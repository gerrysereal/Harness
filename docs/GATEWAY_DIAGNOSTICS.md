# Gateway diagnostics

The Usage page distinguishes durable usage rows from recent gateway diagnostics.

- Known authenticated local 400/404/429 and catalog-empty rejections that have
  not reached the provider receive a diagnostic code and request ID. Existing
  budget and retry rejection rows remain in the usage ledger instead. Unknown
  errors are not assumed to be locally rejected.
- If the short completion accounting transaction fails, a reconciliation
  warning retains its request ID, classified token counts, and provenance.
  A failed commit can be ambiguous; the warning is not a replacement usage
  row, evidence that a provider charged a specific amount, or proof a row
  does not exist. Compare the request ID with persisted usage and the provider
  record. Do not automatically repeat a model request.
- Diagnostics are scoped to the authenticated owner and included in the
  account export. There are two independent process-local buffers (128 entries
  each, latest 20 per category per account, last 24 hours displayed). Restart,
  worker changes, or eviction may hide past diagnostics. No new database writes
  or services are needed. The absence of warnings is not a billing guarantee.
- The API Keys page offers a read-only exact ID check against the enabled
  local catalog for the current account. It is not a provider health,
  credentials, quota, or model capability test; no inference is dispatched.

No admission limits, API authentication, model routing, scopes, or context
handling are changed. Existing usage records remain the source of quota totals.
