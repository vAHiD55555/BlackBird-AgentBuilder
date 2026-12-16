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
OPERATOR_USER = "guardian"
OPERATOR_PASSWORD = "operator-pass-123"
GATE_PHRASE = "open buffy"
GATE_COOKIE = "bb_gate=test-gate-token"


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
        self.gate_phrase = ""
        self.feed_tick = 1_700_000_000.0
        self.engine: dict | None = None
        self.state_tick = None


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

        def _gate_ok(self) -> bool:
            if not state.gate_phrase:
                return True
            return GATE_COOKIE in (self.headers.get("Cookie") or "")

        def do_GET(self):
            if self.path == "/health":
                if state.fail_health:
                    self._send(503, {"status": "down"})
                    return
                self._send(200, {"status": "ok", "feed_stale": state.feed_stale,
                                 "feed_last_tick_at": state.feed_tick})
                return
            if self.path == "/state":
                if not self._gate_ok():
                    self._send(401, {"ok": False})
                    return
                self._send(200, {"snapshot": {"feed_last_tick_at": state.state_tick}})
                return
            if self.path == "/ops/status":
                if not (self._gate_ok() and self._auth_ok()):
                    self._send(401, {"ok": False})
                    return
                payload = {
                    "bank": {"strategies": state.strategies},
                    "bird": {"market": {"price": state.price,
                                        "timestamp": state.ts,
                                        "symbol": "BTCUSDT",
                                        "source": "core-feed"}},
                }
                if state.engine is not None:
                    payload["engine"] = state.engine
                self._send(200, payload)
                return
            self._send(404, {"ok": False})

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                body = json.loads(raw or b"{}")
            except json.JSONDecodeError:
                body = {}
            if self.path == "/gate":
                if state.gate_phrase and body.get("phrase") == state.gate_phrase:
                    self._send(200, {"ok": True},
                               {"Set-Cookie": f"{GATE_COOKIE}; HttpOnly; Path=/"})
                    return
                self._send(401, {"ok": False})
                return
            if self.path == "/api/auth/password":
                if (body.get("username") != OPERATOR_USER or
                        body.get("password") != OPERATOR_PASSWORD):
                    self._send(401, {"ok": False})
                    return
                state.sessions += 1
                self._send(200, {"ok": True},
                           {"Set-Cookie": f"{SESSION_COOKIE}; HttpOnly; Path=/"})
                return
            if self.path == "/api/strategies/activate":
                if not (self._gate_ok() and self._session_ok()):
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

    def _adapter(self, token: str = ADMIN_TOKEN, gate: str = "",
                 username: str = OPERATOR_USER,
                 password: str = OPERATOR_PASSWORD) -> HttpCoreAdapter:
        return HttpCoreAdapter(base_url=self.base_url, admin_token=token,
                               gate_phrase=gate, operator_username=username,
                               operator_password=password, timeout_s=2.0)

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

    def test_market_snapshot_prefers_live_engine_feed(self):
        self.state.engine = {
            "available": True, "price": 44031.5, "symbol": "BTCUSDT",
            "feed": "bybit", "feed_last_tick_at": 1_700_000_050.0,
            "snapshot_ts": 1_700_000_060.0,
        }
        snap = self._adapter().market_snapshot()
        self.assertIsNotNone(snap)
        self.assertEqual(snap.closes, (44031.5,))
        self.assertAlmostEqual(snap.as_of, 1_700_000_050.0)
        self.assertEqual(snap.source, "engine:bybit")

    def test_engine_without_time_falls_back_to_bird_snapshot(self):
        self.state.engine = {"available": True, "price": 44031.5, "symbol": "BTCUSDT",
                             "feed": "bybit", "feed_last_tick_at": None,
                             "snapshot_ts": None}
        snap = self._adapter().market_snapshot()
        self.assertIsNotNone(snap)
        self.assertEqual(snap.closes, (101.5,))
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

    def test_activation_requires_valid_operator_credentials(self):
        blocked = self._adapter(password="wrong")
        result = blocked.activate_strategy("1001-bbbbbb", "key-1")
        self.assertFalse(result.accepted)
        self.assertEqual(self.state.activated, [])
        no_account = self._adapter(username="", password="")
        self.assertFalse(no_account.activate_strategy("1001-bbbbbb", "key-1").accepted)
        self.assertEqual(self.state.activated, [])

    def test_activation_relogs_in_once_after_401(self):
        adapter = self._adapter()
        self.assertTrue(adapter._ensure_session())
        self.assertEqual(self.state.sessions, 1)
        adapter._cookie = "bb_session=expired"
        result = adapter.activate_strategy("1001-bbbbbb", "key-1")
        self.assertTrue(result.accepted)
        self.assertEqual(self.state.sessions, 2)
        self.assertEqual(self.state.activated, ["1001-bbbbbb"])

    def test_gate_is_opened_once_with_the_right_phrase(self):
        self.state.gate_phrase = GATE_PHRASE
        blocked = self._adapter(token=ADMIN_TOKEN, gate="wrong")
        self.assertEqual(blocked.strategies(), ())
        opened = self._adapter(token=ADMIN_TOKEN, gate=GATE_PHRASE)
        self.assertEqual(len(opened.strategies()), 2)

    def test_activation_goes_through_the_gate(self):
        self.state.gate_phrase = GATE_PHRASE
        adapter = self._adapter(token=ADMIN_TOKEN, gate=GATE_PHRASE)
        result = adapter.activate_strategy("1001-bbbbbb", "key-1")
        self.assertTrue(result.accepted)
        self.assertEqual(self.state.activated, ["1001-bbbbbb"])

    def test_market_without_timestamp_uses_feed_tick(self):
        self.state.ts = None
        snap = self._adapter().market_snapshot()
        self.assertIsNotNone(snap)
        self.assertAlmostEqual(snap.as_of, 1_700_000_000.0)

    def test_market_without_health_tick_uses_sentinel_state_tick(self):
        self.state.ts = None
        self.state.feed_tick = None
        self.state.state_tick = 1_700_000_010.0
        self.state.gate_phrase = GATE_PHRASE
        snap = self._adapter(gate=GATE_PHRASE).market_snapshot()
        self.assertIsNotNone(snap)
        self.assertAlmostEqual(snap.as_of, 1_700_000_010.0)

    def test_market_without_any_time_fails_closed(self):
        self.state.ts = None
        self.state.feed_tick = None
        self.state.state_tick = None
        self.assertIsNone(self._adapter().market_snapshot())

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
