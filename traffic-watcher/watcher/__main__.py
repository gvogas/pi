"""Run the watcher: capture thread, a flusher every minute, a name refresher, the web server.

Settings come from environment variables (see compose.yml).
"""
from __future__ import annotations

import logging
import os
import signal
import socket
import struct
import threading
import time
import urllib.request

from prometheus_client import Counter, Gauge

from scapy.arch.linux import L2ListenSocket
from scapy.config import conf
from scapy.layers.dns import DNS
from scapy.sendrecv import sniff

from .aggregate import Aggregator, interface_kind
from .dnsmap import DnsMap
from .names import Names
from .packets import LAYERS, PROTO_UDP, from_scapy, service_name
from .pihole import PiHole
from .store import Store
from .web import serve

log = logging.getLogger("watcher")

SNIFF_ROUND = 300  # seconds; sniffing restarts this often to pick up new Docker bridges
SOL_PACKET, PACKET_STATISTICS = 263, 6
RCVBUF = 4 * 1024 * 1024  # asked for; the kernel caps it at net.core.rmem_max

M_BYTES = Counter("tw_bytes", "Bytes by local side, remote, service and direction",
                  ["local", "remote", "service", "direction"])
M_IFACE = Counter("tw_interface_bytes", "Bytes seen per interface", ["interface", "direction"])
M_PACKETS = Counter("tw_capture_packets", "Packets captured")
M_DROPS = Counter("tw_capture_dropped_packets", "Packets the kernel dropped because the watcher fell behind", ["interface"])
M_NAT = Counter("tw_nat_deduplicated_packets", "Wi-Fi packets skipped as a container's (already counted on its bridge)")
M_NEW = Counter("tw_new_destinations", "First contacts between a local side and a named remote", ["local"])
M_DNS = Gauge("tw_dns_names", "Addresses currently named from DNS answers")
M_FLUSH = Gauge("tw_last_flush_timestamp_seconds", "When totals were last written")
M_PH_Q = Gauge("tw_pihole_client_queries", "Pi-hole DNS queries per client, last 24 h", ["client"])
M_PH_B = Gauge("tw_pihole_client_blocked", "Pi-hole blocked queries per client, last 24 h", ["client"])
M_PH_TOTAL = Gauge("tw_pihole_queries", "Pi-hole queries, last 24 h", ["status"])


def env(name: str, default: str) -> str:
    return os.environ.get(name, default)


