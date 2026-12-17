"""Tests for the standalone Trader Harness (unit + integration against a stub Core).

No network, no real Core, no real model, no secrets.
"""

from __future__ import annotations

import http.client
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trader_harness.api import build_server
from trader_harness.auth import (ROLE_ADMIN, ROLE_USER, Principal, authenticate,
                                 hash_password, parse_users)
from trader_harness.config import Settings
from trader_harness.contracts import AuditUnavailable, ModelUnavailable
from trader_harness.core_client import HttpCoreClient
from trader_harness.model.mock import MockModelProvider
from trader_harness.orchestrator import TraderHarness
from trader_harness.policy import normalize_intent, validate_intent
from trader_harness.store import Store

ADMIN = Principal("owner@test.local", ROLE_ADMIN)
USER = Principal("viewer@test.local", ROLE_USER)
OPERATOR_USER = "trader-harness@test.local"
OPERATOR_PASSWORD = "operator-pass-123"
ADMIN_TOKEN = "core-admin-token"
GATE_PHRASE = "open buffy"


class CoreState:
    def __init__(self) -> None:
        self.gate_phrase = ""
        self.halted = False
        self.stale = False
        self.overview_mode = "paper"
        self.price = 100000.0
        self.trend = "up"
        self.qty = 0.0
        self.techniques = [{"code": "T4", "name": "Trend Pullback", "status": "active"}]
        self.strategies = [{"id": "1000-aaaaaa", "name": "Rulebook", "status": "active"}]
        self.intent_status = 200
        self.reject_reason = ""
        self.intents: list[dict] = []
        self.sessions: set[str] = set()
        self.gate_cookies: set[str] = set()
        self.logins = 0
        self._seq = 0


def _make_core_handler(state: CoreState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code: int, payload: dict, headers: dict | None = None) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _cookies(self) -> dict[str, str]:
            out = {}
            for part in (self.headers.get("Cookie") or "").split(";"):
                if "=" in part:
                    k, v = part.split("=", 1)
                    out[k.strip()] = v.strip()
            return out

        def _gate_ok(self) -> bool:
            if not state.gate_phrase:
                return True
            return self._cookies().get("bb_gate") in state.gate_cookies

        def _session_ok(self) -> bool:
            return self._cookies().get("bb_session") in state.sessions

        def do_GET(self):
            path = self.path.split("?")[0]
            if not self._gate_ok():
                self._send(401, {"ok": False, "error": "gate closed"})
                return
            if path in ("/health", "/healthz"):
                self._send(200, {"status": "ok", "service": "blackbird",
                                 "feed_stale": state.stale})
                return
            if path == "/api/public/status":
                self._send(200, {"ok": True, "service": "blackbird", "status": "ok"})
                return
            if path == "/ops/status":
                if self.headers.get("X-Admin-Token") != ADMIN_TOKEN:
                    self._send(401, {"ok": False})
                    return
                self._send(200, {"bird": {}, "bank": {"strategies": state.strategies}})
                return
            if not self._session_ok():
                self._send(401, {"ok": False, "error": "auth required"})
                return
            if path == "/api/overview":
                self._send(200, {
                    "provenance": {"mode": state.overview_mode},
                    "market": {"symbol": "BTCUSDT", "price": state.price,
                               "trend": state.trend, "stale": state.stale,
                               "timestamp": time.time(), "source": "stub"},
                    "account": {"equity": 1000.0, "peak": 1000.0, "cash": 1000.0,
                                "qty": state.qty, "halted": state.halted, "source": "engine"},
                    "engine": {"available": True, "fresh": not state.stale,
                               "kill_switch": state.halted, "mode": "paper"},
                    "journal": {"entries": 1, "ok": True, "source": "stub",
                                "recent": [{"kind": "trade", "payload": "{}"}]},
                    "strategies": {"strategies": state.strategies},
                    "sections": {"techniques": {"items": state.techniques}},
                })
                return
            if path == "/api/strategies":
                self._send(200, {"strategies": state.strategies})
                return
            if path == "/api/techniques":
                self._send(200, {"ok": True, "techniques": state.techniques,
                                 "count": len(state.techniques)})
                return
            self._send(404, {"ok": False})

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                body = json.loads(raw or b"{}")
            except json.JSONDecodeError:
                body = {}
            path = self.path.split("?")[0]
            if path == "/gate":
                if state.gate_phrase and body.get("phrase") == state.gate_phrase:
                    state._seq += 1
                    token = f"gate-{state._seq}"
                    state.gate_cookies.add(token)
                    self._send(200, {"ok": True},
                               {"Set-Cookie": f"bb_gate={token}; HttpOnly; Path=/"})
                    return
                self._send(401, {"ok": False})
                return
            if not self._gate_ok():
                self._send(401, {"ok": False, "error": "gate closed"})
                return
            if path == "/api/auth/login":
                if (body.get("username") == OPERATOR_USER and
                        body.get("password") == OPERATOR_PASSWORD):
                    state.logins += 1
                    state._seq += 1
                    token = f"sess-{state._seq}"
                    state.sessions.add(token)
                    self._send(200, {"ok": True, "user": {"role": "user"}},
                               {"Set-Cookie": f"bb_session={token}; HttpOnly; Path=/"})
                    return
                self._send(401, {"ok": False})
                return
            if path == "/api/auth/token":
                if body.get("token") == ADMIN_TOKEN:
                    state._seq += 1
                    token = f"sess-{state._seq}"
                    state.sessions.add(token)
                    self._send(200, {"ok": True},
                               {"Set-Cookie": f"bb_session={token}; HttpOnly; Path=/"})
                    return
                self._send(401, {"ok": False})
                return
            if path == "/api/trader/intent":
                if not self._session_ok():
                    self._send(401, {"ok": False, "error": "auth required"})
                    return
                if state.intent_status != 200:
                    self._send(state.intent_status, {"ok": False, "error": "not found"})
                    return
                if state.halted:
                    self._send(200, {"ok": False, "accepted": False,
                                     "reason": "kill switch active", "code": "KILL_SWITCH"})
                    return
                if state.reject_reason:
                    self._send(200, {"ok": False, "accepted": False,
                                     "reason": state.reject_reason, "code": "RISK_LIMIT"})
                    return
                state.intents.append(body)
                self._send(200, {"ok": True, "accepted": True,
                                 "order_id": f"ord-{len(state.intents)}",
                                 "message": "paper order accepted"})
                return
            self._send(404, {"ok": False})

    return Handler


