import unittest

from guardian.auth import Principal
from guardian.policy import PolicyEngine
from tests.helpers import ADMIN, AGENT, USER


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.policy = PolicyEngine(activation_cooldown_s=300, max_switches_per_hour=2)

    def test_unknown_operation_denied(self):
        decision = self.policy.check(AGENT, "shell_exec")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, "unknown_operation")

    def test_user_cannot_request_activation(self):
        decision = self.policy.check(USER, "request_activation")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, "forbidden_role")

    def test_user_can_read_status(self):
        self.assertTrue(self.policy.check(USER, "read_status").allowed)
        self.assertTrue(self.policy.check(USER, "read_audit").allowed)

    def test_agent_can_request_activation_with_approval(self):
        decision = self.policy.check(AGENT, "request_activation")
        self.assertTrue(decision.allowed)
        self.assertTrue(decision.requires_approval)

    def test_agent_cannot_approve_anything(self):
        for operation in ("approve_script", "set_pause", "change_roles", "run_script"):
            with self.subTest(operation=operation):
                self.assertFalse(self.policy.check(AGENT, operation).allowed)

    def test_user_cannot_approve_scripts(self):
        self.assertFalse(self.policy.check(USER, "approve_script").allowed)

    def test_admin_can_approve_scripts(self):
        self.assertTrue(self.policy.check(ADMIN, "approve_script").allowed)

    def test_paused_blocks_state_changes_but_not_reads(self):
        self.policy.paused = True
        self.assertFalse(self.policy.check(AGENT, "request_activation").allowed)
        self.assertTrue(self.policy.check(USER, "read_status").allowed)

    def test_disabled_state_changes_block_writes(self):
        policy = PolicyEngine(allow_state_changes=False)
        self.assertFalse(policy.check(AGENT, "request_activation").allowed)

    def test_cooldown_blocks_fast_switch(self):
        now = 1000.0
        self.assertFalse(self.policy.activation_allowed(now - 10, 0, now).allowed)
        self.assertTrue(self.policy.activation_allowed(now - 1000, 0, now).allowed)

    def test_hourly_switch_limit(self):
        now = 1000.0
        decision = self.policy.activation_allowed(None, 2, now)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, "switch_limit")

    def test_agent_cannot_approve_own_proposal(self):
        self.assertFalse(self.policy.can_approve(Principal("agent", "AGENT", kind="agent")).allowed)


if __name__ == "__main__":
    unittest.main()