class App:
    def __init__(self):
        self.dns = DnsMap()
        self.names = Names(
            docker_dir=env("DOCKER_CONTAINERS_DIR", "/docker/containers"),
            tailscale_sock=env("TAILSCALE_SOCKET", "/run/tailscale/tailscaled.sock"),
            dns=self.dns,
            hostname=env("PI_NAME", socket.gethostname()),
        )
        self.agg = Aggregator()
        self.store = Store(env("DB_PATH", "/data/traffic.db"),
                           learning_hours=float(env("LEARNING_HOURS", "24")),
                           retention_days=int(env("RETENTION_DAYS", "30")))
        pw_file = env("PIHOLE_PASSWORD_FILE", "/run/secrets/pihole_password")
        self.pihole = PiHole(env("PIHOLE_URL", "http://127.0.0.1:8081"),
                             open(pw_file).read().strip()) if os.path.exists(pw_file) else None
        self.max_remote_labels = int(env("MAX_REMOTE_LABELS", "200"))
        self.remote_labels: set[str] = set()
        self.ntfy_url = env("NTFY_URL", "")
        self.ntfy_token_file = env("NTFY_TOKEN_FILE", "")
        self.notify_new = env("NOTIFY_NEW_DESTINATIONS", "false").lower() == "true"
        self.rate_out = self.rate_in = self.packets_per_s = 0.0
        self.capture_drops = 0
        self._socks: dict = {}  # open Scapy sockets -> interface name
        self.last_flush = time.time()
        self.stop = threading.Event()

    # -- capture (Scapy) ----------------------------------------------------------------
    def interfaces(self) -> list[str]:
        """Wi-Fi/Ethernet, tailscale0 and the Docker bridges that exist right now."""
        names = []
        for name in os.listdir("/sys/class/net"):
            if interface_kind(name):
                try:
                    with open(f"/sys/class/net/{name}/operstate") as f:
                        state = f.read().strip()
                except OSError:
                    continue
                # Bridges with no containers report "down" but still carry nothing: skip them.
                if state != "down":
                    names.append(name)
        return sorted(names)

    def on_packet(self, p) -> None:
        """Scapy calls this for every captured packet."""
        parsed = from_scapy(p)
        if parsed is None:
            return
        pkt, length = parsed
        if pkt.proto == PROTO_UDP and pkt.sport == 53:
            dns = p.getlayer(DNS)
            if dns is not None:
                self.dns.observe(dns)
        ifname = p.sniffed_on
        kind = self._kinds.get(ifname)
        if kind is None:
            kind = self._kinds[ifname] = interface_kind(ifname) or "lan"
        self.agg.add(kind, ifname, pkt, length, float(p.time))

    def capture(self) -> None:
        conf.layers.filter(LAYERS)  # dissect only what we use
        self._kinds: dict[str, str] = {}
        while not self.stop.is_set():
            ifaces = self.interfaces()
            log.info("capturing with Scapy on %s", ", ".join(ifaces))
            # Our own Scapy sockets (not promiscuous: this Pi's traffic only), so the flusher
            # can read the kernel's drop counter on each of them.
            socks = {}
            try:
                for name in ifaces:
                    s = L2ListenSocket(iface=name, promisc=False)
                    s.ins.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, RCVBUF)
                    socks[s] = name
                self._socks = socks
                sniff(opened_socket=socks, prn=self.on_packet, store=False, timeout=SNIFF_ROUND,
                      stop_filter=lambda _p: self.stop.is_set())
            except Exception:
                log.exception("capture failed; retrying in 10 s")
                self.stop.wait(10)
            finally:
                self._read_drops()
                self._socks = {}
                for s in socks:
                    try:
                        s.close()
                    except Exception:
                        pass

    def _read_drops(self) -> None:
        """Add the kernel's per-socket drop counts (they reset each time they are read)."""
        for s, name in list(self._socks.items()):
            try:
                _pkts, drops = struct.unpack("II", s.ins.getsockopt(SOL_PACKET, PACKET_STATISTICS, 8))
            except OSError:
                continue
            if drops:
                self.capture_drops += drops
                M_DROPS.labels(name).inc(drops)

    # -- once a minute -------------------------------------------------------------------
    def flush(self) -> None:
        now = time.time()
        elapsed = max(now - self.last_flush, 1.0)
        totals = self.agg.take(now)
        names = self.names
        merged: dict[tuple, list] = {}
        for (local, remote, proto, port), (b_out, b_in, pk) in totals.flows.items():
            lname = names.local_name(local)
            rname, kind = names.remote(remote)
            svc = service_name(proto, port)
            v = merged.setdefault((lname, rname, kind, svc), [0, 0, 0])
            v[0] += b_out
            v[1] += b_in
            v[2] += pk
        rows = [(l, r, k, s, o, i, p) for (l, r, k, s), (o, i, p) in merged.items()]
        new = self.store.write(rows, now) if rows else []

        sent = recv = 0
        for l, r, k, s, o, i, _ in rows:
            label = self._remote_label(r, k)
            if o:
                M_BYTES.labels(l, label, s, "out").inc(o)
            if i:
                M_BYTES.labels(l, label, s, "in").inc(i)
            sent += o
            recv += i
        for (iface, direction), b in totals.interfaces.items():
            M_IFACE.labels(iface, direction).inc(b)
        M_PACKETS.inc(totals.packets)
        self._read_drops()
        M_NAT.inc(totals.skipped_nat)
        M_DNS.set(len(self.dns))
        self.rate_out, self.rate_in = sent / elapsed, recv / elapsed
        self.packets_per_s = totals.packets / elapsed
        for local, remote, svc in new:
            M_NEW.labels(local).inc()
            log.info("new destination: %s -> %s (%s)", local, remote, svc)
            if self.notify_new:
                self._notify(f"{local} talked to {remote} ({svc}) for the first time")
        self.last_flush = now
        M_FLUSH.set(now)

    def _remote_label(self, remote: str, kind: str) -> str:
        """Keep Prometheus label counts bounded: bare IPs are grouped, and past
        MAX_REMOTE_LABELS distinct names the rest become "other" (SQLite keeps them all)."""
        if kind == "ip":
            return "unresolved"
        if remote in self.remote_labels:
            return remote
        if len(self.remote_labels) < self.max_remote_labels:
            self.remote_labels.add(remote)
            return remote
        return "other"

    def _notify(self, message: str) -> None:
        if not self.ntfy_url:
            return
        try:
            headers = {"Title": "Traffic watcher", "Tags": "satellite"}
            if self.ntfy_token_file and os.path.exists(self.ntfy_token_file):
                headers["Authorization"] = "Bearer " + open(self.ntfy_token_file).read().strip()
            urllib.request.urlopen(urllib.request.Request(
                self.ntfy_url, data=message.encode(), headers=headers, method="POST"), timeout=10)
        except Exception as ex:
            log.warning("ntfy failed: %s", ex)

    def refresh(self) -> None:
        self.agg.topology = self.names.refresh()

    def poll_pihole(self) -> None:
        if not self.pihole:
            return
        ph = self.pihole
        ph.poll()
        if not ph.ok:
            return
        self.names.set_lan_names(ph.device_names)
        M_PH_Q.clear()
        M_PH_B.clear()
        for c in ph.top_clients:
            M_PH_Q.labels(ph.client_label(c)).set(c.get("count", 0))
        for c in ph.top_blocked_clients:
            M_PH_B.labels(ph.client_label(c)).set(c.get("count", 0))
        q = ph.summary.get("queries", {})
        M_PH_TOTAL.labels("total").set(q.get("total", 0))
        M_PH_TOTAL.labels("blocked").set(q.get("blocked", 0))

    # -- main ----------------------------------------------------------------------------
    def every(self, seconds: float, fn, name: str) -> None:
        def loop():
            while not self.stop.wait(seconds):
                try:
                    fn()
                except Exception:
                    log.exception("%s failed", name)
        threading.Thread(target=loop, name=name, daemon=True).start()

    def run(self) -> None:
        self.refresh()
        self.poll_pihole()
        servers = []
        for hp in env("LISTEN", "127.0.0.1:9101").split(","):
            host, port = hp.rsplit(":", 1)
            try:
                srv = serve(self, host, int(port))
            except OSError as ex:
                log.error("can't listen on %s: %s", hp, ex)
                continue
            threading.Thread(target=srv.serve_forever, name=f"web-{hp}", daemon=True).start()
            servers.append(srv)
            log.info("web page and /metrics on http://%s", hp)
        self.every(30, self.refresh, "refresh")
        self.every(60, self.flush, "flush")
        self.every(60, self.poll_pihole, "pihole")
        capture = threading.Thread(target=self.capture, name="capture", daemon=True)
        capture.start()

        def shutdown(*_):
            self.stop.set()
        signal.signal(signal.SIGTERM, shutdown)
        signal.signal(signal.SIGINT, shutdown)
        self.stop.wait()
        log.info("stopping: writing the last totals")
        try:
            self.flush()
        finally:
            if self.pihole:
                self.pihole.logout()
            for srv in servers:
                srv.shutdown()


def main() -> None:
    logging.basicConfig(level=env("LOG_LEVEL", "INFO"), format="%(asctime)s %(name)s %(levelname)s %(message)s")
    App().run()


if __name__ == "__main__":
    main()
