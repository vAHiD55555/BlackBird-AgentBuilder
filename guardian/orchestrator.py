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
from .model.base import build_messages
from .monitor import parse_monitor_targets, run_probes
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
    {"name": "run_monitoring", "description_fa": "بررسی passive مقصدهای مانیتورینگ پیکربندی‌شده (فقط نشانی‌های تنظیمات)",
     "arguments": {}},
]

TOOL_NAMES = {tool["name"] for tool in TOOLS}

TOOL_OPERATIONS = {
    "status": "read_status",
    "market_regime": "read_market",
    "list_strategies": "read_strategies",
    "audit_tail": "read_audit",
    "request_activation": "request_activation",
    "propose_script": "propose_script",
    "run_monitoring": "run_monitoring",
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
        monitor_transport=None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.core = core
        self.model = model
        self.monitor_transport = monitor_transport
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
            "monitoring": {"configured_targets": len(parse_monitor_targets(self.settings.monitor_targets)),
                           "timeout_s": self.settings.monitor_timeout_s},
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

    def _tool_run_monitoring(self, principal: Principal, args: dict):
        # Model-supplied arguments never choose targets: only the
        # deployment-configured GUARDIAN_MONITOR_TARGETS are probed.
        report = run_probes(self.settings.monitor_targets,
                            timeout_s=self.settings.monitor_timeout_s,
                            transport=self.monitor_transport)
        payload = report.to_dict()
        if not report.results:
            return "WAIT", "هیچ مقصد مانیتورینگی پیکربندی نشده است.", payload
        text = (f"مانیتورینگ: {report.healthy_count}/{len(report.results)} مقصد سالم، "
                f"{report.reachable_count} مقصد در دسترس.")
        return ("OK" if report.ok else "WAIT"), text, payload

    def run_monitoring(self, principal: Principal) -> dict:
        """Run configured passive probes for the API. Audited, fail-closed."""
        decision = self.policy.check(principal, "run_monitoring")
        if not decision.allowed:
            self._audit(principal, "monitor.denied", "configured_targets", "DENIED",
                        {"code": decision.code})
            return {"ok": False, "code": decision.code, "error_fa": decision.reason_fa}
        _status, _text, payload = self._tool_run_monitoring(principal, {})
        ok = bool(payload.get("ok"))
        self._audit(principal, "monitor.run", "configured_targets",
                    "OK" if ok else "WAIT",
                    {"configured_targets": payload.get("configured_targets", 0),
                     "reachable_targets": payload.get("reachable_targets", 0),
                     "healthy_targets": payload.get("healthy_targets", 0)})
        if ok:
            code = "ok"
        elif payload.get("configured_targets", 0) == 0:
            code = "no_targets_configured"
        else:
            code = "target_unhealthy"
        return {"ok": ok, "code": code, "report": payload}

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
