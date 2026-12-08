"""SQLite history: hourly totals per (local, remote, service), first/last time each local
thing talked to each remote name, and "new destination" events. Written once a minute."""
from __future__ import annotations

import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS flows (
    hour        INTEGER NOT NULL,   -- unix time, start of the hour
    local       TEXT    NOT NULL,   -- "raspberrypi" or a container name
    remote      TEXT    NOT NULL,   -- github.com, "lan: router", "tailnet: GeorgePC", an IP...
    remote_kind TEXT    NOT NULL,   -- domain, ip, lan, tailnet, pi, container, multicast
    service     TEXT    NOT NULL,   -- https, dns, tcp/high...
    bytes_out   INTEGER NOT NULL DEFAULT 0,
    bytes_in    INTEGER NOT NULL DEFAULT 0,
    packets     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (hour, local, remote, service)
);
CREATE INDEX IF NOT EXISTS flows_hour ON flows(hour);
CREATE TABLE IF NOT EXISTS seen (
    local      TEXT NOT NULL,
    remote     TEXT NOT NULL,
    first_seen INTEGER NOT NULL,
    last_seen  INTEGER NOT NULL,
    PRIMARY KEY (local, remote)
);
CREATE TABLE IF NOT EXISTS events (
    ts     INTEGER NOT NULL,
    kind   TEXT    NOT NULL,      -- new-destination
    local  TEXT    NOT NULL,
    remote TEXT    NOT NULL,
    detail TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class Store:
    def __init__(self, path: str, learning_hours: float = 24, retention_days: int = 30):
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)
        self.lock = threading.Lock()
        self.learning_seconds = learning_hours * 3600
        self.retention_days = retention_days
        row = self.db.execute("SELECT value FROM meta WHERE key='started'").fetchone()
        if row:
            self.started = int(row[0])
        else:
            self.started = int(time.time())
            self.db.execute("INSERT INTO meta VALUES ('started', ?)", (str(self.started),))
        self._seen = {(l, r) for l, r in self.db.execute("SELECT local, remote FROM seen")}
        self._last_prune = 0.0

    def learning(self, now: float) -> bool:
        return now - self.started < self.learning_seconds

    def write(self, rows: list[tuple], now: float) -> list[tuple[str, str, str]]:
        """rows: (local, remote, remote_kind, service, bytes_out, bytes_in, packets).
        Returns the new (local, remote, service) destinations that deserve an event."""
        hour = int(now // 3600 * 3600)
        ts = int(now)
        new_events = []
        with self.lock:
            self.db.execute("BEGIN")
            self.db.executemany(
                """INSERT INTO flows VALUES (?,?,?,?,?,?,?,?)
                   ON CONFLICT(hour, local, remote, service) DO UPDATE SET
                     bytes_out = bytes_out + excluded.bytes_out,
                     bytes_in  = bytes_in  + excluded.bytes_in,
                     packets   = packets   + excluded.packets""",
                [(hour, *r) for r in rows],
            )
            pairs = {}
            for local, remote, kind, service, *_ in rows:
                pairs.setdefault((local, remote), (kind, service))
            for (local, remote), (kind, service) in pairs.items():
                if (local, remote) not in self._seen:
                    self._seen.add((local, remote))
                    # Only named destinations: bare internet IPs are mostly CDNs and would flood.
                    if kind in ("domain", "tailnet", "lan") and not self.learning(now):
                        new_events.append((local, remote, service))
            self.db.executemany(
                """INSERT INTO seen VALUES (?,?,?,?)
                   ON CONFLICT(local, remote) DO UPDATE SET last_seen = excluded.last_seen""",
                [(l, r, ts, ts) for (l, r) in pairs],
            )
            self.db.executemany(
                "INSERT INTO events VALUES (?, 'new-destination', ?, ?, ?)",
                [(ts, l, r, s) for l, r, s in new_events],
            )
            self.db.execute("COMMIT")
            if now - self._last_prune > 3600:
                self._prune(now)
        return new_events

    def _prune(self, now: float) -> None:
        self._last_prune = now
        self.db.execute("DELETE FROM flows WHERE hour < ?", (int(now - self.retention_days * 86400),))
        self.db.execute("DELETE FROM events WHERE ts < ?", (int(now - 90 * 86400),))

    # -- queries for the web page ------------------------------------------------------
    def query(self, sql: str, args: tuple = ()) -> list[tuple]:
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def top_locals(self, since: int, limit: int = 15):
        return self.query(
            """SELECT local, SUM(bytes_out), SUM(bytes_in), COUNT(DISTINCT remote)
               FROM flows WHERE hour >= ? GROUP BY local
               ORDER BY SUM(bytes_out + bytes_in) DESC LIMIT ?""", (since, limit))

    def top_remotes(self, since: int, limit: int = 25):
        return self.query(
            """SELECT remote, remote_kind, GROUP_CONCAT(DISTINCT local), GROUP_CONCAT(DISTINCT service),
                      SUM(bytes_out), SUM(bytes_in)
               FROM flows WHERE hour >= ? GROUP BY remote
               ORDER BY SUM(bytes_out + bytes_in) DESC LIMIT ?""", (since, limit))

    def top_services(self, since: int, limit: int = 15):
        return self.query(
            """SELECT service, SUM(bytes_out), SUM(bytes_in), COUNT(DISTINCT remote)
               FROM flows WHERE hour >= ? GROUP BY service
               ORDER BY SUM(bytes_out + bytes_in) DESC LIMIT ?""", (since, limit))

    def events(self, since: int, limit: int = 50):
        return self.query(
            "SELECT ts, local, remote, detail FROM events WHERE ts >= ? ORDER BY ts DESC LIMIT ?",
            (since, limit))

    def hourly(self, since: int):
        return self.query(
            "SELECT hour, SUM(bytes_out), SUM(bytes_in) FROM flows WHERE hour >= ? GROUP BY hour ORDER BY hour",
            (since,))
