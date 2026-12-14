import unittest

from guardian.contracts import ModelUnavailable, StrategyInfo
from guardian.core.fake_core import FakeCoreAdapter
from guardian.model.mock import MockModelProvider
from tests.helpers import ADMIN, AGENT, USER, Harness

ACTIVATION_TEXT = "لطفاً استراتژی را فعال کن 1000-aaaaaa"


class OfflineModel:
    name = "offline"

    def health(self):
        return False, "no endpoint"

    def generate(self, request):
        raise ModelUnavailable("offline")


class BrokenOutputModel:
    name = "broken"

    def health(self):
        return True, "ok"

    def generate(self, request):
        raise ModelUnavailable("model output is not JSON")


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()

    def tearDown(self):
        self.h.close()

    def test_status_chat_reports_core_state(self):
        result = self.h.guardian.chat(USER, "وضعیت BlackBird چطور است؟")
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["tool"], "status")
        self.assertIn("Core", result["reply"])

    def test_unknown_message_gets_help_text(self):
        result = self.h.guardian.chat(USER, "؟")
        self.assertEqual(result["status"], "OK")
        self.assertIsNone(result["tool"])

    def test_empty_message_is_wait(self):
        self.assertEqual(self.h.guardian.chat(USER, "   ")["status"], "WAIT")

    def test_every_chat_is_audited(self):
        self.h.guardian.chat(USER, "وضعیت")
        actions = [row["action"] for row in self.h.store.audit_tail()]
        self.assertIn("chat.request", actions)
        self.assertIn("tool.status", actions)

    def test_model_unavailable_fails_closed(self):
        h = Harness(model=OfflineModel())
        try:
            result = h.guardian.chat(AGENT, ACTIVATION_TEXT)
            self.assertEqual(result["status"], "WAIT")
            self.assertEqual(h.core.activations, [])
            self.assertEqual(h.guardian.list_approvals(ADMIN), [])
        finally:
            h.close()

    def test_broken_model_output_fails_closed(self):
        h = Harness(model=BrokenOutputModel())
        try:
            result = h.guardian.chat(AGENT, ACTIVATION_TEXT)
            self.assertEqual(result["status"], "WAIT")
            self.assertEqual(h.core.activations, [])
        finally:
            h.close()


