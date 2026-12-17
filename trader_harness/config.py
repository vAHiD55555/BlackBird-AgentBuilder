"""Configuration — environment driven, provider neutral, fail closed."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name).lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def _env_list(name: str, default: str = "") -> tuple[str, ...]:
    raw = _env(name, default)
    return tuple(item.strip() for item in raw.split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    """Immutable runtime settings."""

    secret: str
    users: str
    model_provider: str          # mock | openai_compat | workers_ai
    model_id: str
    model_timeout_s: float
    model_max_retries: int
    openai_compat_base_url: str
    openai_compat_api_key: str
    workers_ai_account_id: str
    workers_ai_api_token: str
    core_base_url: str
    core_operator_username: str
    core_operator_password: str
    core_operator_token: str
    core_admin_token: str
    core_gate_phrase: str
    core_timeout_s: float
    change_intent_path: str
    data_dir: Path
    paper_only: bool
    allow_orders: bool
    max_notional: float
    max_risk: float
    allowed_symbols: tuple[str, ...]
    max_market_age_s: float
    host: str
    port: int
    request_timeout_s: float = 10.0
    extra: dict = field(default_factory=dict)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "trader_harness.sqlite3"

    @classmethod
    def from_env(cls) -> "Settings":
        data_dir = Path(_env("HARNESS_DATA_DIR", "var/harness")).resolve()
        return cls(
            secret=_env("HARNESS_SECRET"),
            users=_env("HARNESS_USERS"),
            model_provider=_env("HARNESS_MODEL_PROVIDER", "mock").lower(),
            model_id=_env("HARNESS_MODEL_ID", ""),
            model_timeout_s=_env_float("HARNESS_MODEL_TIMEOUT_S", 20.0),
            model_max_retries=_env_int("HARNESS_MODEL_MAX_RETRIES", 1),
            openai_compat_base_url=_env("HARNESS_OPENAI_BASE_URL"),
            openai_compat_api_key=_env("HARNESS_OPENAI_API_KEY"),
            workers_ai_account_id=_env("CLOUDFLARE_ACCOUNT_ID"),
            workers_ai_api_token=_env("CLOUDFLARE_API_TOKEN"),
            core_base_url=_env("BLACKBIRD_CORE_URL").rstrip("/"),
            core_operator_username=_env("BLACKBIRD_OPERATOR_USERNAME"),
            core_operator_password=_env("BLACKBIRD_OPERATOR_PASSWORD"),
            core_operator_token=_env("BLACKBIRD_OPERATOR_TOKEN"),
            core_admin_token=_env("BLACKBIRD_ADMIN_TOKEN"),
            core_gate_phrase=_env("BLACKBIRD_GATE_PHRASE"),
            core_timeout_s=_env_float("BLACKBIRD_CORE_TIMEOUT_S", 8.0),
            change_intent_path=_env("BLACKBIRD_INTENT_PATH", "/api/trader/intent"),
            data_dir=data_dir,
            paper_only=_env_bool("HARNESS_PAPER_ONLY", True),
            allow_orders=_env_bool("HARNESS_ALLOW_ORDERS", True),
            max_notional=_env_float("HARNESS_MAX_NOTIONAL", 1000.0),
            max_risk=_env_float("HARNESS_MAX_RISK", 50.0),
            allowed_symbols=_env_list("HARNESS_ALLOWED_SYMBOLS", "BTCUSDT"),
            max_market_age_s=_env_float("HARNESS_MAX_MARKET_AGE_S", 180.0),
            host=_env("HARNESS_HOST", "0.0.0.0"),
            port=(
                _env_int("HARNESS_PORT", 0)
                or _env_int("PORT", 0)
                or _env_int("SERVER_PORT", 0)
                or 8090
            ),
        )

    def validate(self) -> list[str]:
        """Return configuration problems. Empty list means usable."""
        problems: list[str] = []
        if len(self.secret) < 32:
            problems.append("HARNESS_SECRET must be at least 32 characters")
        if self.paper_only is False:
            problems.append("HARNESS_PAPER_ONLY must stay true in v0.1")
        if self.users.strip() == "":
            problems.append("HARNESS_USERS is required (generate with scripts/make_harness_token.py)")
        if not self.core_base_url:
            problems.append("BLACKBIRD_CORE_URL is required")
        has_user = bool(self.core_operator_username and self.core_operator_password)
        if not (has_user or self.core_operator_token):
            problems.append(
                "BLACKBIRD_OPERATOR_USERNAME + BLACKBIRD_OPERATOR_PASSWORD "
                "(or BLACKBIRD_OPERATOR_TOKEN) are required"
            )
        if self.model_provider not in ("mock", "openai_compat", "workers_ai"):
            problems.append(f"unknown HARNESS_MODEL_PROVIDER: {self.model_provider}")
        if self.model_provider == "openai_compat" and not self.openai_compat_base_url:
            problems.append("HARNESS_OPENAI_BASE_URL is required for openai_compat")
        if self.model_provider == "workers_ai" and not (
            self.workers_ai_account_id and self.workers_ai_api_token
        ):
            problems.append("CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN are required for workers_ai")
        if self.max_notional <= 0:
            problems.append("HARNESS_MAX_NOTIONAL must be positive")
        if self.max_risk <= 0:
            problems.append("HARNESS_MAX_RISK must be positive")
        return problems
