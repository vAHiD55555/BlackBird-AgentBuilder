# Hosting, Wasmer and Runtime Decisions

## Hostless
Hostless (user confirms hostless.app and hostless.cloud refer to the same service) is the preferred candidate for a first deployment experiment, not yet a verified production dependency.

Before deployment, verify from current official documentation/account dashboard:
- Python runtime/container support and supported start command.
- Persistent background worker behavior and sleep/restart policy.
- Free-tier CPU/RAM/storage, monthly quotas and renewal rules.
- Persistent storage/database availability and backup behavior.
- Outbound network restrictions and access to required market/API endpoints.
- GitHub integration, secret management, logs and deployment rollback.
- Availability from the user's network and any regional restrictions.

Do not rely on previously quoted resource numbers without rechecking. If persistent workers or storage are not supported on the free tier, use Hostless only for API/webhooks or choose another host for the worker.

## Wasmer
Wasmer is an optional sandbox/runtime, not the LLM and not automatically the host for the whole Guardian.
Use it only after confirming:
- Supported guest language/runtime and Python package compatibility.
- Filesystem, network and environment isolation controls.
- CPU/memory/time quotas and licensing/plan limits.
- Whether the selected Wasmer product is local runtime or hosted cloud service.

Start with a local/mock sandbox interface. Keep arbitrary shell execution prohibited. If Wasmer cannot meet Python dependency or isolation requirements, choose another hardened sandbox; do not weaken controls to force integration.

## Bot-Hosting.net
A possible low-cost experiment for small bot processes, but previous free-tier figures and renewal requirements require current verification. Do not assume it can host the full BlackBird engine.

## Operational recommendation
Keep Guardian lightweight. BlackBird Core remains the owner of market execution and risk. Guardian communicates through an authenticated narrow API. Use durable external state/queue if host storage is ephemeral.