def _start(server: ThreadingHTTPServer) -> None:
    threading.Thread(target=server.serve_forever, daemon=True).start()


def make_settings(data_dir: Path, **overrides) -> Settings:
    values = dict(
        secret="s" * 40,
        users="",
        model_provider="mock",
        model_id="",
        model_timeout_s=5.0,
        model_max_retries=0,
        openai_compat_base_url="",
        openai_compat_api_key="",
        workers_ai_account_id="",
        workers_ai_api_token="",
        core_base_url="http://127.0.0.1:9",
        core_operator_username=OPERATOR_USER,
        core_operator_password=OPERATOR_PASSWORD,
        core_operator_token="",
        core_admin_token="",
        core_gate_phrase="",
        core_timeout_s=2.0,
        change_intent_path="/api/trader/intent",
        data_dir=Path(data_dir),
        paper_only=True,
        allow_orders=True,
        max_notional=1000.0,
        max_risk=50.0,
        allowed_symbols=("BTCUSDT",),
        max_market_age_s=180.0,
        host="127.0.0.1",
        port=0,
    )
    values.update(overrides)
    return Settings(**values)


VALID_INTENT = {
    "action": "open", "side": "buy", "symbol": "BTCUSDT", "size": 0.005,
    "entry": 100000.0, "stop": 99000.0, "target": 103000.0,
    "technique_id": "T4", "reason": "trend pullback setup",
}


