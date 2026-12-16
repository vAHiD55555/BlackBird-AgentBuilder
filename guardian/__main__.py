"""Entry point: python -m guardian

Builds the adapters from environment settings, then serves the API.
Nothing is hardwired to a host: this runs on a VM, a container, a PaaS process
or localhost. For Cloudflare Workers the same policy/regime/strategy modules are
importable, but the Worker port is not part of this milestone.
"""

from __future__ import annotations

import sys

from .api import build_server
from .config import Settings
from .core import build_core_adapter
from .model import build_model_provider
from .orchestrator import Guardian
from .store import Store


def build_guardian(settings: Settings) -> tuple[Guardian, Store]:
    store = Store(settings.db_path)
    guardian = Guardian(
        settings=settings,
        store=store,
        core=build_core_adapter(settings),
        model=build_model_provider(settings),
    )
    return guardian, store


def main() -> int:
    settings = Settings.from_env()
    problems = settings.validate()
    if problems:
        for problem in problems:
            print(f"[config] {problem}", file=sys.stderr)
        return 2
    guardian, _store = build_guardian(settings)
    server = build_server(settings, guardian)
    print(f"[guardian] listening on http://{settings.host}:{settings.port} "
          f"(model={settings.model_provider}, core={settings.core_base_url or 'unset'})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("[guardian] stopping")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