class ActivationTests(unittest.TestCase):
    def setUp(self):
        # An inactive paper strategy, so activation has an observable effect.
        self.h = Harness(core=FakeCoreAdapter(strategies=(
            StrategyInfo("1000-aaaaaa", "Rulebook", "trend", "any", "paper"),
            StrategyInfo("1001-bbbbbb", "Range Box", "range", "range", "paper"),
        )))
        self.g = self.h.guardian

    def tearDown(self):
        self.h.close()

    def _request(self):
        return self.g.chat(AGENT, ACTIVATION_TEXT)

    def test_agent_request_creates_pending_approval(self):
        result = self._request()
        self.assertEqual(result["status"], "PENDING_APPROVAL")
        pending = self.g.list_approvals(ADMIN)
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["payload"]["strategy_id"], "1000-aaaaaa")
        self.assertEqual(self.h.core.activations, [])

    def test_unregistered_strategy_is_denied(self):
        result = self.g.chat(AGENT, "فعال کن 9999-zzzzzz")
        self.assertEqual(result["status"], "DENIED")
        self.assertEqual(self.g.list_approvals(ADMIN), [])

    def test_user_cannot_request_activation(self):
        result = self.g.chat(USER, ACTIVATION_TEXT)
        self.assertEqual(result["status"], "DENIED")
        self.assertEqual(self.g.list_approvals(ADMIN), [])

    def test_admin_approval_activates_once(self):
        approval_id = self._request()["result"]["approval_id"]
        outcome = self.g.decide_approval(ADMIN, approval_id, "APPROVED")
        self.assertTrue(outcome["ok"], outcome)
        self.assertEqual(self.h.core.activations, ["1000-aaaaaa"])
        again = self.g.decide_approval(ADMIN, approval_id, "APPROVED")
        self.assertFalse(again["ok"])
        self.assertEqual(self.h.core.activations, ["1000-aaaaaa"])

    def test_agent_cannot_approve_its_own_request(self):
        approval_id = self._request()["result"]["approval_id"]
        outcome = self.g.decide_approval(AGENT, approval_id, "APPROVED")
        self.assertFalse(outcome["ok"])
        self.assertEqual(self.h.core.activations, [])

    def test_user_cannot_approve(self):
        approval_id = self._request()["result"]["approval_id"]
        self.assertFalse(self.g.decide_approval(USER, approval_id, "APPROVED")["ok"])
        self.assertEqual(self.h.core.activations, [])

    def test_rejection_keeps_core_untouched(self):
        approval_id = self._request()["result"]["approval_id"]
        self.assertTrue(self.g.decide_approval(ADMIN, approval_id, "REJECTED")["ok"])
        self.assertEqual(self.h.core.activations, [])

    def test_pause_blocks_activation(self):
        self.assertTrue(self.g.set_pause(ADMIN, True, "test")["ok"])
        self.assertEqual(self.g.chat(AGENT, ACTIVATION_TEXT)["status"], "DENIED")
        self.assertEqual(self.h.core.activations, [])

    def test_agent_cannot_pause(self):
        self.assertFalse(self.g.set_pause(AGENT, True)["ok"])

    def test_stale_market_data_returns_wait(self):
        h = Harness(core=FakeCoreAdapter(stale=True))
        try:
            result = h.guardian.chat(AGENT, ACTIVATION_TEXT)
            self.assertEqual(result["status"], "WAIT")
            self.assertEqual(h.core.activations, [])
        finally:
            h.close()

    def test_unreachable_core_returns_wait(self):
        h = Harness(core=FakeCoreAdapter(reachable=False))
        try:
            result = h.guardian.chat(AGENT, "وضعیت")
            self.assertEqual(result["status"], "WAIT")
            self.assertFalse(h.guardian.status_view()["core"]["reachable"])
        finally:
            h.close()

    def test_insufficient_market_data_returns_wait(self):
        h = Harness(core=FakeCoreAdapter(price_series=(100, 100.5)))
        try:
            result = h.guardian.chat(AGENT, ACTIVATION_TEXT)
            self.assertEqual(result["status"], "WAIT")
            self.assertEqual(h.core.activations, [])
        finally:
            h.close()


class ScriptProposalTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.g = self.h.guardian

    def tearDown(self):
        self.h.close()

    def test_clean_proposal_is_pending(self):
        result = self.g.chat(AGENT, "اسکریپت جدید لازم است\n```python\nx = 1 + 1\n```")
        self.assertEqual(result["status"], "PENDING_APPROVAL", result)
        scripts = self.g.scripts()
        self.assertEqual(len(scripts), 1)
        self.assertEqual(scripts[0]["state"], "AWAITING_ADMIN_APPROVAL")

    def test_dangerous_proposal_is_denied(self):
        result = self.g.chat(AGENT, "اسکریپت جدید لازم است\n```python\nimport os\nos.system('id')\n```")
        self.assertEqual(result["status"], "DENIED")
        self.assertEqual(self.g.scripts(), [])

    def test_admin_approves_clean_script(self):
        result = self.g.chat(AGENT, "اسکریپت جدید لازم است\n```python\nx = 2\n```")
        script = result["result"]
        outcome = self.g.approve_script(ADMIN, script["script_id"], script["version"])
        self.assertTrue(outcome["ok"], outcome)
        self.assertEqual(self.g.scripts()[0]["state"], "APPROVED_IMMUTABLE")

    def test_agent_cannot_approve_script(self):
        result = self.g.chat(AGENT, "اسکریپت جدید لازم است\n```python\nx = 3\n```")
        script = result["result"]
        self.assertFalse(self.g.approve_script(AGENT, script["script_id"], script["version"])["ok"])

    def test_run_is_always_denied_in_v01(self):
        outcome = self.g.run_script(ADMIN, "any", 1)
        self.assertFalse(outcome["ok"])
        self.assertEqual(outcome["code"], "execution_disabled")


if __name__ == "__main__":
    unittest.main()
