"""In-memory Core adapter for tests and offline development.

It implements the same contract and the same paper-only, registered-ID rules.
Nothing here reaches a network, so the full Guardian flow is testable offline.
"""

from __future__ import annotations

import time

from ..contracts import (ActivationResult, AdminResult, CoreStatus, MarketSnapshot,
                        StrategyInfo)


class FakeCoreAdapter:
    name = "fake_core"

    def __init__(self, *, strategies: tuple[StrategyInfo, ...] | None = None,
                 price_series: tuple[float, ...] | None = None,
                 reachable: bool = True, stale: bool = False,
                 mode: str = "paper", config: dict | None = None,
                 admin: bool = True, halted: bool = False,
                 kill_switch: bool = False, feed_fresh: bool | None = None,
                 threat_level: str = "green", worst: str = "ok",
                 active_count: int | None = None,
                 land_state: dict | None = None) -> None:
        self._strategies = list(strategies or (
            StrategyInfo("1000-aaaaaa", "Rulebook", "trend", "any", "active"),
            StrategyInfo("1001-bbbbbb", "Range Box", "range", "range", "active"),
        ))
        self._prices = list(price_series or (100.0, 100.2, 100.4, 100.6, 100.9, 101.2))
        self.reachable = reachable
        self.stale = stale
        self.activations: list[str] = []
        self.mode = mode
        self.config = dict(config or {
            "BLACKBIRD_SYMBOL": "BTCUSDT",
            "BLACKBIRD_MAX_TRADES_DAY": 12,
            "BLACKBIRD_RISK_PER_TRADE": 0.002,
        })
        self.admin = admin
        self.halted = halted
        self.kill_switch = kill_switch
        self.feed_fresh = (not stale) if feed_fresh is None else feed_fresh
        self.threat_level = threat_level
        self.worst = worst
        self.active_count = active_count
        if isinstance(land_state, dict):
            if "mode" in land_state:
                self.mode = land_state["mode"]
            if "config" in land_state and isinstance(land_state["config"], dict):
                self.config = dict(land_state["config"])
            if "admin" in land_state:
                self.admin = bool(land_state["admin"])
            if "halted" in land_state:
                self.halted = bool(land_state["halted"])
            if "kill_switch" in land_state:
                self.kill_switch = bool(land_state["kill_switch"])
            if "feed_fresh" in land_state:
                self.feed_fresh = bool(land_state["feed_fresh"])
            if "threat_level" in land_state:
                self.threat_level = str(land_state["threat_level"])
            if "worst" in land_state:
                self.worst = str(land_state["worst"])
            if "active_count" in land_state:
                self.active_count = land_state["active_count"]
            if "strategies" in land_state:
                strs = land_state["strategies"]
                if isinstance(strs, (list, tuple)):
                    converted = []
                    for s in strs:
                        if isinstance(s, StrategyInfo):
                            converted.append(s)
                        elif isinstance(s, dict):
                            converted.append(StrategyInfo(
                                str(s.get("id", "")), str(s.get("name", "")),
                                str(s.get("kind", "")), str(s.get("regime", "")),
                                str(s.get("status", ""))))
                        else:
                            converted.append(s)
                    self._strategies = converted

    def health(self) -> CoreStatus:
        if not self.reachable:
            return CoreStatus(False, "unreachable", None, "Core در دسترس نیست.", ())
        detail = "Core در دسترس است."
        if self.stale:
            detail += " داده فید کهنه است."
        return CoreStatus(True, "ok", self.stale, detail, tuple(self._strategies))

    def market_snapshot(self) -> MarketSnapshot | None:
        if not self.reachable or not self._prices:
            return None
        as_of = time.time() - (600 if self.stale else 0)
        return MarketSnapshot("BTCUSDT", tuple(self._prices), as_of, "fake-core")

    def strategies(self) -> tuple[StrategyInfo, ...]:
        return tuple(self._strategies)

    def activate_strategy(self, strategy_id: str, idempotency_key: str) -> ActivationResult:
        if not self.reachable:
            return ActivationResult(False, "Core در دسترس نیست.")
        for index, item in enumerate(self._strategies):
            if item.id == strategy_id:
                if item.status == "active":
                    return ActivationResult(True, "استراتژی از قبل فعال بود.", "active")
                self._strategies[index] = StrategyInfo(
                    item.id, item.name, item.kind, item.regime, "active")
                self.activations.append(strategy_id)
                return ActivationResult(True, "فعال‌سازی در Core تأیید شد.", "active")
        return ActivationResult(False, "استراتژی در Core ثبت نشده است.")

    def _strategy_dicts(self) -> list[dict]:
        out = []
        for s in self._strategies:
            if isinstance(s, StrategyInfo):
                out.append({"id": s.id, "name": s.name, "kind": s.kind,
                            "regime": s.regime, "status": s.status})
            elif isinstance(s, dict):
                out.append(dict(s))
            else:
                out.append({"id": getattr(s, "id", ""), "name": getattr(s, "name", ""),
                            "kind": getattr(s, "kind", ""),
                            "regime": getattr(s, "regime", ""),
                            "status": getattr(s, "status", "")})
        return out

    def land_state(self) -> dict:  # override normalized
        if not self.reachable:
            return {}
        return {
            "mode": self.mode,
            "strategies": self._strategy_dicts(),
            "config": dict(self.config),
            "admin": self.admin,
            "halted": self.halted,
            "kill_switch": self.kill_switch,
            "feed_fresh": self.feed_fresh,
            "threat_level": self.threat_level,
            "worst": self.worst,
        }

    def add_strategy(self, name, kind, regime, params) -> AdminResult:
        if not self.reachable:
            return AdminResult(False, "WAIT", "Core در دسترس نیست.")
        if self.mode != "paper":
            return AdminResult(False, "DENIED", "Core در حالت paper نیست.")
        if not self.admin:
            return AdminResult(False, "DENIED", "دسترسی ادمین در Core برقرار نیست.")
        sid = f"manual-{len(self._strategies) + 1}"
        self._strategies.append(StrategyInfo(sid, name, kind, regime, "active"))
        return AdminResult(True, "OK", "استراتژی در Core افزوده شد.",
                           {"strategy": {"id": sid, "name": name, "kind": kind,
                                         "regime": regime, "status": "active"}})

    def retire_strategy(self, strategy_id) -> AdminResult:
        if not self.reachable:
            return AdminResult(False, "WAIT", "Core در دسترس نیست.")
        for i, s in enumerate(self._strategies):
            sid = s.id if isinstance(s, StrategyInfo) else (s.get("id") if isinstance(s, dict) else getattr(s, "id", ""))
            if sid == strategy_id:
                if isinstance(s, StrategyInfo):
                    self._strategies[i] = StrategyInfo(s.id, s.name, s.kind, s.regime, "retired")
                elif isinstance(s, dict):
                    self._strategies[i] = {**s, "status": "retired"}
                else:
                    s.status = "retired"
                return AdminResult(True, "OK", "استراتژی در Core بازنشسته شد.",
                                   {"id": strategy_id})
        return AdminResult(False, "DENIED", "استراتژی در Core یافت نشد.")

    def change_config(self, key, value) -> AdminResult:
        if not self.reachable:
            return AdminResult(False, "WAIT", "Core در دسترس نیست.")
        if not self.admin:
            return AdminResult(False, "DENIED", "دسترسی ادمین در Core برقرار نیست.")
        key = str(key or "").strip().upper()
        # Basic type coercion
        current = self.config.get(key)
        if isinstance(current, bool):
            new_val = str(value).lower() in ("true", "1", "yes")
        elif isinstance(current, int):
            try:
                new_val = int(value)
            except (TypeError, ValueError):
                return AdminResult(False, "DENIED", "مقدار عدد صحیح نیست.")
        elif isinstance(current, float):
            try:
                new_val = float(value)
            except (TypeError, ValueError):
                return AdminResult(False, "DENIED", "مقدار عدد اعشاری نیست.")
        else:
            new_val = value
        self.config[key] = new_val
        return AdminResult(True, "OK", f"{key} تغییر کرد.", {"key": key, "value": new_val})

    def set_price_series(self, prices: tuple[float, ...]) -> None:
        self._prices = list(prices)
