"""Strategy selection over the Core registry.

The selector can only return an ID that exists in the Core snapshot. It never
invents a strategy, never builds parameters, and returns WAIT when nothing
matches or data is not trustworthy.
"""

from __future__ import annotations

from dataclasses import dataclass

from .contracts import RegimeResult, StrategyInfo

# Regime -> acceptable strategy kinds, in priority order. Configurable mapping:
# replace this dict through `RegimeMap` without touching the code below.
DEFAULT_REGIME_KINDS: dict[str, tuple[str, ...]] = {
    "TREND_UP": ("trend", "breakout", "momentum"),
    "TREND_DOWN": ("trend", "short", "momentum"),
    "RANGE": ("range", "mean_reversion", "grid"),
    "HIGH_VOLATILITY": ("volatility", "range"),
    "LOW_LIQUIDITY": (),
    "UNKNOWN": (),
}


@dataclass(frozen=True)
class Selection:
    strategy_id: str | None
    reason_fa: str
    candidate_kinds: tuple[str, ...] = ()

    @property
    def is_wait(self) -> bool:
        return self.strategy_id is None


class StrategySelector:
    def __init__(self, regime_kinds: dict[str, tuple[str, ...]] | None = None) -> None:
        self.regime_kinds = dict(regime_kinds or DEFAULT_REGIME_KINDS)

    def kinds_for(self, label: str) -> tuple[str, ...]:
        return tuple(self.regime_kinds.get(label, ()))

    def select(self, regime: RegimeResult, strategies: tuple[StrategyInfo, ...]) -> Selection:
        if regime.label == "UNKNOWN" or not regime.data_ok:
            return Selection(None, "رژیم بازار نامشخص است؛ انتخاب استراتژی انجام نمی‌شود.")
        kinds = self.kinds_for(regime.label)
        if not kinds:
            return Selection(None, f"برای رژیم {regime.label} استراتژی مجاز تعریف نشده است.")
        by_id = {s.id: s for s in strategies}
        for wanted in kinds:
            for strategy in sorted(by_id.values(), key=lambda s: s.id):
                if strategy.kind.lower() != wanted:
                    continue
                if strategy.status != "active":
                    continue
                return Selection(
                    strategy.id,
                    f"در رژیم {regime.label} استراتژی «{strategy.name}» از نوع {strategy.kind} در Core فعال است.",
                    kinds,
                )
        return Selection(
            None,
            f"هیچ استراتژی فعالی از نوع {', '.join(kinds)} برای رژیم {regime.label} در Core نیست.",
            kinds,
        )
