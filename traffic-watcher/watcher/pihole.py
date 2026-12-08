"""Pi-hole v6 API: DNS queries per device, blocked domains, and LAN device names.

Keeps one session (Pi-hole limits how many may be open) and logs out on shutdown.
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request

log = logging.getLogger("pihole")


class PiHole:
    def __init__(self, url: str, password: str):
        self.url = url.rstrip("/")
        self.password = password
        self.sid: str | None = None
        self.summary: dict = {}
        self.top_clients: list = []
        self.top_blocked_clients: list = []
        self.top_blocked_domains: list = []
        self.top_domains: list = []
        self.device_names: dict[str, str] = {}
        self.ok = False

    def _call(self, method: str, path: str, body: dict | None = None, retry: bool = True):
        req = urllib.request.Request(
            self.url + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json", **({"sid": self.sid} if self.sid else {})},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            if e.code == 401 and retry and path != "/api/auth":
                self.login()
                return self._call(method, path, body, retry=False)
            raise

    def login(self) -> None:
        self.sid = None
        data = self._call("POST", "/api/auth", {"password": self.password})
        self.sid = data["session"]["sid"]

    def logout(self) -> None:
        if self.sid:
            try:
                self._call("DELETE", "/api/auth", retry=False)
            except Exception:
                pass
            self.sid = None

    def poll(self) -> None:
        try:
            if not self.sid:
                self.login()
            self.summary = self._call("GET", "/api/stats/summary")
            self.top_clients = self._call("GET", "/api/stats/top_clients?count=15").get("clients", [])
            self.top_blocked_clients = self._call(
                "GET", "/api/stats/top_clients?count=15&blocked=true").get("clients", [])
            self.top_domains = self._call("GET", "/api/stats/top_domains?count=15").get("domains", [])
            self.top_blocked_domains = self._call(
                "GET", "/api/stats/top_domains?count=15&blocked=true").get("domains", [])
            names = {}
            for dev in self._call("GET", "/api/network/devices?max_devices=100").get("devices", []):
                for ip in dev.get("ips", []):
                    if ip.get("name"):
                        names[ip["ip"]] = ip["name"]
            self.device_names = names
            self.ok = True
        except Exception as e:
            self.ok = False
            log.warning("Pi-hole poll failed: %s", e)

    @staticmethod
    def client_label(c: dict) -> str:
        return c.get("name") or c.get("ip", "?")
