"""Remember which name each IP address was looked up as, from DNS answers seen on the wire
(dissected by Scapy).

Plain DNS only: lookups over DNS-over-HTTPS/TLS (browsers, Unbound's upstream) can't be read,
so some addresses stay unnamed ("unresolved").
"""
from __future__ import annotations

from collections import OrderedDict
from typing import Optional

TYPE_A, TYPE_AAAA = 1, 28

# Second-level labels under which registrations happen one level deeper (example.co.uk)
_SECOND_LEVEL = {"co", "com", "net", "org", "gov", "edu", "ac", "or", "ne", "go"}


def registered_domain(name: str) -> str:
    """Rough "registered domain" (eTLD+1) without the public suffix list:
    api.github.com -> github.com, news.bbc.co.uk -> bbc.co.uk."""
    labels = name.rstrip(".").lower().split(".")
    if len(labels) >= 3 and labels[-2] in _SECOND_LEVEL and len(labels[-1]) == 2:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def _records(section):
    """Scapy has returned DNS sections both as lists and as chained packets."""
    if not section:
        return []
    if isinstance(section, list):
        return section
    out, rr = [], section
    while rr is not None and hasattr(rr, "type"):
        out.append(rr)
        rr = rr.payload if rr.payload else None
    return out


class DnsMap:
    def __init__(self, max_entries: int = 50_000):
        self.max_entries = max_entries
        self._names: OrderedDict[str, str] = OrderedDict()

    def observe(self, dns) -> None:
        """Record the A/AAAA answers of one Scapy DNS layer (ignores queries)."""
        try:
            if dns.qr != 1 or not dns.qd:
                return
            q = _records(dns.qd)[0]
            qname = q.qname.decode(errors="replace").rstrip(".").lower()
            for rr in _records(dns.an):
                if rr.type in (TYPE_A, TYPE_AAAA) and isinstance(rr.rdata, str):
                    self._names[rr.rdata] = qname
                    self._names.move_to_end(rr.rdata)
        except Exception:
            return
        while len(self._names) > self.max_entries:
            self._names.popitem(last=False)

    def name(self, addr: str) -> Optional[str]:
        return self._names.get(addr)

    def __len__(self) -> int:
        return len(self._names)
