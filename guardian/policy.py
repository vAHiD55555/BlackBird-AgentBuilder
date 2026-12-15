"""Deterministic policy engine. Model output is untrusted input for this module.

Every tool the agent can call goes through `PolicyEngine.check`. Denial is the
default: an operation that is not listed here cannot run.
"""

from __future__ import annotations

from dataclasses import dataclass

from .auth import (ROLE_ADMIN, ROLE_ADMIN_AI, ROLE_MANAGER_AI,
                   ROLE_USER, Principal)

# Operation table: allowed principals, state-changing flag, approval requirement.
OPERATIONS: dict[str, dict] = {
    "read_status":       {"roles": (ROLE_USER, ROLE_ADMIN, ROLE_ADMIN_AI, ROLE_MANAGER_AI, "AGENT"), "state_changing": False, "approval": False},
    "read_market":       {"roles": (ROLE_USER, ROLE_ADMIN, ROLE_ADMIN_AI, ROLE_MANAGER_AI, "AGENT"), "state_changing": False, "approval": False},
    "read_strategies":   {"roles": (ROLE_USER, ROLE_ADMIN, ROLE_ADMIN_AI, ROLE_MANAGER_AI, "AGENT"), "state_changing": False, "approval": False},
    "read_audit":        {"roles": (ROLE_USER, ROLE_ADMIN, ROLE_ADMIN_AI, ROLE_MANAGER_AI, "AGENT"), "state_changing": False, "approval": False},
    "run_diagnostic":    {"roles": (ROLE_ADMIN, ROLE_ADMIN_AI, "AGENT"),             "state_changing": False, "approval": False},
    "request_activation": {"roles": (ROLE_ADMIN, ROLE_ADMIN_AI, ROLE_MANAGER_AI, "AGENT"),            "state_changing": True,  "approval": True},
    "propose_script":    {"roles": (ROLE_ADMIN, ROLE_ADMIN_AI, ROLE_MANAGER_AI, "AGENT"),             "state_changing": True,  "approval": False},
    "approve_script":    {"roles": (ROLE_ADMIN,),                     "state_changing": True,  "approval": False},
    "run_script":        {"roles": (),                                "state_changing": True,  "approval": False},
    "set_pause":         {"roles": (ROLE_ADMIN,),                     "state_changing": True,  "approval": False},
    "change_roles":      {"roles": (),                                "state_changing": True,  "approval": False},
    "read_land":         {"roles": (ROLE_USER, ROLE_ADMIN, ROLE_ADMIN_AI, ROLE_MANAGER_AI, "AGENT"), "state_changing": False, "approval": False},
    "admin_add_strategy":    {"roles": (ROLE_ADMIN, ROLE_ADMIN_AI, "AGENT"), "state_changing": True, "approval": True},
    "admin_retire_strategy": {"roles": (ROLE_ADMIN, ROLE_ADMIN_AI, "AGENT"), "state_changing": True, "approval": True},
    "admin_change_config":   {"roles": (ROLE_ADMIN, ROLE_ADMIN_AI, "AGENT"), "state_changing": True, "approval": True},
    "add_strategy":          {"roles": (ROLE_ADMIN, ROLE_ADMIN_AI, "AGENT"), "state_changing": True, "approval": True},
    "retire_strategy":       {"roles": (ROLE_ADMIN, ROLE_ADMIN_AI, "AGENT"), "state_changing": True, "approval": True},
    "change_config":         {"roles": (ROLE_ADMIN, ROLE_ADMIN_AI, "AGENT"), "state_changing": True, "approval": True},
}


@dataclass(frozen=True)
class Decision:
    allowed: bool
    code: str
    reason_fa: str
    requires_approval: bool = False
    state_changing: bool = False


def _role_key(principal: Principal) -> str:
    return "AGENT" if principal.is_agent else principal.role


class PolicyEngine:
    """Combines role rules with runtime gates (pause, paper mode, cooldown)."""

    def __init__(
        self,
        *,
        paper_only: bool = True,
        allow_state_changes: bool = True,
        paused: bool = False,
        activation_cooldown_s: float = 300.0,
        max_switches_per_hour: int = 4,
    ) -> None:
        self.paper_only = paper_only
        self.allow_state_changes = allow_state_changes
        self.paused = paused
        self.activation_cooldown_s = activation_cooldown_s
        self.max_switches_per_hour = max_switches_per_hour

    # -------------------------------------------------------------- checks
    def check(self, principal: Principal, operation: str) -> Decision:
        spec = OPERATIONS.get(operation)
        if spec is None:
            return Decision(False, "unknown_operation", "این عملیات در فهرست مجاز نیست.")
        if _role_key(principal) not in spec["roles"]:
            return Decision(False, "forbidden_role", "نقش شما اجازه این عملیات را ندارد.")
        state_changing = bool(spec["state_changing"])
        if state_changing and principal.is_agent and (operation in ("approve_script", "set_pause",
                                                                   "change_roles", "run_script")
                                                     or operation.startswith("admin_approve")):
            return Decision(False, "agent_self_approval", "عامل اجازه تأیید یا تغییر دسترسی خودش را ندارد.")
        if spec["approval"] and not principal.is_agent and principal.role != ROLE_ADMIN:
            return Decision(False, "approval_needs_admin", "فقط مدیر می‌تواند این درخواست را نهایی کند.")
        if state_changing and not self.allow_state_changes:
            return Decision(False, "state_changes_disabled",
                            "تغییر وضعیت در این استقرار غیرفعال است.")
        if state_changing and self.paused and operation != "set_pause":
            return Decision(False, "guardian_paused", "Guardian در حالت توقف اضطراری است.")
        if operation == "set_pause" and principal.is_agent:
            return Decision(False, "agent_cannot_pause", "توقف اضطراری فقط با انسان است.")
        return Decision(True, "allowed", "مجاز است.", spec["approval"], state_changing)

    # ------------------------------------------------------------- gates
    def activation_allowed(self, last_switch_ts: float | None, switches_last_hour: int,
                           now: float) -> Decision:
        if self.paused:
            return Decision(False, "guardian_paused", "Guardian متوقف است؛ فعال‌سازی انجام نمی‌شود.")
        if last_switch_ts is not None and (now - last_switch_ts) < self.activation_cooldown_s:
            remaining = int(self.activation_cooldown_s - (now - last_switch_ts))
            return Decision(False, "cooldown", f"فاصله لازم بین تغییرها رعایت نشده؛ {remaining} ثانیه مانده.")
        if switches_last_hour >= self.max_switches_per_hour:
            return Decision(False, "switch_limit", "سقف تعداد تعویض استراتژی در یک ساعت پر شده است.")
        return Decision(True, "allowed", "مجاز است.", True, True)

    def can_approve(self, principal: Principal) -> Decision:
        if principal.is_agent:
            return Decision(False, "agent_self_approval", "عامل نمی‌تواند درخواست خودش را تأیید کند.")
        if principal.role != ROLE_ADMIN:
            return Decision(False, "approval_needs_admin", "تأیید فقط با نقش ADMIN ممکن است.")
        return Decision(True, "allowed", "مجاز است.", False, True)
