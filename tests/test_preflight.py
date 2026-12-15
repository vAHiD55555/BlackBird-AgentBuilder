import unittest

from guardian.preflight import check


class PreflightTests(unittest.TestCase):
    def _snapshot(self, **overrides):
        base = {
            "mode": "paper",
            "feed_fresh": True,
            "admin": True,
            "halted": False,
            "kill_switch": False,
            "threat_level": "green",
            "worst": "ok",
        }
        base.update(overrides)
        return base

    def _land(self, **overrides):
        base = {
            "mode": "paper",
            "strategies": [{"id": "1", "name": "A", "status": "active"}],
            "config": {"BLACKBIRD_MODE": "paper"},
        }
        base.update(overrides)
        return base

    def test_green_when_all_checks_pass(self):
        result = check(self._snapshot(), self._land())
        self.assertTrue(result["green"])
        self.assertEqual(result["reasons_fa"], [])

    def test_non_paper_mode_fails(self):
        result = check(self._snapshot(mode="live"), self._land())
        self.assertFalse(result["green"])

    def test_stale_feed_fails(self):
        result = check(self._snapshot(feed_fresh=False), self._land())
        self.assertFalse(result["green"])

    def test_halted_fails(self):
        result = check(self._snapshot(halted=True), self._land())
        self.assertFalse(result["green"])

    def test_missing_admin_fails(self):
        result = check(self._snapshot(admin=False), self._land())
        self.assertFalse(result["green"])

    def test_non_green_threat_level_fails(self):
        result = check(self._snapshot(threat_level="red"), self._land())
        self.assertFalse(result["green"])

    def test_missing_land_key_fails(self):
        result = check(self._snapshot(), {"mode": "paper"})
        self.assertFalse(result["green"])

    def test_empty_snapshot_fails(self):
        result = check({}, self._land())
        self.assertFalse(result["green"])



if __name__ == "__main__":
    unittest.main()
