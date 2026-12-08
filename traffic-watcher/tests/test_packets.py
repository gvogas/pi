import unittest

from scapy.layers.inet import IP, TCP, UDP, ICMP
from scapy.layers.inet6 import IPv6, IPv6ExtHdrHopByHop
from scapy.layers.l2 import ARP, Ether

from watcher.packets import PROTO_TCP, PROTO_UDP, from_scapy, service_name, service_port


def wire(pkt):
    """Rebuild from bytes, as a capture would hand it over."""
    return type(pkt)(bytes(pkt))


class FromScapyTest(unittest.TestCase):
    def test_ipv4_tcp_on_ethernet(self):
        p = wire(Ether() / IP(src="192.168.2.81", dst="140.82.112.3") / TCP(sport=41000, dport=443) / b"hello")
        pkt, length = from_scapy(p)
        self.assertEqual(pkt, ("192.168.2.81", "140.82.112.3", PROTO_TCP, 41000, 443))
        self.assertEqual(length, 20 + 20 + 5)

    def test_raw_ip_like_tailscale0(self):
        p = wire(IP(src="100.112.164.71", dst="100.66.101.73") / UDP(sport=50000, dport=53))
        pkt, length = from_scapy(p)
        self.assertEqual((pkt.proto, pkt.sport, pkt.dport, length), (PROTO_UDP, 50000, 53, 28))

    def test_ipv6_with_extension_header(self):
        p = wire(Ether() / IPv6(src="2001:db8::1", dst="2001:db8::2") / IPv6ExtHdrHopByHop() / TCP(sport=443, dport=50000))
        pkt, length = from_scapy(p)
        self.assertEqual((pkt.src, pkt.proto, pkt.sport, pkt.dport), ("2001:db8::1", PROTO_TCP, 443, 50000))
        self.assertEqual(length, 40 + 8 + 20)

    def test_icmp_and_later_fragment_have_no_ports(self):
        pkt, _ = from_scapy(wire(IP(src="10.0.0.1", dst="10.0.0.2") / ICMP()))
        self.assertEqual((pkt.proto, pkt.sport, pkt.dport), (1, 0, 0))
        pkt, _ = from_scapy(wire(IP(src="10.0.0.1", dst="10.0.0.2", proto=17, frag=100) / (b"\x00" * 16)))
        self.assertEqual((pkt.sport, pkt.dport), (0, 0))

    def test_non_ip_is_ignored(self):
        self.assertIsNone(from_scapy(wire(Ether() / ARP())))


class ServiceTest(unittest.TestCase):
    def test_service_port(self):
        self.assertEqual(service_port(41000, 443), 443)   # we are the client
        self.assertEqual(service_port(53, 50000), 53)     # we are the server
        self.assertEqual(service_port(1883, 8443), 1883)  # neither ephemeral: lower
        self.assertEqual(service_port(41641, 41641), 41641)

    def test_names(self):
        self.assertEqual(service_name(PROTO_TCP, 443), "https")
        self.assertEqual(service_name(PROTO_UDP, 443), "quic")
        self.assertEqual(service_name(PROTO_TCP, 8080), "tcp/high")
        self.assertEqual(service_name(PROTO_TCP, 631), "tcp/631")
        self.assertEqual(service_name(1, 0), "icmp")
        self.assertEqual(service_name(47, 0), "ip47")


if __name__ == "__main__":
    unittest.main()
