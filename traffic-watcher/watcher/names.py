"""Find out what's what: the Pi's addresses and Docker subnets, container names, Tailscale
peers, LAN device names (from Pi-hole) and the router. Refreshed every 30 s."""
from __future__ import annotations

import glob
import http.client
import ipaddress
import json
import logging
import socket
import struct
import subprocess
from typing import Optional

from .aggregate import Topology
from .dnsmap import DnsMap, registered_domain

log = logging.getLogger("names")

# Public resolvers are dialled by address, never looked up, so DNS answers can't name them.
WELL_KNOWN = {
    "1.1.1.1": "cloudflare-dns.com", "1.0.0.1": "cloudflare-dns.com",
    "2606:4700:4700::1111": "cloudflare-dns.com", "2606:4700:4700::1001": "cloudflare-dns.com",
    "9.9.9.9": "quad9.net", "149.112.112.112": "quad9.net", "2620:fe::fe": "quad9.net",
    "8.8.8.8": "dns.google", "8.8.4.4": "dns.google",
}

TAILNET_V4 = ipaddress.ip_network("100.64.0.0/10")
TAILNET_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")


def _ip_from_route_hex(h: str) -> str:
    """/proc/net/route stores IPv4 addresses as little-endian hex."""
    return str(ipaddress.IPv4Address(struct.pack("<L", int(h, 16))))


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path: str):
        super().__init__("local-tailscaled.sock", timeout=5)
        self._path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(5)
        self.sock.connect(self._path)


class Names:
    def __init__(self, docker_dir: str, tailscale_sock: str, dns: DnsMap, hostname: str):
        self.docker_dir = docker_dir
        self.tailscale_sock = tailscale_sock
        self.dns = dns
        self.hostname = hostname
        self.containers: dict[str, str] = {}
        self.peers: dict[str, str] = {}
        self.lan: dict[str, str] = {}   # filled from Pi-hole's network table
        self.gateway: Optional[str] = None
        self.local_addrs: frozenset = frozenset()
        self.bridge_gateways: frozenset = frozenset()

    # -- refresh -------------------------------------------------------------------------
    def refresh(self) -> Topology:
        local, bridge_nets, gateways = self._interfaces()
        self.local_addrs = frozenset(local)
        self.bridge_gateways = frozenset(gateways)
        self.containers = self._containers() or self.containers
        self.peers = self._tailscale_peers() or self.peers
        self.gateway = self._default_gateway()
        return Topology(
            local_addrs=self.local_addrs,
            container_addrs=frozenset(self.containers),
            bridge_nets=tuple(bridge_nets),
        )

    def _interfaces(self):
        """All the Pi's addresses, and the IPv4 subnets of its Docker bridges."""
        local, nets, gateways = set(), [], set()
        try:
            out = subprocess.run(["ip", "-j", "addr"], capture_output=True, text=True, timeout=5).stdout
            for iface in json.loads(out or "[]"):
                name = iface.get("ifname", "")
                for a in iface.get("addr_info", []):
                    ip = ipaddress.ip_address(a["local"])
                    local.add(str(ip))
                    if (name == "docker0" or name.startswith("br-")) and ip.version == 4:
                        nets.append(ipaddress.ip_network(f"{a['local']}/{a['prefixlen']}", strict=False))
                        gateways.add(str(ip))
        except Exception as e:  # keep going with what we had
            log.warning("reading interfaces failed: %s", e)
        return local, nets, gateways

    def _containers(self) -> dict[str, str]:
        """Container addresses -> names, from Docker's own files (no Docker API access)."""
        found: dict[str, str] = {}
        for path in glob.glob(f"{self.docker_dir}/*/config.v2.json"):
            try:
                with open(path) as f:
                    cfg = json.load(f)
                if not cfg.get("State", {}).get("Running"):
                    continue
                name = cfg.get("Name", "").lstrip("/")
                for net in (cfg.get("NetworkSettings", {}).get("Networks") or {}).values():
                    for key in ("IPAddress", "GlobalIPv6Address"):
                        if net.get(key):
                            found[str(ipaddress.ip_address(net[key]))] = name
            except Exception:
                continue
        return found

    def _tailscale_peers(self) -> dict[str, str]:
        try:
            conn = _UnixHTTPConnection(self.tailscale_sock)
            conn.request("GET", "/localapi/v0/status")
            data = json.loads(conn.getresponse().read())
            conn.close()
        except Exception as e:
            log.debug("tailscale status failed: %s", e)
            return {}
        peers: dict[str, str] = {}
        for p in list((data.get("Peer") or {}).values()) + [data.get("Self") or {}]:
            name = p.get("HostName") or p.get("DNSName", "").split(".")[0]
            for ip in p.get("TailscaleIPs") or []:
                peers[str(ipaddress.ip_address(ip))] = name
        return peers

    @staticmethod
    def _default_gateway() -> Optional[str]:
        try:
            with open("/proc/net/route") as f:
                for line in f.readlines()[1:]:
                    parts = line.split()
                    if parts[1] == "00000000" and int(parts[3], 16) & 2:
                        return _ip_from_route_hex(parts[2])
        except OSError:
            pass
        return None

    def set_lan_names(self, names: dict[str, str]) -> None:
        lan = {}
        for ip, name in names.items():
            try:
                lan[str(ipaddress.ip_address(ip))] = name
            except ValueError:
                pass
        self.lan = lan

    # -- naming --------------------------------------------------------------------------
    def local_name(self, key: str) -> str:
        if key == "host":
            return self.hostname
        return self.containers.get(key) or f"container {ipaddress.ip_address(key)}"

    def remote(self, addr: str) -> tuple[str, str]:
        """(name, kind) for the far end. kind: container, pi, tailnet, lan, multicast,
        localhost, domain, ip. Unnamed internet addresses come back as (ip text, "ip")."""
        ip = ipaddress.ip_address(addr)
        if addr in self.containers:
            return self.containers[addr], "container"
        if addr in self.local_addrs or addr in self.bridge_gateways:
            return self.hostname, "pi"
        if ip.is_multicast or (ip.version == 4 and ip.packed[3] == 255 and ip.is_private) or addr == "255.255.255.255":
            return "multicast/broadcast", "multicast"
        if ip.is_loopback:
            return "localhost", "localhost"
        if ip in TAILNET_V4 or ip in TAILNET_V6:
            return f"tailnet: {self.peers.get(addr, str(ip))}", "tailnet"
        if ip.is_private or ip.is_link_local:
            if addr == self.gateway:
                return "lan: router", "lan"
            return f"lan: {self.lan.get(addr, str(ip))}", "lan"
        name = self.dns.name(addr) or WELL_KNOWN.get(addr)
        if name:
            return registered_domain(name), "domain"
        return str(ip), "ip"
