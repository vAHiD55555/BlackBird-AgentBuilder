"""Council filter for Guardian's bounded admin edits.

Every state-changing admin operation proposed by Guardian must pass three
officers, one per main core. A single veto blocks execution (fail closed).
"""

from __future__ import annotations

import re
from typing import Any

ESSENCE_KEY_RE = re.compile(
    r"(MODE|BROKER|API_KEY|API_SECRET|ADMIN_TOKEN|SECRET|PASSWORD|USERS|ACCESS|"
    r"ROLE|VAR_DIR|CONFIG_PATH|STARTUP|PORT|HOST|REDIS|AI_|GATE_|INGEST|TOKEN)", re.I)

ALLOWED_CONFIG = frozenset({
    "BLACKBIRD_SYMBOL",
    "BLACKBIRD_MAX_TRADES_DAY",
    "BLACKBIRD_RISK_PER_TRADE",
    "BLACKBIRD_MAX_POSITION_FRACTION",
    "BLACKBIRD_DAILY_LOSS_LIMIT",
    "BLACKBIRD_TOTAL_LOSS_LIMIT",
    "BLACKBIRD_COOLDOWN_SEC",
    "BLACKBIRD_KLINES",
})

CONFIG_RULES: dict[str, dict] = {
    "BLACKBIRD_SYMBOL": {"type": "symbol"},
    "BLACKBIRD_MAX_TRADES_DAY": {"type": "int", "min": 1, "max": 30},
    "BLACKBIRD_RISK_PER_TRADE": {"type": "float", "min": 0.0005, "max": 0.01},
    "BLACKBIRD_MAX_POSITION_FRACTION": {"type": "float", "min": 0.05, "max": 0.20},
    "BLACKBIRD_DAILY_LOSS_LIMIT": {"type": "float", "min": 0.005, "max": 0.04},
    "BLACKBIRD_TOTAL_LOSS_LIMIT": {"type": "float", "min": 0.02, "max": 0.12},
    "BLACKBIRD_COOLDOWN_SEC": {"type": "float", "min": 60.0, "max": 86400.0},
    "BLACKBIRD_KLINES": {"type": "int", "min": 30, "max": 500},
}

PARAM_BOUNDS: dict[str, tuple[float, float, str]] = {
    "ema_fast": (2, 100, "int"),
    "ema_slow": (5, 300, "int"),
    "atr_period": (2, 100, "int"),
    "atr_mult": (0.5, 5.0, "float"),
    "rr": (0.5, 5.0, "float"),
    "min_edge_mult": (0.5, 5.0, "float"),
    "min_atr_mult": (0.5, 5.0, "float"),
    "max_hold_bars": (1, 100, "int"),
    "slope_lookback": (1, 20, "int"),
}

STRATEGY_KINDS = frozenset({"trend", "range"})
STRATEGY_REGIMES = frozenset({"any", "trend", "range"})

VALID_OPS = frozenset({"config_change", "strategy_add", "strategy_retire"})


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _to_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if str(value).strip() != str(number):
        try:
            if float(value) != number:
                return None
        except (TypeError, ValueError):
            return None
    return number


