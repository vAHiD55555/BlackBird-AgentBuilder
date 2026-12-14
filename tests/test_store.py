import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from guardian.contracts import AuditUnavailable
from guardian.store import Store


class AuditTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self._tmp.name) / "test.sqlite3")

    def tearDown(self):
        self.store.close()
        self._tmp.cleanup()

    def test_chain_is_valid(self):
        for index in range(5):
            self.store.append("agent", "BLACKBIRD_OPERATOR", "tool.status", "core", "OK",
                              {"index": index})
        ok, message = self.store.verify_audit()
        self.assertTrue(ok, message)
        self.assertEqual(len(self.store.audit_tail()), 5)

    def test_update_is_blocked_by_database(self):
        self.store.append("agent", "BLACKBIRD_OPERATOR", "tool.status", "core", "OK")
        raw = sqlite3.connect(str(self.store.path))
        with self.assertRaises(sqlite3.DatabaseError):
            raw.execute("UPDATE audit SET status = 'TAMPERED'")
        raw.close()

    def test_tampering_is_detected_by_the_chain(self):
        self.store.append("agent", "BLACKBIRD_OPERATOR", "tool.status", "core", "OK")
        self.store.append("agent", "BLACKBIRD_OPERATOR", "tool.status", "core", "OK")
        raw = sqlite3.connect(str(self.store.path))
        raw.execute("DROP TRIGGER audit_no_update")
        raw.execute("UPDATE audit SET status = 'TAMPERED' WHERE seq = 1")
        raw.commit()
        raw.close()
        ok, message = self.store.verify_audit()
        self.assertFalse(ok)
        self.assertIn("hash mismatch", message)

    def test_unsorted_details_are_canonical(self):
        first = self.store.append("a", "USER", "x", "y", "OK", {"b": 1, "a": 2})
        self.assertEqual(first, 1)
        row = self.store.audit_tail()[0]
        self.assertEqual(json.loads(row["details"]), {"a": 2, "b": 1})


class StateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self._tmp.name) / "test.sqlite3")

    def tearDown(self):
        self.store.close()
        self._tmp.cleanup()

    def test_claim_is_one_shot(self):
        self.assertTrue(self.store.claim("k1"))
        self.assertFalse(self.store.claim("k1"))

    def test_approval_flow(self):
        approval_id = self.store.create_approval("strategy_activation", {"strategy_id": "s1"}, AGREED)
        pending = self.store.list_approvals("PENDING")
        self.assertEqual(len(pending), 1)
        self.assertTrue(self.store.decide_approval(approval_id, "APPROVED", "admin"))
        self.assertFalse(self.store.decide_approval(approval_id, "REJECTED", "admin"))
        self.assertEqual(self.store.get_approval(approval_id)["status"], "APPROVED")

    def test_script_versions_start_pending(self):
        version = self.store.add_script_version(
            "s1", "name", "purpose", "x = 1\n", "hash", "agent", {"ok": True, "findings": []})
        self.assertEqual(version, 1)
        row = self.store.script_version("s1", version)
        self.assertEqual(row["state"], "AWAITING_ADMIN_APPROVAL")
        self.assertTrue(self.store.approve_script("s1", version, "admin"))
        self.assertEqual(self.store.script_version("s1", version)["state"], "APPROVED_IMMUTABLE")


AGREED = "agent@test"


if __name__ == "__main__":
    unittest.main()