class StubCoreMixin:
    @classmethod
    def setUpClass(cls):
        cls.state = CoreState()
        cls.core_server = ThreadingHTTPServer(("127.0.0.1", 0), _make_core_handler(cls.state))
        _start(cls.core_server)
        cls.core_url = f"http://127.0.0.1:{cls.core_server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.core_server.shutdown()
        cls.core_server.server_close()

    def setUp(self):
        self.state.gate_phrase = ""
        self.state.halted = False
        self.state.stale = False
        self.state.overview_mode = "paper"
        self.state.intent_status = 200
        self.state.reject_reason = ""
        self.state.intents.clear()
        self.state.logins = 0
        self.state.sessions.clear()
        self.state.gate_cookies.clear()
        self.state.qty = 0.0
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def make_client(self, **overrides) -> HttpCoreClient:
        values = dict(base_url=self.core_url, username=OPERATOR_USER,
                      password=OPERATOR_PASSWORD, timeout_s=2.0)
        values.update(overrides)
        return HttpCoreClient(**values)

    def make_harness(self, **settings_overrides):
        settings = make_settings(self.data_dir, core_base_url=self.core_url, **settings_overrides)
        store = Store(settings.db_path)
        self.addCleanup(store.close)
        harness = TraderHarness(settings=settings, store=store,
                                core=self.make_client(), model=MockModelProvider())
        return harness, store, settings


