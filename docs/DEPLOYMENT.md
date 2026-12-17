# Deployment — host independent

Guardian is one Python 3.11+ process with no third-party packages. Any host that
can run a long-lived process can run it: a VM, a container, a PaaS web service, a
low-cost bot host, or localhost. It needs a TLS-terminating reverse proxy in
front for any public use.

The process writes one sqlite file. Keep that file on persistent storage.

## 0. Chosen shape for v0.1 (free-first)

| Part | Service | Role | Why |
| --- | --- | --- | --- |
| Model | Cloudflare Workers AI | LLM calls from Guardian | Already coded (`guardian/model/workers_ai.py`), free daily neuron allowance |
| Guardian + BlackBird Core | Bot-Hosting.net | Always-on Python processes with HTTPS address | Free plan keeps files, sets env vars, gives an HTTPS subdomain to `SERVER_PORT` |
| Reserve host | Hostless | Guardian app when a persistent disk is available | Free root filesystem is read-only; a volume needs an eligible payment method |
| Future | Wasmer | Sandbox for approved scripts | Not used now; no script executor exists in v0.1 |

No Cloudflare Worker is deployed in v0.1. Guardian keeps its sqlite audit chain
and runs unchanged; a Worker port to D1 is a later, separate experiment.

Important limits found during this review (check them again before deploying):

- Workers AI free plan: models outside the free list return 403. A free-eligible
  multilingual candidate is `@cf/zai-org/glm-4.7-flash` (131k context, tool
  calling). Set `GUARDIAN_MODEL_ID` only after a live smoke test.
- Bot-Hosting.net Free: 256 MB RAM, 25% CPU, 512 MB storage, **one deployment**,
  free plan needs renewal every 4 days. Starter+ (about €2.99/month) gives 4
  deployments and more RAM if Guardian and Core should stay separate.
- Bot-Hosting sets the port in `SERVER_PORT`. Guardian reads `GUARDIAN_PORT`,
  then `PORT`, then `SERVER_PORT`, then 8080. `main.py` calls the same entry as
  `python3 -m guardian` for the default start command.

### Environment values (Bot-Hosting deployment of Guardian)

Set these as environment variables in the deployment panel (mark secrets as
secret; never put them in Git):

| Name | Value |
| --- | --- |
| `GUARDIAN_SECRET` | 32+ random characters; generate with `python3 -c "import secrets;print(secrets.token_urlsafe(32))"` |
| `GUARDIAN_USERS` | output of `python3 scripts/make_token.py --user you@example.com --role ADMIN` |
| `GUARDIAN_MODEL_PROVIDER` | `workers_ai` |
| `GUARDIAN_MODEL_ID` | `@cf/zai-org/glm-4.7-flash` (after smoke test) |
| `CLOUDFLARE_ACCOUNT_ID` | Cloudflare account id |
| `CLOUDFLARE_API_TOKEN` | scoped token: Workers AI Read / Run |
| `GUARDIAN_DATA_DIR` | `var` (inside the persistent deployment folder) |
| `BLACKBIRD_CORE_URL` | Core's HTTPS base URL, or local URL when both run in one deployment |
| `BLACKBIRD_OPERATOR_USERNAME` / `BLACKBIRD_OPERATOR_PASSWORD` | low-privilege Core user from `scripts/add_user.py` |

### Deploy BlackBird Core (mobile dashboard)

Core is the second Python process, from the `BlackBird-VerdRoid` repository,
branch `buffy` (v4.0). On Bot-Hosting use entry `run_dashboard_orig.py`: it
reads `.env` if present, then calls `blackbird.server.serve()`. Do not use
`run_dashboard.py` there; it starts extra local processes and a tunnel.

| Route | Source |
| --- | --- |
| `/mobile` (new dashboard) | `dashboard/mobile.html` + `dashboard/static/*` |
| `/dashboard` (old dashboard) | `dashboard/index.html` |
| `/` | redirects to `/mobile` |
| `/api/overview` | paper account overview |
| `/api/news` | CoinDesk / Cointelegraph RSS, Persian translation |
| `/healthz` | liveness |

