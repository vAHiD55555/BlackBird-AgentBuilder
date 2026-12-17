"""Provider-independent contracts: plain dataclasses and Protocols."""

from __future__ import annotations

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


class AuditUnavailable(RuntimeError):
    """Raised when the append-only audit store cannot be written."""


# ------------------------------------------------------------- core layer
@dataclass(frozen=True)
class IntentOutcome:
    """Result of one trade intent sent to Core. Never raises for network errors."""

    status: str          # ACCEPTED | REJECTED | DENIED | ENDPOINT_MISSING | UNCERTAIN
    detail_fa: str
    core_http: int | None = None
    core_body: dict = field(default_factory=dict)
    order_id: str = ""


class CoreClient(Protocol):
    name: str

    def health(self) -> dict:
        ...

    def overview(self) -> dict:
        ...

    def submit_intent(self, intent: dict) -> IntentOutcome:
        ...
