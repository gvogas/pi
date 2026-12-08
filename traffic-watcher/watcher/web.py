"""The web page (/), JSON (/api/summary), Prometheus metrics (/metrics) and /healthz."""
from __future__ import annotations

import html
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

RANGES = {"1h": 3600, "24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}


def human(n: float) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} TB"


def ago(ts: int, now: float) -> str:
    s = int(now - ts)
    if s < 90:
        return f"{s} s ago"
    if s < 5400:
        return f"{s // 60} min ago"
    if s < 172800:
        return f"{s // 3600} h ago"
    return f"{s // 86400} d ago"


e = html.escape

CSS = """
:root{--bg:#f6f7f9;--card:#fff;--fg:#1d2330;--muted:#667085;--line:#e4e7ec;--out:#3b6fd8;--in:#20a084;--warn:#c4590c}
@media (prefers-color-scheme:dark){:root{--bg:#0f1218;--card:#171b23;--fg:#e6e8ec;--muted:#98a2b3;--line:#283040;--out:#6f9bff;--in:#3cc9a5;--warn:#f59e4b}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
header{display:flex;flex-wrap:wrap;gap:12px;align-items:baseline;justify-content:space-between;padding:20px 16px 8px;max-width:1200px;margin:auto}
h1{font-size:20px;margin:0}h2{font-size:14px;margin:0 0 10px;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:.04em}
nav a{color:var(--muted);text-decoration:none;padding:4px 10px;border-radius:999px;border:1px solid var(--line);margin-left:4px}
nav a.on{background:var(--fg);color:var(--bg);border-color:var(--fg)}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:14px;padding:8px 16px 32px;max-width:1200px;margin:auto}
section{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px;overflow-x:auto}
section.wide{grid-column:1/-1}
table{width:100%;border-collapse:collapse}td,th{padding:5px 6px;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap}
th{color:var(--muted);font-weight:500;font-size:12px}td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
tr:last-child td{border-bottom:0}.muted{color:var(--muted)}.tag{font-size:11px;color:var(--muted);border:1px solid var(--line);border-radius:6px;padding:0 5px;margin-left:4px}
.stats{display:flex;flex-wrap:wrap;gap:22px}.stat b{display:block;font-size:22px;font-variant-numeric:tabular-nums}.stat span{color:var(--muted);font-size:12px}
.bar{display:inline-block;height:8px;border-radius:4px;vertical-align:middle;margin-right:1px}
.out{background:var(--out)}.in{background:var(--in)}.warn{color:var(--warn)}
svg text{fill:var(--muted);font-size:10px}.legend span{margin-right:12px;font-size:12px;color:var(--muted)}
"""


def _bar(out_b: int, in_b: int, peak: int) -> str:
    peak = max(peak, 1)
    wo, wi = 120 * out_b / peak, 120 * in_b / peak
    return f'<span class="bar out" style="width:{wo:.0f}px"></span><span class="bar in" style="width:{wi:.0f}px"></span>'


