# traffic-watcher

Who on the Pi talks to what. A small Python service (Scapy for capture and dissection) that
watches every packet on Wi-Fi, Tailscale and the Docker bridges. It attributes each one to a
**local side** (the Pi itself, or a container by name) and a **remote side** (github.com,
`tailnet: GeorgePC`, `lan: router`...), keeps hourly totals, and notices first contacts.

| What | Where |
|---|---|
| Web page | https://raspberrypi.taild01a7f.ts.net:8449 (tailnet only): totals, per hour, who talks, where it goes, services, new destinations, Pi-hole by device. Ranges 1h / 24h / 7d / 30d |
| Grafana | "Traffic watcher" dashboard (https://raspberrypi.taild01a7f.ts.net:8447/d/traffic-watcher) |
| Metrics | `/metrics` on 127.0.0.1:9101 and 172.17.0.1:9101 (Prometheus job `traffic-watcher`) |
| JSON | `/api/summary?range=24h` |
| History | `data/traffic.db` (SQLite): 30 days of hourly totals, 90 days of events |

## How it works

```
 wlan0 ─┐
 tailscale0 ─┤  Scapy sniff()  ─►  from_scapy()  ─►  Aggregator  ──(every 60 s)──►  SQLite + Prometheus
 br-* ──┘      (not promiscuous)    addresses,         local / remote /                 │
                                    ports, length      service totals                   └► web page
        DNS answers (UDP 53) ─────►  DnsMap: IP → name looked up
 Docker's files, Tailscale API, Pi-hole API, /proc/net/route ─► Names (every 30 s)
```

- **Local side**: on a Docker bridge, the container's address names it (from Docker's own
  `config.v2.json` files, read-only: no Docker API). On Wi-Fi and Tailscale, it's the Pi.
- **NAT**: a container's internet traffic shows up on its bridge, then again on Wi-Fi under
  the Pi's address. It is counted once, on the bridge. The Wi-Fi copy is recognised by
  (protocol, remote address, remote port, local port) seen on a bridge in the last 2 minutes
  (`tw_nat_deduplicated_packets_total`).
- **Remote side**, in order: a container, the Pi itself, multicast/broadcast, a Tailscale peer
  (`tailnet: GeorgePC`), a LAN address (`lan: router`, or Pi-hole's name for it), a name
  from a DNS answer seen earlier, reduced to the registered domain (`api.github.com` →
  `github.com`), a well-known resolver, or else the bare IP (`unresolved` in Prometheus).
- **Services**: named from the non-ephemeral port (https, quic, dns, dns-over-tls, mqtt,
  tailscale...). Unknown ports become `tcp/<port>` below 1024, else `tcp/high`.
- **New destinations**: the first time a local side talks to a named remote (domain, LAN
  device or tailnet peer). The first 24 h are a learning period with no events. Bare IPs never
  raise one (mostly CDNs). Set `NOTIFY_NEW_DESTINATIONS=true` in `compose.yml` to also get
  them on the phone through ntfy (`bureau-alerts`).

## Limits (worth knowing)

- **It sees the Pi's traffic only.** The Pi is on Wi-Fi and isn't the router, so other devices'
  traffic doesn't pass through it. Pi-hole's per-device DNS counts are the view of other
  devices, once they use Pi-hole as their DNS. Today only the Pi itself does.
- **Scapy is slow-ish.** About 150 µs to dissect a packet plus the sniff loop: around
  600 µs per packet in total, so roughly 1,500 packets/s on one core. The Pi normally does
  ~60/s. During big downloads or image pulls the kernel drops what the watcher can't keep up
  with, and **byte totals undercount**. That's shown as "packets missed" on the page and as
  `tw_capture_dropped_packets_total`. (Test, 2026-12-08: 320 MB through a bridge in 0.7 s,
  44 MB counted.) For exact byte counts at any speed, the next step would be the kernel's
  connection-tracking counters, keeping Scapy for DNS and discovery.
- **Encrypted DNS is invisible**: lookups over DNS-over-HTTPS/TLS can't be read, so those
  addresses stay unresolved. So do connections that started before the watcher.
- **Double counting by design**: Tailscale traffic appears on tailscale0 (inside the tunnel)
  and on Wi-Fi as `tailscale` (the encrypted outer packets).

## Day to day

```bash
cd ~/Desktop/pi-projects/traffic-watcher
sudo docker compose up -d --build     # start, or apply code/setting changes
sudo docker compose logs -f
sqlite3 data/traffic.db "SELECT * FROM events ORDER BY ts DESC LIMIT 20"
```

Tests (also run by Forgejo CI on every push, `.forgejo/workflows/ci.yml`):

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -t . -v
```

## Layout

| Path | What |
|---|---|
| `watcher/packets.py` | Scapy packet → (src, dst, proto, ports, length); service names |
| `watcher/aggregate.py` | Local/remote attribution, NAT de-duplication, running totals |
| `watcher/dnsmap.py` | IP → looked-up name, from Scapy-dissected DNS answers |
| `watcher/names.py` | The Pi's addresses, Docker subnets, container names, Tailscale peers, router |
| `watcher/pihole.py` | Pi-hole v6 API client (one session, logged out on stop) |
| `watcher/store.py` | SQLite schema, hourly upserts, new-destination detection, pruning |
| `watcher/web.py` | Web page, JSON, `/metrics`, `/healthz` |
| `watcher/__main__.py` | Threads: capture, flush (60 s), refresh (30 s), Pi-hole (60 s), web |
| `tests/` | Unit tests (unittest, no network or root needed) |
| `compose.yml`, `Dockerfile` | The container |
| `data/` | `traffic.db` (git-ignored) |

## Security

- Host network (it has to see the real interfaces), but every Linux capability is dropped
  except `NET_RAW` (capture) and `DAC_READ_SEARCH` (to read the secret files, which belong to
  george, mode 600). It also runs with `no-new-privileges` and a read-only filesystem apart from
  `data/` and `/tmp`.
- Not promiscuous: it doesn't ask the Wi-Fi card for other devices' frames.
- No Docker API: container names come from Docker's files, mounted read-only.
- The Pi-hole password and ntfy token are read from `~/homelab/secrets`, not copied.
- The page and metrics listen on 127.0.0.1 (published to the tailnet only) and 172.17.0.1
  (containers only, for Prometheus).

## Changes on the Pi itself

- Tailscale serve: `:8449` → `http://127.0.0.1:9101`
  (`tailscale serve --bg --https=8449 http://127.0.0.1:9101`).
- In `../home-dashboard`: Prometheus job `traffic-watcher`, the Grafana dashboard
  `grafana/dashboards/traffic-watcher.json`, and two Homepage tiles under "Network".
