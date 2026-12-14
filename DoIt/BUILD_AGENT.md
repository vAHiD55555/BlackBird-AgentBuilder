# Build Agent — Immediate Work Order

## Task 0 — Repository reconnaissance
Inspect BlackBird-VerdRoid and identify the actual API and strategy control surface. Do not infer endpoints from old conversation summaries.

## Task 1 — Guardian skeleton
Create a minimal Python service with:
- /healthz
- authenticated /api/chat (mock provider acceptable initially)
- /api/status
- /api/market/regime
- /api/strategies
- /api/approvals
- /api/audit
Use a secure authentication mechanism appropriate to a single-owner mobile deployment. Store password/token hashes safely; never hardcode credentials.

## Task 2 — Policy core
Implement role checks, operation allowlist, parameter validation, paper-only enforcement, cooldown and kill switch. Add tests proving denials as well as allowed cases.

## Task 3 — Strategy orchestration
Read actual strategy IDs from the Core adapter or a checked-in fixture until integration is available. Regime-to-strategy mapping must be configurable. Unknown regime always maps to WAIT.

## Task 4 — Script proposals
Implement proposal creation, static validation metadata, sandbox test result capture, Admin approval state, immutable approved version and hash. Do not execute arbitrary code in this milestone.

## Task 5 — Chat interface
Build a lightweight responsive mobile UI. User can ask Guardian for status, request a task, inspect strategy reasoning, and approve/reject eligible proposals. Approval endpoint must require Admin authentication and explicit action.

## Task 6 — Verification and deployment
Run unit/integration tests. Add deployment config only after verifying Hostless requirements. Keep local development reproducible.
