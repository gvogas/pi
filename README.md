# Raspberry Pi home lab

A Raspberry Pi 5 that runs my own Git server, monitoring and network traffic watcher. Everything runs in Docker Compose, and the web pages are reachable only over my private Tailscale network.

| Project | What it does | Built with |
|---|---|---|
| [git-server](git-server/) | A self-hosted GitHub: repos, issues, pull requests, and a runner that runs CI jobs on the Pi | Forgejo, Forgejo Actions, Docker-in-Docker |
| [home-dashboard](home-dashboard/) | A start page for every service, plus graphs for the Pi and each container | Homepage, Prometheus, Grafana, node-exporter, cAdvisor |
| [traffic-watcher](traffic-watcher/) | A Python service I wrote that shows which container talks to which site, and flags new destinations | Python, Scapy, SQLite |

The Git server and dashboard run existing open-source software that I configured. The traffic watcher is my own code, with unit tests that run on the Pi's own CI runner.

## How it fits together

```mermaid
flowchart LR
    me["My devices"] -->|Tailscale, HTTPS| serve["tailscale serve"]

    subgraph pi["Raspberry Pi 5"]
        serve --> homepage["Homepage"]
        serve --> grafana["Grafana"]
        serve --> forgejo["Forgejo"]
        serve --> watcher["Traffic watcher"]

        grafana --> prometheus["Prometheus"]
        prometheus --> exporters["node-exporter, cAdvisor"]
        prometheus --> watcher

        runner["CI runner"] --> forgejo
        runner --> dind["Separate Docker daemon<br/>for CI jobs"]
    end
```

## Decisions worth a look

- **Nothing is open to the internet.** The web services listen on local addresses, and `tailscale serve` publishes them to my own devices over HTTPS.
- **CI jobs never touch the Pi's main Docker daemon.** Access to that daemon is as good as root, so jobs run as unprivileged containers inside a separate one. [More on the isolation](git-server/README.md#how-the-ci-is-isolated), including what it doesn't protect against.
- **The traffic watcher counts container traffic once.** The same packet appears on a Docker bridge and again on Wi-Fi under the Pi's address, so the watcher matches the two and drops the copy. [How it works](traffic-watcher/README.md#how-it-works)
- **The watcher runs with few permissions.** It drops every Linux capability except the two it needs, and its filesystem is read-only apart from its data folder and `/tmp`.
- **Storage is capped.** Prometheus keeps 15 days or 1 GB of metrics, whichever comes first, to spare the SD card.

## Known limits

- The traffic watcher sees only the Pi's own traffic, because the Pi isn't the router.
- During very large downloads it can't keep up with every packet, so its totals come out low. The page shows how many it missed.

## Running it

Each folder is its own Compose project, with a README covering setup, updates and layout. These files describe my Pi, so hostnames, paths and secrets need changing before they'd work on another one. Secrets and data stay out of Git.

The dashboard and the traffic watcher also connect to other services on the same Pi that aren't in this repo, such as Pi-hole, Uptime Kuma and ntfy.
