"""HTTP service for the Trader Harness — stdlib only, mobile friendly."""

from __future__ import annotations

import json
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .auth import Principal, authenticate, issue_token, verify_token
from .config import Settings
from .orchestrator import TraderHarness

MAX_BODY = 256 * 1024
STATIC_DIR = Path(__file__).resolve().parent / "static"

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
}


class RateLimiter:
    def __init__(self, limit: int = 30, window_s: float = 60.0) -> None:
        self.limit = limit
        self.window_s = window_s
        self._hits: dict[str, list[float]] = {}

    def allow(self, key: str, now: float | None = None) -> bool:
        now = now if now is not None else time.time()
        hits = [t for t in self._hits.get(key, []) if now - t < self.window_s]
        if len(hits) >= self.limit:
            self._hits[key] = hits
            return False
        hits.append(now)
        self._hits[key] = hits
        return True


class App:
    def __init__(self, settings: Settings, harness: TraderHarness) -> None:
        self.settings = settings
        self.harness = harness
        self.login_limiter = RateLimiter(limit=10, window_s=60)
        self.chat_limiter = RateLimiter(limit=40, window_s=60)

    def principal_from_header(self, header: str | None) -> Principal | None:
        if not header:
            return None
        token = header.replace("Bearer ", "", 1).strip()
        return verify_token(self.settings.secret, token)


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "TraderHarness/0.1"
        sys_version = ""

        def _send(self, status: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for key, value in SECURITY_HEADERS.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, status: int, text: str) -> None:
            body = text.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            for key, value in SECURITY_HEADERS.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def _body(self) -> dict:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                raise ValueError("bad content length")
            if length < 0 or length > MAX_BODY:
                raise ValueError("body too large")
            raw = self.rfile.read(length) if length else b"{}"
            try:
                data = json.loads(raw.decode("utf-8") or "{}")
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise ValueError("invalid JSON body") from exc
            if not isinstance(data, dict):
                raise ValueError("body must be an object")
            return data

        def _client_ip(self) -> str:
            return self.client_address[0] if self.client_address else "unknown"

        def log_message(self, fmt: str, *args) -> None:
            print(f"[harness] {self._client_ip()} {fmt % args}")

        # ----------------------------------------------------------- GET
        def do_GET(self) -> None:  # noqa: N802
            path = urllib.parse.urlparse(self.path).path
            if path == "/healthz":
                self._send(200, {"ok": True, "service": "blackbird-trader-harness",
                                 "version": "0.1.0", "paper_only": True})
                return
            if path in ("/", "/index.html"):
                index = STATIC_DIR / "index.html"
                if not index.exists():
                    self._send(404, {"ok": False, "error_fa": "صفحه پیدا نشد."})
                    return
                self._send_html(200, index.read_text(encoding="utf-8"))
                return
            if path == "/favicon.ico":
                self._send(404, {"ok": False})
                return
            principal = app.principal_from_header(self.headers.get("Authorization"))
            if principal is None:
                self._send(401, {"ok": False, "error_fa": "ورود لازم است."})
                return
            h = app.harness
            if path == "/api/status":
                self._send(200, {"ok": True, "status": h.status(principal)})
            elif path == "/api/market":
                self._send(200, {"ok": True, "result": h.market_status(principal)})
            elif path == "/api/regime":
                self._send(200, {"ok": True, "result": h.market_regime(principal)})
            elif path == "/api/strategies":
                self._send(200, {"ok": True, "result": h.call_tool(principal, "list_strategies", {})})
            elif path == "/api/techniques":
                self._send(200, {"ok": True, "result": h.call_tool(principal, "list_techniques", {})})
            elif path == "/api/journal":
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                try:
                    limit = int((q.get("limit") or ["20"])[0])
                except ValueError:
                    limit = 20
                self._send(200, {"ok": True, "result": h.trade_journal(principal, limit)})
            elif path == "/api/rejections":
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                try:
                    limit = int((q.get("limit") or ["20"])[0])
                except ValueError:
                    limit = 20
                self._send(200, {"ok": True, "result": h.last_rejections(principal, limit)})
            elif path == "/api/audit":
                self._send(200, {"ok": True, "result": h.audit_tail(principal, 50)})
            else:
                self._send(404, {"ok": False, "error_fa": "مسیر پیدا نشد."})

        # ---------------------------------------------------------- POST
        def do_POST(self) -> None:  # noqa: N802
            path = urllib.parse.urlparse(self.path).path
            try:
                body = self._body()
            except ValueError as exc:
                self._send(400, {"ok": False, "error_fa": str(exc)})
                return

            if path == "/api/login":
                if not app.login_limiter.allow(self._client_ip()):
                    self._send(429, {"ok": False, "error_fa": "تعداد تلاش زیاد است."})
                    return
                principal = authenticate(
                    app.settings.users,
                    str(body.get("username") or ""),
                    str(body.get("password") or ""),
                )
                if principal is None:
                    app.harness._audit(Principal("anonymous", "USER"), "login.failed",
                                       self._client_ip(), "DENIED", {})
                    self._send(401, {"ok": False, "error_fa": "نام کاربری یا رمز نادرست است."})
                    return
                token = issue_token(app.settings.secret, principal.subject, principal.role)
                app.harness._audit(principal, "login.ok", principal.subject, "OK", {})
                self._send(200, {"ok": True, "token": token, "role": principal.role,
                                 "subject": principal.subject})
                return

            principal = app.principal_from_header(self.headers.get("Authorization"))
            if principal is None:
                self._send(401, {"ok": False, "error_fa": "ورود لازم است."})
                return
            h = app.harness

            if path == "/api/chat":
                if not app.chat_limiter.allow(self._client_ip()):
                    self._send(429, {"ok": False, "error_fa": "تعداد پیام زیاد است."})
                    return
                result = h.chat(principal, str(body.get("message") or ""),
                                str(body.get("conversation_id") or "") or None)
                self._send(200, result)
            elif path == "/api/intent":
                result = h.submit_trade(principal, body)
                code = 200
                if result.get("status") == "DENIED":
                    code = 403
                self._send(code, result)
            elif path == "/api/pause":
                result = h.set_pause(principal, bool(body.get("paused")),
                                     str(body.get("reason") or ""))
                self._send(200 if result.get("ok") else 403, result)
            elif path.startswith("/api/tools/"):
                name = path[len("/api/tools/"):].strip("/")
                args = body.get("arguments")
                if args is None:
                    args = {k: v for k, v in body.items() if k != "arguments"}
                result = h.call_tool(principal, name, args if isinstance(args, dict) else {})
                code = 200
                if result.get("status") == "DENIED" or (
                    not result.get("ok") and "فقط ADMIN" in str(result.get("error_fa") or "")
                ):
                    code = 403
                self._send(code, result)
            else:
                self._send(404, {"ok": False, "error_fa": "مسیر پیدا نشد."})

    return Handler


def build_server(settings: Settings, harness: TraderHarness) -> ThreadingHTTPServer:
    app = App(settings, harness)
    server = ThreadingHTTPServer((settings.host, settings.port), make_handler(app))
    server.daemon_threads = True
    return server
