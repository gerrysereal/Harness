# API token budget and Cline — small VPS/PaaS

Based on 7b24351. No new service or dependency. Keep one API worker.
This change includes one additive Alembic migration (0013_api_usage_breakdown),
four nullable columns on usage_logs. Back up PostgreSQL before redeploying;
production startup/Docker already runs Alembic. Historical records remain intact
and their provenance is displayed as unknown rather than guessed. Roll out API
first, then frontend.

## Settings

- API_MAX_INPUT_TOKENS=16384: reject oversized *estimated* API inputs before contacting
  provider. A value of 0 disables this deployment cap, not model context validation.
- API_MAX_OUTPUT_TOKENS=4096: cap model/request output; set 2048 for short coding tasks
  if quality permits. 0 uses model limit only.
- API_ENFORCE_ESTIMATED_QUOTA=true: on cache misses cap output to the remaining
  estimated daily quota. Reject if estimated input alone would consume the quota.
  Serving scoped, zero-provider-token cache hits remains possible at the quota.
  Estimates are model-independent heuristics, not exact tokenizer counts or hard spending
  guarantees. Providers may add unseen context and report a different count. Existing
  single-worker admission protects concurrent requests per account; multiple workers,
  API provider hidden prompts, and web agent multi-step usage are not hard-budget reservations.
- Actual reported tokens remain the accounting source when supplied; estimates fill
  missing fields. Confirmed pre-inference HTTP 4xx rejections with no generated content
  or usage are logged as rejected and count zero provider tokens; estimates remain visible.
  Other errors/timeouts remain conservatively estimated. Historical usage is never rewritten.
- Existing daily quota resets at midnight UTC (07:00 WIB). Admin Users can now set
  token quotas individually; do not raise quotas for all users just to run a test.

## Cline behavior

The OpenAI-style API no longer adds the web chat personality system prompt.
Client-supplied system messages and tool protocol are preserved; the gateway does
not silently remove tool definitions, user context, or past tool-call/result pairs.
Ordinary tool-free requests retain existing deterministic compression and scoped cache.
When tools are present, the gateway must not replay cached completions: doing so can
replay stale actions. Provider prefix caching remains available when supported.

The gateway requests streaming usage from the provider, remembers explicitly unsupported
stream_options for the current process, and forwards usage and cached-token details
when the IDE requests stream_options.include_usage. Estimates include system,
history (including tool results/call arguments), and tool schema separately.
Input caps and output caps are protection, not automatic compression of Cline's
client-generated context. Use a fresh focused task, avoid unnecessary tools or huge
rules files, let the client compact context, and use provider/model prompt caching
where supported. Do not claim a percentage of savings until a matched real task is
benchmarked. Changing model, task or history is not an A/B benchmark.

## Verification

After backend redeploy, check /healthz and /usage/me as an authenticated test account.
Confirm migration revision 0013, then run one short tool-free chat (MISS then HIT on
identical request) and one small Cline task. Dashboard shows daily API/web and per-model
totals, as well as historical cumulative stats. Headers include X-Harness-Estimated-Input,
-System, -History, -Tools and -Max-Output on misses. A 400 input-limit error means no
upstream call; 429 indicates insufficient daily estimated budget.
Run pytest, Ruff, mypy, frontend lint, typecheck, tests, and a production build in CI/staging.
