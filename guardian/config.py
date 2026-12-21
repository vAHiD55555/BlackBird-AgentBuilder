"""Configuration — environment driven, provider neutral.

Nothing here contains a vendor URL that cannot be replaced from the environment.
"""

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


@dataclass(frozen=True)
class Settings:
    """Immutable runtime settings."""

    secret: str
    model_provider: str          # mock | openai_compat | workers_ai
    model_id: str
    model_timeout_s: float
    model_max_retries: int
    openai_compat_base_url: str
    openai_compat_api_key: str
    workers_ai_account_id: str
    workers_ai_api_token: str
    core_base_url: str
    core_admin_token: str
    core_gate_phrase: str
    core_operator_username: str
    core_operator_password: str
    core_timeout_s: float
    data_dir: Path
    market_max_age_s: float
    regime_min_confidence: float
    activation_cooldown_s: float
    max_switches_per_hour: int
    allow_state_changes: bool
    paper_only: bool
    host: str
    port: int
    users: str = field(default="")     # raw GUARDIAN_USERS value
    monitor_targets: str = ""          # raw GUARDIAN_MONITOR_TARGETS value
    monitor_timeout_s: float = 5.0

    @property
    def db_path(self) -> Path:
        return self.data_dir / "guardian.sqlite3"

    @classmethod
    def from_env(cls) -> "Settings":
        data_dir = Path(_env("GUARDIAN_DATA_DIR", "var")).resolve()
        return cls(
            secret=_env("GUARDIAN_SECRET"),
            model_provider=_env("GUARDIAN_MODEL_PROVIDER", "mock").lower(),
            model_id=_env("GUARDIAN_MODEL_ID", ""),
            model_timeout_s=_env_float("GUARDIAN_MODEL_TIMEOUT_S", 20.0),
            model_max_retries=_env_int("GUARDIAN_MODEL_MAX_RETRIES", 1),
            openai_compat_base_url=_env("GUARDIAN_OPENAI_BASE_URL"),
            openai_compat_api_key=_env("GUARDIAN_OPENAI_API_KEY"),
            workers_ai_account_id=_env("CLOUDFLARE_ACCOUNT_ID"),
            workers_ai_api_token=_env("CLOUDFLARE_API_TOKEN"),
            core_base_url=_env("BLACKBIRD_CORE_URL"),
            core_admin_token=_env("BLACKBIRD_ADMIN_TOKEN"),
            core_gate_phrase=_env("BLACKBIRD_GATE_PHRASE"),
            core_operator_username=_env("BLACKBIRD_OPERATOR_USERNAME"),
            core_operator_password=_env("BLACKBIRD_OPERATOR_PASSWORD"),
            core_timeout_s=_env_float("BLACKBIRD_CORE_TIMEOUT_S", 8.0),
            data_dir=data_dir,
            market_max_age_s=_env_float("GUARDIAN_MARKET_MAX_AGE_S", 180.0),
            regime_min_confidence=_env_float("GUARDIAN_REGIME_MIN_CONFIDENCE", 0.60),
            activation_cooldown_s=_env_float("GUARDIAN_ACTIVATION_COOLDOWN_S", 300.0),
            max_switches_per_hour=_env_int("GUARDIAN_MAX_SWITCHES_PER_HOUR", 4),
            allow_state_changes=_env_bool("GUARDIAN_ALLOW_STATE_CHANGES", True),
            paper_only=_env_bool("GUARDIAN_PAPER_ONLY", True),
            host=_env("GUARDIAN_HOST", "0.0.0.0"),
            port=_env_int("GUARDIAN_PORT", _env_int("PORT", _env_int("SERVER_PORT", 8080))),
            users=_env("GUARDIAN_USERS"),
            monitor_targets=_env("GUARDIAN_MONITOR_TARGETS"),
            monitor_timeout_s=_env_float("GUARDIAN_MONITOR_TIMEOUT_S", 5.0),
        )

    def validate(self) -> list[str]:
        """Return configuration problems. Empty list means usable."""
        problems: list[str] = []
        if len(self.secret) < 32:
            problems.append("GUARDIAN_SECRET must be at least 32 characters")
        if self.paper_only is False:
            problems.append("GUARDIAN_PAPER_ONLY must stay true in v0.1")
        if self.model_provider not in ("mock", "openai_compat", "workers_ai"):
            problems.append(f"unknown GUARDIAN_MODEL_PROVIDER: {self.model_provider}")
        if self.model_provider == "openai_compat" and not self.openai_compat_base_url:
            problems.append("GUARDIAN_OPENAI_BASE_URL is required for openai_compat")
        if self.model_provider == "workers_ai" and not (
            self.workers_ai_account_id and self.workers_ai_api_token
        ):
            problems.append("CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN are required for workers_ai")
        if not (0.1 <= self.monitor_timeout_s <= 30.0):
            problems.append("GUARDIAN_MONITOR_TIMEOUT_S must be between 0.1 and 30 seconds")
        return problems
