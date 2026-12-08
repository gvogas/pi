# home-dashboard

A start page and metrics for the Raspberry Pi 5 home lab (`~/homelab`). Its own Compose
project (`dashboard`), joined to the home lab's network (`homelab_default`) so it can reach
Uptime Kuma, Pi-hole and ntfy by name. It changes nothing in `~/homelab`.

| Service | Address (tailnet only) | Version | What |
|---|---|---|---|
| Homepage | https://raspberrypi.taild01a7f.ts.net:8446 | v2.9.1 | Start page: every service, its status, Pi-hole stats, Pi CPU/RAM/temp/disk |
| Grafana | https://raspberrypi.taild01a7f.ts.net:8447 | 13.3.2 | Graphs. User `admin`, password in `secrets/grafana-admin-password` |
| Prometheus | http://127.0.0.1:9090 (Pi only) | v3.16.0 | Stores metrics: 30 s interval, 15 days or 1 GB, whichever comes first |
| node-exporter | 172.17.0.1:9100 (containers only) | v1.13.1 | The Pi: CPU, temperature, memory, disk, network |
| cAdvisor | (internal) | v0.61.1 | Each container: CPU, network, disk I/O (memory after the reboot, below) |

Grafana dashboards (folder "Home lab"), loaded from `grafana/dashboards/`:
- **Node Exporter Full** (grafana.com 1860), the home dashboard
- **cadvisor dashboard** (grafana.com 19792)

Prometheus also collects **Uptime Kuma's monitors** (`monitor_status`, `monitor_response_time`)
with the read-only key in `~/homelab/secrets/kuma-api-key`, so they can be graphed or alerted on.

## Day to day

```bash
cd ~/Desktop/pi-projects/home-dashboard
sudo docker compose up -d        # start, or apply changes
sudo docker compose ps
sudo docker compose logs -f <service>
curl -X POST http://127.0.0.1:9090/-/reload    # after editing prometheus/prometheus.yml
```

Homepage reloads `homepage/config/*.yaml` on its own when they change.
Updates: bump the pinned version in `compose.yml`, then `docker compose up -d`.

## Layout

| Path | What |
|---|---|
| `compose.yml` | All five services |
| `prometheus/prometheus.yml` | What is collected |
| `grafana/provisioning/` | Prometheus data source and the dashboard loader |
| `grafana/dashboards/*.json` | Dashboards (export from Grafana and save here to keep a change) |
| `homepage/config/` | `services.yaml` (tiles), `widgets.yaml` (top bar), `settings.yaml` |
| `data/` | Prometheus and Grafana data (git-ignored) |
| `secrets/` | `grafana-admin-password` (mode 600, git-ignored) |
| `.env` | `TZ`, and `HOMELAB_SECRETS` (the Pi-hole password and Kuma key are read from `~/homelab/secrets`, not copied) |
| `host/` | Copies of what was changed on the Pi itself |

## Changes on the Pi itself

- **Tailscale serve** (`host/tailscale-serve.json`): `:8446` → Homepage, `:8447` → Grafana.
  Re-apply with `tailscale serve --bg --https=8446 http://127.0.0.1:3002` and
  `tailscale serve --bg --https=8447 http://127.0.0.1:3000`.
- **Memory cgroup** (2026-12-08): `cgroup_enable=memory cgroup_memory=1` added to
  `/boot/firmware/cmdline.txt` (copy in `host/boot-cmdline.txt`, original at
  `/boot/firmware/cmdline.txt.bak-2026-12-08`). Takes effect at the next reboot; until then
  cAdvisor shows no per-container memory. Check after rebooting:
  `cat /sys/fs/cgroup/cgroup.controllers` lists `memory`.

## Why things are set up this way

- **Everything on 127.0.0.1 or internal**, published only to the tailnet, like the home lab.
- **node-exporter uses the host network** to see the Pi's real interfaces, and listens on the
  docker0 address (172.17.0.1) so containers can reach it and the LAN can't.
- **cAdvisor reads the Docker socket** to name containers, which is root-equivalent; it has no
  published port. Homepage gets no Docker socket at all.
- **Grafana**: only the Prometheus plugin runs (`GF_PLUGINS_DISABLE_PLUGINS`); the others were
  ~20 MB each. Telemetry and update checks are off.
- **Prometheus capped at 1 GB** to spare the 58 GB SD card. Raise it after moving to the SSD.

## Resource use (2026-12-08, idle)

About 600 MB of RAM in total (Grafana ~300, Homepage ~160, Prometheus ~80, cAdvisor ~30,
node-exporter ~20) and ~2.5 GB of images.

## Ideas next

- Grafana alert rules to ntfy (Pi temperature > 75 °C, disk > 90%, a Kuma monitor down 10 min).
- A "Home lab" overview dashboard: Kuma monitors, Pi-hole, temperature on one screen.
- Home Assistant's Prometheus integration, and ntfy's `enable-metrics`.
