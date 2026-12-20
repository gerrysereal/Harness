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
docker compose up -d --build api web
```
Keep API at **1 worker** (`uvicorn app.main:app`) for in-process FIFO queue and rate limiting.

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
