# Architecture

## Logical components
1. **Chat/API service** — authenticated mobile-friendly conversation interface.
2. **LLM adapter** — provider-neutral interface for chat, analysis, tool planning, and script drafting.
3. **Guardian orchestrator** — task queue, policy checks, workflow state, retries, and scheduling.
4. **Market observer** — consumes timestamped market data and BlackBird metrics.
5. **Regime classifier** — deterministic features plus optional model-assisted interpretation; outputs schema-validated regime/confidence/evidence.
6. **Strategy registry/selector** — selects only existing strategy IDs from the BlackBird allowlist.
7. **Policy engine** — enforces role, operation allowlist, parameter bounds, approvals, cooldowns, and kill switch.
8. **BlackBird adapter** — narrow authenticated API to Core; no direct database mutation or shell access.
9. **Script registry and proposal workflow** — approved immutable script versions and unapproved proposals kept separate.
10. **Sandbox adapter** — optional Wasmer/Wasm or equivalent isolated environment for static checks and tests.
11. **Audit/event store** — append-only action records and operational state.
12. **Notifier** — in-app messages and optional user-approved notification channels.

## Deployment shape
Start as one small Python service with modular packages and a background worker in the same deployment, provided the host supports persistent processes. Keep the web/chat API and worker separable so they can be split later. Use an external durable database if the host filesystem is ephemeral; do not assume local disk persists across redeploys.

## Request flow
Owner chat -> authenticated API -> LLM produces a structured tool proposal -> orchestrator validates schema -> policy engine checks authorization -> tool adapter executes read-only or approved operation -> result is summarized to owner -> audit event is appended.

## Strategy activation flow
Market data -> freshness/quality gate -> regime classification -> candidate strategy lookup -> deterministic risk gate -> cooldown and conflict check -> operator authorization -> paper-only Core command -> verify Core acknowledgement/state -> audit event and user report.

The LLM may recommend a strategy but cannot bypass the deterministic gates. Strategy activation must be a typed command with a registered strategy ID, allowed symbol set, paper mode, and bounded parameters.

## Script proposal flow
Task cannot be completed with approved tools -> Guardian writes proposal in a non-executable location -> static analysis and sandbox tests -> report diff, purpose, dependencies, permissions, and test evidence -> Admin approval -> immutable version copied into approved registry -> execution only via named allowlisted runner.

## Failure behavior
- Stale/missing market data: WAIT.
- Unknown regime or low confidence: WAIT.
- BlackBird API unavailable: no activation; alert owner.
- Risk engine unavailable: no activation.
- Audit store unavailable: deny state-changing actions.
- Duplicate command: idempotency key prevents duplicate execution.
- Worker restart: recover from durable queue/state; do not replay unsafe commands blindly.
