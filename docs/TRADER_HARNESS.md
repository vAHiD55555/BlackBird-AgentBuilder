# BlackBird Trader Harness (v0.1)

Direction (confirmed by owner, 2026-12-17): **BlackBird Core is the watcher /
risk manager. The AI agent is the trader.** The agent runs in its own trader
harness on a separate host, and calls BlackBird Core as an external client over
HTTP. Guardian (the supervising agent) remains in the repo for its own role.

Paper only. Nothing in this service can trade live, holds exchange keys, or
changes Core rules or risk limits.

## What it does

- Narrow authenticated Core client (`trader_harness/core_client.py`).
- Deterministic harness-side policy gate (`trader_harness/policy.py`); Core keeps
  final risk enforcement.
- Tool/API surface for an LLM agent and a mobile-friendly chat/console UI.
- Every tool call and trade intent is logged with inputs, rationale, and Core's
  response in an append-only, hash-chained sqlite audit log.
- Provider-neutral model adapter: `mock` (default), `openai_compat`,
  `workers_ai` — same pattern as `guardian/model/`.

## Core API verified live source (branch gpt-6/blackbird-continuation)

| Core endpoint | Auth | Used by harness |
| --- | --- | --- |
| `POST /gate {"phrase"}` | phrase | opens gate cookie `bb_gate` when Core URL is the public URL |
| `POST /api/auth/login {"username","password"}` | public | operator session cookie `bb_session` (Core uses `BLACKBIRD_USERS`) |
| `POST /api/auth/token {"token"}` | admin token | optional alternative session login (`BLACKBIRD_OPERATOR_TOKEN`) |
| `GET /health` | public | `status()` / health |
| `GET /api/public/status` | public | preflight |
| `GET /api/overview` | session | market, account, risk, journal, strategies, techniques, engine state |
| `GET /api/strategies` | session | strategy registry |
| `GET /api/techniques` | session | technique bank (technique IDs) |
| `GET /ops/status` | admin token / admin session | optional full ops view |
| `POST /api/cycle`, `POST /api/series`, `POST /api/strategies/*`, `POST /api/control` | session/admin | **not used** — the harness never drives Core strategies or limits |

Important: there is **no `/api/auth/password`** on this Core branch. Login is
`/api/auth/login`; there is no `scripts/add_user.py`. Core users come from the
`BLACKBIRD_USERS` env (`email:sha256(salt+password):role`), generated with
`blackbird.simple_auth.generate_user_entry`.

**Missing from Core:** an external paper trade-intent endpoint (open / close /
size / stop with accept/reject + reason), and a dedicated positions endpoint.
Today Core only runs its own internal cycle. See
[CORE_API_GAPS.md](CORE_API_GAPS.md) for the exact gap and the proposed smallest
Core-side addition (not implemented in this task, Core untouched).

The harness sends intents to the proposed path `POST /api/trader/intent`
(configurable with `BLACKBIRD_INTENT_PATH`). If Core answers 404/405 the audit
records `ENDPOINT_MISSING` and nothing is treated as accepted. No order is
invented or faked.

## Tool / API surface

Tools (LLM function-call names, also callable with `POST /api/tools/<name>`
and `{"arguments": {...}}`):

| Tool | Role | Purpose |
| --- | --- | --- |
| `status` | USER/ADMIN | Core, model, audit, pause state |
| `market_status` | USER/ADMIN | price, trend, staleness, paper account |
| `market_regime` | USER/ADMIN | advisory regime label from Core market data |
| `list_strategies` | USER/ADMIN | registered Core strategies |
| `list_techniques` | USER/ADMIN | Core technique bank |
| `trade_journal` | USER/ADMIN | Core journal tail + account |
| `last_rejections` | USER/ADMIN | last rejected intents and reasons |
| `audit_tail` | USER/ADMIN | harness audit records + chain verification |
| `submit_trade` | ADMIN | paper trade intent (open) to Core |
| `close_position` | ADMIN | paper close intent to Core |

REST endpoints:

- `GET /healthz` (public), `GET /` (mobile UI)
- `POST /api/login` → `{token, role, subject}` (Bearer token)
- `GET /api/status`, `/api/market`, `/api/regime`, `/api/strategies`,
  `/api/techniques`, `/api/journal`, `/api/rejections`, `/api/audit`
- `POST /api/chat {message, conversation_id?}`
- `POST /api/intent` (ADMIN): trade intent body
- `POST /api/pause {paused, reason}` (ADMIN)
- `POST /api/tools/<name>`

Intent body example:

```json
{
  "action": "open", "side": "buy", "symbol": "BTCUSDT",
  "size": 0.005, "entry": 100000, "stop": 99000, "target": 103000,
  "technique_id": "T4", "strategy_id": "",
  "reason": "trend pullback setup", "idempotency_key": "optional-key"
}
```

The harness always sends `paper_only: true`. There is no live flag anywhere in
the request schema.

## Fail-closed rules

