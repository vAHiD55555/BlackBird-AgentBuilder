# Core API gaps for the Trader Harness

Checked against `vAHiD55555/BlackBird-VerdRoid`, branch
`gpt-6/blackbird-continuation` (2026-12-17). Core was not modified.

## What Core actually has

- `POST /api/auth/login {username,password}` — simple user login from
  `BLACKBIRD_USERS`; sets `bb_session`. No `/api/auth/password` endpoint.
- `POST /api/auth/token {token}` — admin token login.
- `GET /health`, `/api/public/status` — public.
- `GET /api/overview` — session; market, account (qty/entry/cash/halted),
  risk, journal tail, strategies, techniques, engine state, `provenance.mode`.
- `GET /api/strategies`, `GET /api/techniques` — session.
- `GET /ops/status` — admin token or admin session.
- `POST /api/cycle`, `POST /api/series` — run Core's own internal paper cycle.
- `POST /api/strategies/add|retire|activate` — session (no operator order API).
- `POST /api/control {action: halt|resume}` — admin kill switch.
- Public URL sits behind the AngryBird gate (`POST /gate` → `bb_gate` cookie).

## Missing for the external trader harness

1. **External paper trade-intent endpoint.** Core has no way for an external
   authenticated client to submit an open/close/size/stop intent and receive an
   accept/reject decision. Core only trades through its own cycle.
2. **Dedicated positions endpoint.** Positions exist inside the engine state
   (`account.qty`, `account.entry`), but there is no `GET /api/positions`.
3. **Operator-scoped role check.** `/api/strategies/activate` is open to any
   logged-in session; the harness does not call it, but a dedicated operator
   permission for trade intents is safer.

The harness implements the client side for (1) at the proposed path
`BLACKBIRD_INTENT_PATH` (default `POST /api/trader/intent`). When Core returns
404/405, the harness records `ENDPOINT_MISSING`, does not fake acceptance, and
stops. Read-only functions work against the current Core today.

## Proposed smallest Core-side addition (separate, not implemented)

Add one handler in `blackbird/server.py`, after Core's own session check, that
routes the intent through the existing paper broker, risk limits and kill
switch. Suggested contract:

```
POST /api/trader/intent
Auth: bb_session (Core simple user or admin) + optional gate cookie
Request:
{
  "idempotency_key": "string (required, unique per intent)",
  "paper_only": true,
  "action": "open" | "close",
  "side": "buy" | "sell",
  "symbol": "BTCUSDT",
  "size": 0.005,
  "entry": 100000,          // optional reference/limit price
  "stop": 99000,            // required for open
  "target": 103000,         // optional
  "technique_id": "T4",     // from Core technique bank
  "strategy_id": "",        // optional registered strategy id
  "reason": "text"
}
Accepted (200):
{"ok": true, "accepted": true, "order_id": "...", "message": "..."}
Rejected (200 or 4xx):
{"ok": false, "accepted": false, "code": "RISK_LIMIT|KILL_SWITCH|STALE_DATA|...", "reason": "..."}
```

Core-side requirements for this endpoint:

- Refuse when `BLACKBIRD_MODE != paper` or kill switch/halt is active.
- Enforce all Core risk limits, freshness, symbol allowlist and duplicate
  `idempotency_key` (no double execution).
- Use the same paper broker / journal / audit path as Core's internal cycle.
- Never accept a live flag; paper only.
- Return 404/405 while unimplemented (current behaviour) so the harness fails
  closed.

No Core change is included here; this is a proposal for a separate small commit
after owner approval.
