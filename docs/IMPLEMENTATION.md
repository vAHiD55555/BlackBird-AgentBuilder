# Implementation Report — Guardian v0.1 (first vertical slice)

Date: 2026-12-14. Status: **implemented and tested locally**. Not deployed.
Not connected to a live Core instance. No live inference call was made.

## What exists now

| Area | State | Evidence |
| --- | --- | --- |
| Provider-neutral contracts | done | `guardian/contracts.py` |
| Model adapter + mock provider | done | `guardian/model/`, `tests/test_adapters.py` |
| Cloudflare Workers AI adapter | code only, optional | `guardian/model/workers_ai.py` |
| OpenAI-compatible/self-hosted adapter | code only | `guardian/model/openai_compat.py` |
| Policy engine (roles, pause, cooldown, approvals) | done | `guardian/policy.py`, `tests/test_policy.py` |
| USER/ADMIN auth, agent identity | done | `guardian/auth.py`, `tests/test_auth.py` |
| Append-only hash-chained audit | done | `guardian/store.py`, `tests/test_store.py` |
| Deterministic regime classifier | done | `guardian/regime.py`, `tests/test_regime.py` |
| Strategy selector (registered IDs only) | done | `guardian/strategies.py` |
| Core HTTP adapter | done, unverified against a live Core | `guardian/core/http_core.py` |
| Script proposal + static checks + approval | done; execution disabled | `guardian/scripts_guard.py`, `docs/SECURITY.md` |
| Persian chat UI + API | done | `guardian/api.py`, `guardian/static/index.html` |
| Passive security checks | done | `guardian/security/passive.py`, `tests/test_adapters.py` |
| Independent monitoring probes | not built | next milestone |
| Active security testing | not built | needs allowlist + human approval design |

## Test evidence

Command: `python3 -m unittest discover -s tests -t .`

Result: 110 tests, all pass, no network, no keys.

## BlackBird Core integration (from real code, not from old summaries)

Inspected `vAHiD55555/BlackBird-VerdRoid` (master, stdlib `http.server`).

- `GET /health`, `/healthz` — public. Returns `status`, `feed_stale`,
  `feed_last_tick_at`, `feed_last_error`.
- `GET /ops/status` — needs `X-Admin-Token` or an Admin session. Returns
  `bird` (snapshot incl. market price/timestamp), `bank` (strategy registry)
  and `engine` (live engine feed state: price, feed, tick time, stale flag).
- `POST /api/auth/password` `{"username", "password"}` — returns a `bb_session`
  cookie for the JSON API. Guardian uses its own local Core account with the
  lowest role (`user`), created with Core's `scripts/add_user.py`. The admin
  token is used only for the read-only `GET /ops/status` call.
- `POST /api/strategies/activate` `{"id": sid}` — needs a session; calls
  `BANK.activate(sid)`, answers `{"ok": bool}`. There is **no** idempotency key
  in Core, so Guardian keeps its own. On 401 (definite rejection) Guardian
  logs in again once and resends; any other error is reported as uncertain.
- `POST /api/control` `{"action": "halt"}` — Core kill switch.

Guardian uses only these. It never writes the Core database and never runs Core
code. Activation is re-verified by reading the strategy status back; an
acknowledgement alone is not treated as success.

Paper mode: Core enforces its own configuration. Guardian adds
`GUARDIAN_PAPER_ONLY`, which must stay `true`, and sends no live-mode flag at all.

## Permission matrix

| Operation | USER | ADMIN | BLACKBIRD_OPERATOR |
| --- | --- | --- | --- |
| chat, status, market, strategies, audit | yes | yes | yes |
| run_diagnostic | no | yes | yes |
| request_activation | no | yes (still needs approval) | yes (creates approval) |
| approve/reject request | no | yes | no |
| propose_script | no | yes | yes |
| approve_script | no | yes | no |
| run_script | no | no (disabled in v0.1) | no |
| pause / resume | no | yes | no |
| change roles, limits, secrets, Core code | no | no (owner action only) | no |

Rules enforced in code, with tests:

- Unknown operation = denied (default deny).
- Agent cannot approve its own proposal or request, cannot pause, cannot change roles.
- Paused Guardian blocks every state-changing operation.
- Cooldown and hourly switch limit apply before any activation.
- Duplicate approval execution is blocked by a one-shot claim.
- Audit write failure aborts the request (fail closed).

## API

All JSON. Auth: `Authorization: Bearer <token>` from `POST /api/login`.

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/healthz` | public liveness, no secrets |
| POST | `/api/login` | username + password, rate limited |
| POST | `/api/chat` | `{message, conversation_id?}` |
| GET | `/api/status` | full operational view |
| GET | `/api/market/regime` | regime + suggested registered strategy |
| GET | `/api/strategies` | Core registry as read by Guardian |
| GET | `/api/approvals` | pending approvals (ADMIN sees requester) |
| POST | `/api/approvals/decide` | ADMIN only |
| GET | `/api/audit` | tail + chain verification |
| GET | `/api/scripts` | proposals without code bodies |
| POST | `/api/scripts/approve` | ADMIN only |
| POST | `/api/scripts/run` | always refused in v0.1 |
| POST | `/api/pause` | ADMIN only |

## Fail-closed behavior (implemented)

| Condition | Result |
| --- | --- |
| Model provider unhealthy or output invalid | `WAIT`, no tool, no state change |
| Audit store write fails | request refused |
| Core unreachable | `WAIT`, no activation |
| Market data stale / too few points | `WAIT` |
| Regime UNKNOWN or confidence below threshold | `WAIT` |
| Core rejects or does not confirm activation | reported as failure, no retry |
| Duplicate approval execution | refused by one-shot key |

## Known limitations

1. Not deployed anywhere; no host, no Cloudflare account, no live model call.
2. Core adapter is written from source inspection, not from a live round trip.
3. No sandbox executor: approved scripts cannot run at all (deliberate).
4. Chat history is stored but the model receives only the current status context,
   not the earlier turns (bounded prompt).
5. In-memory rate limiting resets on restart; no shared limiter across replicas.
6. SQLite state is a single file: one process, or one writer at a time.
7. Single-owner model: no user management UI, users come from `GUARDIAN_USERS`.
8. The HTTP server is stdlib `ThreadingHTTPServer`. It must sit behind a TLS
   reverse proxy for any public deployment.

## Next milestone (recommended order)

1. Live Core round trip against a paper Core instance; record responses.
2. Independent monitoring probes (external uptime checks) with two locations.
3. Sandbox runner for approved scripts (isolated process, no network, limits).
4. Cloudflare-first deployment experiment, only after eligibility is confirmed.
