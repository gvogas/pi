# git-server

Your own GitHub-like site on the Pi: **Forgejo** (repos, issues, pull requests, Actions) and a
**Forgejo Actions runner** that runs CI jobs on the Pi. Its own Compose project (`git-server`).

| What | Address (tailnet only) | Version |
|---|---|---|
| Forgejo web | https://raspberrypi.taild01a7f.ts.net:8448 | 17.0.2 (rootless image) |
| Git over SSH | `ssh://git@raspberrypi.taild01a7f.ts.net:2222/<owner>/<repo>.git` | Forgejo's built-in SSH server |
| Git over HTTPS | `https://raspberrypi.taild01a7f.ts.net:8448/<owner>/<repo>.git` | password or access token |
| Runner | (internal) `raspberrypi`, labels `docker`, `ubuntu-latest` | 13.2.2 |
| CI Docker daemon | (internal, `ci` network only) | docker 29.10.0-dind |

Login: user **george**, password in `secrets/forgejo-admin-password`. Registration is off,
every repo is private by default, and nothing is visible without signing in.
The email on the account is a placeholder (`george@raspberrypi.local`): change it in
Settings if you like; mail is off anyway.

## Using it

```bash
# From any machine on the tailnet (add its SSH public key in Settings → SSH keys first;
# the Pi's own ~/.ssh/id_ed25519.pub is already added)
git clone ssh://git@raspberrypi.taild01a7f.ts.net:2222/george/ci-hello.git

# Push an existing repo to a new Forgejo repo (create it on the web first, or push-to-create
# is off, so use the "+" → New repository button)
git remote add pi ssh://git@raspberrypi.taild01a7f.ts.net:2222/george/<repo>.git
git push pi main
```

**Mirror a GitHub repo**: "+" → New migration → GitHub, paste the URL, tick "This repository
will be a mirror". Forgejo pulls it every 8 hours (a backup of your GitHub work on the Pi).
Private repos need a GitHub token with read access.

## CI (Forgejo Actions)

Workflows go in `.forgejo/workflows/*.yml` and use the same syntax as GitHub Actions.
`runs-on: docker` (or `ubuntu-latest`) runs the job in `node:22.23.5-bookworm` on the Pi.
`actions/checkout@v4` and most GitHub actions work (fetched from data.forgejo.org).
Example: `examples/ci-hello/` (also the `george/ci-hello` repo, its first run passed:
aarch64, 4 cores, Debian 12).

To use another image for a job: `container: python:3.13-slim` under the job.

```bash
cd ~/Desktop/pi-projects/git-server
sudo docker compose up -d          # start, or apply changes
sudo docker compose ps
sudo docker compose logs -f runner # watch jobs being picked up
```

Updates: bump the pinned versions in `compose.yml`, then `docker compose up -d`.

## How the CI is isolated

```
Pi's Docker ── forgejo (172.30.10.10 on ci) ── runner ──► dind (own dockerd, privileged)
                                                             └─ job containers (unprivileged)
```

- Jobs never touch the Pi's Docker daemon (which runs the home lab and is root-equivalent).
  They run inside a separate Docker daemon (`dind`), as ordinary unprivileged containers,
  with no Docker socket mounted in (`docker_host: "-"`).
- `dind` itself is privileged (Docker-in-Docker needs it): a job would have to escape its
  container and then dind to reach the Pi. Fine for your own code. **Don't run untrusted
  code** (someone else's pull requests) on it.
- Job containers can't use Docker's DNS, so they reach Forgejo through
  `--add-host=forgejo:172.30.10.10` (`runner/config.yml`) on the fixed `ci` subnet.
- One job at a time (`capacity: 1`), 1 hour limit.

## Layout

| Path | What |
|---|---|
| `compose.yml` | Forgejo, dind, runner |
| `runner/config.yml` | Runner settings: labels (images), capacity, job options |
| `examples/ci-hello/` | A sample workflow |
| `data/forgejo/` | Repos, SQLite database, app.ini (git-ignored, back up) |
| `data/runner/.runner` | Runner registration (git-ignored) |
| `data/dind/` | Images and caches of the CI daemon (git-ignored, can be deleted) |
| `secrets/` | `forgejo-admin-password`, `forgejo-setup-token` (API token used for setup; delete it in Settings → Applications when no longer needed) |
| `host/tailscale-serve.json` | Copy of the Tailscale serve settings |

## Changes on the Pi itself

- **Tailscale serve**: `:8448` → `http://127.0.0.1:3003` (web),
  TCP `:2222` → `127.0.0.1:2222` (SSH). Re-apply with
  `tailscale serve --bg --https=8448 http://127.0.0.1:3003` and
  `tailscale serve --bg --tcp=2222 tcp://127.0.0.1:2222`.
- Forgejo's web port is also published on `172.17.0.1:3003` (docker0: containers only, not the
  LAN) so the dashboard's Homepage can check it's up.

## Re-registering the runner

```bash
TOKEN=$(sudo docker exec forgejo forgejo actions generate-runner-token)
sudo docker compose run --rm --no-deps runner forgejo-runner register --no-interactive \
  --config /data/config.yml --instance http://forgejo:3000 --token "$TOKEN" --name raspberrypi
sudo docker compose restart runner
```

## Disk

Forgejo and its runner images are ~1 GB; the CI daemon's job image (node, ~1 GB) and caches
live in `data/dind/` and grow with use. Clean them with
`sudo docker exec forgejo-dind docker system prune -af`. Move CI here to the SSD when it arrives.
