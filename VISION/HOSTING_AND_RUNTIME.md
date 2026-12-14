# Hosting and Runtime — Cloudflare-First

## Primary v0.1 target: Cloudflare
Use Cloudflare Workers as the lightweight event-driven control plane, Workers AI for bounded inference, D1 for durable structured state, and Cron Triggers for scheduled checks. KV and R2 are optional and must be used only after checking current quotas.

This is a free-first deployment experiment, not a guarantee of perpetual free operation or availability from Iran.

Before deployment verify current official terms, sanctions/export restrictions, account eligibility, product availability, regional access, and actual account quotas.

Official docs:
- https://developers.cloudflare.com/workers/
- https://developers.cloudflare.com/workers-ai/
- https://developers.cloudflare.com/d1/
- https://developers.cloudflare.com/workers/configuration/cron-triggers/
- https://developers.cloudflare.com/workers/platform/limits/

Workers are event-driven and should not be treated as an always-on Linux VM. Use scheduled/event-driven execution, not a permanent daemon. Cron cadence and AI quotas may limit how frequently Guardian can inspect markets. Never promise tick-level monitoring on the free tier.

## Hostless
Keep Hostless as a secondary candidate only if its current plan supports a needed API or worker function. Do not assume its free tier provides GPU, persistent background processes or sufficient memory. It is not required for the initial Cloudflare-first design.

## Wasmer
Optional sandbox/runtime for testing approved scripts. Not the LLM and not automatically the full-app host. Verify runtime compatibility, isolation controls, network/filesystem restrictions and current plan limits before use.

## Bot-Hosting.net
Possible future low-cost bot-process host, not a dependency for v0.1. Verify current pricing, sleep behavior, persistence and regional eligibility before relying on it.

## Future self-hosted inference
If a lawful and accessible GPU host becomes available, serve an open-weight model through llama.cpp (GGUF) or vLLM. Store model artifacts independently with checksums. Model storage alone does not provide inference compute.

## Operational boundaries
BlackBird Core remains responsible for market execution and risk. Guardian communicates through an authenticated narrow API. AI quota exhaustion, host failure, stale data or audit persistence failure must result in read-only/degraded behavior or WAIT, never unsafe execution.
