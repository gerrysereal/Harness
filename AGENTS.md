# Harness Engineering Guidelines (AGENTS.md)

## Architecture & Scope
- Monorepo: `apps/web` (Next.js App Router, strict TS, Tailwind, Vitest) and `apps/api` (FastAPI, Pydantic v2, async SQLAlchemy 2, Alembic, pytest).
- No local model training/hosting; connect only to admin-configured OpenAI-compatible endpoints.
- Do not add unrequested libraries, features, or tools.

## Hard Constraints
- Keep system prompts < ~400 tokens and append-only message history for prompt-cache stability.
- Count tokens per model and enforce context budget (`context_limit - max_output - margin`).
- SSE streaming sends headers immediately, `: keepalive` every 15 s, queue position events, and cancels upstream on stop/disconnect.

## Security (Non-Negotiable)
- Argon2id passwords, HttpOnly/Secure/SameSite cookies, CSRF protection, strict CORS allowlist, security headers, rate-limited auth.
- Scope every query by `user_id`; admin routes require admin role.
- Treat uploaded files and web content as untrusted DATA wrapped in delimiters; never execute uploads.
- Secrets only in env; encrypt model API keys at rest; never log prompts, keys, or tokens by default.

## UI & Design System
- Default Indonesian (`id`), English (`en`) supported. Mobile-first, light & dark themes.
- Use CSS design tokens from `src/app/globals.css`, one accent color (`--accent`), real copy, and explicit loading/empty/error states.