| Condition | Result |
| --- | --- |
| Missing env at startup | process exits 2 with `[config]` problems |
| `HARNESS_PAPER_ONLY` not true | refused at startup and in policy |
| Core mode not `paper` | intent `REJECTED` (`LIVE_OR_UNKNOWN_MODE`) |
| Core kill switch (`account.halted`, `engine.kill_switch`) | intent `REJECTED` (`KILL_SWITCH`) |
| Stale market data (flag or older than `HARNESS_MAX_MARKET_AGE_S`) | intent `REJECTED` (`STALE_DATA`) |
| Unknown technique/strategy, bad stop/target, size/risk above harness bounds | `REJECTED` before Core |
| Harness paused | `REJECTED` (`HARNESS_PAUSED`) |
| Audit write failure | state-changing action `DENIED` |
| Core unreachable / 5xx / timeout | `UNCERTAIN`, no retry, no assumed success |
| Core endpoint missing (404/405) | `ENDPOINT_MISSING` |
| Model unavailable / bad output | `WAIT`, no tool, no state change |
| Duplicate `idempotency_key` | stored result returned, Core not called again |

## Environment variables

Copy `.env.harness.example` to the host's secret/env panel. Examples only:

| Name | Example | Notes |
| --- | --- | --- |
| `HARNESS_SECRET` | 48 random chars | signs login tokens; 32+ required |
| `HARNESS_USERS` | `owner@example.com:scrypt$...:ADMIN` | generate with `python3 scripts/make_harness_token.py --user owner@example.com --role ADMIN` |
| `BLACKBIRD_CORE_URL` | `https://blackbird.loc.cc` | public URL (through gate) or direct internal URL |
| `BLACKBIRD_OPERATOR_USERNAME` | `trader-harness@blackbird.local` | low-privilege Core user (`user` role in Core `BLACKBIRD_USERS`) |
| `BLACKBIRD_OPERATOR_PASSWORD` | `change-me-long` | never committed |
| `BLACKBIRD_OPERATOR_TOKEN` | empty | optional alternative to user/password; creates admin Core session |
| `BLACKBIRD_ADMIN_TOKEN` | empty | optional, only for read-only `/ops/status` |
| `BLACKBIRD_GATE_PHRASE` | empty or gate phrase | needed when `BLACKBIRD_CORE_URL` is the public gated URL |
| `BLACKBIRD_INTENT_PATH` | `/api/trader/intent` | proposed Core endpoint; see gaps doc |
| `BLACKBIRD_CORE_TIMEOUT_S` | `8` | Core request timeout |
| `HARNESS_MODEL_PROVIDER` | `mock` | `mock` \| `openai_compat` \| `workers_ai` |
| `HARNESS_MODEL_ID` | empty | required for openai_compat/workers_ai |
| `HARNESS_OPENAI_BASE_URL` / `HARNESS_OPENAI_API_KEY` | empty | for openai_compat |
| `CLOUDFLARE_ACCOUNT_ID` / `CLOUDFLARE_API_TOKEN` | empty | for workers_ai |
| `HARNESS_PAPER_ONLY` | `true` | must stay true |
| `HARNESS_ALLOW_ORDERS` | `true` | set `false` to run read-only observation |
| `HARNESS_MAX_NOTIONAL` | `1000` | harness-side cap per order (USDT) |
| `HARNESS_MAX_RISK` | `50` | harness-side cap `size * |entry-stop|` |
| `HARNESS_ALLOWED_SYMBOLS` | `BTCUSDT` | comma separated |
| `HARNESS_MAX_MARKET_AGE_S` | `180` | stale-data threshold |
| `HARNESS_DATA_DIR` | `var/harness` | persistent dir; sqlite lives here |
| `HARNESS_HOST` | `0.0.0.0` | bind address |
| `HARNESS_PORT` | `8090` | `PORT` and `SERVER_PORT` are also read |

### Creating the low-privilege Core user (Core side)

Core has **no** `scripts/add_user.py`; users come from `BLACKBIRD_USERS`. On the
Core host run:

```bash
python3 - <<'PY'
from blackbird.simple_auth import generate_user_entry
print(generate_user_entry("trader-harness@blackbird.local", "CHANGE_ME_LONG", "user"))
PY
```

Then append that line to Core's `BLACKBIRD_USERS` env (comma separated with the
existing users). Use the same username/password for
`BLACKBIRD_OPERATOR_USERNAME` / `BLACKBIRD_OPERATOR_PASSWORD` on the harness.
Keep `BLACKBIRD_USERS_SALT` identical on Core (default `blackbird-salt-v1`).

## Run locally

```bash
python3 -m unittest tests.test_trader_harness        # 31 tests, no network
python3 -m unittest discover -s tests -t .           # full suite (Guardian + harness)
```

```bash
cp .env.harness.example .env.harness                 # fill values
set -a; . ./.env.harness; set +a
python3 -m trader_harness                            # http://127.0.0.1:8090
# health: curl http://127.0.0.1:8090/healthz
```

Docker: `docker build -t blackbird-trader-harness .` then run with `-p 8090:8090
-v harness-data:/data` and the env vars above. Persist `/data`.

One process on a bot/PaaS host: start command `python -m trader_harness`;
the host port is read from `HARNESS_PORT`, then `PORT`, then `SERVER_PORT`.

## Security model

- USER is read-only + chat. ADMIN can submit paper intents and pause.
- The agent cannot bypass the policy gate or Core limits; the model output is
  untrusted and only named tools with validated arguments are accepted.
- No exchange keys or withdrawal credentials exist in this service.
- No shell execution, no file access from tools, no Core admin/limit endpoints.
- Secrets are read from env only; logs contain no tokens or bodies.

## Not verified yet

- Live Core round trip (no deployment, no real credentials used here).
- Core's paper order endpoint does not exist yet; acceptance/rejection is tested
  against a local stub implementing the proposed contract.
- No live model call (mock provider used).
- No real host deployment or TLS proxy.