class ConfigTests(unittest.TestCase):
    def test_missing_env_fails_closed(self):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("HARNESS_") and not k.startswith("BLACKBIRD_")
               and k not in ("PORT", "SERVER_PORT")}
        proc = subprocess.run([sys.executable, "-m", "trader_harness"], cwd=ROOT,
                              env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("HARNESS_SECRET", proc.stderr)
        self.assertIn("HARNESS_USERS", proc.stderr)
        self.assertIn("BLACKBIRD_CORE_URL", proc.stderr)

    def test_validate_reports_each_missing_value(self):
        settings = make_settings(Path("/tmp/x"), secret="", users="", core_base_url="",
                                 core_operator_username="", core_operator_password="")
        problems = " | ".join(settings.validate())
        for name in ("HARNESS_SECRET", "HARNESS_USERS", "BLACKBIRD_CORE_URL",
                     "BLACKBIRD_OPERATOR_USERNAME"):
            self.assertIn(name, problems)

    def test_live_mode_is_refused(self):
        settings = make_settings(Path("/tmp/x"), paper_only=False)
        self.assertTrue(any("HARNESS_PAPER_ONLY" in p for p in settings.validate()))

    def test_valid_settings_have_no_problems(self):
        settings = make_settings(Path("/tmp/x"), users="a:" + hash_password("password-123") + ":ADMIN")
        self.assertEqual(settings.validate(), [])

    def test_port_fallbacks(self):
        base = {"HARNESS_SECRET": "x" * 40, "HARNESS_USERS": "u", "BLACKBIRD_CORE_URL": "http://x",
                "BLACKBIRD_OPERATOR_USERNAME": "u", "BLACKBIRD_OPERATOR_PASSWORD": "p"}
        with mock.patch.dict(os.environ, {**base, "SERVER_PORT": "9123"}, clear=True):
            self.assertEqual(Settings.from_env().port, 9123)
        with mock.patch.dict(os.environ, {**base, "PORT": "8123"}, clear=True):
            self.assertEqual(Settings.from_env().port, 8123)
        with mock.patch.dict(os.environ, base, clear=True):
            self.assertEqual(Settings.from_env().port, 8090)


class CoreClientTests(StubCoreMixin, unittest.TestCase):
    def test_login_session_and_reads(self):
        client = self.make_client()
        self.assertTrue(client.health()["ok"])
        self.assertTrue(client.public_status()["ok"])
        ov = client.overview()
        self.assertTrue(ov["ok"])
        self.assertEqual(ov["data"]["provenance"]["mode"], "paper")
        self.assertTrue(client.strategies()["ok"])
        self.assertTrue(client.techniques()["ok"])
        self.assertEqual(self.state.logins, 1)  # session reused across reads

    def test_wrong_password_fails_closed(self):
        client = self.make_client(password="wrong-password")
        self.assertFalse(client.overview()["ok"])
        self.assertFalse(client.submit_intent({"action": "open"}).status == "ACCEPTED")

    def test_gate_phrase_is_used_when_core_has_gate(self):
        self.state.gate_phrase = GATE_PHRASE
        blocked = self.make_client(gate_phrase="wrong phrase")
        self.assertFalse(blocked.overview()["ok"])
        opened = self.make_client(gate_phrase=GATE_PHRASE)
        self.assertTrue(opened.overview()["ok"])

    def test_token_login_alternative(self):
        client = self.make_client(username="", password="", operator_token=ADMIN_TOKEN)
        self.assertTrue(client.overview()["ok"])

    def test_intent_accepted_and_paper_only_flag(self):
        outcome = self.make_client().submit_intent(dict(VALID_INTENT))
        self.assertEqual(outcome.status, "ACCEPTED")
        self.assertEqual(outcome.order_id, "ord-1")
        self.assertEqual(len(self.state.intents), 1)
        sent = self.state.intents[0]
        self.assertIs(sent["paper_only"], True)
        self.assertNotIn("live", sent)
        self.assertNotIn("mode", sent)

    def test_intent_rejected_by_core_risk(self):
        self.state.reject_reason = "daily loss limit reached"
        outcome = self.make_client().submit_intent(dict(VALID_INTENT))
        self.assertEqual(outcome.status, "REJECTED")
        self.assertIn("daily loss limit", outcome.detail_fa)
        self.assertEqual(self.state.intents, [])

    def test_kill_switch_rejection_from_core(self):
        self.state.halted = True
        outcome = self.make_client().submit_intent(dict(VALID_INTENT))
        self.assertEqual(outcome.status, "REJECTED")
        self.assertIn("kill switch", outcome.detail_fa)

    def test_missing_core_endpoint_is_reported_not_faked(self):
        self.state.intent_status = 404
        outcome = self.make_client().submit_intent(dict(VALID_INTENT))
        self.assertEqual(outcome.status, "ENDPOINT_MISSING")
        self.assertEqual(outcome.core_http, 404)


class HarnessTests(StubCoreMixin, unittest.TestCase):
    def test_trade_intent_accepted_and_audited(self):
        harness, store, _ = self.make_harness()
        result = harness.submit_trade(ADMIN, dict(VALID_INTENT, idempotency_key="k-1"))
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "ACCEPTED")
        self.assertEqual(len(self.state.intents), 1)
        ok, detail = store.verify_audit()
        self.assertTrue(ok, detail)
        actions = [r["action"] for r in store.audit_tail(20)]
        self.assertIn("trade.intent.submit", actions)
        self.assertIn("trade.intent.result", actions)
        # every action carries inputs, rationale and Core response
        sent = store.get_intent(result["intent_id"])
        self.assertEqual(sent["payload"]["reason"], "trend pullback setup")
        self.assertEqual(sent["core_body"]["order_id"], "ord-1")

    def test_duplicate_idempotency_key_does_not_resend(self):
        harness, _store, _ = self.make_harness()
        first = harness.submit_trade(ADMIN, dict(VALID_INTENT, idempotency_key="same-key"))
        second = harness.submit_trade(ADMIN, dict(VALID_INTENT, idempotency_key="same-key"))
        self.assertTrue(first["ok"])
        self.assertTrue(second.get("duplicate"))
        self.assertEqual(len(self.state.intents), 1)

    def test_core_risk_rejection_is_recorded(self):
        harness, _store, _ = self.make_harness()
        self.state.reject_reason = "max open positions reached"
        result = harness.submit_trade(ADMIN, dict(VALID_INTENT))
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "REJECTED")
        self.assertIn("max open positions", result["detail_fa"])
        rejections = harness.last_rejections(ADMIN)["rejections"]
        self.assertEqual(len(rejections), 1)
        self.assertIn("max open positions", rejections[0]["detail_fa"])

    def test_kill_switch_blocks_before_core(self):
        harness, _store, _ = self.make_harness()
        self.state.halted = True
        result = harness.submit_trade(ADMIN, dict(VALID_INTENT))
        self.assertEqual(result["status"], "REJECTED")
        self.assertEqual(result["code"], "KILL_SWITCH")
        self.assertEqual(self.state.intents, [])

    def test_stale_market_waits(self):
        harness, _store, _ = self.make_harness()
        self.state.stale = True
        result = harness.submit_trade(ADMIN, dict(VALID_INTENT))
        self.assertEqual(result["status"], "REJECTED")
        self.assertEqual(result["code"], "STALE_DATA")
        self.assertEqual(self.state.intents, [])

    def test_harness_bounds_reject_before_core(self):
        harness, _store, _ = self.make_harness()
        big = harness.submit_trade(ADMIN, dict(VALID_INTENT, size=0.02))
        self.assertEqual(big["code"], "MAX_NOTIONAL")
        bad_stop = harness.submit_trade(ADMIN, dict(VALID_INTENT, stop=101000.0))
        self.assertEqual(bad_stop["code"], "BAD_STOP")
        unknown = harness.submit_trade(ADMIN, dict(VALID_INTENT, technique_id="T999"))
        self.assertEqual(unknown["code"], "UNKNOWN_TECHNIQUE")
        self.assertEqual(self.state.intents, [])

    def test_no_live_trading_path(self):
        harness, _store, settings = self.make_harness()
        self.state.overview_mode = "live"
        result = harness.submit_trade(ADMIN, dict(VALID_INTENT))
        self.assertEqual(result["status"], "REJECTED")
        self.assertEqual(result["code"], "LIVE_OR_UNKNOWN_MODE")
        self.assertEqual(self.state.intents, [])
        # Even if Core claimed live, a non-paper harness setting is refused by policy.
        live_settings = make_settings(self.data_dir, paper_only=False)
        intent = normalize_intent(VALID_INTENT, idempotency_key="x")
        allowed, code, _ = validate_intent(
            intent, settings=live_settings, overview={"provenance": {"mode": "paper"}},
            techniques=self.state.techniques, strategies=self.state.strategies, paused=False)
        self.assertFalse(allowed)
        self.assertEqual(code, "LIVE_FORBIDDEN")

    def test_pause_blocks_orders_and_requires_admin(self):
        harness, _store, _ = self.make_harness()
        denied = harness.set_pause(USER, True, "test")
        self.assertFalse(denied["ok"])
        self.assertTrue(harness.set_pause(ADMIN, True, "observe")["ok"])
        result = harness.submit_trade(ADMIN, dict(VALID_INTENT))
        self.assertEqual(result["code"], "HARNESS_PAUSED")
        self.assertEqual(self.state.intents, [])

    def test_user_cannot_submit_or_use_write_tools(self):
        harness, _store, _ = self.make_harness()
        result = harness.submit_trade(USER, dict(VALID_INTENT))
        self.assertEqual(result["status"], "DENIED")
        tool = harness.call_tool(USER, "submit_trade", dict(VALID_INTENT))
        self.assertEqual(tool["status"], "DENIED")
        self.assertEqual(self.state.intents, [])
        # USER can still read
        self.assertTrue(harness.call_tool(USER, "market_status", {})["ok"])

    def test_unknown_tool_is_denied(self):
        harness, _store, _ = self.make_harness()
        result = harness.call_tool(ADMIN, "run_shell", {"cmd": "rm -rf /"})
        self.assertFalse(result["ok"])
        self.assertEqual(self.state.intents, [])

    def test_close_position_uses_core_position(self):
        harness, _store, _ = self.make_harness()
        self.state.qty = 0.005
        result = harness.close_position(ADMIN, {"symbol": "BTCUSDT", "reason": "exit"})
        self.assertTrue(result["ok"], result)
        sent = self.state.intents[0]
        self.assertEqual(sent["action"], "close")
        self.assertEqual(sent["side"], "sell")
        self.assertAlmostEqual(sent["size"], 0.005)

    def test_audit_chain_detects_tampering_and_blocks_writes(self):
        harness, store, _ = self.make_harness()
        harness.submit_trade(ADMIN, dict(VALID_INTENT))
        ok, _ = store.verify_audit()
        self.assertTrue(ok)
        with self.assertRaises(sqlite3.DatabaseError):
            store._conn.execute("UPDATE audit SET status = 'X' WHERE seq = 1")
        with self.assertRaises(sqlite3.DatabaseError):
            store._conn.execute("DELETE FROM audit WHERE seq = 1")
        # audit write failure blocks state-changing actions
        with mock.patch.object(store, "append", side_effect=AuditUnavailable("disk full")):
            result = harness.submit_trade(ADMIN, dict(VALID_INTENT, idempotency_key="k-fail"))
        self.assertEqual(result["status"], "DENIED")
        self.assertEqual(len(self.state.intents), 1)

    def test_chat_mock_model_tools_and_model_failure(self):
        harness, _store, _ = self.make_harness()
        reply = harness.chat(ADMIN, "وضعیت")
        self.assertEqual(reply["status"], "OK")
        self.assertEqual(reply["tool"], "status")
        intent_text = "intent " + json.dumps(VALID_INTENT)
        reply = harness.chat(ADMIN, intent_text)
        self.assertEqual(reply["tool"], "submit_trade")
        self.assertEqual(reply["status"], "ACCEPTED")
        self.assertEqual(len(self.state.intents), 1)
        with mock.patch.object(harness.model, "generate", side_effect=ModelUnavailable("down")):
            failed = harness.chat(ADMIN, "intent " + json.dumps(dict(VALID_INTENT, idempotency_key="k2")))
        self.assertEqual(failed["status"], "WAIT")
        self.assertEqual(len(self.state.intents), 1)

    def test_missing_core_endpoint_reported(self):
        harness, _store, _ = self.make_harness()
        self.state.intent_status = 404
        result = harness.submit_trade(ADMIN, dict(VALID_INTENT))
        self.assertEqual(result["status"], "ENDPOINT_MISSING")
        self.assertFalse(result["ok"])


