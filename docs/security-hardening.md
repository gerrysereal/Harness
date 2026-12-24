# Security hardening — lightweight VPS/PaaS

Patch base: 9df3faa. No new services, dependencies, database migrations, or external model.
Use **one API worker**; all current rate limits, cache and admission control are process-local.
Tune MAX_INFLIGHT_CHAT_REQUESTS down (for example 4–8) if RAM or upstream capacity is limited.
Each account has one in-flight chat at a time, across web and API. A concurrent request gets
429/Retry-After. Accounting still uses a daily soft limit: one completion may cross the
remaining quota and the next request will be rejected. Strict cross-worker/prepaid budget
requires a database reservation design, not this in-memory admission guard.

## Deployment
- Set APP_ENV=production, COOKIE_SECURE=true, strong APP_SECRET_KEY and Fernet
  MODEL_KEY_ENCRYPTION_KEY. Keep the database port private and require HTTPS.
- Existing admins stay admins. For a fresh installation, reserve ADMIN_BOOTSTRAP_EMAIL,
  set ADMIN_BOOTSTRAP_TOKEN using at least 32 random characters, and POST /auth/signup with
  email, display_name, password and admin_bootstrap_token over HTTPS. Keep the token out of
  logs, shell history and frontend code. Clear ADMIN_BOOTSTRAP_TOKEN after setup.
  Production login and /auth/me no longer auto-promote by email.
- BYOK requires public HTTPS in production, with IP pinned per outbound request and the
  requested hostname preserved for Host/TLS verification. MCP and web fetch also use
  public-only pinning. Admin-configured trusted model endpoints still support local Ollama.
  Apply network egress restrictions as defense in depth. Test actual provider connectivity
  in staging before deployment because some PaaS networks rely on outbound proxies.
- New MCP servers default to admin-only. Existing allow_all_users settings remain intact.
  Explicitly choose allowed tools. Tool-result cache now includes actor ID/role and server
  configuration. Downstream AgentWorkbench must independently enforce signed/service-authenticated
  actor identity and sandbox restrictions; its implementation is not in this repository.

## Cache, guard, and API
Exact and semantic entries are scoped to account, source, role, model configuration,
generation limits and guard settings. Semantic cache also scopes to non-query context;
it is advisory only and is not used on web requests with tool schemas, files, images or RAG
or API tool conversations. Cache entries larger than 32,768 characters and semantic prompts
above 4,096 characters are not cached. Smaller LRU defaults: exact 128, semantic 64,
tool 64. Tune RESPONSE_CACHE_ENTRIES, SEMANTIC_CACHE_ENTRIES, TOOL_CACHE_ENTRIES
to the available RAM at startup. Cross-account reuse is
intentionally disabled. Provider KV-cache and deterministic compression remain available.

When output filtering is enabled, text is buffered and checked before any content delta is
sent, to catch tokens split across chunks. Keepalives continue but time-to-first-visible-text
can increase. Reasoning fragments and partial tool arguments are not streamed raw to the UI
under output guard. This favors correctness over immediate raw-token streaming. Upstream
response size and error detail are capped. Guard regexes are not a guarantee against all
secrets or prompt injection; validate with staging data.

OpenAI-compatible API now assembles function tool-call deltas, returns finish_reason=tool_calls,
preserves tool_call_id and prior tool calls on subsequent messages, forwards temperature and
tool_choice, and clamps max_tokens to the model's configured maximum. It passes client tool calls
back to the IDE; it does not autonomously execute MCP in the OpenAI API route.
Guard blocks executable tool output containing recognized sensitive values instead of changing
arguments. Tool conversations that exceed available context are rejected rather than silently
orphaning tool results.

Run `pytest -q`, `ruff check .` and `mypy app` from apps/api. Regression fixtures are local
and use synthetic data, mock providers and SQLite; they do not access the deployment.
