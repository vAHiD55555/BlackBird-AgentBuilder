"""Guardian orchestration: chat -> model proposal -> policy -> tool -> audit.

This module is where fail-closed behavior lives. Order of checks in `chat`:

1. append the inbound event to the audit log (no audit -> no work)
2. check the model adapter health (no inference -> WAIT, read-only facts)
3. validate tool name and arguments against a fixed allowlist
4. check the policy engine (role, pause, paper mode, approval requirement)
5. execute only read tools or create an approval record

The model never calls a tool directly and never writes state.
"""

from __future__ import annotations

import json
import time
import uuid

from . import AGENT_IDENTITY
from .auth import Principal, ROLE_ADMIN
from .config import Settings
from .contracts import (AuditUnavailable, CoreAdapter, CoreStatus, ModelProvider,
                        ModelRequest, ModelUnavailable, RegimeResult)
from .council import evaluate as council_evaluate
from .preflight import check as preflight_check
from .model.base import build_messages
from .observer import MarketObserver
from .policy import Decision, PolicyEngine
from .regime import gated_label
from .scripts_guard import static_check
from .store import Store
from .strategies import StrategySelector

CONVERSATION_KEY = "conversation:{}"
MAX_HISTORY = 20

TOOLS: list[dict] = [
    {"name": "status", "description_fa": "وضعیت Core، بازار و Guardian",
     "arguments": {}},
    {"name": "market_regime", "description_fa": "رژیم بازار و دلیل آن",
     "arguments": {}},
    {"name": "list_strategies", "description_fa": "فهرست استراتژی‌های ثبت‌شده در Core",
     "arguments": {}},
    {"name": "request_activation", "description_fa": "ثبت درخواست فعال‌سازی استراتژی برای تأیید مدیر",
     "arguments": {"strategy_id": "شناسه استراتژی ثبت‌شده در Core"}},
    {"name": "audit_tail", "description_fa": "آخرین رویدادهای ممیزی",
     "arguments": {"limit": "عدد بین ۱ تا ۵۰"}},
    {"name": "propose_script", "description_fa": "ثبت پیشنهاد اسکریپت جدید برای بررسی و تأیید مدیر",
     "arguments": {"name": "نام", "purpose": "هدف", "code": "متن کد پایتون"}},
    {"name": "admin_add_strategy", "description_fa": "افزودن استراتژی کاغذی جدید در Core (با فیلتر شورا)",
     "arguments": {"name": "نام", "kind": "نوع", "regime": "رژیم", "params": "پارامترها"}},
    {"name": "admin_retire_strategy", "description_fa": "بازنشستگی استراتژی کاغذی در Core (با فیلتر شورا)",
     "arguments": {"strategy_id": "شناسه استراتژی"}},
    {"name": "admin_change_config", "description_fa": "تغییر بounded پیکربندی Core (با فیلتر شورا)",
     "arguments": {"key": "کلید", "value": "مقدار"}},
    {"name": "add_strategy", "description_fa": "افزودن استراتژی کاغذی جدید در Core (با فیلتر شورا)",
     "arguments": {"name": "نام", "kind": "نوع", "regime": "رژیم", "params": "پارامترها"}},
    {"name": "retire_strategy", "description_fa": "بازنشستگی استراتژی کاغذی در Core (با فیلتر شورا)",
     "arguments": {"strategy_id": "شناسه استراتژی"}},
    {"name": "change_config", "description_fa": "تغییر بounded پیکربندی Core (با فیلتر شورا)",
     "arguments": {"key": "کلید", "value": "مقدار"}},
]

TOOL_NAMES = {tool["name"] for tool in TOOLS}

TOOL_OPERATIONS = {
    "status": "read_status",
    "market_regime": "read_market",
    "list_strategies": "read_strategies",
    "audit_tail": "read_audit",
    "request_activation": "request_activation",
    "propose_script": "propose_script",
    "admin_add_strategy": "admin_add_strategy",
    "admin_retire_strategy": "admin_retire_strategy",
    "admin_change_config": "admin_change_config",
    "add_strategy": "add_strategy",
    "retire_strategy": "retire_strategy",
    "change_config": "change_config",
}


