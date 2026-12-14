# Access Control and Script Governance

## Roles
### USER
- Chat, read dashboards/reports, inspect audit history.
- Submit tasks and request actions.
- Approve explicitly presented proposals only if authenticated as an authorized Admin.

### BLACKBIRD_OPERATOR
- Read health, market-data status, positions and paper-trading reports.
- Run registered read-only diagnostics.
- Run specifically allowlisted low-risk runbooks.
- Activate/deactivate existing registered strategies in paper mode only, subject to policy gates.
- Cannot edit Core code, secrets, role assignments, risk limits, or its own permissions.
- Cannot execute arbitrary commands or unregistered scripts.

### ADMIN
- Manage users, roles, credentials, allowlists, strategy registry and policy configuration.
- Review and approve proposed scripts and version changes.
- Approve any future live-trading capability separately; live trading remains disabled in v0.1.

## Script lifecycle
DRAFT -> STATIC_CHECKED -> SANDBOX_TESTED -> AWAITING_ADMIN_APPROVAL -> APPROVED_IMMUTABLE -> EXECUTABLE

Any change to an approved script creates a new version and resets approval. A hash identifies the exact approved artifact. The agent cannot approve its own proposal.

## Execution policy
- Named script IDs only; no free-form command strings.
- Fixed interpreter/entrypoint and pinned dependencies.
- Strict CPU, memory, wall-clock, output-size and filesystem limits.
- Network disabled by default; per-script egress allowlist if essential.
- Read-only mount of project inputs; isolated temporary workspace.
- No access to host Docker socket, cloud metadata endpoint, SSH keys, exchange secrets, or GitHub write token.
- Every run has actor, script ID/version/hash, parameters, start/end, exit status, resource use and output digest recorded.
- Human approval required for new code, destructive actions, production deploys, Core modifications, and any action outside existing policy.

## Strategy activation safeguards
- Paper mode is enforced by Core-side configuration, not merely an LLM instruction.
- Only strategy IDs present in Core registry may be activated.
- Risk limits are owned by Core/risk engine and cannot be raised by Guardian.
- Enforce cooldown, maximum switches per interval, one active strategy per conflict group, and emergency pause.
- Require fresh data and minimum confidence; otherwise WAIT.
- Verify activation acknowledgement and actual Core state after command.

## Emergency controls
- Global Guardian pause.
- Strategy deactivation request.
- Core-side independent kill switch.
- Credential revocation procedure.
