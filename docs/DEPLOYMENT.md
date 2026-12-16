# Deployment — host independent

Guardian is one Python 3.11+ process with no third-party packages. Any host that
can run a long-lived process can run it: a VM, a container, a PaaS web service, a
low-cost bot host, or localhost. It needs a TLS-terminating reverse proxy in
front for any public use.

The process writes one sqlite file. Keep that file on persistent storage.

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