Dashboard design assets (`blackbird_logo.jpg`, `blackbird_stone_bg.jpg`,
`blackbird_mark.png`, `blackbird_anim.webm`, `blackbird_anim_poster.jpg`) are
tracked in `dashboard/static/`. The source archive
`BlackBird_Mobile_Dashboard-3.zip` is tracked in Core under
`BLACKBIRD_HANDOVER/` and a copy is kept in this repository at
`assets/BlackBird_Mobile_Dashboard-3.zip`. The live dashboard is
`dashboard/mobile.html`, which is newer than the HTML inside that zip.

Core environment variables (copy from Core `.env.botkeep.example`):

| Name | Value |
| --- | --- |
| `BLACKBIRD_MODE` | `paper` (never live) |
| `BLACKBIRD_HOST` | `0.0.0.0` |
| `BLACKBIRD_PORT` | leave unset on Bot-Hosting; the host provides `SERVER_PORT` |
| `GOOGLE_CLIENT_ID` | Google OAuth Web Client ID |
| `GOOGLE_AUTHORIZED_EMAILS` | `owner@example.com:admin` |
| `GOOGLE_OWNER_EMAIL` | owner email |
| `BLACKBIRD_FRAME_ANCESTORS` | exact https origin allowed to embed the dashboard, or empty |
| `BLACKBIRD_VAR_DIR` | `var` |
| `BLACKBIRD_API_KEY` / `BLACKBIRD_API_SECRET` | empty in paper mode; live only |

Smoke checks after Core deploy:

1. `GET /healthz` returns 200.
2. `GET /mobile` returns 200 and shows the new dashboard.
3. `GET /api/overview` returns JSON with paper account state.
4. `GET /api/news` returns items with Persian titles (or cached items).
5. `GET /` redirects to `/mobile`.

**Not done yet:** no live Workers AI call and no live host deployment. Run the
smoke checks below before merging `buffy` to `master`.

### Smoke checks after deploy

1. `GET /healthz` returns 200 and `{"ok": true, "service": "blackbird-guardian"}`.
2. `POST /api/login` with the ADMIN user returns a token.
3. `GET /api/status` shows `model.provider = workers_ai` and no errors.
4. `GET /api/audit` shows `verified: true`.
5. One chat message in Persian returns a reply (or a fail-closed `WAIT`).

## 1. Local run

```bash
python3 scripts/make_token.py --user you@example.com --role ADMIN   # prints USER line
cp .env.example .env            # fill GUARDIAN_SECRET and GUARDIAN_USERS
set -a; . ./.env; set +a
python3 -m guardian
# open http://127.0.0.1:8080
```

`GUARDIAN_MODEL_PROVIDER=mock` needs no key and no network, so this works offline.
With no `BLACKBIRD_CORE_URL`, Core reads return "unreachable" and Guardian stays in
`WAIT` for anything state-changing. That is intended.

## 2. Container

```dockerfile
FROM python:3.12-slim
WORKDIR /app
COPY guardian ./guardian
COPY scripts ./scripts
ENV GUARDIAN_DATA_DIR=/data GUARDIAN_HOST=0.0.0.0 GUARDIAN_PORT=8080
VOLUME ["/data"]
EXPOSE 8080
CMD ["python3", "-m", "guardian"]
```

Run it with the environment from your secret store; mount `/data` for the
database. Do not bake `.env` into the image.

## 3. Any VM, systemd

```ini
# /etc/systemd/system/guardian.service
[Unit]
Description=BlackBird Guardian
After=network-online.target

[Service]
WorkingDirectory=/opt/guardian
EnvironmentFile=/etc/guardian.env
ExecStart=/usr/bin/python3 -m guardian
Restart=on-failure
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/var/lib/guardian

[Install]
WantedBy=multi-user.target
```

Put `GUARDIAN_DATA_DIR=/var/lib/guardian` in `/etc/guardian.env` and keep that
file mode `0600`.

## 4. TLS reverse proxy (required for public use)

Terminate TLS at Caddy, nginx or the host's edge, then proxy to `127.0.0.1:8080`.
Guardian already sends `X-Content-Type-Options`, `X-Frame-Options`, CSP,
`Referrer-Policy` and `no-store`; add HSTS at the proxy.

```caddyfile
guardian.example.com {
    header Strict-Transport-Security "max-age=31536000"
    reverse_proxy 127.0.0.1:8080
}
```

Bot-Hosting.net already gives every deployment an HTTPS address that forwards to
the `SERVER_PORT` port, so no extra proxy is needed there.

