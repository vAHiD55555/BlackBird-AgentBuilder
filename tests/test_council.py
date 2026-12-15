import unittest

from guardian.council import evaluate


class CouncilTests(unittest.TestCase):
    def _context(self, **overrides):
        base = {
            "mode": "paper",
            "green": True,
            "admin": True,
            "halted": False,
            "kill_switch": False,
            "feed_fresh": True,
            "active_count": 2,
            "strategies": [
                {"id": "1", "name": "Rulebook", "kind": "trend",
                 "regime": "any", "status": "active", "source": "seeded"},
                {"id": "2", "name": "Range Box", "kind": "range",
                 "regime": "range", "status": "active", "source": "manual"},
            ],
            "config": {"BLACKBIRD_MAX_TRADES_DAY": 12},
        }
        base.update(overrides)
        return base

    def test_all_three_cores_approve_valid_strategy_add(self):
        edit = {"op": "strategy_add", "name": "New Trend", "kind": "trend",
                "regime": "any", "params": {"ema_fast": 5, "ema_slow": 20}}
        result = evaluate(edit, self._context())
        self.assertTrue(result["approved"])
        self.assertEqual(len(result["votes"]), 3)
        self.assertTrue(all(v["vote"] == "approve" for v in result["votes"]))

    def test_non_paper_mode_is_rejected(self):
        edit = {"op": "strategy_add", "name": "New Trend", "kind": "trend",
                "regime": "any", "params": {}}
        result = evaluate(edit, self._context(mode="live"))
        self.assertFalse(result["approved"])
        self.assertIn("paper", result["reason_fa"].lower() or result["reason_fa"])

    def test_unknown_operation_is_rejected(self):
        result = evaluate({"op": "shell_exec"}, self._context())
        self.assertFalse(result["approved"])

    def test_config_change_outside_allowlist_is_rejected(self):
        edit = {"op": "config_change", "key": "BLACKBIRD_MODE", "value": "live"}
        result = evaluate(edit, self._context())
        self.assertFalse(result["approved"])

    def test_retiring_last_active_strategy_is_rejected(self):
        edit = {"op": "strategy_retire", "id": "1"}
        result = evaluate(edit, self._context(active_count=1))
        self.assertFalse(result["approved"])

    def test_missing_green_blocks_even_valid_edit(self):
        edit = {"op": "strategy_add", "name": "New Trend", "kind": "trend",
                "regime": "any", "params": {}}
        result = evaluate(edit, self._context(green=False))
        self.assertFalse(result["approved"])



if __name__ == "__main__":
    unittest.main()