def _chart(rows: list, since: int, now: float) -> str:
    """Hourly bars, sent (up) and received (down)."""
    if not rows:
        return '<p class="muted">No data yet: totals are written once a minute.</p>'
    data = {h: (o or 0, i or 0) for h, o, i in rows}
    start = since // 3600 * 3600
    hours = list(range(start, int(now // 3600 * 3600) + 1, 3600))[-24 * 7:]
    peak = max(max(o, i) for o, i in data.values()) or 1
    w, h, mid = 1000, 160, 80
    bw = w / max(len(hours), 1)
    parts = [f'<svg viewBox="0 0 {w} {h + 14}" width="100%" height="{h + 14}" preserveAspectRatio="none" role="img" aria-label="Traffic per hour">']
    for k, hr in enumerate(hours):
        o, i = data.get(hr, (0, 0))
        ho, hi = (mid - 4) * o / peak, (mid - 4) * i / peak
        x = k * bw
        parts.append(f'<rect x="{x:.1f}" y="{mid - ho:.1f}" width="{max(bw - 1, 1):.1f}" height="{ho:.1f}" fill="var(--out)"><title>{time.strftime("%a %H:00", time.localtime(hr))}: sent {human(o)}, received {human(i)}</title></rect>')
        parts.append(f'<rect x="{x:.1f}" y="{mid}" width="{max(bw - 1, 1):.1f}" height="{hi:.1f}" fill="var(--in)"><title>{time.strftime("%a %H:00", time.localtime(hr))}: sent {human(o)}, received {human(i)}</title></rect>')
    step = max(1, len(hours) // 8)
    for k in range(0, len(hours), step):
        parts.append(f'<text x="{k * bw + 2:.0f}" y="{h + 12}">{time.strftime("%a %H:00" if len(hours) > 24 else "%H:00", time.localtime(hours[k]))}</text>')
    parts.append(f'<text x="{w - 4}" y="10" text-anchor="end">peak {human(peak)}/h</text></svg>')
    return "".join(parts) + '<div class="legend"><span>▲ sent</span><span>▼ received</span></div>'


def render(app, rng: str) -> str:
    now = time.time()
    since = int(now - RANGES[rng])
    since_hour = since // 3600 * 3600
    st = app.store
    locals_ = st.top_locals(since_hour)
    remotes = st.top_remotes(since_hour)
    services = st.top_services(since_hour)
    events = st.events(int(now - 7 * 86400))
    total_out = sum(r[1] or 0 for r in locals_)
    total_in = sum(r[2] or 0 for r in locals_)
    nav = "".join(f'<a class="{"on" if k == rng else ""}" href="?range={k}">{k}</a>' for k in RANGES)
    learning_note = ""
    if st.learning(now):
        left = (st.started + st.learning_seconds - now) / 3600
        learning_note = (f'<p class="warn">Learning for another {left:.0f} h: until then every destination '
                         'counts as normal and no "new destination" events are recorded.</p>')

    out = [f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="60">
<title>Traffic watcher</title><style>{CSS}</style></head><body>
<header><h1>Traffic watcher <span class="muted" style="font-size:13px;font-weight:400">on {e(app.names.hostname)}</span></h1><nav>{nav}</nav></header><main>
<section class="wide"><div class="stats">
<div class="stat"><b>{human(total_out)}</b><span>sent ({rng})</span></div>
<div class="stat"><b>{human(total_in)}</b><span>received ({rng})</span></div>
<div class="stat"><b>{human(app.rate_out)}/s</b><span>sending now (1 min)</span></div>
<div class="stat"><b>{human(app.rate_in)}/s</b><span>receiving now (1 min)</span></div>
<div class="stat"><b>{len(app.dns):,}</b><span>addresses named from DNS</span></div>
<div class="stat"><b>{app.packets_per_s:,.0f}/s</b><span>packets captured (1 min)</span></div>
<div class="stat"><b>{app.capture_drops:,}</b><span>packets missed (watcher too slow)</span></div>
</div>{learning_note}</section>
<section class="wide"><h2>Per hour</h2>{_chart(st.hourly(since_hour), since_hour, now)}</section>"""]

    peak = max([(r[1] or 0) + (r[2] or 0) for r in locals_] or [1])
    out.append('<section><h2>On the Pi: who talks</h2><table><tr><th>Local</th><th class="n">Sent</th><th class="n">Received</th><th class="n">Destinations</th><th></th></tr>')
    for local, o, i, n in locals_:
        out.append(f'<tr><td>{e(local)}</td><td class="n">{human(o)}</td><td class="n">{human(i)}</td><td class="n">{n}</td><td>{_bar(o or 0, i or 0, peak)}</td></tr>')
    out.append("</table></section>")

    out.append('<section><h2>Services</h2><table><tr><th>Service</th><th class="n">Sent</th><th class="n">Received</th><th class="n">Destinations</th></tr>')
    for svc, o, i, n in services:
        out.append(f'<tr><td>{e(svc)}</td><td class="n">{human(o)}</td><td class="n">{human(i)}</td><td class="n">{n}</td></tr>')
    out.append("</table></section>")

    peak = max([(r[4] or 0) + (r[5] or 0) for r in remotes] or [1])
    out.append('<section class="wide"><h2>Where it goes</h2><table><tr><th>Remote</th><th>Talked to by</th><th>Services</th><th class="n">Sent</th><th class="n">Received</th><th></th></tr>')
    for remote, kind, locs, svcs, o, i in remotes:
        tag = "" if kind == "domain" else f'<span class="tag">{e(kind)}</span>'
        out.append(f'<tr><td>{e(remote)}{tag}</td><td class="muted">{e((locs or "")[:60])}</td><td class="muted">{e((svcs or "")[:40])}</td><td class="n">{human(o)}</td><td class="n">{human(i)}</td><td>{_bar(o or 0, i or 0, peak)}</td></tr>')
    out.append("</table></section>")

    out.append('<section><h2>New destinations (7 days)</h2>')
    if events:
        out.append('<table><tr><th>When</th><th>Local</th><th>First talked to</th><th>Service</th></tr>')
        for ts, local, remote, svc in events:
            out.append(f'<tr><td class="muted">{ago(ts, now)}</td><td>{e(local)}</td><td>{e(remote)}</td><td class="muted">{e(svc)}</td></tr>')
        out.append("</table>")
    else:
        out.append('<p class="muted">None yet.</p>')
    out.append("</section>")

    ph = app.pihole
    out.append('<section><h2>DNS by device (Pi-hole, 24 h)</h2>')
    if ph and ph.ok:
        q = ph.summary.get("queries", {})
        out.append(f'<p class="muted">{q.get("total", 0):,} queries, {q.get("blocked", 0):,} blocked ({q.get("percent_blocked", 0):.1f}%). Devices show up here once they use Pi-hole as their DNS.</p>')
        out.append('<table><tr><th>Device</th><th class="n">Queries</th></tr>')
        for c in ph.top_clients:
            out.append(f'<tr><td>{e(ph.client_label(c))} <span class="muted">{e(c.get("ip", ""))}</span></td><td class="n">{c.get("count", 0):,}</td></tr>')
        out.append("</table>")
        if ph.top_blocked_domains:
            out.append('<h2 style="margin-top:14px">Most blocked</h2><table>')
            for d in ph.top_blocked_domains[:10]:
                out.append(f'<tr><td>{e(d.get("domain", ""))}</td><td class="n">{d.get("count", 0):,}</td></tr>')
            out.append("</table>")
    else:
        out.append('<p class="muted">Pi-hole not reachable.</p>')
    out.append("</section></main></body></html>")
    return "".join(out)


def summary(app, rng: str) -> dict:
    now = time.time()
    since = int(now - RANGES[rng]) // 3600 * 3600
    st = app.store
    return {
        "range": rng,
        "rate": {"out": app.rate_out, "in": app.rate_in},
        "locals": [dict(zip(("local", "bytes_out", "bytes_in", "destinations"), r)) for r in st.top_locals(since)],
        "remotes": [dict(zip(("remote", "kind", "locals", "services", "bytes_out", "bytes_in"), r)) for r in st.top_remotes(since)],
        "services": [dict(zip(("service", "bytes_out", "bytes_in", "destinations"), r)) for r in st.top_services(since)],
        "events": [dict(zip(("ts", "local", "remote", "service"), r)) for r in st.events(int(now - 7 * 86400))],
    }


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            url = urlparse(self.path)
            rng = parse_qs(url.query).get("range", ["24h"])[0]
            if rng not in RANGES:
                rng = "24h"
            try:
                if url.path == "/":
                    self._send(200, render(app, rng).encode(), "text/html; charset=utf-8")
                elif url.path == "/api/summary":
                    self._send(200, json.dumps(summary(app, rng)).encode(), "application/json")
                elif url.path == "/metrics":
                    self._send(200, generate_latest(), CONTENT_TYPE_LATEST)
                elif url.path == "/healthz":
                    healthy = time.time() - app.last_flush < 180
                    self._send(200 if healthy else 503, b"ok" if healthy else b"stale", "text/plain")
                else:
                    self._send(404, b"not found", "text/plain")
            except Exception as ex:  # never kill the server over one page
                self._send(500, f"error: {ex}".encode(), "text/plain")

    return Handler


def serve(app, host: str, port: int) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer((host, port), make_handler(app))
    srv.daemon_threads = True
    return srv
