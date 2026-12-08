import unittest

from scapy.layers.dns import DNS, DNSQR, DNSRR
from scapy.layers.inet import IP, UDP

from watcher.dnsmap import DnsMap, registered_domain


def response(qname, answers, qtype="A"):
    an = [DNSRR(rrname=qname, type="CNAME", rdata="edge.cdn.example.net.")]
    an += [DNSRR(rrname="edge.cdn.example.net.", type=qtype, rdata=ip) for ip in answers]
    pkt = IP() / UDP(sport=53, dport=50000) / DNS(qr=1, qd=DNSQR(qname=qname, qtype=qtype), an=an)
    return IP(bytes(pkt))[DNS]  # as captured


class DnsMapTest(unittest.TestCase):
    def test_answers_map_to_the_question(self):
        m = DnsMap()
        m.observe(response("api.github.com.", ["140.82.112.5", "140.82.112.6"]))
        m.observe(response("www.example.org.", ["2001:db8::5"], "AAAA"))
        self.assertEqual(m.name("140.82.112.6"), "api.github.com")
        self.assertEqual(m.name("2001:db8::5"), "www.example.org")
        self.assertIsNone(m.name("8.8.8.8"))

    def test_queries_are_ignored(self):
        m = DnsMap()
        q = IP(bytes(IP() / UDP(dport=53) / DNS(qr=0, qd=DNSQR(qname="x.com."))))[DNS]
        m.observe(q)
        self.assertEqual(len(m), 0)

    def test_size_cap(self):
        m = DnsMap(max_entries=2)
        for i in range(5):
            m.observe(response(f"h{i}.example.com.", [f"10.0.0.{i}"]))
        self.assertEqual(len(m), 2)
        self.assertEqual(m.name("10.0.0.4"), "h4.example.com")

    def test_registered_domain(self):
        self.assertEqual(registered_domain("api.github.com"), "github.com")
        self.assertEqual(registered_domain("github.com."), "github.com")
        self.assertEqual(registered_domain("news.bbc.co.uk"), "bbc.co.uk")
        self.assertEqual(registered_domain("localhost"), "localhost")


if __name__ == "__main__":
    unittest.main()
