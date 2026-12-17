"""Trader Harness orchestrator: tools, policy gate, Core calls, audit."""

from __future__ import annotations

import json
import time
import uuid

from .auth import Principal
from .config import Settings
from .contracts import AuditUnavailable, ModelRequest, ModelUnavailable
from .model.base import build_messages
from .policy import normalize_intent, validate_intent
from .store import Store

TOOLS: list[dict] = [
    {"name": "status", "description_fa": "وضعیت کلی Core، مدل، ممیزی و توقف هارنس",
     "arguments": {}},
    {"name": "market_status", "description_fa": "قیمت، روند، کهنگی داده و حساب کاغذی از Core",
     "arguments": {}},
    {"name": "market_regime", "description_fa": "رژیم بازار (تحلیلی، از داده Core)",
     "arguments": {}},
    {"name": "list_strategies", "description_fa": "فهرست استراتژی‌های ثبت‌شده در Core",
     "arguments": {}},
    {"name": "list_techniques", "description_fa": "بانک تکنیک‌های مجاز Core",
     "arguments": {}},
    {"name": "trade_journal", "description_fa": "ژورنال معاملات کاغذی Core",
     "arguments": {"limit": "int (optional)"}},
    {"name": "last_rejections", "description_fa": "آخرین سفارش‌های ردشده و دلیل رد",
     "arguments": {"limit": "int (optional)"}},
    {"name": "audit_tail", "description_fa": "آخرین رویدادهای ممیزی هارنس",
     "arguments": {"limit": "int (optional)"}},
    {"name": "submit_trade", "description_fa": "ارسال قصد معامله کاغذی (open) به Core",
     "arguments": {
         "symbol": "str", "side": "buy|sell", "action": "open", "size": "float",
         "entry": "float (optional)", "stop": "float", "target": "float (optional)",
         "technique_id": "str (from Core bank)", "strategy_id": "str (optional)",
         "reason": "str", "idempotency_key": "str (optional)"}},
    {"name": "close_position", "description_fa": "ارسال درخواست بستن پوزیشن کاغذی به Core",
     "arguments": {"symbol": "str", "size": "float (optional)", "reason": "str"}},
]

READ_TOOLS = {
    "status", "market_status", "market_regime", "list_strategies",
    "list_techniques", "trade_journal", "last_rejections", "audit_tail",
}
WRITE_TOOLS = {"submit_trade", "close_position"}


