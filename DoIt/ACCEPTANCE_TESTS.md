# Acceptance Tests — Guardian v0.1

A release is not accepted unless these behaviors are demonstrated:

## Identity and authorization
- Unauthenticated requests are rejected.
- USER cannot execute operator commands or approve scripts.
- BLACKBIRD_OPERATOR can run only allowlisted operations with bounded parameters.
- Operator cannot change roles, risk limits, secrets or its own permissions.
- Only ADMIN can approve a script version.
- Agent cannot approve its own proposal.

## Script governance
- Unregistered script ID is rejected.
- Modified bytes/hash invalidate previous approval.
- Draft and sandbox-tested scripts cannot execute.
- Approved immutable version is the only executable artifact.
- Arbitrary shell string from model output is rejected.

## Market and strategy
- Stale market data results in WAIT.
- Missing/invalid data results in WAIT.
- Unknown/low-confidence regime results in WAIT.
- Selector can return only an existing registered strategy ID.
- Strategy switch respects cooldown and conflict rules.
- Paper mode is enforced by Core adapter and tests.
- Core timeout/no acknowledgement results in no assumed success.

## Reliability and audit
- Every state-changing action produces an audit event.
- Audit persistence failure blocks state-changing operations.
- Duplicate command does not execute twice.
- Emergency pause blocks strategy activation.
- Worker restart does not blindly replay a state-changing command.
- Secrets are absent from logs and repository.

## Chat and usability
- Owner can chat from Android mobile browser.
- Guardian can explain current status and last action in Persian.
- Chat does not bypass the same policy engine as API calls.

## Deployment
- Health endpoint works on deployed host.
- Worker persistence/restart behavior is verified.
- Secrets are configured outside Git.
- Backup/recovery procedure is documented.
