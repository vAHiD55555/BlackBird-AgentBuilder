"""In-memory Core adapter for tests and offline development.

It implements the same contract and the same paper-only, registered-ID rules.
Nothing here reaches a network, so the full Guardian flow is testable offline.
"""

from __future__ import annotations

import time

from ..contracts import (ActivationResult, CoreStatus, MarketSnapshot, StrategyInfo)


class FakeCoreAdapter:
    name = "fake_core"

    def __init__(self, *, strategies: tuple[StrategyInfo, ...] | None = None,
                 price_series: tuple[float, ...] | None = None,
                 reachable: bool = True, stale: bool = False) -> None:
        self._strategies = list(strategies or (
            StrategyInfo("1000-aaaaaa", "Rulebook", "trend", "any", "active"),
            StrategyInfo("1001-bbbbbb", "Range Box", "range", "range", "active"),
        ))
        self._prices = list(price_series or (100.0, 100.2, 100.4, 100.6, 100.9, 101.2))
        self.reachable = reachable
        self.stale = stale
        self.activations: list[str] = []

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

    def set_price_series(self, prices: tuple[float, ...]) -> None:
        self._prices = list(prices)
