"""Narrow authenticated HTTP client for the real BlackBird Core.

Verified against vAHiD55555/BlackBird-VerdRoid branch gpt-6/blackbird-continuation:

- POST /gate {"phrase": ...}                  optional gate cookie (bb_gate)
- POST /api/auth/login {"username","password"} simple user login -> bb_session cookie
- POST /api/auth/token {"token": ...}          admin token login -> bb_session cookie
- GET  /health, /api/public/status             public
- GET  /api/overview, /api/strategies, /api/techniques   session required
- GET  /ops/status                             admin token or admin session

Core has NO external paper order endpoint today. The harness sends trade intents
to a PROPOSED path (default /api/trader/intent, configurable with
BLACKBIRD_INTENT_PATH). When Core answers 404/405 the outcome is
ENDPOINT_MISSING and nothing is treated as accepted. See docs/CORE_API_GAPS.md.

Rules:
- No exchange keys, no live-trading flag, no Core rule or limit changes.
- Reads may re-login once on 401. Writes never retry except one re-login on 401
  (401 is a definite rejection: the write did not run).
- Every failure is reported, never hidden.
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request

from .contracts import IntentOutcome


class HttpCoreClient:
    name = "http_core"

    def __init__(
        self,
        *,
        base_url: str,
        username: str = "",
        password: str = "",
        operator_token: str = "",
        admin_token: str = "",
        gate_phrase: str = "",
        intent_path: str = "/api/trader/intent",
        timeout_s: float = 8.0,
    ) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.username = username
        self.password = password
        self.operator_token = operator_token
        self.admin_token = admin_token
        self.gate_phrase = gate_phrase
        self.intent_path = intent_path or "/api/trader/intent"
        self.timeout_s = timeout_s
        self._gate_cookie = ""
        self._session_cookie = ""
        self._last_set_cookie = ""

    # ------------------------------------------------------------- cookies
    @staticmethod
    def _cookie_from(set_cookie: str, name: str) -> str:
        for part in (set_cookie or "").split(","):
            part = part.strip()
            if part.startswith(name + "="):
                return part.split(";", 1)[0]
        return ""

    def _gate_login(self) -> bool:
        if self._gate_cookie:
            return True
        if not (self.gate_phrase and self.base_url):
            return False
        try:
            status, data = self._request(
                "/gate", method="POST", body={"phrase": self.gate_phrase}, skip_gate=True
            )
        except (urllib.error.URLError, socket.timeout, OSError):
            return False
        if status != 200 or not data.get("ok"):
            return False
        self._gate_cookie = self._cookie_from(self._last_set_cookie, "bb_gate")
        return bool(self._gate_cookie)

    def _ensure_session(self, force: bool = False) -> bool:
        if self._session_cookie and not force:
            return True
        if not self.base_url:
            return False
        self._session_cookie = ""
        if self.operator_token:
            path, body = "/api/auth/token", {"token": self.operator_token}
        elif self.username and self.password:
            path, body = "/api/auth/login", {"username": self.username, "password": self.password}
        else:
            return False
        self._last_set_cookie = ""
        try:
            status, data = self._request(path, method="POST", body=body)
        except (urllib.error.HTTPError, urllib.error.URLError, socket.timeout, OSError):
            return False
        if status != 200 or not data.get("ok"):
            return False
        self._session_cookie = self._cookie_from(self._last_set_cookie, "bb_session")
        return bool(self._session_cookie)

    # ---------------------------------------------------------------- http
    def _request(
        self,
        path: str,
        *,
        method: str = "GET",
        body: dict | None = None,
        skip_gate: bool = False,
    ) -> tuple[int, dict]:
        if not skip_gate:
            self._gate_login()
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if self.admin_token:
            headers["X-Admin-Token"] = self.admin_token
        cookies = [c for c in (self._gate_cookie, self._session_cookie) if c]
        if cookies:
            headers["Cookie"] = "; ".join(cookies)
        req = urllib.request.Request(
            f"{self.base_url}{path}", data=data, headers=headers, method=method
        )
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            raw = resp.read().decode("utf-8", "replace")
            self._last_set_cookie = resp.headers.get("Set-Cookie") or ""
            try:
                payload = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                payload = {"_raw": raw[:400]}
            return resp.status, payload

    def _read(self, path: str) -> dict:
        """Authenticated GET with one safe re-login on 401."""
        if not self.base_url:
            return {"ok": False, "error": "unconfigured", "detail_fa": "آدرس Core تنظیم نشده است."}
        if not self._ensure_session():
            return {"ok": False, "error": "login_failed",
                    "detail_fa": "ورود به Core برقرار نشد."}
        for attempt in range(2):
            try:
                status, data = self._request(path)
            except urllib.error.HTTPError as exc:
                if exc.code == 401 and attempt == 0 and self._ensure_session(force=True):
                    continue
                return {"ok": False, "error": f"http_{exc.code}",
                        "detail_fa": f"Core پاسخ {exc.code} داد."}
            except (urllib.error.URLError, socket.timeout, OSError) as exc:
                return {"ok": False, "error": "unreachable",
                        "detail_fa": f"Core در دسترس نیست ({type(exc).__name__})."}
            if status == 401 and attempt == 0 and self._ensure_session(force=True):
                continue
            if status != 200 or not isinstance(data, dict):
                return {"ok": False, "error": f"http_{status}",
                        "detail_fa": f"Core پاسخ {status} داد."}
            return {"ok": True, "data": data}
        return {"ok": False, "error": "unauthorized", "detail_fa": "Core نشست را نپذیرفت."}

    # --------------------------------------------------------------- reads
    def health(self) -> dict:
        if not self.base_url:
            return {"ok": False, "error": "unconfigured", "detail_fa": "آدرس Core تنظیم نشده است."}
        try:
            status, data = self._request("/health", skip_gate=False)
        except urllib.error.HTTPError as exc:
            return {"ok": False, "error": f"http_{exc.code}",
                    "detail_fa": f"Core پاسخ {exc.code} داد."}
        except (urllib.error.URLError, socket.timeout, OSError) as exc:
            return {"ok": False, "error": "unreachable",
                    "detail_fa": f"Core در دسترس نیست ({type(exc).__name__})."}
        if status != 200 or not isinstance(data, dict):
            return {"ok": False, "error": f"http_{status}",
                    "detail_fa": f"Core پاسخ {status} داد."}
        return {"ok": True, "data": data}

    def public_status(self) -> dict:
        try:
            status, data = self._request("/api/public/status")
        except (urllib.error.HTTPError, urllib.error.URLError, socket.timeout, OSError) as exc:
            return {"ok": False, "error": type(exc).__name__}
        return {"ok": status == 200, "data": data if isinstance(data, dict) else {}}

    def overview(self) -> dict:
        return self._read("/api/overview")

    def strategies(self) -> dict:
        return self._read("/api/strategies")

    def techniques(self) -> dict:
        return self._read("/api/techniques")

    def ops_status(self) -> dict:
        return self._read("/ops/status")

    # -------------------------------------------------------------- writes
    def submit_intent(self, intent: dict) -> IntentOutcome:
        """Send one paper trade intent to Core. Never retries ambiguous failures."""
        if not self.base_url:
            return IntentOutcome("DENIED", "آدرس Core تنظیم نشده است.")
        if not self._ensure_session():
            return IntentOutcome("DENIED", "نشست امن با Core برقرار نشد؛ سفارشی ارسال نشد.")
        payload = dict(intent)
        payload["paper_only"] = True  # always explicit; no live flag exists
        try:
            try:
                status, data = self._request(self.intent_path, method="POST", body=payload)
            except urllib.error.HTTPError as exc:
                if exc.code == 401 and self._ensure_session(force=True):
                    try:
                        status, data = self._request(self.intent_path, method="POST", body=payload)
                    except urllib.error.HTTPError as exc2:
                        return self._http_error_outcome(exc2)
                else:
                    return self._http_error_outcome(exc)
        except (urllib.error.URLError, socket.timeout, OSError):
            return IntentOutcome("UNCERTAIN", "ارتباط با Core قطع شد؛ نتیجه نامشخص است. ارسال دوباره انجام نشد.")
        if not isinstance(data, dict):
            data = {}
        if status == 200 and (data.get("accepted") is True or data.get("ok") is True):
            order_id = str(data.get("order_id") or data.get("id") or "")
            return IntentOutcome(
                "ACCEPTED",
                str(data.get("message") or "Core سفارش کاغذی را پذیرفت."),
                core_http=status, core_body=data, order_id=order_id,
            )
        if status in (200, 400, 409, 422) and (
            data.get("accepted") is False or data.get("ok") is False or status != 200
        ):
            reason = str(data.get("reason") or data.get("error") or data.get("message") or "Core سفارش را رد کرد.")
            return IntentOutcome("REJECTED", reason, core_http=status, core_body=data)
        return IntentOutcome("UNCERTAIN", f"پاسخ نامشخص Core (HTTP {status}).",
                             core_http=status, core_body=data)

    @staticmethod
    def _http_error_outcome(exc: urllib.error.HTTPError) -> IntentOutcome:
        try:
            raw = exc.read().decode("utf-8", "replace")
            data = json.loads(raw) if raw else {}
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        if exc.code in (404, 405):
            return IntentOutcome(
                "ENDPOINT_MISSING",
                "Core هنوز مسیر سفارش کاغذی بیرونی را ندارد؛ سفارش ثبت نشد.",
                core_http=exc.code, core_body=data,
            )
        if exc.code == 401:
            return IntentOutcome("DENIED", "Core نشست را نپذیرفت؛ سفارشی اجرا نشد.",
                                 core_http=exc.code, core_body=data)
        if 400 <= exc.code < 500:
            reason = str(data.get("reason") or data.get("error") or f"Core پاسخ {exc.code} داد.")
            return IntentOutcome("REJECTED", reason, core_http=exc.code, core_body=data)
        return IntentOutcome("UNCERTAIN", f"Core پاسخ {exc.code} داد؛ نتیجه نامشخص است.",
                             core_http=exc.code, core_body=data)
