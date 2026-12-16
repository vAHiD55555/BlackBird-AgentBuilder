"""Market observer: keeps a portable rolling price history and computes the regime.

Guardian does not depend on a market-data vendor. It records the price points
that the Core reports, stores them in its own database, and classifies from that
history. A gap in observation therefore becomes stale data, which becomes WAIT.
"""

from __future__ import annotations

from .contracts import CoreAdapter, MarketSnapshot, RegimeResult
from .regime import RegimePolicy, classify
from .store import Store

HISTORY_KEY = "market_history"
MAX_POINTS = 120


class MarketObserver:
    def __init__(self, core: CoreAdapter, store: Store, *, max_age_s: float = 120.0,
                 min_confidence: float = 0.60) -> None:
        self.core = core
        self.store = store
        self.policy = RegimePolicy(max_age_s=max_age_s, min_confidence=min_confidence)

    def observe(self) -> tuple[MarketSnapshot | None, RegimeResult]:
        snapshot = self.core.market_snapshot()
        if snapshot is None:
            return None, classify(None, self.policy)
        history = self._record(snapshot)
        merged = MarketSnapshot(snapshot.symbol, tuple(history), snapshot.as_of, snapshot.source)
        return merged, classify(merged, self.policy)

    def _record(self, incoming: MarketSnapshot) -> list[float]:
        stored = self.store.get_value(HISTORY_KEY, {"symbol": "", "closes": [], "last": 0.0})
        last = float(stored.get("last") or 0.0)
        if len(incoming.closes) > 1:
            # The provider already supplies a window (for example a Core feed).
            closes: list[float] = [float(c) for c in incoming.closes if c > 0]
        else:
            closes = [float(c) for c in stored.get("closes", []) if c]
            if stored.get("symbol") != incoming.symbol:
                closes = []
            if incoming.price > 0 and incoming.price != last:
                closes.append(incoming.price)
        closes = closes[-MAX_POINTS:]
        self.store.set_value(HISTORY_KEY, {
            "symbol": incoming.symbol,
            "closes": closes,
            "last": incoming.price,
            "as_of": incoming.as_of,
        })
        return closes or [incoming.price]

    def last_switch(self) -> tuple[float | None, int]:
        state = self.store.get_value("activation_state", {"last_switch_ts": None, "switches": []})
        now = __import__("time").time()
        switches = [float(t) for t in state.get("switches", []) if now - float(t) < 3600]
        self.store.set_value("activation_state", {
            "last_switch_ts": state.get("last_switch_ts"),
            "switches": switches,
        })
        return state.get("last_switch_ts"), len(switches)

    def record_switch(self) -> None:
        state = self.store.get_value("activation_state", {"last_switch_ts": None, "switches": []})
        now = __import__("time").time()
        switches = [float(t) for t in state.get("switches", []) if now - float(t) < 3600]
        switches.append(now)
        self.store.set_value("activation_state", {"last_switch_ts": now, "switches": switches})
