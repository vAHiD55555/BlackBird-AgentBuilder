"""Deterministic harness-side policy checks for paper trade intents.

These checks are a first gate only. BlackBird Core keeps all final risk
enforcement, limits, kill switches, paper mode and audit. The harness can
reject an intent; it can never approve something Core rejects, and it has no
live-trading path.
"""

from __future__ import annotations

import math
import time

SIDES = ("buy", "sell")
ACTIONS = ("open", "close")


def _num(value) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(out):
        return None
    return out


def normalize_intent(raw: dict, *, idempotency_key: str) -> dict:
    """Build a clean intent dict from untrusted input. Unknown keys are dropped."""
    action = str(raw.get("action") or "open").strip().lower()
    side = str(raw.get("side") or "").strip().lower()
    intent = {
        "idempotency_key": idempotency_key,
        "action": action,
        "side": side,
        "symbol": str(raw.get("symbol") or "").strip().upper(),
        "size": _num(raw.get("size")),
        "entry": _num(raw.get("entry")),
        "stop": _num(raw.get("stop")),
        "target": _num(raw.get("target")),
        "technique_id": str(raw.get("technique_id") or "").strip(),
        "strategy_id": str(raw.get("strategy_id") or "").strip(),
        "reason": str(raw.get("reason") or "").strip()[:1000],
        "paper_only": True,
    }
    return intent


def validate_intent(
    intent: dict,
    *,
    settings,
    overview: dict,
    techniques: list[dict],
    strategies: list[dict],
    paused: bool,
    now: float | None = None,
) -> tuple[bool, str, str]:
    """Return (allowed, code, detail_fa). Empty code means allowed."""
    now = now if now is not None else time.time()

    # --- paper only, always -------------------------------------------------
    if not settings.paper_only:
        return False, "LIVE_FORBIDDEN", "حالت کاغذی اجباری است؛ معامله واقعی مسیر ندارد."
    if intent.get("paper_only") is not True:
        return False, "LIVE_FORBIDDEN", "سفارش باید صریحاً کاغذی باشد."
    if not settings.allow_orders:
        return False, "ORDERS_DISABLED", "ارسال سفارش در این استقرار خاموش است."
    if paused:
        return False, "HARNESS_PAUSED", "هارنس متوقف است؛ سفارش جدید پذیرفته نمی‌شود."

    # --- Core state ---------------------------------------------------------
    if not overview:
        return False, "CORE_UNREACHABLE", "وضعیت Core در دسترس نیست؛ WAIT."
    provenance = overview.get("provenance") or {}
    mode = str(provenance.get("mode") or "").strip().lower()
    if mode != "paper":
        return False, "LIVE_OR_UNKNOWN_MODE", f"حالت Core «{mode or 'نامشخص'}» است، نه paper؛ سفارش رد شد."
    account = overview.get("account") or {}
    engine = overview.get("engine") or {}
    if account.get("halted") is True or engine.get("kill_switch") is True or engine.get("halted") is True:
        return False, "KILL_SWITCH", "کلید توقف Core فعال است؛ سفارش جدید ممنوع."
    market = overview.get("market") or {}
    if market.get("stale") is True:
        return False, "STALE_DATA", "داده بازار کهنه است؛ WAIT."
    ts = _num(market.get("timestamp"))
    if ts is not None and ts > 0:
        if ts > 1e11:
            ts /= 1000.0
        age = max(0.0, now - ts)
        if age > settings.max_market_age_s:
            return False, "STALE_DATA", f"داده بازار {int(age)} ثانیه قدیمی است؛ WAIT."

    # --- shape --------------------------------------------------------------
    action = intent.get("action")
    side = intent.get("side")
    symbol = intent.get("symbol") or ""
    if action not in ACTIONS:
        return False, "BAD_ACTION", "نوع سفارش باید open یا close باشد."
    if side not in SIDES:
        return False, "BAD_SIDE", "جهت سفارش باید buy یا sell باشد."
    if symbol not in settings.allowed_symbols:
        return False, "SYMBOL_NOT_ALLOWED", f"نماد {symbol or 'خالی'} در فهرست مجاز نیست."
    size = _num(intent.get("size"))
    if size is None or size <= 0:
        return False, "BAD_SIZE", "حجم سفارش باید عددی مثبت باشد."

    # --- technique / strategy must exist in Core registries -----------------
    technique_id = intent.get("technique_id") or ""
    if action == "open" and not technique_id:
        return False, "TECHNIQUE_REQUIRED", "شناسه تکنیک لازم است."
    closing = action == "close" and technique_id == "CLOSE"
    if technique_id and not closing:
        known_techniques = {str(t.get("code") or t.get("id") or "") for t in techniques if isinstance(t, dict)}
        if technique_id not in known_techniques:
            return False, "UNKNOWN_TECHNIQUE", f"تکنیک {technique_id} در بانک تکنیک Core نیست."
    strategy_id = intent.get("strategy_id") or ""
    if strategy_id:
        known_strategies = {str(s.get("id") or "") for s in strategies if isinstance(s, dict)}
        if strategy_id not in known_strategies:
            return False, "UNKNOWN_STRATEGY", f"استراتژی {strategy_id} در Core ثبت نشده است."

    # --- price / risk bounds ------------------------------------------------
    price = _num(market.get("price"))
    entry = _num(intent.get("entry")) or price
    if entry is None or entry <= 0:
        return False, "NO_PRICE", "قیمت مرجع در دسترس نیست؛ WAIT."
    notional = size * entry
    if notional > settings.max_notional:
        return False, "MAX_NOTIONAL", (
            f"ارزش سفارش {notional:.2f} از سقف هارنس {settings.max_notional:.2f} بیشتر است."
        )
    if action == "open":
        stop = _num(intent.get("stop"))
        target = _num(intent.get("target"))
        if stop is None or stop <= 0:
            return False, "STOP_REQUIRED", "حد ضرر برای باز کردن پوزیشن لازم است."
        if side == "buy" and stop >= entry:
            return False, "BAD_STOP", "در خرید، حد ضرر باید کمتر از ورود باشد."
        if side == "sell" and stop <= entry:
            return False, "BAD_STOP", "در فروش، حد ضرر باید بیشتر از ورود باشد."
        if target is not None:
            if side == "buy" and target <= entry:
                return False, "BAD_TARGET", "در خرید، هدف باید بیشتر از ورود باشد."
            if side == "sell" and target >= entry:
                return False, "BAD_TARGET", "در فروش، هدف باید کمتر از ورود باشد."
        risk = size * abs(entry - stop)
        if risk > settings.max_risk:
            return False, "MAX_RISK", (
                f"ریسک سفارش {risk:.2f} از سقف هارنس {settings.max_risk:.2f} بیشتر است."
            )
    return True, "", ""
