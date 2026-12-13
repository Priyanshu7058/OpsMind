"""Offline tests for the clustering logic (no Loki needed).  Run:  python pipeline/test_log_clusters.py"""
import unittest

from loki_client import Entry
from log_clusters import analyse


def lines(service, level, texts, start=0):
    return [Entry(start + i, service, level, t) for i, t in enumerate(texts)]


class ClusterTests(unittest.TestCase):
    def test_lines_that_differ_only_in_numbers_share_one_pattern(self):
        base = lines("payments", "INFO", ["payment of %d.50 processed in %d ms" % (i, 100 + i) for i in range(20)])
        result = analyse(base, [], 60, 60)
        self.assertEqual(len([r for r in result if r["baseline_count"] == 20]), 1)
        self.assertIn("<NUM>", result[0]["template"])

    def test_ip_addresses_are_masked_as_a_whole(self):
        base = lines("payments", "WARN", ["connection to server at \"172.18.0.%d\", port 5432 failed" % i for i in range(5)])
        result = analyse(base, [], 60, 60)
        self.assertIn("<IP>", result[0]["template"])
        self.assertNotIn("<NUM>.<NUM>", result[0]["template"])

    def test_pattern_missing_from_baseline_is_new(self):
        base = lines("payments", "INFO", ["payment of %d.50 processed in %d ms" % (i, i) for i in range(10)])
        inc = lines("payments", "ERROR", ["connection pool exhausted: waited 1.5s for a free connection"] * 8)
        result = analyse(base, inc, 60, 60)
        new = [r for r in result if r["change"] == "NEW"]
        self.assertEqual(len(new), 1)
        self.assertEqual(new[0]["incident_count"], 8)
        self.assertEqual(result[0]["change"], "NEW")  # changed patterns are listed first

    def test_pattern_that_became_much_more_frequent_is_up(self):
        msg = ["payments timed out after 2.0s"]
        result = analyse(lines("orders", "ERROR", msg * 2), lines("orders", "ERROR", msg * 30), 60, 60)
        self.assertEqual(result[0]["change"], "UP")

    def test_common_pattern_that_vanishes_is_gone(self):
        base = lines("orders", "INFO", ["order created in %d ms" % (100 + i) for i in range(20)])
        result = analyse(base, [], 60, 60)
        self.assertEqual(result[0]["change"], "GONE")

    def test_steady_pattern_is_stable(self):
        msg = lambda n: ["order created in %d ms" % (100 + i) for i in range(n)]
        result = analyse(lines("orders", "INFO", msg(20)), lines("orders", "INFO", msg(20)), 60, 60)
        self.assertEqual(result[0]["change"], "STABLE")


if __name__ == "__main__":
    unittest.main(verbosity=2)