class ApiTests(StubCoreMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.admin_entry = "owner@test.local:" + hash_password("admin-pass-123") + ":ADMIN"
        self.user_entry = "viewer@test.local:" + hash_password("viewer-pass-123") + ":USER"
        users = self.admin_entry + "," + self.user_entry
        self.settings = make_settings(self.data_dir, users=users, core_base_url=self.core_url)
        self.store = Store(self.settings.db_path)
        self.addCleanup(self.store.close)
        self.harness = TraderHarness(
            settings=self.settings, store=self.store, core=self.make_client(),
            model=MockModelProvider())
        self.server = build_server(self.settings, self.harness)
        _start(self.server)
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def _call(self, method: str, path: str, body: dict | None = None,
              token: str | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        data = json.dumps(body).encode("utf-8") if body is not None else None
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        conn.close()
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"_raw": raw}
        return resp.status, payload

    def _login(self, username: str, password: str) -> str:
        status, data = self._call("POST", "/api/login",
                                  {"username": username, "password": password})
        self.assertEqual(status, 200, data)
        return data["token"]

    def test_healthz_and_ui_are_public(self):
        status, data = self._call("GET", "/healthz")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertTrue(data["paper_only"])
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/")
        resp = conn.getresponse()
        html = resp.read().decode("utf-8")
        conn.close()
        self.assertEqual(resp.status, 200)
        self.assertIn("Trader Harness", html)

    def test_auth_denies_missing_and_bad_tokens(self):
        status, _ = self._call("GET", "/api/status")
        self.assertEqual(status, 401)
        status, _ = self._call("POST", "/api/login",
                               {"username": "owner@test.local", "password": "wrong"})
        self.assertEqual(status, 401)
        status, _ = self._call("GET", "/api/status", token="v1.bad.token")
        self.assertEqual(status, 401)

    def test_admin_can_trade_and_user_cannot(self):
        admin = self._login("owner@test.local", "admin-pass-123")
        user = self._login("viewer@test.local", "viewer-pass-123")
        status, data = self._call("GET", "/api/status", token=user)
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        status, data = self._call("POST", "/api/intent", dict(VALID_INTENT), token=user)
        self.assertEqual(status, 403)
        status, data = self._call("POST", "/api/pause", {"paused": True}, token=user)
        self.assertEqual(status, 403)
        status, data = self._call("POST", "/api/intent", dict(VALID_INTENT), token=admin)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["status"], "ACCEPTED")
        status, data = self._call("GET", "/api/audit", token=admin)
        self.assertEqual(status, 200)
        self.assertTrue(data["result"]["verified"])
        status, data = self._call("POST", "/api/chat", {"message": "بازار"}, token=admin)
        self.assertEqual(status, 200)
        self.assertEqual(data["tool"], "market_status")


class AuthUnitTests(unittest.TestCase):
    def test_password_hash_and_user_parse(self):
        entry = "owner@test.local:" + hash_password("admin-pass-123") + ":ADMIN"
        users = parse_users(entry)
        self.assertIn("owner@test.local", users)
        principal = authenticate(entry, "owner@test.local", "admin-pass-123")
        self.assertIsNotNone(principal)
        self.assertTrue(principal.is_admin)
        self.assertIsNone(authenticate(entry, "owner@test.local", "wrong"))
        self.assertIsNone(authenticate(entry, "nobody@test.local", "admin-pass-123"))


if __name__ == "__main__":
    unittest.main()
