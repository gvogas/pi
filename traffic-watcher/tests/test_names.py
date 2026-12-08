import unittest

from watcher.dnsmap import DnsMap
from watcher.names import Names, _ip_from_route_hex


class NamesTest(unittest.TestCase):
    def setUp(self):
        self.n = Names("/nonexistent", "/nonexistent", DnsMap(), "raspberrypi")
        self.n.containers = {"172.18.0.2": "uptime-kuma"}
        self.n.local_addrs = frozenset({"192.168.2.81"})
        self.n.bridge_gateways = frozenset({"172.18.0.1"})
        self.n.peers = {"100.66.101.73": "GeorgePC"}
        self.n.lan = {"192.168.2.40": "laptop"}
        self.n.gateway = "192.168.2.1"
        self.n.dns._names["140.82.112.3"] = "api.github.com"

    def test_remote_kinds(self):
        r = self.n.remote
        self.assertEqual(r("172.18.0.2"), ("uptime-kuma", "container"))
        self.assertEqual(r("172.18.0.1"), ("raspberrypi", "pi"))
        self.assertEqual(r("100.66.101.73"), ("tailnet: GeorgePC", "tailnet"))
        self.assertEqual(r("192.168.2.1"), ("lan: router", "lan"))
        self.assertEqual(r("192.168.2.40"), ("lan: laptop", "lan"))
        self.assertEqual(r("192.168.2.99"), ("lan: 192.168.2.99", "lan"))
        self.assertEqual(r("224.0.0.251"), ("multicast/broadcast", "multicast"))
        self.assertEqual(r("192.168.2.255"), ("multicast/broadcast", "multicast"))
        self.assertEqual(r("140.82.112.3"), ("github.com", "domain"))
        self.assertEqual(r("9.9.9.9"), ("quad9.net", "domain"))
        self.assertEqual(r("93.184.215.14"), ("93.184.215.14", "ip"))

    def test_local_names(self):
        self.assertEqual(self.n.local_name("host"), "raspberrypi")
        self.assertEqual(self.n.local_name("172.18.0.2"), "uptime-kuma")
        self.assertEqual(self.n.local_name("172.18.0.9"), "container 172.18.0.9")

    def test_route_hex(self):
        self.assertEqual(_ip_from_route_hex("0102A8C0"), "192.168.2.1")


if __name__ == "__main__":
    unittest.main()
