"""HTTP adapter for the real BlackBird Core.

Design rules:
- Read-only by default; the only write is a bounded paper-strategy activation.
- No retries on writes: an unknown outcome must never be replayed.
- Every failure is reported to the caller instead of being hidden.
"""

from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request

from ..contracts import ActivationResult, CoreStatus, StrategyInfo


class HttpCoreAdapter:
    name = "http_core"

    def __init__(self, *, base_url: str, admin_token: str = "", timeout_s: float = 8.0) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.admin_token = admin_token
        self.timeout_s = timeout_s
        self._cookie: str | None = None

    # -------------------------------------------------------------- http
    def _request(self, path: str, *, method: str = "GET", body: dict | None = None,
                 cookie: str | None = None) -> tuple[int, dict]:
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if self.admin_token:
            headers["X-Admin-Token"] = self.admin_token
        if cookie:
            headers["Cookie"] = cookie
        req = urllib.request.Request(f"{self.base_url}{path}", data=data,
                                     headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            raw = resp.read().decode("utf-8", "replace")
            set_cookie = resp.headers.get("Set-Cookie") or ""
            self._last_set_cookie = set_cookie
            try:
                payload = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                payload = {"_raw": raw[:400]}
            return resp.status, payload

    # ------------------------------------------------------------ health
    def health(self) -> CoreStatus:
        if not self.base_url:
            return CoreStatus(False, "unconfigured",
                              None, "آدرس Core تنظیم نشده است.", ())
        try:
            _, data = self._request("/health")
        except urllib.error.HTTPError as exc:
            return CoreStatus(False, f"http_{exc.code}", None,
                              f"Core پاسخ {exc.code} داد.", ())
        except (urllib.error.URLError, socket.timeout, OSError) as exc:
            return CoreStatus(False, "unreachable", None,
                              f"Core در دسترس نیست ({type(exc).__name__}).", ())
        stale = data.get("feed_stale")
        status = str(data.get("status") or "unknown")
        detail = "Core در دسترس است." if status == "ok" else f"وضعیت Core: {status}"
        if stale is True:
            detail += " داده فید کهنه است."
        return CoreStatus(True, status, stale if isinstance(stale, bool) else None, detail,
                          self._strategies_safe())

    def _strategies_safe(self) -> tuple[StrategyInfo, ...]:
        if not self.admin_token:
            return ()
        try:
            _, data = self._request("/ops/status")
        except (urllib.error.HTTPError, urllib.error.URLError, socket.timeout, OSError):
            return ()
        bank = data.get("bank") or {}
        items = bank.get("strategies") or []
        out: list[StrategyInfo] = []
        for item in items:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            out.append(StrategyInfo(
                id=str(item["id"]),
                name=str(item.get("name") or "unnamed"),
                kind=str(item.get("kind") or "unknown").lower(),
                regime=str(item.get("regime") or "any").lower(),
                status=str(item.get("status") or "unknown").lower(),
            ))
        return tuple(out)

    def strategies(self) -> tuple[StrategyInfo, ...]:
        return self._strategies_safe()

    # ------------------------------------------------------------ market
    def market_snapshot(self):
        """Return the latest price point from Core's own snapshot, or None."""
        from ..contracts import MarketSnapshot

        if not self.base_url or not self.admin_token:
            return None
        try:
            _, data = self._request("/ops/status")
        except (urllib.error.HTTPError, urllib.error.URLError, socket.timeout, OSError):
            return None
        bird = data.get("bird") or {}
        market = bird.get("market") or {}
        try:
            price = float(market.get("price"))
        except (TypeError, ValueError):
            return None
        if price <= 0:
            return None
        ts = market.get("timestamp")
        try:
            as_of = float(ts) if ts is not None else time.time()
        except (TypeError, ValueError):
            as_of = time.time()
        # Core may report seconds or milliseconds.
        if as_of > 1e11:
            as_of /= 1000.0
        source = str(market.get("source") or market.get("feed") or "core")
        return MarketSnapshot(symbol=str(market.get("symbol") or "UNKNOWN"),
                              closes=(price,), as_of=as_of, source=source)

    # --------------------------------------------------------- activation
    def _ensure_session(self) -> bool:
        if self._cookie:
            return True
        if not (self.admin_token and self.base_url):
            return False
        try:
            status, data = self._request("/api/auth/token", method="POST",
                                         body={"token": self.admin_token})
        except (urllib.error.HTTPError, urllib.error.URLError, socket.timeout, OSError):
            return False
        if status != 200 or not data.get("ok", True):
            return False
        cookie = getattr(self, "_last_set_cookie", "")
        for part in cookie.split(","):
            if part.strip().startswith("bb_session="):
                self._cookie = part.strip().split(";", 1)[0]
                break
        return bool(self._cookie)

    def activate_strategy(self, strategy_id: str, idempotency_key: str) -> ActivationResult:
        if not strategy_id:
            return ActivationResult(False, "شناسه استراتژی خالی است.")
        if not self._ensure_session():
            return ActivationResult(
                False, "نشست امن با Core برقرار نشد؛ فعال‌سازی انجام نشد.")
        try:
            status, data = self._request(
                "/api/strategies/activate", method="POST",
                body={"id": strategy_id, "idempotency_key": idempotency_key},
                cookie=self._cookie,
            )
        except urllib.error.HTTPError as exc:
            return ActivationResult(False, f"Core پاسخ {exc.code} داد؛ نتیجه نامشخص است.")
        except (urllib.error.URLError, socket.timeout, OSError):
            return ActivationResult(False, "ارتباط با Core قطع شد؛ وضعیت نامشخص است.")
        if status != 200 or not data.get("ok"):
            return ActivationResult(False, "Core فعال‌سازی را نپذیرفت.")

        # Verify the real state instead of trusting the acknowledgement alone.
        state = None
        for item in self.strategies():
            if item.id == strategy_id:
                state = item.status
                break
        if state != "active":
            return ActivationResult(
                False, "Core فعال‌سازی را تأیید کرد اما وضعیت استراتژی فعال نیست.", state)
        return ActivationResult(True, "فعال‌سازی در Core تأیید شد.", state)
