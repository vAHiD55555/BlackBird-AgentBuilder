"""Deterministic mock provider.

Purpose: run and test the whole Guardian flow with no network, no key and no
quota. It is also the development default, so `python -m guardian` works
offline. It is intentionally rule based and therefore predictable in tests.
"""

from __future__ import annotations

import re

from ..contracts import ModelRequest, ModelResponse, ToolCall


class MockModelProvider:
    name = "mock"

    def __init__(self, *, healthy: bool = True) -> None:
        self._healthy = healthy

    def health(self) -> tuple[bool, str]:
        return self._healthy, "mock model ready" if self._healthy else "mock model disabled"

    def generate(self, request: ModelRequest) -> ModelResponse:
        user_text = ""
        for message in reversed(list(request.messages)):
            if message.role == "user":
                user_text = message.content
                break
        call = self._pick_tool(user_text)
        reply = self._reply(user_text, call)
        return ModelResponse(text=reply, tool_call=call, provider=self.name,
                             model="mock-rule-v1", usage={"tokens": 0})

    # ------------------------------------------------------------ intent
    @staticmethod
    def _pick_tool(text: str) -> ToolCall | None:
        t = text.strip()
        low = t.lower()

        if any(w in t for w in ("فعال کن", "فعال‌سازی", "activate")):
            strategy = _extract_after(t, ("فعال کن", "فعال‌سازی", "استراتژی"))
            return ToolCall("request_activation", {"strategy_id": strategy})

        if any(w in t for w in ("اسکریپت", "کد جدید", "script")) and "```" in t:
            code = t.split("```")[1]
            code = code.split("\n", 1)[1] if "\n" in code else code
            return ToolCall("propose_script", {
                "name": "proposal-from-chat",
                "purpose": t.split("```")[0].strip()[:200] or "proposal from chat",
                "code": code,
            })

        if any(w in t for w in ("مانیتورینگ", "مانیتور", "پایش", "پروب", "monitor", "monitoring", "probe")):
            return ToolCall("run_monitoring", {})

        if any(w in t for w in ("ممیزی", "audit", "گزارش رویداد")):
            return ToolCall("audit_tail", {"limit": 10})

        if any(w in t for w in ("رژیم", "بازار", "تحلیل", "market", "regime")):
            return ToolCall("market_regime", {})

        if any(w in t for w in ("استراتژی", "strategy")):
            return ToolCall("list_strategies", {})

        if any(w in t for w in ("وضعیت", "سلامت", "status", "health", "چه خبر")):
            return ToolCall("status", {})

        if low in ("help", "؟", "?") or "چه کاری" in t:
            return None
        return None

    @staticmethod
    def _reply(text: str, call: ToolCall | None) -> str:
        if call is None:
            return (
                "من Guardian هستم. می‌توانم وضعیت BlackBird، رژیم بازار، فهرست استراتژی‌ها، "
                "گزارش ممیزی و پیشنهاد اسکریپت را بررسی کنم. بگو کدام را می‌خواهی."
            )
        labels = {
            "status": "وضعیت را بررسی می‌کنم.",
            "market_regime": "وضعیت بازار را بررسی می‌کنم.",
            "list_strategies": "فهرست استراتژی‌ها را می‌خوانم.",
            "request_activation": "درخواست فعال‌سازی را ثبت می‌کنم.",
            "audit_tail": "آخرین رویدادهای ممیزی را می‌خوانم.",
            "propose_script": "پیشنهاد اسکریپت را ثبت می‌کنم.",
            "run_monitoring": "مانیتورینگ passive مقصدهای پیکربندی‌شده را بررسی می‌کنم.",
        }
        return labels.get(call.name, "درخواست را بررسی می‌کنم.")


def _extract_after(text: str, keywords: tuple[str, ...]) -> str:
    """Pull a plausible strategy id (digits-dash or word) out of Persian text."""
    for keyword in keywords:
        if keyword in text:
            tail = text.split(keyword, 1)[1].strip(" :،.\n")
            if tail:
                token = re.split(r"[\s،.,]+", tail)[0]
                return token
    return ""
