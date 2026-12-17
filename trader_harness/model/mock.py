"""Deterministic mock provider — no network, no key, no quota.

Used for tests and offline development. It is rule based and predictable.
"""

from __future__ import annotations

import json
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
        reply = self._reply(call)
        return ModelResponse(text=reply, tool_call=call, provider=self.name,
                             model="mock-rule-v1", usage={"tokens": 0})

    @staticmethod
    def _pick_tool(text: str) -> ToolCall | None:
        t = text.strip()
        low = t.lower()

        # Explicit trade intent:  intent {"symbol":"BTCUSDT", ...}
        m = re.search(r"(?:intent|سفارش)\s*(\{.*\})", t, re.DOTALL | re.IGNORECASE)
        if m:
            try:
                args = json.loads(m.group(1))
            except json.JSONDecodeError:
                args = None
            if isinstance(args, dict):
                return ToolCall("submit_trade", args)

        if any(w in t for w in ("ببند", "close position", "close_position")) or low.startswith("close "):
            symbol = ""
            parts = t.split()
            for part in parts:
                if part.upper().endswith("USDT"):
                    symbol = part.upper()
            return ToolCall("close_position", {"symbol": symbol, "reason": t[:200]})

        if any(w in t for w in ("رد", "rejection", "reject")):
            return ToolCall("last_rejections", {"limit": 10})
        if any(w in t for w in ("ژورنال", "journal", "معاملات")):
            return ToolCall("trade_journal", {"limit": 10})
        if any(w in t for w in ("تکنیک", "technique")):
            return ToolCall("list_techniques", {})
        if any(w in t for w in ("استراتژی", "strategy")):
            return ToolCall("list_strategies", {})
        if any(w in t for w in ("رژیم", "regime")):
            return ToolCall("market_regime", {})
        if any(w in t for w in ("بازار", "قیمت", "market", "price")):
            return ToolCall("market_status", {})
        if any(w in t for w in ("ممیزی", "audit")):
            return ToolCall("audit_tail", {"limit": 10})
        if any(w in t for w in ("وضعیت", "سلامت", "status", "health")):
            return ToolCall("status", {})
        return None

    @staticmethod
    def _reply(call: ToolCall | None) -> str:
        if call is None:
            return ("من هارنس معامله‌گر کاغذی هستم. می‌توانم وضعیت بازار، رژیم، تکنیک‌ها، "
                    "استراتژی‌ها، ژورنال، ردها و ارسال سفارش کاغذی را انجام دهم.")
        labels = {
            "status": "وضعیت را بررسی می‌کنم.",
            "market_status": "وضعیت بازار را می‌خوانم.",
            "market_regime": "رژیم بازار را بررسی می‌کنم.",
            "list_strategies": "فهرست استراتژی‌ها را می‌خوانم.",
            "list_techniques": "بانک تکنیک‌ها را می‌خوانم.",
            "trade_journal": "ژورنال معاملات را می‌خوانم.",
            "last_rejections": "آخرین ردها را می‌خوانم.",
            "submit_trade": "سفارش کاغذی را به Core می‌فرستم.",
            "close_position": "درخواست بستن پوزیشن را می‌فرستم.",
            "audit_tail": "ممیزی را می‌خوانم.",
        }
        return labels.get(call.name, "درخواست را بررسی می‌کنم.")
