"""Turn a packet captured by Scapy into the few fields the watcher needs, and name services.

Scapy does the dissecting (Ethernet, IPv4/IPv6 and their extension headers, TCP/UDP, DNS);
this module just picks out addresses, ports and the length. See tests/test_packets.py.
"""
from __future__ import annotations

from typing import NamedTuple, Optional

from scapy.layers.dns import DNS
from scapy.layers.inet import ICMP, IP, TCP, UDP
from scapy.layers.inet6 import (
    IPv6, IPv6ExtHdrDestOpt, IPv6ExtHdrFragment, IPv6ExtHdrHopByHop, IPv6ExtHdrRouting,
)
from scapy.layers.l2 import CookedLinux, Ether

PROTO_ICMP, PROTO_TCP, PROTO_UDP, PROTO_ICMPV6 = 1, 6, 17, 58

# Only these layers get dissected: everything above TCP/UDP (except DNS) stays raw bytes,
# which keeps Scapy fast enough for a Pi's traffic. Applied by the capture (conf.layers.filter).
LAYERS = [Ether, CookedLinux, IP, IPv6, IPv6ExtHdrHopByHop, IPv6ExtHdrRouting,
          IPv6ExtHdrDestOpt, IPv6ExtHdrFragment, TCP, UDP, ICMP, DNS]


class Packet(NamedTuple):
    src: str
    dst: str
    proto: int
    sport: int
    dport: int


def from_scapy(p) -> Optional[tuple[Packet, int]]:
    """(Packet, length on the wire from the IP header) or None for non-IP (ARP, ...)."""
    ip = p.getlayer(IP)
    if ip is not None:
        length = ip.len or len(ip)
        proto = ip.proto
        if ip.frag:  # a later fragment: no ports in it
            return Packet(ip.src, ip.dst, proto, 0, 0), length
    else:
        ip = p.getlayer(IPv6)
        if ip is None:
            return None
        length = (ip.plen + 40) if ip.plen else len(ip)
        proto = ip.nh
    l4 = p.getlayer(TCP) or p.getlayer(UDP)
    if l4 is not None:
        proto = PROTO_TCP if isinstance(l4, TCP) else PROTO_UDP
        return Packet(ip.src, ip.dst, proto, l4.sport, l4.dport), length
    if isinstance(ip, IPv6):
        # The protocol after any extension headers
        last = ip
        while last.payload and isinstance(last.payload, (IPv6ExtHdrHopByHop, IPv6ExtHdrRouting,
                                                         IPv6ExtHdrDestOpt, IPv6ExtHdrFragment)):
            last = last.payload
        proto = getattr(last, "nh", proto)
    return Packet(ip.src, ip.dst, proto, 0, 0), length


EPHEMERAL = 32768  # Linux default ip_local_port_range starts here


def service_port(local_port: int, remote_port: int) -> int:
    """The port that names the service: the non-ephemeral one, else the lower one."""
    l_eph, r_eph = local_port >= EPHEMERAL, remote_port >= EPHEMERAL
    if l_eph != r_eph:
        return remote_port if l_eph else local_port
    return min(local_port, remote_port)


_SERVICES = {
    (PROTO_TCP, 22): "ssh", (PROTO_TCP, 25): "smtp", (PROTO_TCP, 53): "dns", (PROTO_UDP, 53): "dns",
    (PROTO_UDP, 67): "dhcp", (PROTO_UDP, 68): "dhcp", (PROTO_TCP, 80): "http", (PROTO_UDP, 123): "ntp",
    (PROTO_TCP, 143): "imap", (PROTO_UDP, 137): "netbios", (PROTO_UDP, 138): "netbios",
    (PROTO_TCP, 443): "https", (PROTO_UDP, 443): "quic", (PROTO_TCP, 445): "smb",
    (PROTO_TCP, 465): "smtps", (PROTO_UDP, 546): "dhcpv6", (PROTO_UDP, 547): "dhcpv6",
    (PROTO_TCP, 587): "smtp", (PROTO_TCP, 853): "dns-over-tls", (PROTO_TCP, 993): "imaps",
    (PROTO_UDP, 1900): "ssdp", (PROTO_TCP, 1883): "mqtt", (PROTO_TCP, 2222): "git-ssh",
    (PROTO_UDP, 3478): "stun", (PROTO_TCP, 5900): "vnc", (PROTO_UDP, 5353): "mdns",
    (PROTO_UDP, 5355): "llmnr", (PROTO_TCP, 8883): "mqtts", (PROTO_UDP, 41641): "tailscale",
}


def service_name(proto: int, port: int) -> str:
    """A readable service label, kept low-cardinality for Prometheus."""
    if proto in (PROTO_ICMP, PROTO_ICMPV6):
        return "icmp"
    name = _SERVICES.get((proto, port))
    if name:
        return name
    pname = {PROTO_TCP: "tcp", PROTO_UDP: "udp"}.get(proto, f"ip{proto}")
    if proto not in (PROTO_TCP, PROTO_UDP):
        return pname
    return f"{pname}/{port}" if port < 1024 else f"{pname}/high"
