# Harness

General-purpose multi-user AI assistant web app connecting to any OpenAI-compatible model endpoint.

## Stack
- **Web** (`apps/web`): Next.js (App Router, TypeScript strict, Tailwind CSS), Vitest
- **API** (`apps/api`): FastAPI (Pydantic v2, async), SQLAlchemy 2, Alembic, pytest
- **Database**: PostgreSQL 16

## Quick Start
1. Copy `.env.example` to `.env` and fill in secrets.
2. Start all services with Docker Compose:
   ```bash
   docker compose up --build
   ```
3. Endpoints:
   - Web UI: `http://localhost:3000` (health: `/api/health`)
   - API: `http://localhost:8000` (health: `/healthz`, `/readyz`)

## Local Development
- Web: `pnpm install`, `pnpm lint:web`, `pnpm typecheck:web`, `pnpm test:web`, `pnpm build:web`
- API: create `.venv` in `apps/api`, `pip install -e ".[dev]"`, then run `ruff check .`, `mypy app`, `pytest`.

## Operations & Security
- Deployment & reverse proxy (long SSE timeouts): `docs/DEPLOYMENT.md`
- Security review checklist: `docs/SECURITY.md`
- Backups & restore: `scripts/backup.sh`, `scripts/restore.sh`
