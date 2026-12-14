"""BlackBird Core adapters.

Guardian never writes to the Core database and never runs Core code. It calls a
narrow HTTP surface that was verified against the real repository
(vAHiD55555/BlackBird-VerdRoid, branch master, commit inspected 2026-12-14):

- GET  /health, /healthz                      -> public liveness + feed freshness
- GET  /ops/status                            -> admin token: bank snapshot
- POST /api/auth/token {"token": ...}         -> session cookie for API routes
- POST /api/strategies/activate {"id": sid}   -> status change (paper bank)
- POST /api/control {"action": "halt"}        -> Core owned kill switch

Activation is intentionally not implemented for /api/control in Guardian: the
Core kill switch stays a human-only operation outside this agent.
"""

from __future__ import annotations

from ..config import Settings
from ..contracts import CoreAdapter
from .http_core import HttpCoreAdapter


def build_core_adapter(settings: Settings) -> CoreAdapter:
    return HttpCoreAdapter(
        base_url=settings.core_base_url,
        admin_token=settings.core_admin_token,
        timeout_s=settings.core_timeout_s,
    )


__all__ = ["build_core_adapter", "HttpCoreAdapter"]
