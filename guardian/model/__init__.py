"""Model adapters.

Selection happens through Settings.model_provider. No business module imports a
concrete adapter; they receive a `ModelProvider`.
"""

from __future__ import annotations

from ..config import Settings
from ..contracts import ModelProvider
from .mock import MockModelProvider


def build_model_provider(settings: Settings) -> ModelProvider:
    if settings.model_provider == "mock":
        return MockModelProvider()
    if settings.model_provider == "openai_compat":
        from .openai_compat import OpenAICompatibleProvider
        return OpenAICompatibleProvider(
            base_url=settings.openai_compat_base_url,
            api_key=settings.openai_compat_api_key,
            model=settings.model_id or "default",
            timeout_s=settings.model_timeout_s,
        )
    if settings.model_provider == "workers_ai":
        from .workers_ai import WorkersAIProvider
        return WorkersAIProvider(
            account_id=settings.workers_ai_account_id,
            api_token=settings.workers_ai_api_token,
            model=settings.model_id,
            timeout_s=settings.model_timeout_s,
        )
    raise ValueError(f"unknown model provider: {settings.model_provider}")


__all__ = ["build_model_provider", "MockModelProvider"]
