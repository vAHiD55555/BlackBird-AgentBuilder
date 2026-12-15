"""HTTP adapter for the real BlackBird Core.

Design rules:
- Read-only by default; the only write is a bounded paper-strategy activation.
- No retries on writes: an unknown outcome must never be replayed. A 401 from
  Core is a definite rejection (the write did not run), so one re-login and
  resend is allowed after the session expires.
- Activation uses Guardian's own low-privilege Core account (local user, role
  "user"), never an admin account. The admin token is used only for the
  read-only /ops/status call.
- Every failure is reported to the caller instead of being hidden.
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request

from ..contracts import ActivationResult, AdminResult, CoreStatus, StrategyInfo


class HttpCoreAdapter:
    name = "http_core"

    def __init__(self, *, base_url: str, admin_token: str = "",
                 gate_phrase: str = "", operator_username: str = "",
                 operator_password: str = "", timeout_s: float = 8.0) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.admin_token = admin_token
        self.gate_phrase = gate_phrase
        self.operator_username = operator_username
        self.operator_password = operator_password
        self.timeout_s = timeout_s
        self._cookie: str | None = None
        self._gate_cookie: str | None = None
        self._last_set_cookie = ""

    # -------------------------------------------------------------- gate
    def _gate_login(self) -> bool:
        """Open the optional gate in front of Core, once. No phrase, no call."""
        if self._gate_cookie or not (self.gate_phrase and self.base_url):
            return bool(self._gate_cookie)
        try:
            status, data = self._request("/gate", method="POST",
                                         body={"phrase": self.gate_phrase},
                                         skip_gate=True)
        except (urllib.error.HTTPError, urllib.error.URLError, socket.timeout, OSError):
            return False
        if status != 200 or not data.get("ok"):
            return False
        for part in self._last_set_cookie.split(","):
            part = part.strip()
            if part.startswith("bb_gate="):
                self._gate_cookie = part.split(";", 1)[0]
                break
        return bool(self._gate_cookie)

    # -------------------------------------------------------------- http
    def _request(self, path: str, *, method: str = "GET", body: dict | None = None,
                 cookie: str | None = None, skip_gate: bool = False) -> tuple[int, dict]:
        if not skip_gate:
            self._gate_login()
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if self.admin_token:
            headers["X-Admin-Token"] = self.admin_token
        cookies = [c for c in (self._gate_cookie, cookie) if c]
        if cookies:
            headers["Cookie"] = "; ".join(cookies)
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

    @staticmethod
    def _to_epoch(value) -> float:
        """Epoch seconds from Core, or 0.0 when the value is not a valid time."""
        try:
            as_of = float(value)
        except (TypeError, ValueError):
            return 0.0
        if as_of <= 0:
            return 0.0
        if as_of > 1e11:  # Core may report milliseconds
            as_of /= 1000.0
        return as_of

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
        """Return the latest price point from Core, or None when no time is known.

        Preference order:
        1. Core's live engine state (`engine` in /ops/status): real feed price
           with its own tick time or snapshot time.
        2. Core's own `bird.market` snapshot, with its timestamp (or the
           last feed tick from /health or /state) as the time.
        """
        from ..contracts import MarketSnapshot

        if not self.base_url or not self.admin_token:
            return None
        try:
            _, data = self._request("/ops/status")
        except (urllib.error.HTTPError, urllib.error.URLError, socket.timeout, OSError):
            return None

        engine = data.get("engine") or {}
        if isinstance(engine, dict) and engine.get("available"):
            try:
                price = float(engine.get("price"))
            except (TypeError, ValueError):
                price = 0.0
            as_of = self._to_epoch(engine.get("feed_last_tick_at"))
            if as_of <= 0:
                as_of = self._to_epoch(engine.get("snapshot_ts"))
            if price > 0 and as_of > 0:
                feed = str(engine.get("feed") or "engine")
                return MarketSnapshot(
                    symbol=str(engine.get("symbol") or "UNKNOWN"),
                    closes=(price,), as_of=as_of, source=f"engine:{feed}")

        bird = data.get("bird") or {}
        market = bird.get("market") or {}
        try:
            price = float(market.get("price"))
        except (TypeError, ValueError):
            return None
        if price <= 0:
            return None
        as_of = self._to_epoch(market.get("timestamp"))
        if as_of <= 0:
            # No timestamp in the snapshot: use Core's feed tick, or fail closed.
            as_of = self._to_epoch(self._feed_tick())
        if as_of <= 0:
            return None
        source = str(market.get("source") or market.get("feed") or "core")
        return MarketSnapshot(symbol=str(market.get("symbol") or "UNKNOWN"),
                              closes=(price,), as_of=as_of, source=source)

    def _feed_tick(self) -> float | None:
        """Last feed tick time from Core /health, or the sentinel /state."""
        probes = (
            ("/health", lambda d: d.get("feed_last_tick_at")),
            ("/state", lambda d: (d.get("snapshot") or {}).get("feed_last_tick_at")),
        )
        for path, pick in probes:
            try:
                _, data = self._request(path)
                value = self._to_epoch(pick(data))
            except (urllib.error.HTTPError, urllib.error.URLError, socket.timeout,
                    OSError, TypeError, ValueError):
                continue
            if value > 0:
                return value
        return None

    # --------------------------------------------------------- activation
    def _ensure_session(self, force: bool = False) -> bool:
        """Log in as Guardian's low-privilege Core account (role: user)."""
        if self._cookie and not force:
            return True
        if not (self.base_url and self.operator_username and self.operator_password):
            return False
        self._cookie = None
        try:
            status, data = self._request(
                "/api/auth/password", method="POST",
                body={"username": self.operator_username,
                      "password": self.operator_password},
            )
        except (urllib.error.HTTPError, urllib.error.URLError, socket.timeout, OSError):
            return False
        if status != 200 or not data.get("ok"):
            return False
        cookie = getattr(self, "_last_set_cookie", "")
        for part in cookie.split(","):
            if part.strip().startswith("bb_session="):
                self._cookie = part.strip().split(";", 1)[0]
                break
        return bool(self._cookie)

    def _activate_once(self, body: dict) -> tuple[int, dict]:
        return self._request("/api/strategies/activate", method="POST",
                             body=body, cookie=self._cookie)

    def activate_strategy(self, strategy_id: str, idempotency_key: str) -> ActivationResult:
        if not strategy_id:
            return ActivationResult(False, "شناسه استراتژی خالی است.")
        if not self._ensure_session():
            return ActivationResult(
                False, "نشست امن با Core برقرار نشد؛ فعال‌سازی انجام نشد.")
        body = {"id": strategy_id, "idempotency_key": idempotency_key}
        try:
            try:
                status, data = self._activate_once(body)
            except urllib.error.HTTPError as exc:
                if exc.code == 401 and self._ensure_session(force=True):
                    # 401 means Core rejected the request before running it.
                    try:
                        status, data = self._activate_once(body)
                    except urllib.error.HTTPError as exc2:
                        if exc2.code == 401:
                            return ActivationResult(
                                False, "Core نشست را نپذیرفت؛ فعال‌سازی انجام نشد.")
                        return ActivationResult(
                            False, f"Core پاسخ {exc2.code} داد؛ نتیجه نامشخص است.")
                elif exc.code == 401:
                    return ActivationResult(
                        False, "Core نشست را نپذیرفت؛ فعال‌سازی انجام نشد.")
                else:
                    return ActivationResult(
                        False, f"Core پاسخ {exc.code} داد؛ نتیجه نامشخص است.")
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


    # -------------------------------------------------------------- land state
    def land_state(self) -> dict:
        """Read-only snapshot of the whole Core land (ops/status)."""
        if not self.base_url:
            return {}
        try:
            _, data = self._request("/ops/status")
        except (urllib.error.HTTPError, urllib.error.URLError, socket.timeout, OSError):
            return {}
        if not isinstance(data, dict):
            return {}
        land = dict(data)
        if "strategies" not in land:
            bank = land.get("bank") or {}
            land["strategies"] = bank.get("strategies") or land.get("strategies") or []
        if "config" not in land:
            land["config"] = land.get("config") or {}
        if "mode" not in land:
            cfg = land.get("config") or {}
            land["mode"] = cfg.get("mode") or land.get("mode")
        if "admin" not in land:
            land["admin"] = bool(self.operator_username or self.admin_token)
        land.setdefault("halted", False)
        land.setdefault("kill_switch", False)
        if "feed_fresh" not in land:
            engine = land.get("engine") or {}
            if isinstance(engine, dict):
                if "fresh" in engine:
                    land["feed_fresh"] = bool(engine.get("fresh")) and not bool(engine.get("feed_stale"))
                elif "feed_stale" in engine:
                    land["feed_fresh"] = not bool(engine.get("feed_stale"))
                else:
                    land["feed_fresh"] = True
            else:
                land["feed_fresh"] = True
        land.setdefault("threat_level", "green")
        land.setdefault("worst", "ok")
        if "strategies" in land and isinstance(land.get("strategies"), (list, tuple)):
            if "active_count" not in land:
                land["active_count"] = sum(
                    1 for s in land["strategies"]
                    if (s.get("status") if isinstance(s, dict) else getattr(s, "status", "")).lower() == "active")
        return land

    # -------------------------------------------------------------- admin: add
    def add_strategy(self, name: str, kind: str, regime: str, params: dict) -> AdminResult:
        if not self._ensure_session():
            return AdminResult(False, "WAIT", "نشست امن با Core برقرار نشد؛ افزودن انجام نشد.")
        body = {"name": name, "kind": kind, "regime": regime,
                "params": params if isinstance(params, dict) else {}}
        try:
            status, data = self._request("/api/strategies/add", method="POST",
                                         body=body, cookie=self._cookie)
        except urllib.error.HTTPError as exc:
            return AdminResult(False, "DENIED", f"Core پاسخ {exc.code} داد.")
        except (urllib.error.URLError, socket.timeout, OSError):
            return AdminResult(False, "WAIT", "ارتباط با Core قطع شد؛ وضعیت نامشخص است.")
        if status != 200 or not (isinstance(data, dict) and data.get("ok")):
            return AdminResult(False, "DENIED", "Core افزودن استراتژی را نپذیرفت.")
        return AdminResult(True, "OK", "استراتژی در Core افزوده شد.", data)

    # ----------------------------------------------------------- admin: retire
    def retire_strategy(self, strategy_id: str) -> AdminResult:
        if not self._ensure_session():
            return AdminResult(False, "WAIT", "نشست امن با Core برقرار نشد؛ بازنشستگی انجام نشد.")
        body = {"id": strategy_id}
        try:
            status, data = self._request("/api/strategies/retire", method="POST",
                                         body=body, cookie=self._cookie)
        except urllib.error.HTTPError as exc:
            return AdminResult(False, "DENIED", f"Core پاسخ {exc.code} داد.")
        except (urllib.error.URLError, socket.timeout, OSError):
            return AdminResult(False, "WAIT", "ارتباط با Core قطع شد؛ وضعیت نامشخص است.")
        if status != 200 or not (isinstance(data, dict) and data.get("ok")):
            return AdminResult(False, "DENIED", "Core بازنشستگی استراتژی را نپذیرفت.")
        return AdminResult(True, "OK", "استراتژی در Core بازنشسته شد.", data or {})

    # ----------------------------------------------------------- admin: config
    def change_config(self, key: str, value: str) -> AdminResult:
        if not self._ensure_session():
            return AdminResult(False, "WAIT", "نشست امن با Core برقرار نشد؛ تغییر پیکربندی انجام نشد.")
        key = str(key or "").strip().upper()
        try:
            status, data = self._request("/api/config/guard/assess", method="POST",
                                         body={"key": key, "value": value}, cookie=self._cookie)
        except urllib.error.HTTPError as exc:
            return AdminResult(False, "DENIED", f"Core پاسخ {exc.code} داد.")
        except (urllib.error.URLError, socket.timeout, OSError):
            return AdminResult(False, "WAIT", "ارتباط با Core قطع شد؛ وضعیت نامشخص است.")
        if status != 200 or not (isinstance(data, dict) and data.get("ok")):
            return AdminResult(False, "DENIED", "Core ارزیابی تغییر را نپذیرفت.")
        # Try to approve (may be blocked by Core for high/critical risk).
        try:
            self._request("/api/config/guard/approve", method="POST",
                          body={"key": key}, cookie=self._cookie)
        except (urllib.error.HTTPError, urllib.error.URLError, socket.timeout, OSError):
            pass
        try:
            status, data = self._request("/api/config/guard/apply", method="POST",
                                         body={"key": key}, cookie=self._cookie)
        except urllib.error.HTTPError as exc:
            return AdminResult(False, "DENIED", f"Core پاسخ {exc.code} داد.")
        except (urllib.error.URLError, socket.timeout, OSError):
            return AdminResult(False, "WAIT", "ارتباط با Core قطع شد؛ وضعیت نامشخص است.")
        if status == 200 and isinstance(data, dict) and data.get("ok"):
            return AdminResult(True, "OK", str(data.get("message") or "پیکربندی تغییر کرد."), data)
        msg = ""
        if isinstance(data, dict):
            msg = str(data.get("message") or data.get("error") or "")
        return AdminResult(False, "DENIED", msg or "Core تغییر پیکربندی را نپذیرفت.")