class Guardian:
    def __init__(
        self,
        *,
        settings: Settings,
        store: Store,
        core: CoreAdapter,
        model: ModelProvider,
        policy: PolicyEngine | None = None,
        selector: StrategySelector | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.core = core
        self.model = model
        self.paused = bool(store.get_value("state", {"paused": False}).get("paused", False))
        self.policy = policy or PolicyEngine(
            paper_only=settings.paper_only,
            allow_state_changes=settings.allow_state_changes,
            paused=self.paused,
            activation_cooldown_s=settings.activation_cooldown_s,
            max_switches_per_hour=settings.max_switches_per_hour,
        )
        self.selector = selector or StrategySelector()
        self.observer = MarketObserver(
            core, store,
            max_age_s=settings.market_max_age_s,
            min_confidence=settings.regime_min_confidence,
        )

    # --------------------------------------------------------------- audit
    def _audit(self, principal: Principal, action: str, target: str, status: str,
               details: dict | None = None) -> bool:
        try:
            self.store.append(principal.subject, principal.role, action, target,
                              status, details or {})
            return True
        except AuditUnavailable:
            return False

    # -------------------------------------------------------------- status
    def status_view(self) -> dict:
        core = self.core.health()
        regime_snapshot, regime = self.observer.observe()
        ok, model_status = self.model.health()
        audit_ok, audit_msg = self.store.verify_audit()
        return {
            "guardian": {"paused": self.paused, "paper_only": self.settings.paper_only,
                         "version": "0.1.0", "agent": AGENT_IDENTITY},
            "core": {"reachable": core.reachable, "status": core.status,
                     "feed_stale": core.feed_stale, "detail_fa": core.detail_fa,
                     "strategies": len(core.strategies)},
            "market": {
                "symbol": regime_snapshot.symbol if regime_snapshot else None,
                "price": regime_snapshot.price if regime_snapshot else None,
                "age_s": round(regime_snapshot.age_s(), 1) if regime_snapshot else None,
                "regime": regime.label,
                "confidence": regime.confidence,
                "reason_fa": regime.reason_fa,
                "data_ok": regime.data_ok,
            },
            "model": {"provider": self.model.name, "usable": ok, "detail": model_status},
            "audit": {"ok": audit_ok, "detail": audit_msg},
            "pending_approvals": len(self.store.list_approvals("PENDING")),
        }

    # ---------------------------------------------------------------- chat
    def chat(self, principal: Principal, text: str, conversation_id: str | None = None) -> dict:
        conversation_id = conversation_id or uuid.uuid4().hex
        text = (text or "").strip()
        if not text:
            return self._reply(principal, "پیام خالی است.", "WAIT", conversation_id)
        if len(text) > 4000:
            return self._reply(principal, "پیام بیش از حد بلند است.", "DENIED", conversation_id)

        if not self._audit(principal, "chat.request", conversation_id, "OK",
                           {"chars": len(text)}):
            return self._reply(principal, "گزارش ممیزی در دسترس نیست؛ عملیات متوقف شد.",
                               "WAIT", conversation_id, audited=False)

        context = self._context()
        usable, model_detail = self.model.health()
        if not usable:
            self._audit(principal, "model.unavailable", self.model.name, "WAIT",
                        {"detail": model_detail})
            return self._reply(
                principal,
                "مدل زبانی در دسترس نیست. فعلاً فقط گزارش مستقیم وضعیت را می‌دهم: "
                + self._facts_fa(context) + "\nتغییر وضعیت انجام نمی‌شود.",
                "WAIT", conversation_id)

        request = ModelRequest(
            messages=build_messages(text, context, TOOLS),
            tools=TOOLS,
            timeout_s=self.settings.model_timeout_s,
            max_retries=self.settings.model_max_retries,
        )
        try:
            response = self.model.generate(request)
        except ModelUnavailable as exc:
            self._audit(principal, "model.failed", self.model.name, "WAIT", {"error": str(exc)})
            return self._reply(principal,
                               "پاسخ مدل قابل استفاده نبود؛ تغییری انجام نشد. "
                               + self._facts_fa(context),
                               "WAIT", conversation_id)

        call = response.tool_call
        if call is None:
            self._remember(conversation_id, text, response.text)
            self._audit(principal, "chat.answer", conversation_id, "OK", {"tool": None})
            return {"status": "OK", "reply": response.text, "tool": None,
                    "conversation_id": conversation_id, "provider": response.provider}

        if call.name not in TOOL_NAMES:
            self._audit(principal, "tool.rejected", call.name, "DENIED",
                        {"reason": "unknown_tool"})
            return self._reply(principal, response.text or
                               "این ابزار در فهرست مجاز نیست؛ اقدامی انجام نشد.",
                               "DENIED", conversation_id)

        operation = TOOL_OPERATIONS[call.name]
        decision = self.policy.check(principal, operation)
        if not decision.allowed:
            self._audit(principal, "tool.denied", call.name, "DENIED",
                        {"code": decision.code, "principal": principal.subject})
            return self._reply(principal, f"{response.text}\n{decision.reason_fa}".strip(),
                               "DENIED", conversation_id, tool=call.name)

        handler = getattr(self, f"_tool_{call.name}")
        status, result_fa, payload = handler(principal, call.arguments)
        self._audit(principal, f"tool.{call.name}", str(call.arguments)[:200], status,
                    {"payload": payload})
        self._remember(conversation_id, text, result_fa)
        return {"status": status, "reply": f"{response.text}\n{result_fa}".strip(),
                "tool": call.name, "conversation_id": conversation_id,
                "result": payload, "provider": response.provider}

    # ------------------------------------------------------------- context
    def _context(self) -> dict:
        core = self.core.health()
        _, regime = self.observer.observe()
        return {
            "core_reachable": core.reachable,
            "core_detail_fa": core.detail_fa,
            "feed_stale": core.feed_stale,
            "regime": regime.label,
            "confidence": regime.confidence,
            "regime_reason_fa": regime.reason_fa,
            "data_ok": regime.data_ok,
            "paused": self.paused,
            "paper_only": self.settings.paper_only,
        }

    @staticmethod
    def _facts_fa(context: dict) -> str:
        state = "در دسترس" if context["core_reachable"] else "در دسترس نیست"
        return (f"Core: {state}. رژیم بازار: {context['regime']} "
                f"(اطمینان {context['confidence']}).")

    def _remember(self, conversation_id: str, user_text: str, reply: str) -> None:
        key = CONVERSATION_KEY.format(conversation_id)
        history = list(self.store.get_value(key, {"messages": []}).get("messages", []))
        now = time.time()
        if user_text:
            history.append({"role": "user", "text": user_text[:1000], "ts": now})
        history.append({"role": "guardian", "text": reply[:2000], "ts": now})
        self.store.set_value(key, {"messages": history[-MAX_HISTORY:]})

    def history(self, conversation_id: str) -> list[dict]:
        key = CONVERSATION_KEY.format(conversation_id)
        return list(self.store.get_value(key, {"messages": []}).get("messages", []))

    def _reply(self, principal: Principal, text: str, status: str, conversation_id: str,
               *, tool: str | None = None, audited: bool = True) -> dict:
        if audited and status != "OK":
            self._audit(principal, "chat.wait", conversation_id, status, {"reply": text[:300]})
        self._remember(conversation_id, "", text)
        return {"status": status, "reply": text, "tool": tool,
                "conversation_id": conversation_id}

    # --------------------------------------------------------------- tools
    def _tool_status(self, principal: Principal, args: dict):
        view = self.status_view()
        market = view["market"]
        text = (
            f"Core: {'در دسترس' if view['core']['reachable'] else 'قطع'} "
            f"({view['core']['detail_fa']}). "
            f"رژیم بازار: {market['regime']} با اطمینان {market['confidence']}. "
            f"استراتژی‌های ثبت‌شده: {view['core']['strategies']}. "
            f"درخواست‌های منتظر تأیید: {view['pending_approvals']}. "
            f"وضعیت ممیزی: {view['audit']['detail']}."
        )
        status = "OK" if view["core"]["reachable"] else "WAIT"
        return status, text, view

    def _tool_market_regime(self, principal: Principal, args: dict):
        snapshot, regime = self.observer.observe()
        label = gated_label(regime, self.settings.regime_min_confidence)
        strategies = self.core.strategies()
        selection = self.selector.select(regime, strategies)
        text = f"رژیم: {label}. {regime.reason_fa} پیشنهاد Guardian: {selection.reason_fa}"
        payload = {
            "label": label, "confidence": regime.confidence,
            "reason_fa": regime.reason_fa, "data_ok": regime.data_ok,
            "price": snapshot.price if snapshot else None,
            "age_s": round(snapshot.age_s(), 1) if snapshot else None,
            "selection": {"strategy_id": selection.strategy_id,
                          "reason_fa": selection.reason_fa},
        }
        if label == "UNKNOWN" or not regime.data_ok:
            return "WAIT", text, payload
        return "OK", text, payload

    def _tool_list_strategies(self, principal: Principal, args: dict):
        strategies = self.core.strategies()
        if not strategies:
            return "WAIT", "فهرست استراتژی‌ها از Core خوانده نشد.", {"strategies": []}
        lines = [f"- {s.id} | {s.name} | نوع {s.kind} | وضعیت {s.status}" for s in strategies[:20]]
        return "OK", "استراتژی‌های ثبت‌شده در Core:\n" + "\n".join(lines), {
            "strategies": [s.__dict__ for s in strategies[:20]]}

    def _tool_request_activation(self, principal: Principal, args: dict):
        strategy_id = str(args.get("strategy_id") or "").strip()
        if not strategy_id:
            return "DENIED", "شناسه استراتژی مشخص نیست.", {"reason": "missing_strategy_id"}

        strategies = self.core.strategies()
        known = {s.id for s in strategies}
        if strategy_id not in known:
            return "DENIED", "این استراتژی در Core ثبت نشده است.", {
                "reason": "unregistered_strategy", "strategy_id": strategy_id}

        snapshot, regime = self.observer.observe()
        if snapshot is None or not regime.data_ok:
            return "WAIT", "داده بازار تازه نیست؛ درخواست فعال‌سازی ثبت نشد.", {
                "reason": "stale_or_missing_data"}
        if regime.label == "UNKNOWN" or gated_label(regime, self.settings.regime_min_confidence) == "UNKNOWN":
            return "WAIT", "رژیم بازار نامشخص است؛ درخواست فعال‌سازی ثبت نشد.", {
                "reason": "unknown_regime"}

        last_ts, switches = self.observer.last_switch()
        gate = self.policy.activation_allowed(last_ts, switches, time.time())
        if not gate.allowed:
            return "WAIT", gate.reason_fa, {"reason": gate.code}

        approval_id = self.store.create_approval(
            "strategy_activation",
            {"strategy_id": strategy_id, "paper_only": True,
             "regime": regime.label, "requested_by": principal.subject},
            principal.subject,
        )
        return "PENDING_APPROVAL", (
            f"درخواست فعال‌سازی {strategy_id} ثبت شد (کد {approval_id}). "
            "فقط مدیر می‌تواند آن را تأیید کند."
        ), {"approval_id": approval_id, "strategy_id": strategy_id}

    def _tool_audit_tail(self, principal: Principal, args: dict):
        try:
            limit = int(args.get("limit") or 10)
        except (TypeError, ValueError):
            limit = 10
        rows = self.store.audit_tail(limit)
        ok, msg = self.store.verify_audit()
        lines = [f"#{r['seq']} {r['action']} {r['status']} ({r['actor']})" for r in rows[:limit]]
        text = f"زنجیره ممیزی: {msg}.\n" + "\n".join(lines)
        return ("OK" if ok else "WAIT"), text, {"records": len(rows), "verified": ok}

    def _tool_propose_script(self, principal: Principal, args: dict):
        name = str(args.get("name") or "proposal")[:80]
        purpose = str(args.get("purpose") or "")[:500]
        code = str(args.get("code") or "")
        check = static_check(code)
        if not check["ok"]:
            return "DENIED", "پیشنهاد رد شد: " + "؛ ".join(check["findings"][:5]), {
                "reason": "static_check_failed", "findings": check["findings"]}
        script_id = uuid.uuid4().hex
        version = self.store.add_script_version(
            script_id, name, purpose, code, check["sha256"], principal.subject, check)
        return "PENDING_APPROVAL", (
            f"پیشنهاد اسکریپت {name} ثبت شد (شناسه {script_id} نسخه {version}). "
            "اجرا نمی‌شود تا مدیر تأیید کند."
        ), {"script_id": script_id, "version": version, "sha256": check["sha256"]}

    # ----------------------------------------------------------- admin helpers
    def _admin_snapshot(self) -> tuple[dict, dict]:
        land = {}
        if hasattr(self.core, "land_state"):
            try:
                land = self.core.land_state() or {}
            except Exception:
                land = {}
        core = self.core.health()
        strategies = land.get("strategies")
        if strategies is None:
            strategies = []
        # normalize StrategyInfo objects
        norm_strategies = []
        for item in (strategies or []):
            if isinstance(item, dict):
                norm_strategies.append(item)
            elif hasattr(item, "__dict__"):
                norm_strategies.append(dict(item.__dict__))
            else:
                norm_strategies.append({"id": getattr(item, "id", ""),
                                       "name": getattr(item, "name", ""),
                                       "kind": getattr(item, "kind", ""),
                                       "regime": getattr(item, "regime", ""),
                                       "status": getattr(item, "status", "")})
        land = dict(land)
        land["strategies"] = norm_strategies
        if "config" not in land or not isinstance(land.get("config"), dict):
            land["config"] = {}
        if "mode" not in land:
            land["mode"] = "paper" if self.settings.paper_only else "unknown"
        if "active_count" not in land:
            land["active_count"] = sum(
                1 for s in norm_strategies
                if str(s.get("status", "")).lower() == "active")
        snapshot = {
            "mode": land.get("mode"),
            "feed_fresh": bool(land.get("feed_fresh", not getattr(core, "feed_stale", False))),
            "admin": bool(land.get("admin", getattr(self.core, "admin", True))),
            "halted": bool(land.get("halted", False)),
            "kill_switch": bool(land.get("kill_switch", False)),
            "threat_level": str(land.get("threat_level") or "green"),
            "worst": str(land.get("worst") or "ok"),
        }
        return snapshot, land

    def _admin_preflight(self) -> tuple[bool, dict, dict, dict]:
        snapshot, land = self._admin_snapshot()
        pf = preflight_check(snapshot, land)
        context = {
            "mode": snapshot["mode"],
            "green": bool(pf.get("green")),
            "admin": snapshot["admin"],
            "halted": snapshot["halted"],
            "kill_switch": snapshot["kill_switch"],
            "feed_fresh": snapshot["feed_fresh"],
            "active_count": land.get("active_count"),
            "strategies": land.get("strategies", []),
            "config": land.get("config", {}),
        }
        return bool(pf.get("green")), snapshot, land, context

    def _tool_admin_add_strategy(self, principal, args):
        name = str(args.get("name") or "").strip()
        kind = str(args.get("kind") or "trend").strip().lower()
        regime = str(args.get("regime") or "any").strip().lower()
        params = args.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return "DENIED", "پارامترها باید شیء JSON باشند.", {"reason": "bad_params"}
        edit = {"op": "strategy_add", "name": name, "kind": kind,
                "regime": regime, "params": params}
        core = self.core.health()
        if not core.reachable:
            return "WAIT", "Core در دسترس نیست؛ ویرایش انجام نشد.", {"reason": "core_unreachable"}
        green, _snap, _land, context = self._admin_preflight()
        if not green:
            return ("DENIED", "سرزمین BlackBird سبز نیست؛ ویرایش انجام نشد.",
                    {"reason": "preflight_failed"})
        verdict = council_evaluate(edit, context)
        if not verdict.get("approved"):
            return ("DENIED", verdict.get("reason_fa", "شورا رد کرد."),
                    {"reason": "council_rejected", "votes": verdict.get("votes")})
        approval_id = self.store.create_approval(
            "admin_edit",
            {"op": "strategy_add", "edit": edit, "requested_by": principal.subject},
            principal.subject,
        )
        return "PENDING_APPROVAL", (
            f"درخواست افزودن استراتژی {name} ثبت شد (کد {approval_id}). "
            "فقط مدیر می‌تواند آن را تأیید کند."
        ), {"approval_id": approval_id, "edit": edit}

    def _tool_admin_retire_strategy(self, principal, args):
        strategy_id = str(args.get("strategy_id") or args.get("id") or "").strip()
        if not strategy_id:
            return "DENIED", "شناسه استراتژی مشخص نیست.", {"reason": "missing_id"}
        edit = {"op": "strategy_retire", "id": strategy_id}
        core = self.core.health()
        if not core.reachable:
            return "WAIT", "Core در دسترس نیست؛ ویرایش انجام نشد.", {"reason": "core_unreachable"}
        green, _snap, _land, context = self._admin_preflight()
        if not green:
            return ("DENIED", "سرزمین BlackBird سبز نیست؛ ویرایش انجام نشد.",
                    {"reason": "preflight_failed"})
        verdict = council_evaluate(edit, context)
        if not verdict.get("approved"):
            return ("DENIED", verdict.get("reason_fa", "شورا رد کرد."),
                    {"reason": "council_rejected", "votes": verdict.get("votes")})
        approval_id = self.store.create_approval(
            "admin_edit",
            {"op": "strategy_retire", "edit": edit, "requested_by": principal.subject},
            principal.subject,
        )
        return "PENDING_APPROVAL", (
            f"درخواست بازنشستگی {strategy_id} ثبت شد (کد {approval_id}). "
            "فقط مدیر می‌تواند آن را تأیید کند."
        ), {"approval_id": approval_id, "edit": edit}

    def _tool_admin_change_config(self, principal, args):
        key = str(args.get("key") or "").strip()
        value = args.get("value")
        if value is None:
            value = ""
        value = str(value)
        edit = {"op": "config_change", "key": key, "value": value}
        core = self.core.health()
        if not core.reachable:
            return "WAIT", "Core در دسترس نیست؛ ویرایش انجام نشد.", {"reason": "core_unreachable"}
        green, _snap, _land, context = self._admin_preflight()
        if not green:
            return ("DENIED", "سرزمین BlackBird سبز نیست؛ ویرایش انجام نشد.",
                    {"reason": "preflight_failed"})
        verdict = council_evaluate(edit, context)
        if not verdict.get("approved"):
            return ("DENIED", verdict.get("reason_fa", "شورا رد کرد."),
                    {"reason": "council_rejected", "votes": verdict.get("votes")})
        approval_id = self.store.create_approval(
            "admin_edit",
            {"op": "config_change", "edit": edit, "requested_by": principal.subject},
            principal.subject,
        )
        return "PENDING_APPROVAL", (
            f"درخواست تغییر {key} ثبت شد (کد {approval_id}). "
            "فقط مدیر می‌تواند آن را تأیید کند."
        ), {"approval_id": approval_id, "edit": edit}

    # aliases for tool names without admin_ prefix
    _tool_add_strategy = _tool_admin_add_strategy
    _tool_retire_strategy = _tool_admin_retire_strategy
    _tool_change_config = _tool_admin_change_config

    # -------------------------------------------------- public read helpers
    def read_market(self, principal: Principal) -> dict:
        """Read-only regime view for the API. Does not change state."""
        status, _text, payload = self._tool_market_regime(principal, {})
        return {"status": status, **payload}

    def read_strategies(self, principal: Principal) -> list[dict]:
        return [s.__dict__ for s in self.core.strategies()]

    # ----------------------------------------------------------- approvals
    def list_approvals(self, principal: Principal, status: str | None = "PENDING") -> list[dict]:
        items = self.store.list_approvals(status)
        if not principal.is_admin:
            for item in items:
                item.pop("requested_by", None)
        return items

    def decide_approval(self, principal: Principal, approval_id: str, decision: str,
                        note: str = "") -> dict:
        gate = self.policy.can_approve(principal)
        if not gate.allowed:
            self._audit(principal, "approval.denied", approval_id, "DENIED",
                        {"code": gate.code})
            return {"ok": False, "error_fa": gate.reason_fa, "code": gate.code}

        approval = self.store.get_approval(approval_id)
        if approval is None:
            return {"ok": False, "error_fa": "درخواست پیدا نشد.", "code": "not_found"}
        if approval["status"] != "PENDING":
            return {"ok": False, "error_fa": "این درخواست قبلاً بررسی شده است.",
                    "code": "already_decided"}

        if decision == "REJECTED":
            self.store.decide_approval(approval_id, "REJECTED", principal.subject, note)
            self._audit(principal, "approval.rejected", approval_id, "OK", {"note": note})
            return {"ok": True, "status": "REJECTED"}

        if decision != "APPROVED":
            return {"ok": False, "error_fa": "تصمیم نامعتبر است.", "code": "bad_decision"}

        if not self.store.claim(f"approval-exec:{approval_id}"):
            return {"ok": False, "error_fa": "این درخواست قبلاً اجرا شده است.",
                    "code": "already_executed"}

        kind = approval["kind"]
        if kind == "strategy_activation":
            outcome = self._execute_activation(principal, approval_id, approval["payload"])
        elif kind == "admin_edit":
            outcome = self._execute_admin_edit(principal, approval_id, approval["payload"])
        else:
            outcome = {"ok": False, "error_fa": "نوع درخواست پشتیبانی نمی‌شود.",
                       "code": "unsupported"}

        if not outcome["ok"]:
            self._audit(principal, "approval.failed", approval_id, "WAIT", outcome)
            return outcome

        self.store.decide_approval(approval_id, "APPROVED", principal.subject, note)
        self._audit(principal, "approval.approved", approval_id, "OK",
                    {"kind": kind, "strategy_id": approval["payload"].get("strategy_id")})
        return {"ok": True, "status": "APPROVED", "detail_fa": outcome["detail_fa"]}

    def _execute_activation(self, principal: Principal, approval_id: str,
                            payload: dict) -> dict:
        strategy_id = str(payload.get("strategy_id") or "")
        core = self.core.health()
        if not core.reachable:
            return {"ok": False, "code": "core_unreachable",
                    "error_fa": "Core در دسترس نیست؛ فعال‌سازی انجام نشد."}
        if strategy_id not in {s.id for s in core.strategies}:
            return {"ok": False, "code": "unregistered_strategy",
                    "error_fa": "استراتژی در Core ثبت نشده است."}

        snapshot, regime = self.observer.observe()
        if snapshot is None or not regime.data_ok or regime.label == "UNKNOWN":
            return {"ok": False, "code": "stale_data",
                    "error_fa": "داده بازار تازه یا معتبر نیست؛ فعال‌سازی انجام نشد."}

        last_ts, switches = self.observer.last_switch()
        gate = self.policy.activation_allowed(last_ts, switches, time.time())
        if not gate.allowed:
            return {"ok": False, "code": gate.code, "error_fa": gate.reason_fa}

        result = self.core.activate_strategy(strategy_id, approval_id)
        if not result.accepted:
            return {"ok": False, "code": "core_rejected", "error_fa": result.detail_fa}
        self.observer.record_switch()
        self._audit(principal, "strategy.activated", strategy_id, "OK",
                    {"ack": result.acknowledged_state})
        return {"ok": True, "detail_fa": result.detail_fa}

    def _execute_admin_edit(self, principal: Principal, approval_id: str,
                            payload: dict) -> dict:
        edit = payload.get("edit") or {}
        op = str(payload.get("op") or edit.get("op") or "").strip()
        # Re-check preflight and council at execution time.
        green, _snap, _land, context = self._admin_preflight()
        if not green:
            return {"ok": False, "code": "preflight_failed",
                    "error_fa": "سرزمین BlackBird سبز نیست؛ ویرایش انجام نشد."}
        verdict = council_evaluate(edit, context)
        if not verdict.get("approved"):
            return {"ok": False, "code": "council_rejected",
                    "error_fa": verdict.get("reason_fa", "شورا رد کرد.")}
        core = self.core.health()
        if not core.reachable:
            return {"ok": False, "code": "core_unreachable",
                    "error_fa": "Core در دسترس نیست؛ ویرایش انجام نشد."}
        if op == "strategy_add" or edit.get("op") == "strategy_add":
            e = edit
            result = self.core.add_strategy(
                str(e.get("name") or ""), str(e.get("kind") or "trend"),
                str(e.get("regime") or "any"),
                e.get("params") if isinstance(e.get("params"), dict) else {})
        elif op == "strategy_retire" or edit.get("op") == "strategy_retire":
            result = self.core.retire_strategy(str(edit.get("id") or ""))
        elif op == "config_change" or edit.get("op") == "config_change":
            result = self.core.change_config(str(edit.get("key") or ""),
                                            str(edit.get("value") or ""))
        else:
            return {"ok": False, "code": "unsupported_op",
                    "error_fa": "نوع ویرایش پشتیبانی نمی‌شود."}
        if not getattr(result, "ok", False):
            return {"ok": False, "code": "core_rejected",
                    "error_fa": getattr(result, "detail_fa", "Core ویرایش را نپذیرفت.")}
        self._audit(principal, "admin.edit", str(edit)[:200], "OK",
                    {"op": edit.get("op"), "result": getattr(result, "data", {})})
        return {"ok": True, "detail_fa": getattr(result, "detail_fa", "ویرایش انجام شد.")}

    # ------------------------------------------------------------- scripts
    def scripts(self) -> list[dict]:
        rows = self.store.scripts()
        for row in rows:
            row.pop("code", None)
        return rows

    def approve_script(self, principal: Principal, script_id: str, version: int) -> dict:
        gate = self.policy.can_approve(principal)
        if not gate.allowed:
            self._audit(principal, "script.approve_denied", script_id, "DENIED",
                        {"code": gate.code})
            return {"ok": False, "error_fa": gate.reason_fa, "code": gate.code}
        row = self.store.script_version(script_id, version)
        if row is None:
            return {"ok": False, "error_fa": "نسخه اسکریپت پیدا نشد.", "code": "not_found"}
        if row["created_by"] == principal.subject and principal.is_agent:
            return {"ok": False, "error_fa": "عامل نمی‌تواند کد خودش را تأیید کند.",
                    "code": "self_approval"}
        check = static_check(row["code"])
        if not check["ok"] or check["sha256"] != row["sha256"]:
            self._audit(principal, "script.approve_blocked", script_id, "DENIED",
                        {"reason": "static_check_or_hash_mismatch"})
            return {"ok": False, "error_fa": "بررسی ایستا یا هش تغییر کرده است؛ تأیید رد شد.",
                    "code": "integrity_failed"}
        if not self.store.approve_script(script_id, version, principal.subject):
            return {"ok": False, "error_fa": "این نسخه در وضعیت قابل تأیید نیست.",
                    "code": "bad_state"}
        self._audit(principal, "script.approved", f"{script_id}@{version}", "OK",
                    {"sha256": row["sha256"]})
        return {"ok": True, "detail_fa": "نسخه اسکریپت تأیید و غیرقابل تغییر شد."}

    def run_script(self, principal: Principal, script_id: str, version: int) -> dict:
        self._audit(principal, "script.run_denied", f"{script_id}@{version}", "DENIED",
                    {"reason": "no_sandbox_runner_in_v0.1"})
        return {"ok": False, "code": "execution_disabled",
                "error_fa": "اجرای اسکریپت در v0.1 پیاده‌سازی نشده است؛ هیچ کدی اجرا نشد."}

    # --------------------------------------------------------------- pause
    def set_pause(self, principal: Principal, paused: bool, reason: str = "") -> dict:
        decision = self.policy.check(principal, "set_pause")
        if not decision.allowed:
            self._audit(principal, "pause.denied", str(paused), "DENIED",
                        {"code": decision.code})
            return {"ok": False, "error_fa": decision.reason_fa, "code": decision.code}
        self.paused = bool(paused)
        self.policy.paused = self.paused
        self.store.set_value("state", {"paused": self.paused})
        self._audit(principal, "pause.changed", str(self.paused), "OK", {"reason": reason})
        text = "Guardian متوقف شد." if self.paused else "Guardian از توقف خارج شد."
        return {"ok": True, "paused": self.paused, "detail_fa": text}

    # ------------------------------------------------------------- admin api
    def admin_add_strategy(self, principal, name, kind="trend", regime="any", params=None):
        params = params if isinstance(params, dict) else {}
        decision = self.policy.check(principal, "admin_add_strategy")
        if not decision.allowed:
            self._audit(principal, "admin.add_strategy.denied", name, "DENIED",
                        {"code": decision.code})
            return {"ok": False, "error_fa": decision.reason_fa, "code": decision.code}
        status, text, payload = self._tool_admin_add_strategy(
            principal, {"name": name, "kind": kind, "regime": regime, "params": params})
        self._audit(principal, "admin.add_strategy", name, status, {"payload": payload})
        return {"status": status, "detail_fa": text, **(payload or {})}

    def admin_retire_strategy(self, principal, strategy_id):
        decision = self.policy.check(principal, "admin_retire_strategy")
        if not decision.allowed:
            self._audit(principal, "admin.retire_strategy.denied", strategy_id, "DENIED",
                        {"code": decision.code})
            return {"ok": False, "error_fa": decision.reason_fa, "code": decision.code}
        status, text, payload = self._tool_admin_retire_strategy(
            principal, {"strategy_id": strategy_id})
        self._audit(principal, "admin.retire_strategy", strategy_id, status, {"payload": payload})
        return {"status": status, "detail_fa": text, **(payload or {})}

    def admin_change_config(self, principal, key, value):
        decision = self.policy.check(principal, "admin_change_config")
        if not decision.allowed:
            self._audit(principal, "admin.change_config.denied", key, "DENIED",
                        {"code": decision.code})
            return {"ok": False, "error_fa": decision.reason_fa, "code": decision.code}
        status, text, payload = self._tool_admin_change_config(
            principal, {"key": key, "value": value})
        self._audit(principal, "admin.change_config", key, status, {"payload": payload})
        return {"status": status, "detail_fa": text, **(payload or {})}

    # plain aliases
    add_strategy = admin_add_strategy
    retire_strategy = admin_retire_strategy
    change_config = admin_change_config