def evaluate(edit: dict | None, context: dict | None) -> dict:
    """Return a verdict dict with keys: approved, votes, reason_fa."""
    edit = edit or {}
    context = context or {}
    op = str(edit.get("op") or "").strip()
    mode = str(context.get("mode") or "").strip().lower()
    green = bool(context.get("green"))
    admin = bool(context.get("admin"))
    halted = bool(context.get("halted"))
    kill_switch = bool(context.get("kill_switch"))
    feed_fresh = bool(context.get("feed_fresh"))
    active_count = int(context.get("active_count") or 0)
    strategies = list(context.get("strategies") or [])
    config = dict(context.get("config") or {})

    votes: list[dict] = []

    def vote(core: str, approved: bool, reason_fa: str) -> None:
        votes.append({"core": core, "vote": "approve" if approved else "reject",
                      "reason_fa": reason_fa})

    # --- Alpha: execution / body ---
    alpha_ok = True
    alpha_reason = "در محدوده اجرای کاغذی و ساختار درست است."
    if op not in VALID_OPS:
        alpha_ok = False
        alpha_reason = "عملیات ناشناخته است."
    elif mode != "paper":
        alpha_ok = False
        alpha_reason = "حالت سیستم paper نیست."
    elif not admin:
        alpha_ok = False
        alpha_reason = "دسترسی ادمین در Core برقرار نیست."
    elif op == "strategy_add":
        name = str(edit.get("name") or "").strip()
        kind = str(edit.get("kind") or "").strip().lower()
        regime = str(edit.get("regime") or "").strip().lower()
        params = edit.get("params") if edit.get("params") is not None else {}
        if not (3 <= len(name) <= 80):
            alpha_ok = False
            alpha_reason = "نام استراتژی باید بین ۳ تا ۸۰ نویسه باشد."
        elif kind not in STRATEGY_KINDS:
            alpha_ok = False
            alpha_reason = "نوع استراتژی نامعتبر است."
        elif regime not in STRATEGY_REGIMES:
            alpha_ok = False
            alpha_reason = "رژیم استراتژی نامعتبر است."
        elif not isinstance(params, dict):
            alpha_ok = False
            alpha_reason = "پارامترها باید شیء JSON باشند."
        else:
            for key, value in params.items():
                if key not in PARAM_BOUNDS:
                    alpha_ok = False
                    alpha_reason = f"پارامتر نامعتبر: {key}."
                    break
                lo, hi, typ = PARAM_BOUNDS[key]
                number = _to_float(value)
                if number is None or number < lo or number > hi:
                    alpha_ok = False
                    alpha_reason = f"مقدار پارامتر {key} خارج از محدوده است."
                    break
                if typ == "int":
                    if _to_int(value) is None:
                        alpha_ok = False
                        alpha_reason = f"پارامتر {key} باید عدد صحیح باشد."
                        break
            if alpha_ok and "ema_fast" in params and "ema_slow" in params:
                if not (_to_float(params["ema_fast"]) < _to_float(params["ema_slow"])):
                    alpha_ok = False
                    alpha_reason = "ema_fast باید کمتر از ema_slow باشد."
    elif op == "strategy_retire":
        sid = str(edit.get("id") or "").strip()
        target = next((s for s in strategies if str(s.get("id")) == sid), None)
        if not sid:
            alpha_ok = False
            alpha_reason = "شناسهٔ استراتژی مشخص نیست."
        elif target is None:
            alpha_ok = False
            alpha_reason = "استراتژی در Core یافت نشد."
        elif str(target.get("status") or "").lower() != "active":
            alpha_ok = False
            alpha_reason = "استراتژی فعال نیست."
    elif op == "config_change":
        key = str(edit.get("key") or "").strip().upper()
        value = str(edit.get("value") or "").strip()
        rule = CONFIG_RULES.get(key)
        if key not in ALLOWED_CONFIG:
            alpha_ok = False
            alpha_reason = "این متغیر در فهرست قابل ویرایش Guardian نیست."
        elif rule is None:
            alpha_ok = False
            alpha_reason = "قانونی برای این متغیر نیست."
        elif rule["type"] == "symbol":
            if not re.fullmatch(r"[A-Z0-9]{4,20}", value):
                alpha_ok = False
                alpha_reason = "نماد نامعتبر است."
        elif rule["type"] == "int":
            number = _to_int(value)
            if number is None or number < rule["min"] or number > rule["max"]:
                alpha_ok = False
                alpha_reason = "مقدار عدد صحیح خارج از محدوده است."
        elif rule["type"] == "float":
            number = _to_float(value)
            if number is None or number < rule["min"] or number > rule["max"]:
                alpha_ok = False
                alpha_reason = "مقدار عدد اعشاری خارج از محدوده است."
        if alpha_ok:
            current = str(config.get(key, ""))
            if current and value == current:
                alpha_ok = False
                alpha_reason = "مقدار تغییر نکرده است."
    vote("alpha", alpha_ok, alpha_reason)

    # --- Beta: decision / risk / mind ---
    beta_ok = True
    beta_reason = "در سقف ریسک و ظرفیت بانک است."
    if not alpha_ok:
        beta_ok = False
        beta_reason = "آلفا رد کرد؛ داوری ادامه نمی‌یابد."
    elif op == "strategy_add":
        name = str(edit.get("name") or "").strip().lower()
        if active_count >= 40:
            beta_ok = False
            beta_reason = "سقف ۴۰ استراتژی فعال پر شده است."
        elif any(str(s.get("name") or "").strip().lower() == name
                and str(s.get("status") or "").lower() == "active"
                for s in strategies):
            beta_ok = False
            beta_reason = "استراتژی فعال با این نام از قبل وجود دارد."
    elif op == "strategy_retire":
        sid = str(edit.get("id") or "").strip()
        target = next((s for s in strategies if str(s.get("id")) == sid), None)
        if active_count <= 1:
            beta_ok = False
            beta_reason = "آخرین استراتژی فعال نمی‌تواند بازنشسته شود."
        elif target is not None and str(target.get("source") or "").lower() == "seeded":
            beta_ok = False
            beta_reason = "استراتژی پایه نمی‌تواند بازنشسته شود."
    elif op == "config_change":
        key = str(edit.get("key") or "").strip().upper()
        value = str(edit.get("value") or "").strip()
        rule = CONFIG_RULES.get(key)
        if rule and rule["type"] in ("int", "float"):
            number = _to_float(value)
            if number is not None and key in ("BLACKBIRD_RISK_PER_TRADE", "BLACKBIRD_DAILY_LOSS_LIMIT",
                                             "BLACKBIRD_TOTAL_LOSS_LIMIT",
                                             "BLACKBIRD_MAX_POSITION_FRACTION"):
                current = _to_float(config.get(key, ""))
                if current is not None and number > current:
                    beta_ok = False
                    beta_reason = "افزایش سقف ریسک نیاز به تأیید انسان دارد؛ Guardian فقط می‌تواند سفت کند."
    vote("beta", beta_ok, beta_reason)

    # --- Gamma: safety / integrity ---
    gamma_ok = True
    gamma_reason = "به ذات BlackBird آسیب نمی‌زند و سرزمین سبز است."
    if not alpha_ok or not beta_ok:
        gamma_ok = False
        gamma_reason = "یکی از هسته‌ها رد کرد؛ وتو."
    elif not green:
        gamma_ok = False
        gamma_reason = "سرزمین BlackBird سبز نیست؛ ویرایش انجام نمی‌شود."
    elif halted or kill_switch:
        gamma_ok = False
        gamma_reason = "توقف ایمن یا کلید توقف فعال است."
    elif not feed_fresh:
        gamma_ok = False
        gamma_reason = "فید بازار تازه نیست."
    else:
        if op == "config_change":
            key = str(edit.get("key") or "").strip().upper()
            if key not in ALLOWED_CONFIG or ESSENCE_KEY_RE.search(key):
                gamma_ok = False
                gamma_reason = "این متغیر به ذات BlackBird آسیب می‌زند."
        elif op == "strategy_add":
            params = edit.get("params") if edit.get("params") is not None else {}
            if not isinstance(params, dict) or set(params.keys()) - set(PARAM_BOUNDS.keys()):
                gamma_ok = False
                gamma_reason = "پارامترهای ناشناخته به ذات BlackBird آسیب می‌زند."
            allowed_keys = {"op", "name", "kind", "regime", "params"}
            if set(edit.keys()) - allowed_keys:
                gamma_ok = False
                gamma_reason = "فیلدهای اضافی در درخواست وجود دارد."
        elif op == "strategy_retire":
            sid = str(edit.get("id") or "").strip()
            target = next((s for s in strategies if str(s.get("id")) == sid), None)
            if target is not None and str(target.get("source") or "").lower() == "seeded":
                gamma_ok = False
                gamma_reason = "استراتژی پایه نمی‌تواند بازنشسته شود."
            if active_count <= 1:
                gamma_ok = False
                gamma_reason = "آخرین استراتژی فعال نمی‌تواند بازنشسته شود."
    vote("gamma", gamma_ok, gamma_reason)

    approved = all(v["vote"] == "approve" for v in votes) and len(votes) == 3
    if approved:
        reason_fa = "تأیید ۳/۳ هستهٔ اصلی (alpha، beta، gamma)."
    else:
        rejects = [v for v in votes if v["vote"] == "reject"]
        reason_fa = "وتو: " + " | ".join(f"{v['core']}: {v['reason_fa']}" for v in rejects)
    return {"approved": approved, "votes": votes, "reason_fa": reason_fa}


class Council:
    @staticmethod
    def evaluate(edit=None, context=None):
        return evaluate(edit, context)
