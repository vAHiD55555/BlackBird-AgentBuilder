"""HTTP-level tests for HttpCoreAdapter against a local stand-in speaking the
BlackBird Core contract. No real Core, no external network."""

from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from guardian.core.http_core import HttpCoreAdapter

ADMIN_TOKEN = "admin-secret-token"
SESSION_COOKIE = "bb_session=test-session-123"


class _State:
    def __init__(self) -> None:
        self.strategies = [
            {"id": "1000-aaaaaa", "name": "Rulebook", "kind": "trend",
             "regime": "any", "status": "active"},
            {"id": "1001-bbbbbb", "name": "Range Box", "kind": "range",
             "regime": "range", "status": "inactive"},
        ]
        self.activated: list[str] = []
        self.price = 101.5
        self.ts = 1_700_000_000_000  # milliseconds, like Core may send
        self.feed_stale = False
        self.fail_health = False
        self.reject_activate = False
        self.activate_returns_ok_but_does_not_change = False
        self.sessions = 0


def _make_handler(state: _State):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep test output quiet
            pass

        def _send(self, code: int, payload: dict, headers: dict | None = None) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def _auth_ok(self) -> bool:
            return self.headers.get("X-Admin-Token") == ADMIN_TOKEN

        def _session_ok(self) -> bool:
            return SESSION_COOKIE in (self.headers.get("Cookie") or "")

        def do_GET(self):
            if self.path == "/health":
                if state.fail_health:
                    self._send(503, {"status": "down"})
                    return
                self._send(200, {"status": "ok", "feed_stale": state.feed_stale})
                return
            if self.path == "/ops/status":
                if not self._auth_ok():
                    self._send(401, {"ok": False})
                    return
                self._send(200, {
                    "bank": {"strategies": state.strategies},
                    "bird": {"market": {"price": state.price,
                                        "timestamp": state.ts,
                                        "symbol": "BTCUSDT",
                                        "source": "core-feed"}},
                })
                return
            self._send(404, {"ok": False})

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                body = json.loads(raw or b"{}")
            except json.JSONDecodeError:
                body = {}
            if self.path == "/api/auth/token":
                if body.get("token") != ADMIN_TOKEN:
                    self._send(401, {"ok": False})
                    return
                state.sessions += 1
                self._send(200, {"ok": True},
                           {"Set-Cookie": f"{SESSION_COOKIE}; HttpOnly; Path=/"})
                return
            if self.path == "/api/strategies/activate":
                if not self._session_ok():
                    self._send(401, {"ok": False})
                    return
                if state.reject_activate:
                    self._send(200, {"ok": False})
                    return
                target = body.get("id")
                if not state.activate_returns_ok_but_does_not_change:
                    for item in state.strategies:
                        if item["id"] == target:
                            item["status"] = "active"
                state.activated.append(str(target))
                self._send(200, {"ok": True})
                return
            self._send(404, {"ok": False})

    return Handler


class HttpCoreAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.state = _State()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(self.state))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _adapter(self, token: str = ADMIN_TOKEN) -> HttpCoreAdapter:
        return HttpCoreAdapter(base_url=self.base_url, admin_token=token, timeout_s=2.0)

    def test_health_reads_status_and_strategies(self):
        status = self._adapter().health()
        self.assertTrue(status.reachable)
        self.assertEqual(status.status, "ok")
        self.assertFalse(status.feed_stale)
        ids = [s.id for s in status.strategies]
        self.assertEqual(ids, ["1000-aaaaaa", "1001-bbbbbb"])
        self.assertEqual(status.strategies[0].status, "active")

    def test_health_without_admin_token_lists_no_strategies(self):
        status = self._adapter(token="").health()
        self.assertTrue(status.reachable)
        self.assertEqual(status.strategies, ())

    def test_health_reports_stale_feed_and_http_errors(self):
        self.state.feed_stale = True
        self.assertTrue(self._adapter().health().feed_stale)
        self.state.fail_health = True
        failed = self._adapter().health()
        self.assertFalse(failed.reachable)
        self.assertEqual(failed.status, "http_503")

    def test_unconfigured_and_unreachable_fail_closed(self):
        self.assertFalse(HttpCoreAdapter(base_url="").health().reachable)
        down = HttpCoreAdapter(base_url="http://127.0.0.1:9", timeout_s=0.2)
        self.assertFalse(down.health().reachable)
        self.assertEqual(down.health().status, "unreachable")

    def test_market_snapshot_parses_ms_timestamp(self):
        snap = self._adapter().market_snapshot()
        self.assertIsNotNone(snap)
        self.assertEqual(snap.symbol, "BTCUSDT")
        self.assertEqual(snap.closes, (101.5,))
        self.assertAlmostEqual(snap.as_of, 1_700_000_000.0)
        self.assertEqual(snap.source, "core-feed")

    def test_activation_logs_in_once_and_verifies_state(self):
        adapter = self._adapter()
        result = adapter.activate_strategy("1001-bbbbbb", "key-1")
        self.assertTrue(result.accepted)
        self.assertEqual(result.acknowledged_state, "active")
        self.assertEqual(self.state.activated, ["1001-bbbbbb"])
        self.assertEqual(self.state.sessions, 1)
        # session is reused
        adapter.activate_strategy("1001-bbbbbb", "key-2")
        self.assertEqual(self.state.sessions, 1)

    def test_activation_requires_valid_session(self):
        adapter = self._adapter(token="wrong")
        result = adapter.activate_strategy("1001-bbbbbb", "key-1")
        self.assertFalse(result.accepted)
        self.assertEqual(self.state.activated, [])

    def test_activation_rejected_by_core(self):
        self.state.reject_activate = True
        result = self._adapter().activate_strategy("1001-bbbbbb", "key-1")
        self.assertFalse(result.accepted)
        self.assertEqual(self.state.activated, [])

    def test_activation_not_confirmed_when_state_unchanged(self):
        self.state.activate_returns_ok_but_does_not_change = True
        result = self._adapter().activate_strategy("1001-bbbbbb", "key-1")
        self.assertFalse(result.accepted)
        self.assertEqual(result.acknowledged_state, "inactive")


if __name__ == "__main__":
    unittest.main()
