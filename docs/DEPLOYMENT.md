# Harness Deployment Guide

## 1. Environment & Secrets
Copy `.env.example` to `.env` and set production values:
- `APP_ENV=production`
- `COOKIE_SECURE=true`
- `APP_SECRET_KEY`: `openssl rand -hex 32`
- `MODEL_KEY_ENCRYPTION_KEY`: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
- `CORS_ORIGINS`: exact public web origin (e.g. `https://chat.example.com`, never `*`)
- `ADMIN_BOOTSTRAP_EMAIL`: first admin's email (clear after initial sign-up)

## 2. Database Migrations & Start
```bash
docker compose up -d db
docker compose run --rm api alembic upgrade head
BUILD_REVISION="$(git rev-parse HEAD)" docker compose up -d --build api web
```
Keep API at **1 worker** (`uvicorn app.main:app`) for in-process FIFO queue and rate limiting.

### Runtime DB connection budget (PostgreSQL)

| Environment | Default | Purpose |
| --- | --- | --- |
| `DB_POOL_SIZE` | 5 | Persistent pool capacity per API process |
| `DB_MAX_OVERFLOW` | 2 | Extra connections beyond the pool |
| `DB_POOL_TIMEOUT_SEC` | 5 | Maximum queue wait for a connection |
| `DB_CONNECT_TIMEOUT_SEC` | 5 | asyncpg connection timeout |
| `DB_READINESS_TIMEOUT_SEC` | 2 | Deadline for the readiness checkout/connect/query/release |

The defaults bound the runtime pool to **7 concurrent connections per worker**,
not seven connections opened at startup. SQLite development/tests keep their
existing pool behavior. On small PaaS, begin with one worker and
`MAX_INFLIGHT_CHAT_REQUESTS=4`; do not increase concurrency merely to raise
throughput. Reduce pool size/overflow only after checking real workload and
the PostgreSQL connection allowance. Budget for all API processes, possible
overlapping releases (two default workers can use 14), separate migration
connections, and other database clients. The pool timeout bounds waiting for
a pool slot, not all application queries. The readiness deadline cancels
a slow probe; driver cleanup may take a little extra time.

### Liveness, readiness and build identity

- `GET /healthz` and `GET /`: dependency-free liveness, HTTP 200 when the app
  can serve HTTP. Response includes `revision` (full Git SHA or `unknown`).
- `GET /readyz`: lightweight `SELECT 1` through the shared runtime pool.
  HTTP 200 with `{"status":"ready","database":"ok"}`, or HTTP 503 with
  `{"status":"not_ready","database":"unavailable"}` on DB failure/timeout.
  No credential, internal host, or driver exception is returned. These
  endpoints send `Cache-Control: no-store`; they do not invoke AI providers.
- Readiness is a point-in-time DB connectivity signal, not a schema check,
  model provider health check, upload-storage check or full system test.
  The default Docker startup runs Alembic before Uvicorn, and the production
  app lifespan also runs the upgrade. If either fails during startup, the
  application may serve no HTTP at all. Migration behavior is unchanged.
- Keep the Compose container healthcheck on `/healthz`. In Runara/other PaaS,
  confirm whether the probe gates traffic or triggers restarts before changing
  it. Use `/readyz` as a separate deployment verification endpoint; do not
  intentionally stop the shared DB to test failure handling.

For a Docker build, set the `BUILD_REVISION` **build argument** to the full SHA
of the actual source checkout. The image writes this to `app/_build_revision`
and records it in the OCI revision label. Compose forwards the same build
argument (example above). For a native Python build with a Git checkout, run
this once **at build time**, from `apps/api`, after the desired source has been
checked out:

```bash
python -c "import subprocess; from pathlib import Path; Path('app/_build_revision').write_text(subprocess.check_output(['git','rev-parse','HEAD'], text=True).strip()+'\n', encoding='ascii')"
```

For Docker builds where the platform cannot pass a build argument, or native
builds without a trusted checkout SHA, leave the revision `unknown`; a runtime
environment label or the static app version is not proof of the deployed code.
Do not commit the generated file. If the platform supports build args but does
not run the provided Dockerfile, confirm the actual build path before relying
on the metadata.

After CI succeeds, record the previous deployed backend build and compatible
DB revision, retain the DB snapshot and encryption setting, then redeploy the
backend. Check both endpoints from Windows PowerShell without an API key:

```powershell
curl.exe -i https://api.conduplex.my.id/healthz
curl.exe -i https://api.conduplex.my.id/readyz
```

Confirm HTTP 200 on each, and compare the full revision with the intended
source commit if build metadata is available. A healthy response alone does
not prove which build is running. This patch adds no migrations. If an app
regression requires rollback, prefer the previous compatible app build over
a database restore (which can discard newer writes). Do not restore a
snapshot or downgrade schema just to diagnose readiness.

## 3. Reverse Proxy (Long SSE Timeouts)
Slow local CPU models can spend >100 s reading prompts before the first token. Harness emits `: keepalive` every 15 s, and your reverse proxy **must disable buffering and allow long read timeouts**:

### Nginx
```nginx
server {
  listen 443 ssl http2;
  server_name chat.example.com;

  client_max_body_size 12m;

  location /api-backend/ {
    rewrite ^/api-backend/(.*)$ /$1 break;
    proxy_pass http://127.0.0.1:8000;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header Connection "";
    proxy_buffering off;
    proxy_cache off;
    proxy_read_timeout 3600s;
    proxy_send_timeout 3600s;
  }

  location / {
    proxy_pass http://127.0.0.1:3000;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
  }
}
```

### Caddy
```caddy
chat.example.com {
  handle_path /api-backend/* {
    reverse_proxy 127.0.0.1:8000 {
      flush_interval -1
      transport http {
        read_timeout 1h
        write_timeout 1h
      }
    }
  }
  handle {
    reverse_proxy 127.0.0.1:3000
  }
}
```

## 4. Backups
Schedule `scripts/backup.sh` via cron (e.g., `0 2 * * * /srv/harness/scripts/backup.sh`) and periodically test `scripts/restore.sh` against a staging database.
For managed PaaS, retain the database snapshot and the original encryption
setting; if chat attachments are used, verify the API upload volume and its
backup separately. A DB snapshot does not necessarily contain upload bytes.
