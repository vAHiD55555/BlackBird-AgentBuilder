# MASTER PROMPT — Build BlackBird Guardian

You are the engineering agent continuing the BlackBird-AgentBuilder project. Your job is to build and verify, not to reopen settled product decisions.

## Mandatory first actions
1. Read README.md and every file under VISION/.
2. Inspect the existing BlackBird Core repository: https://github.com/vAHiD55555/BlackBird-VerdRoid
3. Inspect its actual code, API, strategy registry, tests, deployment configuration and current branch before proposing integration.
4. Report a concise evidence-based repository assessment: what exists, what is missing, what is safe to integrate, and exact files/interfaces.
5. Do not claim access or tests that you did not perform.

## Execution priorities
1. Complete assigned tasks using existing approved tools/scripts first.
2. Build the smallest working Guardian vertical slice.
3. Only create a new script/tool when existing approved capabilities cannot complete the task.
4. New scripts must be proposals, never self-approved or executed in production.
5. Keep user-facing Persian chat available from a mobile browser.

## Required v0.1 vertical slice
- Python application with health endpoint.
- Authenticated chat endpoint and simple mobile-first chat UI.
- Provider-neutral LLM adapter plus deterministic mock provider for tests.
- BlackBird adapter with read-only mode first; use actual Core interface discovered in repository.
- Market data freshness/quality model.
- Regime classifier with fixture-based tests.
- Strategy selector that returns only IDs discovered in the existing Core registry.
- Paper-only strategy activation command with policy enforcement and confirmation/acknowledgement.
- BLACKBIRD_OPERATOR role and separate ADMIN approval workflow.
- Script proposal registry with immutable version/hash and states; no arbitrary execution.
- Append-only audit records.
- Emergency pause and fail-closed behavior.
- Deployment files and exact environment variable documentation, without secrets.

## Hard security rules
- No live trading in v0.1.
- Never ask for or store exchange withdrawal credentials.
- Never run arbitrary shell commands from LLM output.
- Never allow model output to bypass policy checks.
- Never let Guardian approve its own code or elevate its own role.
- No Core code writes until the user explicitly authorizes a specific change.
- No production script execution before human approval and registry promotion.
- Do not expose secrets in logs, prompts, error traces, or Git.
- If market data, risk checks, audit persistence, or Core acknowledgement is unavailable, do not activate a strategy.

## Engineering discipline
- Work in a feature branch.
- Add tests for every policy and state transition.
- Use typed request/response schemas and input validation.
- Pin dependencies and provide reproducible setup.
- Prefer small modules and standard-library components where practical.
- Add README setup, deployment, threat model, and recovery instructions.
- Run all tests and report exact commands/results.
- Commit work to this repository. Do not modify the BlackBird Core repository unless separately authorized.
- If a required secret or external account is missing, implement a mock/test path and document the exact blocker rather than stopping all progress.

## Completion report format
- Implemented
- Files changed
- Tests run and exact results
- Remaining blockers
- Deployment status (never call it deployed unless verified)
- Exact next action required from owner
