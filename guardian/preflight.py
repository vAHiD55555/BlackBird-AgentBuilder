"""Preflight checks for Guardian's admin capability.

All checks must pass for the land to be considered green. Fail-closed.
"""

from __future__ import annotations

from typing import Any

REQUIRED_KEYS = ("mode", "strategies", "config")
MAX_AGE_S = 180.0


def _is_paper_mode(value: Any) -> bool:
    return str(value or "").strip().lower() == "paper"


def check(snapshot: dict | None, land_state: dict | None) -> dict:
    """Return {green: bool, reasons_fa: [str], details: {...}}."""
    reasons: list[str] = []
    details: dict[str, Any] = {}
    if not isinstance(snapshot, dict):
        if hasattr(snapshot, "__dict__"):
            snapshot = dict(snapshot.__dict__)
        elif hasattr(snapshot, "_asdict"):
            snapshot = snapshot._asdict()
        else:
            snapshot = {} if snapshot is None else {"value": snapshot}
    if not isinstance(land_state, dict):
        if hasattr(land_state, "__dict__"):
            land_state = dict(land_state.__dict__)
        elif hasattr(land_state, "_asdict"):
            land_state = land_state._asdict()
        else:
            land_state = {} if land_state is None else {"value": land_state}
    snapshot = snapshot or {}
    land_state = land_state or {}
    land = land_state

    # 1. Core reachable and snapshot present
    if not snapshot:
        reasons.append("Core در دسترس نیست یا snapshot خالی است.")
        return {"green": False, "reasons_fa": reasons, "details": details}

    # 2. paper mode
    mode = snapshot.get("mode")
    details["mode"] = mode
    if not _is_paper_mode(mode):
        reasons.append("Core در حالت paper نیست.")

    # 3. feed freshness
    feed_fresh = bool(snapshot.get("feed_fresh", False))
    details["feed_fresh"] = feed_fresh
    if not feed_fresh:
        reasons.append("فید بازار تازه نیست.")

    # 4. no halt / kill switch
    halted = bool(snapshot.get("halted", False))
    kill_switch = bool(snapshot.get("kill_switch", False))
    details["halted"] = halted
    details["kill_switch"] = kill_switch
    if halted:
        reasons.append("توقف ایمن فعال است.")
    if kill_switch:
        reasons.append("کلید توقف فعال است.")

    # 5. admin access
    admin = bool(snapshot.get("admin", False))
    details["admin"] = admin
    if not admin:
        reasons.append("دسترسی ادمین در Core برقرار نیست.")

    # 6. security threat level green
    threat = str(snapshot.get("threat_level") or "").strip().lower()
    details["threat_level"] = threat
    if threat and threat != "green":
        reasons.append("سطح تهدید امنیتی سبز نیست.")

    # 7. land state shape
    for key in REQUIRED_KEYS:
        if key not in land:
            reasons.append(f"land_state فاقد کلید {key} است.")
    if "strategies" in land and not isinstance(land.get("strategies"), (list, tuple)):
        reasons.append("فهرست استراتژی‌ها نامعتبر است.")
    if "config" in land and not isinstance(land.get("config"), dict):
        reasons.append("پیکربندی Core نامعتبر است.")

    # 8. no drift / violation
    worst = str(snapshot.get("worst") or "").strip().lower()
    details["worst"] = worst
    if worst in ("fail", "violation", "drift"):
        reasons.append("وضعیت سرزمین با drift یا violation مواجه است.")

    green = len(reasons) == 0
    return {"green": green, "reasons_fa": reasons, "details": details}


class Preflight:
    @staticmethod
    def check(snapshot=None, land_state=None):
        return check(snapshot, land_state)
