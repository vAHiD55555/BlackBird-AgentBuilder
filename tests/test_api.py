import json
import threading
import unittest
import urllib.error
import urllib.request

from guardian.api import build_server
from guardian.auth import hash_password
from tests.helpers import Harness

USERS = ("admin@test.local:{}:ADMIN,user@test.local:{}:USER").format(
    hash_password("adminpw"), hash_password("userpw"))


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness = Harness(users=USERS)
        cls.server = build_server(cls.harness.settings, cls.harness.guardian)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.harness.close()

    # ------------------------------------------------------------ helpers
    def _request(self, path, method="GET", body=None, token=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data,
                                     method=method)
        req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode())

    def _login(self, username, password):
        status, data = self._request("/api/login", "POST",
                                     {"username": username, "password": password})
        self.assertEqual(status, 200, data)
        return data["token"]

    # -------------------------------------------------------------- tests
    def test_healthz_is_public(self):
        status, data = self._request("/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(data["service"], "blackbird-guardian")

    def test_status_requires_auth(self):
        status, _ = self._request("/api/status")
        self.assertEqual(status, 401)

    def test_bad_login_rejected(self):
        status, _ = self._request("/api/login", "POST",
                                  {"username": "user@test.local", "password": "wrong"})
        self.assertEqual(status, 401)

    def test_user_can_read_and_chat(self):
        token = self._login("user@test.local", "userpw")
        status, data = self._request("/api/status", token=token)
        self.assertEqual(status, 200)
        self.assertTrue(data["status"]["core"]["reachable"])
        status, chat = self._request("/api/chat", "POST",
                                     {"message": "وضعیت"}, token=token)
        self.assertEqual(status, 200)
        self.assertIn(chat["status"], ("OK", "WAIT"))

    def test_user_cannot_pause(self):
        token = self._login("user@test.local", "userpw")
        status, data = self._request("/api/pause", "POST", {"paused": True}, token=token)
        self.assertEqual(status, 403)
        self.assertFalse(data["ok"])

    def test_admin_can_pause_and_resume(self):
        token = self._login("admin@test.local", "adminpw")
        status, data = self._request("/api/pause", "POST",
                                     {"paused": True, "reason": "test"}, token=token)
        self.assertEqual(status, 200, data)
        self.assertTrue(data["paused"])
        status, _ = self._request("/api/chat", "POST",
                                  {"message": "فعال کن 1000-aaaaaa"}, token=token)
        self.assertEqual(status, 200)
        status, data = self._request("/api/pause", "POST", {"paused": False}, token=token)
        self.assertEqual(status, 200)
        self.assertFalse(data["paused"])

    def test_script_run_is_refused(self):
        token = self._login("admin@test.local", "adminpw")
        status, data = self._request("/api/scripts/run", "POST",
                                     {"script_id": "x", "version": 1}, token=token)
        self.assertEqual(status, 403)
        self.assertEqual(data["code"], "execution_disabled")

    def test_audit_endpoint_verifies_chain(self):
        token = self._login("admin@test.local", "adminpw")
        status, data = self._request("/api/audit", token=token)
        self.assertEqual(status, 200)
        self.assertTrue(data["verified"], data["detail"])
        self.assertGreater(len(data["records"]), 0)

    def test_security_headers_present(self):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/healthz")
        with urllib.request.urlopen(req, timeout=5) as resp:
            self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertIn("frame-ancestors", resp.headers.get("Content-Security-Policy", ""))


if __name__ == "__main__":
    unittest.main()
