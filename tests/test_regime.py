import time
import unittest

from guardian.contracts import MarketSnapshot
from guardian.regime import RegimePolicy, classify, gated_label

NOW = 1_700_000_000.0


def snapshot(closes, age_s=0.0):
    return MarketSnapshot("BTCUSDT", tuple(closes), NOW - age_s, "test")


class RegimeTests(unittest.TestCase):
    def test_missing_data_is_unknown(self):
        result = classify(None, now=NOW)
        self.assertEqual(result.label, "UNKNOWN")
        self.assertFalse(result.data_ok)

    def test_stale_data_is_unknown_and_flagged(self):
        result = classify(snapshot([100, 101, 102, 103, 104, 105], age_s=600), now=NOW)
        self.assertEqual(result.label, "UNKNOWN")
        self.assertFalse(result.data_ok)

    def test_too_few_points_is_unknown(self):
        self.assertEqual(classify(snapshot([100, 101]), now=NOW).label, "UNKNOWN")

    def test_trend_up(self):
        result = classify(snapshot([100, 100.2, 100.5, 100.9, 101.2, 101.6]), now=NOW)
        self.assertEqual(result.label, "TREND_UP")
        self.assertGreaterEqual(result.confidence, 0.6)

    def test_trend_down(self):
        result = classify(snapshot([105, 104.5, 104, 103.5, 103, 102.5]), now=NOW)
        self.assertEqual(result.label, "TREND_DOWN")

    def test_high_volatility(self):
        result = classify(snapshot([100, 130, 95, 135, 90, 140]), now=NOW)
        self.assertEqual(result.label, "HIGH_VOLATILITY")

    def test_range(self):
        result = classify(snapshot([100.0, 100.05, 99.98, 100.02, 100.01, 100.0]), now=NOW)
        self.assertEqual(result.label, "RANGE")

    def test_low_confidence_collapses_to_unknown(self):
        result = classify(snapshot([100, 100.2, 100.5, 100.9, 101.2, 101.6]), now=NOW)
        self.assertEqual(gated_label(result, 0.99), "UNKNOWN")
        self.assertEqual(gated_label(result, 0.10), "TREND_UP")

    def test_custom_policy_is_respected(self):
        policy = RegimePolicy(max_age_s=10000.0, min_confidence=0.5)
        result = classify(snapshot([100, 100.5, 101, 101.5, 102, 102.5], age_s=600),
                          policy, now=NOW)
        self.assertEqual(result.label, "TREND_UP")


if __name__ == "__main__":
    unittest.main()
