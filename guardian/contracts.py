"""Provider-independent contracts: plain dataclasses and Protocols.

Adapters implement these. Business logic (policy, regime, orchestrator) only
sees these types, so a provider can be replaced without touching them.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Protocol, Sequence


# ---------------------------------------------------------------- model layer
@dataclass(frozen=True)
class ModelMessage:
    role: str  # "system" | "user" | "assistant"
    content: str


@dataclass(frozen=True)
class ModelRequest:
    messages: Sequence[ModelMessage]
    tools: Sequence[dict] = ()
    timeout_s: float = 20.0
    max_retries: int = 1
    temperature: float = 0.2


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: dict


@dataclass(frozen=True)
class ModelResponse:
    text: str
    tool_call: ToolCall | None = None
    provider: str = ""
    model: str = ""
    usage: dict = field(default_factory=dict)


class ModelUnavailable(RuntimeError):
    """Raised when inference cannot be used. Callers must fail closed."""


class ModelProvider(Protocol):
    name: str

    def health(self) -> tuple[bool, str]:
        """Return (usable, human readable status). Never raises."""
        ...

    def generate(self, request: ModelRequest) -> ModelResponse:
        """Return a response or raise ModelUnavailable."""
        ...


# ------------------------------------------------------------- market layer
@dataclass(frozen=True)
class MarketSnapshot:
    symbol: str
    closes: tuple[float, ...]
    as_of: float
    source: str = "unknown"

    @property
    def price(self) -> float:
        return self.closes[-1] if self.closes else 0.0

    def age_s(self, now: float | None = None) -> float:
        return max(0.0, (now if now is not None else time.time()) - self.as_of)


@dataclass(frozen=True)
class RegimeResult:
    label: str
    confidence: float
    reason_fa: str
    data_ok: bool
    features: dict = field(default_factory=dict)


# --------------------------------------------------------------- core layer
@dataclass(frozen=True)
class StrategyInfo:
    id: str
    name: str
    kind: str
    regime: str
    status: str


@dataclass(frozen=True)
class CoreStatus:
    reachable: bool
    status: str
    feed_stale: bool | None
    detail_fa: str
    strategies: tuple[StrategyInfo, ...] = ()


@dataclass(frozen=True)
class ActivationResult:
    accepted: bool
    detail_fa: str
    acknowledged_state: str | None = None


@dataclass(frozen=True)
class AdminResult:
    """Result of a bounded admin edit performed by Guardian."""

    ok: bool
    status: str  # "OK" | "WAIT" | "DENIED"
    detail_fa: str
    data: dict = field(default_factory=dict)


class CoreAdapter(Protocol):
    name: str

    def health(self) -> CoreStatus:
        """Read-only health probe. Must not raise for a network failure."""
        ...

    def market_snapshot(self) -> MarketSnapshot | None:
        """Latest market snapshot, or None when unavailable."""
        ...

    def strategies(self) -> tuple[StrategyInfo, ...]:
        ...

    def activate_strategy(self, strategy_id: str, idempotency_key: str) -> ActivationResult:
        """Paper-only activation. Core enforces paper mode and risk limits."""
        ...

    def land_state(self) -> dict:
        """Read-only snapshot of the whole Core land for preflight and council."""
        ...

    def add_strategy(self, name: str, kind: str, regime: str, params: dict) -> AdminResult:
        """Paper-only strategy addition. Core enforces its own limits."""
        ...

    def retire_strategy(self, strategy_id: str) -> AdminResult:
        """Paper-only strategy retirement. Core enforces its own limits."""
        ...

    def change_config(self, key: str, value: str) -> AdminResult:
        """Bounded config change through Core's own impact guard."""
        ...


# -------------------------------------------------------------- audit layer
class AuditUnavailable(RuntimeError):
    """Raised when the append-only audit store cannot be written."""


class AuditLog(Protocol):
    def append(
        self,
        actor: str,
        role: str,
        action: str,
        target: str,
        status: str,
        details: dict | None = None,
    ) -> int:
        ...
