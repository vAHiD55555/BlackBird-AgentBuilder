# Katabump deployment runbook — Guardian (paper-safe)

Status: prepared, not deployed. This runbook is for the existing Python server only
after its persistent-data path and startup-command behavior are confirmed in the
Katabump panel. It does not modify BlackBird files or its environment.

## Resource snapshot supplied by owner

- RAM: 99.39 MiB used / 308 MiB
- Disk: 62.01 MiB used / 716 MiB
- CPU: 2.66% used / 25%

This leaves about 208.6 MiB RAM and 654 MiB disk at the time of the snapshot.
It is enough to justify a controlled single-process smoke test, not a guarantee
that both workloads will remain healthy under load.

## Required isolation

Use a distinct Guardian working directory and a distinct persistent data
directory. Do not point Guardian at BlackBird's `.env`, `var/`, SQLite files,
or process command. Keep the existing BlackBird startup command unchanged.

## Runtime settings

Set these in Katabump's environment-variable panel (not in Git):

```dotenv
GUARDIAN_HOST=0.0.0.0
GUARDIAN_PORT=<the port assigned by Katabump>
GUARDIAN_DATA_DIR=<confirmed persistent writable path dedicated to Guardian>
GUARDIAN_PAPER_ONLY=true
GUARDIAN_MODEL_PROVIDER=mock
GUARDIAN_SECRET=<generate a unique random secret of at least 32 characters>
GUARDIAN_USERS=<generated ADMIN user record>
```

Leave all Core and model-provider variables empty for this first smoke test:
`BLACKBIRD_CORE_URL`, `BLACKBIRD_ADMIN_TOKEN`, `BLACKBIRD_OPERATOR_*`,
`GUARDIAN_OPENAI_*`, and `CLOUDFLARE_*`.

Never commit or send secret values in chat. Generate an admin record on a trusted
local environment using `python3 scripts/make_token.py --user <your-login> --role ADMIN`
and enter its output directly in the host panel.

## Startup command

From the Guardian project root:

```bash
python3 -m guardian
```

The app is standard-library-only. No pip install is required. Python 3.11+ is
required by the project.

## Smoke-test gates

1. Confirm Guardian has a separate working directory and the data path is
   persistent across container restart/redeploy.
2. Confirm the port value supplied by Katabump and set `GUARDIAN_PORT` to it.
3. Start only Guardian in mock mode; do not replace the BlackBird process.
4. Open `https://<assigned-host>/healthz`; expect HTTP 200 and
   `{"ok":true,"service":"blackbird-guardian","version":"0.1.0"}`.
5. Sign in, then inspect `/api/status` and `/api/audit`.
6. Restart Guardian and verify the audit chain and login still work.
7. Observe RAM/CPU and BlackBird health before any further integration.

## Stop / rollback

Stop only the Guardian process. Do not delete its data directory until the audit
database has been backed up. BlackBird remains on its original startup command
and data paths. No Core connection, model API key, trading action, or live mode
is part of this milestone.

## Explicit blockers

Do not deploy until the Katabump panel confirms:
- the exact persistent writable directory available to this service;
- whether a second process/startup command is supported without replacing the
  existing BlackBird command;
- the assigned external HTTP port and HTTPS routing behavior;
- Python version (3.11 or newer).

If the service supports only one startup command, Guardian needs a separate
service/container; do not combine launch commands or alter BlackBird to make room.
