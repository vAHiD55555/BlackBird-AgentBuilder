"""HTTP service: small stdlib server, provider neutral.

Runs on any host that can start a Python process. No vendor bindings, no
platform configuration objects, no hidden state in memory: the durable state is
the sqlite file, so a restart loses nothing.

Routes
  GET  /healthz                     public liveness (no secrets)
  POST /api/login                   username + password -> bearer token
  POST /api/chat                    owner chat (policy engine applies)
  GET  /api/status                  full operational view
  GET  /api/market/regime           regime + strategy suggestion
  GET  /api/strategies              Core registry snapshot
  GET  /api/approvals               pending approvals
  POST /api/approvals/decide        ADMIN only
  GET  /api/audit                   audit tail + chain verification
  GET  /api/scripts                 script proposals
  POST /api/scripts/approve         ADMIN only
  POST /api/scripts/run             always denied in v0.1
  POST /api/pause                   ADMIN only emergency pause
  POST /api/monitoring/run          ADMIN only passive probes (configured targets)
"""

from __future__ import annotations

import json
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .auth import AGENT_PRINCIPAL, Principal, authenticate, issue_token, verify_token
from .config import Settings
from .orchestrator import Guardian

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
    """Tiny in-memory limiter for login and chat. Rest resets on redeploy."""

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
    def __init__(self, settings: Settings, guardian: Guardian) -> None:
        self.settings = settings
        self.guardian = guardian
        self.login_limiter = RateLimiter(limit=10, window_s=60)
        self.chat_limiter = RateLimiter(limit=40, window_s=60)
        self.monitor_limiter = RateLimiter(limit=10, window_s=60)

    def principal_from_header(self, header: str | None) -> Principal | None:
        if not header:
            return None
        token = header.replace("Bearer ", "", 1).strip()
        return verify_token(self.settings.secret, token)


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "Guardian/0.1"
        sys_version = ""

        # ------------------------------------------------------ responses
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

        def log_message(self, fmt: str, *args) -> None:  # no secrets, no bodies
            print(f"[guardian] {self._client_ip()} {fmt % args}")

        # ----------------------------------------------------------- verbs
        def do_GET(self) -> None:  # noqa: N802
            path = urllib.parse.urlparse(self.path).path
            if path == "/healthz":
                self._send(200, {"ok": True, "service": "blackbird-guardian",
                                 "version": "0.1.0"})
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
            g = app.guardian
            if path == "/api/status":
                self._send(200, {"ok": True, "status": g.status_view()})
            elif path == "/api/market/regime":
                self._send(200, {"ok": True, "result": g.read_market(principal)})
            elif path == "/api/strategies":
                self._send(200, {"ok": True,
                                 "strategies": g.read_strategies(principal)})
            elif path == "/api/approvals":
                self._send(200, {"ok": True, "approvals": g.list_approvals(principal)})
            elif path == "/api/audit":
                ok, message = g.store.verify_audit()
                self._send(200, {"ok": True, "verified": ok, "detail": message,
                                 "records": g.store.audit_tail(50)})
            elif path == "/api/scripts":
                self._send(200, {"ok": True, "scripts": g.scripts()})
            else:
                self._send(404, {"ok": False, "error_fa": "مسیر پیدا نشد."})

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
                    app.guardian._audit(AGENT_PRINCIPAL, "login.failed",
                                        self._client_ip(), "DENIED", {})
                    self._send(401, {"ok": False, "error_fa": "نام کاربری یا رمز نادرست است."})
                    return
                token = issue_token(app.settings.secret, principal.subject, principal.role)
                app.guardian._audit(principal, "login.ok", principal.subject, "OK", {})
                self._send(200, {"ok": True, "token": token, "role": principal.role,
                                 "subject": principal.subject})
                return

            principal = app.principal_from_header(self.headers.get("Authorization"))
            if principal is None:
                self._send(401, {"ok": False, "error_fa": "ورود لازم است."})
                return
            g = app.guardian

            if path == "/api/chat":
                if not app.chat_limiter.allow(self._client_ip()):
                    self._send(429, {"ok": False, "error_fa": "تعداد پیام زیاد است."})
                    return
                result = g.chat(principal, str(body.get("message") or ""),
                                str(body.get("conversation_id") or "") or None)
                self._send(200, {"ok": True, **result})
            elif path == "/api/approvals/decide":
                result = g.decide_approval(
                    principal,
                    str(body.get("approval_id") or ""),
                    str(body.get("decision") or "").upper(),
                    str(body.get("note") or ""),
                )
                self._send(200 if result.get("ok") else 403, result)
            elif path == "/api/scripts/approve":
                try:
                    version = int(body.get("version") or 0)
                except (TypeError, ValueError):
                    version = 0
                result = g.approve_script(
                    principal, str(body.get("script_id") or ""), version)
                self._send(200 if result.get("ok") else 403, result)
            elif path == "/api/scripts/run":
                result = g.run_script(
                    principal, str(body.get("script_id") or ""),
                    int(body.get("version") or 0))
                self._send(403, result)
            elif path == "/api/monitoring/run":
                if not app.monitor_limiter.allow(self._client_ip()):
                    self._send(429, {"ok": False, "error_fa": "تعداد بررسی زیاد است."})
                    return
                result = g.run_monitoring(principal)
                denied = result.get("code") in ("forbidden_role", "unknown_operation")
                self._send(403 if denied else 200, result)
            elif path == "/api/pause":
                result = g.set_pause(principal, bool(body.get("paused")), str(body.get("reason") or ""))
                self._send(200 if result.get("ok") else 403, result)
            else:
                self._send(404, {"ok": False, "error_fa": "مسیر پیدا نشد."})

    return Handler


def build_server(settings: Settings, guardian: Guardian) -> ThreadingHTTPServer:
    app = App(settings, guardian)
    server = ThreadingHTTPServer((settings.host, settings.port), make_handler(app))
    server.daemon_threads = True
    return server
