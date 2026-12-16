# Security — threat model and assessment method

## Boundaries

1. Guardian is a **control plane**. It cannot trade, cannot move funds, cannot
   write Core data, cannot run shell commands.
2. The model is untrusted. Its output is parsed as JSON, checked against a fixed
   tool list, then checked by the deterministic policy engine.
3. Core stays authoritative for risk, order validation and the kill switch.
4. The agent identity `BLACKBIRD_OPERATOR` has no approval rights.

## Threat model

| # | Threat | Mitigation | State |
| --- | --- | --- | --- |
| T1 | Prompt injection asks for shell/live trade | fixed tool list, policy engine, no shell executor, paper-only | implemented |
| T2 | Agent approves its own code | approval requires ADMIN human principal; agent has no approve operation | implemented |
| T3 | Stolen session token | HMAC-signed token, 12 h expiry, secret only in env; rotate secret to revoke all | implemented |
| T4 | Audit cover-up | append-only sqlite triggers + SHA-256 hash chain; `verify_audit` detects edits | implemented |
| T5 | Duplicate or replayed order | Core not written to; activation re-verified by reading state; one-shot approval claim | implemented |
| T6 | Stale market data used | freshness gate and minimum point count force `WAIT` | implemented |
| T7 | Model outage causes unsafe fallback | `ModelUnavailable` -> `WAIT`, no tool call | implemented |
| T8 | Secrets leak into logs/prompts | logs carry method, path, client IP only; no bodies, no env dump | implemented |
| T9 | Brute force login | rate limit 10/min per IP; scrypt password hashes; constant work for unknown users | implemented |
| T10 | Public exposure without TLS | documented requirement for a TLS proxy; HSTS at edge | partial (deployment step) |
| T11 | Weak configuration | startup refuses to run without a 32+ char secret, and refuses `PAPER_ONLY=false` | implemented |
| T12 | Host compromise | outside Guardian's control; run as an unprivileged user with `NoNewPrivileges` | documented |
| T13 | Malicious approved script | static checks now; no executor exists, so nothing runs | implemented (execution disabled) |

## Security assessment method

**Phase 1 — passive, implemented** (`guardian/security/passive.py`)

- Required security headers present and sane.
- `Server` header disclosure.
- CORS wildcard.
- TLS: handshake succeeds, version is not TLS 1.0/1.1, certificate expiry > 14 days.
- Verdicts are written as `Finding(check, severity, detail_fa, remediation_fa)`.

Rules: only GET, one request per call, fixed 5 s timeout, and the host must be in
an explicit allowlist. Anything else is refused before a socket opens. Allowed
targets are only BlackBird-owned endpoints.

**Phase 2 — active, not implemented**

Deliberately out of scope for this milestone. Before any active test, a written
target allowlist, a request-rate cap, a rollback plan and human approval per test
are required. Forbidden by design: DoS/stress, credential attacks, persistence,
data modification, testing live trading paths.

## Script lifecycle

`PROPOSED -> STATIC_CHECKED -> AWAITING_ADMIN_APPROVAL -> APPROVED_IMMUTABLE`
(`EXECUTABLE` does not exist yet).

Static checks reject: non-allowlisted imports (`os`, `subprocess`, `socket`,
`ctypes`, ...), `eval`/`exec`/`open`/`__import__`, dunder escape shapes, code over
20 kB, syntax errors. Changing one byte changes the SHA-256, which invalidates
approval. The approve endpoint re-runs the check and compares the hash before it
flips the state.

## Incident response

1. `POST /api/pause {"paused": true}` (ADMIN) — blocks every state change.
2. Use the Core-side kill switch separately, if trading is affected.
3. Rotate `GUARDIAN_SECRET` (invalidates sessions) and Core token.
4. Export and verify the audit log: `GET /api/audit`.
5. Restore a known-good sqlite file if the chain does not verify.

## Reporting

A security test is reported as performed only with: target, timestamp, request
count, findings and verdict. No finding is ever invented.
