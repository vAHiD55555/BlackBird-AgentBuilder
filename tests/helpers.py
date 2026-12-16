"""Shared test helpers. No network, no external service, no secrets."""

from __future__ import annotations

import dataclasses
import tempfile
from pathlib import Path

from guardian.auth import AGENT_PRINCIPAL, Principal, ROLE_ADMIN, ROLE_USER
from guardian.config import Settings
from guardian.core.fake_core import FakeCoreAdapter
from guardian.model.mock import MockModelProvider
from guardian.orchestrator import Guardian
from guardian.store import Store

ADMIN = Principal("admin@test.local", ROLE_ADMIN)
USER = Principal("user@test.local", ROLE_USER)
AGENT = AGENT_PRINCIPAL

BASE_SETTINGS = dict(
    secret="t" * 40,
    model_provider="mock",
    model_id="",
    model_timeout_s=5.0,
    model_max_retries=0,
    openai_compat_base_url="",
    openai_compat_api_key="",
    workers_ai_account_id="",
    workers_ai_api_token="",
    core_base_url="",
    core_admin_token="",
    core_gate_phrase="",
    core_operator_username="",
    core_operator_password="",
    core_timeout_s=2.0,
    market_max_age_s=120.0,
    regime_min_confidence=0.60,
    activation_cooldown_s=0.0,
    max_switches_per_hour=4,
    allow_state_changes=True,
    paper_only=True,
    host="127.0.0.1",
    port=0,
    users="",
    monitor_targets="",
    monitor_timeout_s=5.0,
)


def make_settings(data_dir: Path, **overrides) -> Settings:
    values = dict(BASE_SETTINGS, data_dir=Path(data_dir))
    values.update(overrides)
    return Settings(**values)


class Harness:
    """A Guardian with a fake Core, mock model and temporary database."""

    def __init__(self, core=None, model=None, monitor_transport=None, **settings_overrides):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.settings = make_settings(self.data_dir, **settings_overrides)
        self.core = core or FakeCoreAdapter()
        self.model = model or MockModelProvider()
        self.store = Store(self.settings.db_path)
        self.guardian = Guardian(
            settings=self.settings, store=self.store, core=self.core, model=self.model,
            monitor_transport=monitor_transport)

    def close(self) -> None:
        self.store.close()
        self._tmp.cleanup()
