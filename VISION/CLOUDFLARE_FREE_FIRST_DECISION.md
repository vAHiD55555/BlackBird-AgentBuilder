# Cloudflare-First Free Deployment Decision

Decision date: 2026-12-14

## Decision
For Guardian v0.1, use **Cloudflare Workers + Workers AI** as the first zero-cost deployment target, subject to a real account/network smoke test. Do not procure GPU hosting or download model weights now.

This is a managed inference compromise, not self-hosting model weights. It is selected because the free tier can host a lightweight event-driven control plane and provide a bounded daily inference allowance without maintaining a GPU server.

## Proposed stack
- Cloudflare Workers: HTTPS API, mobile chat backend, authenticated command gateway.
- Workers AI: model inference using a model currently available to the account and eligible for the free allowance.
- D1: relational durable state for conversations metadata, approvals, strategy state snapshots and audit events.
- KV: cache/config only; not the source of truth for critical audit or approval state.
- R2: optional object storage for larger reports and artifacts, after verifying current free limits.
- Cron Triggers: periodic health checks and market polling where intervals/quotas permit.
- Durable Objects: optional coordination, rate limiting, single-flight locks and per-agent state if required.

Official documentation:
- Workers AI pricing: https://developers.cloudflare.com/workers-ai/platform/pricing/
- Workers AI models: https://developers.cloudflare.com/workers-ai/models/
- Workers: https://developers.cloudflare.com/workers/
- Workers limits: https://developers.cloudflare.com/workers/platform/limits/
- D1 limits: https://developers.cloudflare.com/d1/platform/limits/
- Cron Triggers: https://developers.cloudflare.com/workers/configuration/cron-triggers/
- R2 pricing: https://developers.cloudflare.com/r2/pricing/
- Durable Objects: https://developers.cloudflare.com/durable-objects/

## Free-tier facts to validate at deployment time
Workers AI has advertised a free daily allocation of 10,000 Neurons, resetting daily; usage beyond the free allocation may be unavailable on the Free plan rather than silently continuing as unlimited free inference. Model availability and per-model neuron consumption vary. Treat this as a quota, not an assurance of a certain number of chat messages.

Cloudflare Workers Free has request, CPU-time, storage and scheduled-trigger limits. D1, KV, R2 and Durable Objects each have separate limits. Check the live dashboard and official pricing/limits pages before deployment; never hardcode historical quota numbers as permanent facts.

## Model choice
Do not hardcode a model name until a deployment smoke test confirms:
1. It is listed in the current Workers AI catalog.
2. It is callable by this account and included in the applicable free allowance.
3. It supports the required context length and structured/tool output behavior.
4. It performs acceptably on Persian chat and Guardian tool-selection evaluations.

Create a model adapter with configurable model ID. Candidate models may include currently catalogued Qwen, Gemma or GLM-family models, but availability, exact version, free eligibility and capability must be checked live. Do not promise that any particular candidate is free merely because it appears in a general catalog.

## Architectural constraints
Workers are event-driven request handlers, not a general-purpose always-on Linux server. Do not design around an infinite Python process or persistent background daemon.
- Use HTTP requests, Cron Triggers, Queues (if selected and limits verified), and Durable Objects for scheduled/event-driven work.
- Use D1 transactions and uniqueness/idempotency keys for approvals and commands.
- A missed Cron run or quota exhaustion must not cause duplicate strategy activations.
- If the market polling cadence cannot fit free quotas, reduce cadence or require a separately approved data source; never imply true tick-by-tick monitoring on a free plan.
- Guardian can remain conversational and responsive while automatic background tasks are quota-limited.

## BlackBird integration
Cloudflare Worker is the control plane, not the trading engine. It calls a narrow authenticated BlackBird Core API. The Core must independently enforce paper mode and risk limits. If Core is hosted elsewhere, verify that it is reachable from Cloudflare and that the connection is authenticated, rate-limited and replay-resistant.

## Fail-closed requirements
- AI quota exhausted, model unavailable, malformed output, or provider timeout: no state-changing operation.
- D1/audit write unavailable: deny state-changing operation.
- Stale market data or Core unreachable: WAIT.
- Cron duplicate/retry: idempotency key and command expiry prevent duplicate execution.
- Keep a manual pause control independent of the model.

## Iran and sanctions caveat
A free tier is not proof of service availability or legal eligibility in Iran. Before relying on Cloudflare, verify the current Cloudflare terms, sanctions/export restrictions, account eligibility, access from the user's actual network, and whether the specific Workers AI product is available. Do not use false account details or evasion methods. If access is blocked, stop and evaluate a compliant alternative rather than designing around circumvention.

## What the owner needs to do
1. Create/sign in to a Cloudflare account only if eligible under its terms.
2. Confirm Workers AI is visible and enabled in the dashboard.
3. Run a small test inference and report the exact model ID and response.
4. Confirm Workers, D1 and Cron Triggers are available on the selected plan.
5. Do not add API tokens to Git or chat; create scoped tokens and configure them as encrypted Worker secrets only after the deployment workflow is ready.

## Exit strategy
Keep the provider interface OpenAI-compatible/provider-neutral. If later a compliant, affordable GPU host becomes available, deploy Qwen3 or another open-weight model there and switch the model adapter without rewriting chat, policy, approvals or BlackBird integration.
