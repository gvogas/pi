import unittest

from watcher.store import Store


class StoreTest(unittest.TestCase):
    def test_hourly_totals_add_up(self):
        s = Store(":memory:", learning_hours=0)
        s.write([("raspberrypi", "github.com", "domain", "https", 100, 1000, 5)], 7200)
        s.write([("raspberrypi", "github.com", "domain", "https", 50, 500, 2)], 7300)
        self.assertEqual(s.top_locals(0), [("raspberrypi", 150, 1500, 1)])

    def test_new_destination_after_learning(self):
        s = Store(":memory:", learning_hours=1)
        t0 = s.started
        # During learning: remembered, no event
        self.assertEqual(s.write([("ntfy", "apple.com", "domain", "https", 1, 1, 1)], t0 + 10), [])
        # After learning: only new, named destinations raise events
        new = s.write([
            ("ntfy", "apple.com", "domain", "https", 1, 1, 1),        # already seen
            ("ntfy", "example.com", "domain", "https", 1, 1, 1),      # new
            ("ntfy", "203.0.113.9", "ip", "https", 1, 1, 1),          # bare IP: no event
        ], t0 + 7200)
        self.assertEqual(new, [("ntfy", "example.com", "https")])
        self.assertEqual(len(s.events(0)), 1)

    def test_prune_old_rows(self):
        s = Store(":memory:", learning_hours=0, retention_days=1)
        s.write([("a", "b.com", "domain", "https", 1, 1, 1)], 0)
        s.write([("a", "c.com", "domain", "https", 1, 1, 1)], 10 * 86400)
        self.assertEqual([r[0] for r in s.top_remotes(0)], ["c.com"])


if __name__ == "__main__":
    unittest.main()
