"""Attribute each packet to a *local* side (the Pi itself, or one of its containers) and a
*remote* side, and add it to running totals.

Interfaces are of three kinds:
  bridge   Docker bridges (docker0, br-*): one side is a container.
  lan      Wi-Fi / Ethernet: one side is the Pi.
  tailnet  tailscale0: one side is the Pi.

A container's traffic to the internet crosses its bridge *and* then Wi-Fi, NATed to the Pi's
address. It is counted on the bridge, where the container is still visible, and skipped on
Wi-Fi by matching (protocol, remote address, remote port, local port): Docker's masquerading
keeps the source port unless two flows collide, so this is a close (not perfect) match.

Pure logic, no sockets: see tests/test_aggregate.py.
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field

from .packets import Packet, service_port

HOST = "host"  # the "local" key for the Pi itself (container keys are their IP addresses)


def interface_kind(name: str) -> str | None:
    if name == "docker0" or name.startswith("br-"):
        return "bridge"
    if name.startswith(("wlan", "eth", "end", "enx")):
        return "lan"
    if name.startswith("tailscale"):
        return "tailnet"
    return None  # lo, veth*, everything else: ignored


@dataclass
class Topology:
    """What the aggregator needs to know about the Pi; refreshed every 30 s, swapped whole."""
    local_addrs: frozenset = frozenset()       # the Pi's own addresses
    container_addrs: frozenset = frozenset()   # known container addresses
    bridge_nets: tuple = ()                    # Docker IPv4 subnets (ipaddress networks)
    _cache: dict = field(default_factory=dict, repr=False)

    def is_container(self, addr: str) -> bool:
        if addr in self.container_addrs:
            return True
        hit = self._cache.get(addr)
        if hit is None:
            hit = False
            if ":" not in addr and addr not in self.local_addrs:
                ip = ipaddress.IPv4Address(addr)
                hit = any(ip in net for net in self.bridge_nets)
            if len(self._cache) > 10_000:
                self._cache.clear()
            self._cache[addr] = hit
        return hit


@dataclass
class Totals:
    # (local, remote, proto, service_port) -> [bytes_out, bytes_in, packets]
    flows: dict = field(default_factory=dict)
    # (interface, "in"|"out") -> bytes; "out" = leaving the Pi (or towards a container)
    interfaces: dict = field(default_factory=dict)
    packets: int = 0
    skipped_nat: int = 0


class Aggregator:
    def __init__(self, nat_window: float = 120.0):
        self.topology = Topology()
        self.nat_window = nat_window
        self._recent_bridge: dict = {}  # (proto, remote, rport, lport) -> last seen
        self._totals = Totals()

    def add(self, kind: str, ifname: str, pkt: Packet, length: int, now: float) -> None:
        """Count one packet. Called from the capture thread only."""
        t = self._totals
        t.packets += 1
        topo = self.topology
        local = None
        if kind == "bridge":
            if topo.is_container(pkt.src):
                local, remote, lport, rport, outgoing = pkt.src, pkt.dst, pkt.sport, pkt.dport, True
            elif topo.is_container(pkt.dst):
                local, remote, lport, rport, outgoing = pkt.dst, pkt.src, pkt.dport, pkt.sport, False
            if local is not None:
                self._recent_bridge[(pkt.proto, remote, rport, lport)] = now
            iface_dir = "out" if local is not None and not outgoing else "in"
        else:
            if pkt.src in topo.local_addrs:
                local, remote, lport, rport, outgoing = HOST, pkt.dst, pkt.sport, pkt.dport, True
            elif pkt.dst in topo.local_addrs:
                local, remote, lport, rport, outgoing = HOST, pkt.src, pkt.dport, pkt.sport, False
            iface_dir = "out" if local is not None and outgoing else "in"

        ikey = (ifname, iface_dir)
        t.interfaces[ikey] = t.interfaces.get(ikey, 0) + length
        if local is None:
            return  # other devices' broadcast/multicast, host<->bridge chatter: interface totals only
        if kind != "bridge" and (pkt.proto, remote, rport, lport) in self._recent_bridge:
            t.skipped_nat += 1
            return  # a container's flow, already counted on its bridge

        key = (local, remote, pkt.proto, service_port(lport, rport) if (rport or lport) else 0)
        v = t.flows.get(key)
        if v is None:
            v = t.flows[key] = [0, 0, 0]
        v[0 if outgoing else 1] += length
        v[2] += 1

    def take(self, now: float) -> Totals:
        """Hand over the totals since the last call and start new ones (flusher thread).
        The swap isn't locked: a packet being counted at that instant may be lost."""
        totals, self._totals = self._totals, Totals()
        cutoff = now - self.nat_window
        for k in [k for k, ts in list(self._recent_bridge.items()) if ts < cutoff]:
            self._recent_bridge.pop(k, None)
        return totals
