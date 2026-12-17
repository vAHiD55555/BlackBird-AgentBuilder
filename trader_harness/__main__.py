"""Entry point: python -m trader_harness

Builds the Core client, model provider and sqlite store from environment
settings, then serves the API + mobile console. Fails closed when required
configuration is missing.
"""

from __future__ import annotations

import sys

from .api import build_server
from .config import Settings
from .core_client import HttpCoreClient
from .model import build_model_provider
from .orchestrator import TraderHarness
from .store import Store


def build_harness(settings: Settings) -> tuple[TraderHarness, Store]:
    store = Store(settings.db_path)
    core = HttpCoreClient(
        base_url=settings.core_base_url,
        username=settings.core_operator_username,
        password=settings.core_operator_password,
        operator_token=settings.core_operator_token,
        admin_token=settings.core_admin_token,
        gate_phrase=settings.core_gate_phrase,
        intent_path=settings.change_intent_path,
        timeout_s=settings.core_timeout_s,
    )
    harness = TraderHarness(
        settings=settings,
        store=store,
        core=core,
        model=build_model_provider(settings),
    )
    return harness, store


def main() -> int:
    settings = Settings.from_env()
    problems = settings.validate()
    if problems:
        for problem in problems:
            print(f"[config] {problem}", file=sys.stderr)
        return 2
    harness, _store = build_harness(settings)
    server = build_server(settings, harness)
    print(f"[harness] listening on http://{settings.host}:{settings.port} "
          f"(model={settings.model_provider}, core={settings.core_base_url}, paper_only=true)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("[harness] stopping")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
