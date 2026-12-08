import ipaddress
import unittest

from watcher.aggregate import HOST, Aggregator, Topology, interface_kind
from watcher.packets import PROTO_TCP as TCP, PROTO_UDP as UDP, Packet

PI, KUMA, GITHUB, PC = "192.168.2.81", "172.18.0.2", "140.82.112.3", "192.168.2.40"


def agg():
    g = Aggregator()
    g.topology = Topology(
        local_addrs=frozenset({PI, "172.18.0.1", "100.112.164.71"}),
        container_addrs=frozenset({KUMA}),
        bridge_nets=(ipaddress.ip_network("172.18.0.0/16"),),
    )
    return g


class AggregateTest(unittest.TestCase):
    def test_interface_kinds(self):
        self.assertEqual(interface_kind("br-31c287fc4025"), "bridge")
        self.assertEqual(interface_kind("docker0"), "bridge")
        self.assertEqual(interface_kind("wlan0"), "lan")
        self.assertEqual(interface_kind("tailscale0"), "tailnet")
        self.assertIsNone(interface_kind("veth3d71736"))
        self.assertIsNone(interface_kind("lo"))

    def test_host_traffic_on_wifi(self):
        g = agg()
        g.add("lan", "wlan0", Packet(PI, GITHUB, TCP, 41000, 443), 100, 0)
        g.add("lan", "wlan0", Packet(GITHUB, PI, TCP, 443, 41000), 1500, 0)
        t = g.take(1)
        self.assertEqual(t.flows, {(HOST, GITHUB, TCP, 443): [100, 1500, 2]})
        self.assertEqual(t.interfaces, {("wlan0", "out"): 100, ("wlan0", "in"): 1500})

    def test_container_counted_on_bridge_not_twice_on_wifi(self):
        g = agg()
        g.add("bridge", "br-x", Packet(KUMA, GITHUB, TCP, 45000, 443), 200, 0)
        g.add("lan", "wlan0", Packet(PI, GITHUB, TCP, 45000, 443), 200, 0)   # same flow after NAT
        g.add("lan", "wlan0", Packet(GITHUB, PI, TCP, 443, 45000), 900, 0)
        g.add("bridge", "br-x", Packet(GITHUB, KUMA, TCP, 443, 45000), 900, 0)
        t = g.take(1)
        self.assertEqual(t.flows, {(KUMA, GITHUB, TCP, 443): [200, 900, 2]})
        self.assertEqual(t.skipped_nat, 2)

    def test_unknown_container_in_bridge_subnet(self):
        g = agg()
        g.add("bridge", "br-x", Packet("172.18.0.9", GITHUB, UDP, 50000, 53), 80, 0)
        self.assertIn(("172.18.0.9", GITHUB, UDP, 53), g.take(1).flows)

    def test_lan_device_to_pihole_container(self):
        g = agg()
        g.add("bridge", "br-x", Packet(PC, KUMA, UDP, 51000, 53), 70, 0)
        self.assertEqual(g.take(1).flows, {(KUMA, PC, UDP, 53): [0, 70, 1]})

    def test_other_devices_broadcast_only_counts_interface(self):
        g = agg()
        g.add("lan", "wlan0", Packet(PC, "255.255.255.255", UDP, 68, 67), 300, 0)
        t = g.take(1)
        self.assertEqual(t.flows, {})
        self.assertEqual(t.interfaces, {("wlan0", "in"): 300})

    def test_nat_entries_expire(self):
        g = agg()
        g.add("bridge", "br-x", Packet(KUMA, GITHUB, TCP, 45000, 443), 200, 0)
        g.take(500)  # beyond the 120 s window
        g.add("lan", "wlan0", Packet(PI, GITHUB, TCP, 45000, 443), 200, 500)
        self.assertEqual(g.take(501).flows, {(HOST, GITHUB, TCP, 443): [200, 0, 1]})


if __name__ == "__main__":
    unittest.main()
