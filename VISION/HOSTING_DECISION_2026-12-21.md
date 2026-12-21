# Hosting Decision — 2026-12-21

## Decision

Do not install OpenAlly or any agent runtime in Termux. Continue the existing **BlackBird Guardian** project as the harness: it already contains a Persian mobile chat UI, provider-neutral model adapters, deterministic policy controls, role-based access, and a hash-chained SQLite audit log.

For the first deployment, evaluate the user's existing **Katabump** service before creating a new hosting account or splitting services. It is already part of the BlackBird environment, but its exact memory, storage persistence, Python runtime, and port contract must be verified from the account panel. No deployment is authorized by this document.

## Provider/API key strategy

The current code supports:
- `mock` for offline tests;
- one OpenAI-compatible endpoint configured by `GUARDIAN_OPENAI_BASE_URL` and `GUARDIAN_OPENAI_API_KEY`;
- an optional Cloudflare Workers AI adapter.

It does **not yet provide a tested multi-provider key pool, automatic provider failover, per-provider budgets, or key rotation**. Those must be implemented and tested before describing the harness as a multi-key router. Never place keys in Git, chat history, prompts, or logs.

## Hosting findings from official documentation (checked 2026-12-21)

### Hostless.cloud

- Free account plan: shared pool of 0.3 vCPU, 512 MiB RAM and 512 MiB storage across all resources.
- Apps and background workers are described as always-on.
- The application root filesystem is read-only. Only temporary paths are writable unless a persistent disk is attached.
- A persistent disk is not part of the no-card Free plan; disk creation requires payment eligibility and incurs charges.
- Guardian currently depends on a durable SQLite database for approvals and its append-only audit chain. Therefore, **do not deploy Guardian's real state to Hostless Free using its default filesystem**. It is suitable for a stateless demo or a future deployment backed by an independently verified durable database.

Official docs:
- https://docs.hostless.cloud/billing/account-plans
- https://docs.hostless.cloud/app/overview
- https://docs.hostless.cloud/app/filesystem
- https://docs.hostless.cloud/storage/disks

### Bot-Hosting.net

- Free plan: 256 MB RAM, 25% CPU, 512 MB storage, one deployment and one database.
- A deployed free workload must be renewed manually every four days.
- Official documentation advertises Python apps, environment variables, HTTPS web apps and SQLite/database support.
- The low memory ceiling and renewal burden make it a fallback test host, not the preferred long-term home. Before using it for the audit database, verify file persistence across restart/redeploy and backup restoration.

Official docs:
- https://bot-hosting.net/docs/billing/free-plan
- https://bot-hosting.net/python-hosting

### Wasmer

Keep Wasmer optional. Do not split Guardian into a separate Wasmer front end yet: Guardian already serves its own mobile web interface, and splitting services adds deployment and authentication complexity without a demonstrated need.

### Katabump

Preferred first candidate only if the existing account confirms:
1. Python 3.11+ (or a compatible runtime);
2. a persistent writable path for `guardian.sqlite3` and its SQLite WAL files;
3. a stable externally reachable HTTP port;
4. enough memory for a single Python process;
5. restart-on-failure and access to environment secrets.

These are account checks, not verified facts. Do not overwrite the BlackBird deployment, its `.env`, or its `var/` directory.

## Deployment shape

Use one Guardian process and one mobile chat/API service. Keep the existing BlackBird Core separate. Guardian must talk to Core only through its narrow authenticated API. No direct Core database writes, shell access, live trading, or arbitrary script execution.

Required runtime settings:
- `GUARDIAN_HOST=0.0.0.0`
- `GUARDIAN_PORT` (now takes priority), otherwise generic `PORT`, otherwise Bot-Hosting `SERVER_PORT`, otherwise 8080
- `GUARDIAN_DATA_DIR` must point to a persistent writable directory, not an ephemeral root or temporary folder
- `GUARDIAN_PAPER_ONLY=true`
- `GUARDIAN_MODEL_PROVIDER=mock` for the first host smoke test; do not add paid model keys until the HTTP service and persistence are verified

Health check: `GET /healthz`.

## Release gates

1. Confirm host resource limits and persistent storage.
2. Deploy with mock inference and no Core connection.
3. Verify HTTPS, `/healthz`, login, chat, restart persistence and audit-chain verification.
4. Configure one model provider and verify its live call, timeout, failure handling and key redaction.
5. Add multi-provider routing, key rotation and usage budgets with tests.
6. Only then connect Guardian to a **paper-only** BlackBird instance using a low-privilege operator account.
7. No live trading. No production Core changes without separate explicit authorization.

## Current implementation delta

This branch adds host-port environment compatibility only. It does not deploy the app, connect any model, connect BlackBird, or change the trading Core.