class TraderHarness:
    def __init__(self, settings: Settings, store: Store, core, model) -> None:
        self.settings = settings
        self.store = store
        self.core = core
        self.model = model

    # ------------------------------------------------------------- audit
    def _audit(self, principal: Principal, action: str, target: str, status: str,
               details: dict | None = None) -> bool:
        try:
            self.store.append(principal.subject, principal.role, action, target, status, details or {})
            return True
        except AuditUnavailable:
            return False

    # ------------------------------------------------------------- state
    def paused(self) -> bool:
        return bool(self.store.get_value("pause", {"paused": False}).get("paused"))

    def set_pause(self, principal: Principal, paused: bool, reason: str = "") -> dict:
        if not principal.is_admin:
            self._audit(principal, "pause.denied", "harness", "DENIED", {"reason": reason})
            return {"ok": False, "error_fa": "فقط ADMIN می‌تواند توقف را تغییر دهد."}
        if not self._audit(principal, "pause.set", "harness", "OK",
                           {"paused": bool(paused), "reason": reason}):
            return {"ok": False, "error_fa": "ممیزی در دسترس نیست؛ تغییر انجام نشد."}
        self.store.set_value("pause", {"paused": bool(paused), "reason": reason,
                                       "by": principal.subject, "ts": time.time()})
        return {"ok": True, "paused": bool(paused),
                "detail_fa": "هارنس متوقف شد." if paused else "هارنس فعال شد."}

    # ------------------------------------------------------------- reads
    def _overview(self) -> tuple[dict, dict]:
        res = self.core.overview()
        if res.get("ok"):
            data = res.get("data") or {}
            return data, {"ok": True}
        return {}, {"ok": False, "error": res.get("error", "unavailable"),
                    "detail_fa": res.get("detail_fa", "Core در دسترس نیست.")}

    def _techniques(self, overview: dict | None = None) -> list[dict]:
        res = self.core.techniques()
        if res.get("ok"):
            items = (res.get("data") or {}).get("techniques")
            if isinstance(items, list):
                return [i for i in items if isinstance(i, dict)]
        if overview:
            items = ((overview.get("sections") or {}).get("techniques") or {}).get("items")
            if isinstance(items, list):
                return [i for i in items if isinstance(i, dict)]
        return []

    def _strategies(self, overview: dict | None = None) -> list[dict]:
        res = self.core.strategies()
        if res.get("ok"):
            data = res.get("data") or {}
            items = data.get("strategies") if isinstance(data, dict) else data
            if isinstance(items, list):
                return [i for i in items if isinstance(i, dict)]
        if overview:
            items = overview.get("strategies")
            if isinstance(items, dict):
                items = items.get("strategies")
            if isinstance(items, list):
                return [i for i in items if isinstance(i, dict)]
        return []

    def market_status(self, principal: Principal) -> dict:
        health = self.core.health()
        overview, ov_err = self._overview()
        if not overview:
            return {"ok": False, "error_fa": ov_err.get("detail_fa", "Core در دسترس نیست."),
                    "health": health.get("data") if health.get("ok") else None}
        market = overview.get("market") or {}
        account = overview.get("account") or {}
        engine = overview.get("engine") or {}
        provenance = overview.get("provenance") or {}
        return {
            "ok": True,
            "market": market,
            "account": {k: account.get(k) for k in (
                "equity", "peak", "cash", "qty", "entry", "realized_pnl",
                "trades", "wins", "halted", "source") if k in account},
            "engine": {k: engine.get(k) for k in (
                "available", "fresh", "age_seconds", "feed", "mode", "kill_switch") if k in engine},
            "mode": provenance.get("mode"),
            "health": health.get("data") if health.get("ok") else None,
        }

    def market_regime(self, principal: Principal) -> dict:
        overview, ov_err = self._overview()
        if not overview:
            return {"ok": False, "regime": "UNKNOWN", "confidence": 0.0,
                    "error_fa": ov_err.get("detail_fa", "Core در دسترس نیست.")}
        market = overview.get("market") or {}
        stale = bool(market.get("stale"))
        trend = str(market.get("trend") or "").strip().lower()
        if stale or not trend:
            label, confidence, reason = "UNKNOWN", 0.0, "داده بازار کهنه یا روند نامشخص است؛ WAIT."
        elif trend in ("up", "bull", "bullish", "trend_up"):
            label, confidence, reason = "TREND_UP", 0.7, "روند داده Core صعودی است."
        elif trend in ("down", "bear", "bearish", "trend_down"):
            label, confidence, reason = "TREND_DOWN", 0.7, "روند داده Core نزولی است."
        elif trend in ("range", "side", "flat", "sideways"):
            label, confidence, reason = "RANGE", 0.6, "بازار در محدوده است."
        else:
            label, confidence, reason = "UNKNOWN", 0.2, f"برچسب روند «{trend}» شناخته نشد؛ WAIT."
        return {"ok": True, "regime": label, "confidence": confidence, "reason_fa": reason,
                "advisory_only": True, "market": market}

    def status(self, principal: Principal) -> dict:
        health = self.core.health()
        overview, ov_err = self._overview()
        model_ok, model_detail = self.model.health()
        audit_ok, audit_detail = self.store.verify_audit()
        return {
            "ok": True,
            "harness": {"paused": self.paused(), "paper_only": self.settings.paper_only,
                        "allow_orders": self.settings.allow_orders, "version": "0.1.0"},
            "core": {
                "reachable": bool(health.get("ok")),
                "health": health.get("data") if health.get("ok") else None,
                "overview_ok": bool(overview),
                "detail_fa": ov_err.get("detail_fa", "") if not overview else "",
                "mode": (overview.get("provenance") or {}).get("mode") if overview else None,
                "halted": (overview.get("account") or {}).get("halted") if overview else None,
            },
            "model": {"provider": self.model.name, "usable": model_ok, "detail": model_detail},
            "audit": {"ok": audit_ok, "detail": audit_detail},
        }

    def trade_journal(self, principal: Principal, limit: int = 20) -> dict:
        overview, ov_err = self._overview()
        if not overview:
            return {"ok": False, "error_fa": ov_err.get("detail_fa", "Core در دسترس نیست.")}
        journal = overview.get("journal") or {}
        recent = journal.get("recent") or []
        if isinstance(recent, list):
            recent = recent[-max(1, min(int(limit or 20), 100)):]
        return {"ok": True, "journal": {"entries": journal.get("entries"),
                                        "ok": journal.get("ok"), "recent": recent,
                                        "source": journal.get("source")},
                "account": overview.get("account") or {}}

    def last_rejections(self, principal: Principal, limit: int = 20) -> dict:
        limit = max(1, min(int(limit or 20), 100))
        rows = [r for r in self.store.list_intents(limit=100)
                if r.get("decision") != "ACCEPTED"][:limit]
        return {"ok": True, "rejections": [
            {"id": r["id"], "ts": r["ts"], "action": r["action"], "decision": r["decision"],
             "detail_fa": r["detail_fa"], "core_http": r["core_http"],
             "payload": r["payload"], "core_body": r["core_body"]}
            for r in rows]}

    def audit_tail(self, principal: Principal, limit: int = 20) -> dict:
        ok, detail = self.store.verify_audit()
        return {"ok": True, "verified": ok, "detail": detail,
                "records": self.store.audit_tail(limit)}

    # ------------------------------------------------------------ writes
    def submit_trade(self, principal: Principal, raw: dict) -> dict:
        if not principal.is_admin:
            self._audit(principal, "trade.intent.denied", str(raw.get("symbol") or ""),
                        "DENIED", {"reason": "role", "role": principal.role})
            return {"ok": False, "status": "DENIED",
                    "error_fa": "فقط ADMIN می‌تواند سفارش کاغذی بفرستد."}
        key = str(raw.get("idempotency_key") or "").strip() or uuid.uuid4().hex
        existing = self.store.get_intent_by_key(key)
        if existing:
            return {"ok": existing["decision"] == "ACCEPTED", "status": existing["decision"],
                    "detail_fa": existing["detail_fa"], "intent_id": existing["id"],
                    "order_id": existing["order_id"], "duplicate": True,
                    "core": existing["core_body"]}

        intent = normalize_intent(raw, idempotency_key=key)
        overview, _ = self._overview()
        techniques = self._techniques(overview)
        strategies = self._strategies(overview)
        allowed, code, detail = validate_intent(
            intent, settings=self.settings, overview=overview,
            techniques=techniques, strategies=strategies, paused=self.paused(),
        )
        if not allowed:
            record = self.store.record_intent(
                actor=principal.subject, idempotency_key=key, action=intent["action"],
                payload=intent, decision="REJECTED", detail_fa=detail,
                core_body={"code": code, "stage": "harness_policy"},
            )
            self._audit(principal, "trade.intent", intent["symbol"], "REJECTED",
                        {"code": code, "detail_fa": detail, "intent": intent,
                         "intent_id": record.get("id")})
            return {"ok": False, "status": "REJECTED", "code": code,
                    "detail_fa": detail, "intent_id": record.get("id")}

        if not self._audit(principal, "trade.intent.submit", intent["symbol"], "SENT",
                           {"intent": intent}):
            return {"ok": False, "status": "DENIED",
                    "error_fa": "ممیزی در دسترس نیست؛ سفارش ارسال نشد."}

        outcome = self.core.submit_intent(intent)
        record = self.store.record_intent(
            actor=principal.subject, idempotency_key=key, action=intent["action"],
            payload=intent, decision=outcome.status, detail_fa=outcome.detail_fa,
            core_http=outcome.core_http, core_body=outcome.core_body,
            order_id=outcome.order_id,
        )
        self._audit(principal, "trade.intent.result", intent["symbol"], outcome.status,
                    {"intent_id": record.get("id"), "core_http": outcome.core_http,
                     "order_id": outcome.order_id, "detail_fa": outcome.detail_fa,
                     "core_body": outcome.core_body})
        return {"ok": outcome.status == "ACCEPTED", "status": outcome.status,
                "detail_fa": outcome.detail_fa, "intent_id": record.get("id"),
                "order_id": outcome.order_id, "core": outcome.core_body}

    def close_position(self, principal: Principal, args: dict) -> dict:
        symbol = str(args.get("symbol") or "").strip().upper()
        overview, _ = self._overview()
        account = overview.get("account") or {}
        side = str(args.get("side") or "").strip().lower()
        if side not in ("buy", "sell"):
            try:
                qty = float(account.get("qty") or 0)
            except (TypeError, ValueError):
                qty = 0.0
            side = "sell" if qty >= 0 else "buy"
        size = args.get("size")
        if size in (None, "", 0):
            try:
                size = abs(float(account.get("qty") or 0))
            except (TypeError, ValueError):
                size = 0
        raw = {
            "action": "close", "side": side, "symbol": symbol, "size": size,
            "entry": args.get("entry"), "technique_id": args.get("technique_id") or "CLOSE",
            "strategy_id": args.get("strategy_id") or "",
            "reason": args.get("reason") or "close position request",
            "idempotency_key": args.get("idempotency_key"),
        }
        return self.submit_trade(principal, raw)

    # -------------------------------------------------------------- tools
    def call_tool(self, principal: Principal, name: str, arguments: dict | None = None) -> dict:
        args = arguments if isinstance(arguments, dict) else {}
        name = str(name or "").strip()
        if name not in READ_TOOLS and name not in WRITE_TOOLS:
            self._audit(principal, "tool.unknown", name[:80], "DENIED", {"arguments": args})
            return {"ok": False, "error_fa": f"ابزار «{name}» مجاز نیست."}
        if name in WRITE_TOOLS and not principal.is_admin:
            self._audit(principal, "tool." + name, str(args.get("symbol") or ""), "DENIED",
                        {"reason": "role", "role": principal.role})
            return {"ok": False, "status": "DENIED",
                    "error_fa": "فقط ADMIN می‌تواند سفارش بفرستد."}

        if name == "status":
            result = self.status(principal)
        elif name == "market_status":
            result = self.market_status(principal)
        elif name == "market_regime":
            result = self.market_regime(principal)
        elif name == "list_strategies":
            overview, _ = self._overview()
            result = {"ok": True, "strategies": self._strategies(overview)}
        elif name == "list_techniques":
            overview, _ = self._overview()
            result = {"ok": True, "techniques": self._techniques(overview)}
        elif name == "trade_journal":
            result = self.trade_journal(principal, int(args.get("limit") or 20))
        elif name == "last_rejections":
            result = self.last_rejections(principal, int(args.get("limit") or 20))
        elif name == "audit_tail":
            result = self.audit_tail(principal, int(args.get("limit") or 20))
        elif name == "submit_trade":
            result = self.submit_trade(principal, args)
        else:  # close_position
            result = self.close_position(principal, args)

        if name in READ_TOOLS:
            self._audit(principal, "tool." + name, str(args.get("symbol") or "core"),
                        "OK" if result.get("ok") else "WAIT",
                        {"arguments": args, "ok": bool(result.get("ok"))})
        return result

    # --------------------------------------------------------------- chat
    def _facts(self) -> str:
        overview, _ = self._overview()
        health = self.core.health()
        facts = {
            "paused": self.paused(),
            "paper_only": self.settings.paper_only,
            "allow_orders": self.settings.allow_orders,
            "core_health": health.get("data") if health.get("ok") else {"ok": False},
            "mode": (overview.get("provenance") or {}).get("mode") if overview else None,
            "market": overview.get("market") if overview else None,
            "account": overview.get("account") if overview else None,
        }
        return json.dumps(facts, ensure_ascii=False)[:3000]

    def chat(self, principal: Principal, text: str, conversation_id: str | None = None) -> dict:
        conversation_id = conversation_id or uuid.uuid4().hex
        text = (text or "").strip()
        if not text:
            return {"ok": True, "reply": "پیام خالی است.", "status": "WAIT",
                    "conversation_id": conversation_id}
        if len(text) > 4000:
            return {"ok": True, "reply": "پیام بیش از حد بلند است.", "status": "DENIED",
                    "conversation_id": conversation_id}
        if not self._audit(principal, "chat.request", conversation_id, "OK",
                           {"chars": len(text)}):
            return {"ok": False, "reply": "ممیزی در دسترس نیست؛ عملیات متوقف شد.",
                    "status": "WAIT", "conversation_id": conversation_id}
        self.store.add_message(conversation_id, principal.subject, "user", text)

        usable, model_detail = self.model.health()
        if not usable:
            self._audit(principal, "model.unavailable", self.model.name, "WAIT",
                        {"detail": model_detail})
            reply = "مدل زبانی در دسترس نیست. فقط وضعیت مستقیم: " + self._facts()
            return {"ok": True, "reply": reply, "status": "WAIT",
                    "conversation_id": conversation_id}

        request = ModelRequest(
            messages=build_messages(text, self._facts(), TOOLS),
            tools=TOOLS,
            timeout_s=self.settings.model_timeout_s,
            max_retries=self.settings.model_max_retries,
        )
        try:
            response = self.model.generate(request)
        except ModelUnavailable as exc:
            self._audit(principal, "model.failed", self.model.name, "WAIT", {"error": str(exc)})
            return {"ok": True, "reply": "مدل پاسخ نداد؛ WAIT. " + self._facts(),
                    "status": "WAIT", "conversation_id": conversation_id}

        result = None
        status = "OK"
        if response.tool_call is not None:
            result = self.call_tool(principal, response.tool_call.name,
                                    response.tool_call.arguments)
            status = str(result.get("status") or ("OK" if result.get("ok") else "WAIT"))
        reply = response.text or "انجام شد."
        self.store.add_message(conversation_id, principal.subject, "assistant", reply)
        self._audit(principal, "chat.reply", conversation_id, status,
                    {"tool": response.tool_call.name if response.tool_call else None,
                     "provider": response.provider})
        out = {"ok": True, "reply": reply, "status": status,
               "conversation_id": conversation_id}
        if result is not None:
            out["tool"] = response.tool_call.name
            out["tool_result"] = result
        return out