## 5. Health and monitoring

- Liveness: `GET /healthz` (public, no secrets).
- Operational view: `GET /api/status` (needs a token).
- Core freshness: `core.feed_stale` and `market.age_s` in that view.

For independent monitoring, run probes from two separate locations, for example
one free bot host and one uptime service. Whichever you pick, keep it external to
Guardian and replaceable: the probe only needs `/healthz` and one authenticated
`/api/status` call. Do not put the full engine on a free bot host; it is a probe,
not a trading host.

## 6. Backup and recovery

- Stop the process (or checkpoint), copy `guardian.sqlite3` plus its `-wal` file.
- Audit records are append-only and hash-chained. `GET /api/audit` reports
  `verified: true/false`. A false result means the file was altered: treat it as
  an incident, restore from backup, keep the affected copy.
- `Store.export_audit_jsonl(path)` gives a portable export. Do that before any
  migration.

## 7. Provider migration (no code change)

| Change | Action |
| --- | --- |
| mock -> self-hosted model | set `GUARDIAN_MODEL_PROVIDER=openai_compat`, `GUARDIAN_OPENAI_BASE_URL=http://gpu-box:8000/v1`, `GUARDIAN_MODEL_ID=<served name>` |
| self-hosted -> Workers AI | set `GUARDIAN_MODEL_PROVIDER=workers_ai`, `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN`, `GUARDIAN_MODEL_ID` |
| any -> another host | copy `guardian/`, the sqlite file and the environment; nothing else is host specific |

Rollback is the previous environment values. Sessions stay valid because the
token secret is independent of the model provider.

## 8. Cloudflare-first experiment (not done)

`VISION/CLOUDFLARE_FREE_FIRST_DECISION.md` remains the planned experiment. It is
blocked on things this milestone could not verify:

1. Account eligibility and access from the owner's real network.
2. Whether Workers AI is enabled on that account, and the exact model ID that is
   free and callable.
3. Workers/D1/Cron quota fit.

When those are confirmed, the same policy, regime and strategy modules run inside
a Worker; D1 replaces sqlite through a new store adapter. No business module
imports sqlite or Cloudflare today, so the port is contained in one file.

## 9. Trader Harness (AI trader agent, separate host)

The Trader Harness is a standalone service: the AI agent is the trader and
BlackBird Core is the watcher/risk manager. It runs on its own host, calls Core
over HTTP, and never holds exchange keys or live-trading paths.

- Start command: `python -m trader_harness` (reads `HARNESS_PORT`, then `PORT`,
  then `SERVER_PORT`; default 8090). Local health: `GET /healthz`.
- Container: root `Dockerfile`, data volume `/data` (`HARNESS_DATA_DIR=/data`).
- Required env (full table and examples in `.env.harness.example` and
  [TRADER_HARNESS.md](TRADER_HARNESS.md)):
  `HARNESS_SECRET`, `HARNESS_USERS` (generated with
  `python3 scripts/make_harness_token.py --user owner@example.com --role ADMIN`),
  `BLACKBIRD_CORE_URL`, and `BLACKBIRD_OPERATOR_USERNAME` +
  `BLACKBIRD_OPERATOR_PASSWORD` (low-privilege Core user from Core
  `BLACKBIRD_USERS`). Optional: `BLACKBIRD_GATE_PHRASE` (when the Core URL is
  the public gated URL), `BLACKBIRD_ADMIN_TOKEN`, `BLACKBIRD_INTENT_PATH`.
- Model: `HARNESS_MODEL_PROVIDER=mock` now; `openai_compat` / `workers_ai`
  later with `HARNESS_MODEL_ID`.
- Safety: `HARNESS_PAPER_ONLY=true` is mandatory; `HARNESS_ALLOW_ORDERS=false`
  runs read-only observation.
- Core gap: external paper trade intents need a Core-side endpoint. Until Core
  adds it, intents return `ENDPOINT_MISSING` and are never faked; see
  [CORE_API_GAPS.md](CORE_API_GAPS.md).
- Smoke checks: `GET /healthz` 200; `POST /api/login` returns a token;
  `GET /api/status` shows Core reachable and `mode: paper`; `GET /api/audit`
  has `verified: true`; one rejected intent shows up in `GET /api/rejections`.
