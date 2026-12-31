# Security Workspace — phase 1: local metadata preview

Admin navigation: **Security Workspace** (`/security`). This is a browser-only preview, not a security scanner or live ARTEX connector. It uses the existing `/auth/me` role check; no new backend route or stored data exists. The UI does not ingest raw HTTP requests, headers, body, traffic packages, or live targets. No provider calls.

## Verify safely

1. Sign in as an administrator and open Security Workspace. An ordinary account cannot access the import UI.
2. Review `docs/examples/security-preview.synthetic.json`, tick the metadata review checkbox, and import it. Confirm one synthetic medium finding, no claim of verification, and project/source/finding identity.
3. Import it again: the count remains one. A conflicting record with the same identity is rejected without modifying the previous view. Click Clear preview or leave the page.
4. Verify QA remains separate: no health check resolves a security finding. The sample does not prove an actual vulnerability.

## Contract v1

One strict JSON document: `schema_version: 1`, `format: "harness-security-preview"`, `findings` (1–100 objects). Each object contains only:

- `project`, `source_instance`, `finding_id`: stable case-sensitive identifiers (1–80 ASCII alphanumeric, dot, hyphen, underscore; alphanumeric first).
- `provenance`: `synthetic` or `operator-reviewed` (a claim, not authenticated provenance).
- `severity`: critical, high, medium, low, info.
- `title` (120 characters), `summary` and `remediation` (500 each): short reviewed plain text; no control characters. No links or markup are evaluated.
- `observed_at_utc`: valid ISO UTC timestamp, with optional three-digit fractional seconds.

Bounded to 64 KiB per file, 100 unique findings per in-memory preview. Duplicate identity is project + source instance + finding ID. Exact duplicates are idempotent; conflicts reject the whole import. No persistence or cross-account sharing. Reloading or clearing removes the preview.

Before using actual evidence, obtain explicit asset authorization, manually review and redact metadata, and map fields to this schema. Do not upload native ARTEX exports directly: the installed release's actual finding schema needs separate verification. No raw HTTP, credentials, secrets, personal data, or exploit instructions should be placed in the text fields. The importer cannot guarantee that text is secret-free.

Future work (not implemented): mapping a reviewed export from the pinned ARTEX release, durable access-controlled records and audited retest evidence, then optional bounded analysis via the existing Harness model gateway. No automatic testing or scanning from this preview.

## Phase 2: offline ARTEX findings metadata converter

ARTEX Core v0.7.2 (commit `1418228fc374b9df6bcb2fa1dded695571bf7ceb`) exposes its
[Findings JSON export](https://github.com/BaaRai/ARTEX/blob/v0.7.2/server/server.go#L2748-L2848)
as a JSON array of [FindingDTO objects](https://github.com/BaaRai/ARTEX/blob/v0.7.2/server/dto.go#L514-L549).
The standalone `finding_id` and `id` are identical in this export; `ts` is the
record's creation timestamp (not necessarily the time of the latest verification).
Unlike Markdown/ZIP, JSON does not contain original HTTP body files, but can
still carry sensitive free text, report content, asset labels and evidence metadata.

The converter runs locally, with Python standard library only. It keeps the two
matching standalone IDs, recognized severity and workflow status, creation time
(normalized to UTC), and bounded traffic count/evidence version. The source text,
name, class, raw evidence, assets, headers, bindings, and every other field are
discarded. The output uses a generic title and a review reminder; it does not
invent a vulnerability description, fix, or verification result. Keep the source
file private and use a single explicitly authorized project per export. IDs are
scoped to the supplied stable source instance and project. Do not reuse the same
source instance identifier for a reset/replaced ARTEX database.

**Smoke test without a real finding or model call:** from the Harness repository
on PowerShell:

```powershell
cd D:\harness\apps\api
python -m app.evals.artex_metadata --input ..\..\docs\examples\artex-findings.synthetic.json --output "$HOME\Downloads\artex-preview-demo.json" --project synthetic-lab --source-instance artex-demo --provenance synthetic
```

Use a new output filename if one exists; the converter never overwrites.
Review the generated file and import it via Security Workspace. Expect one
`Medium` synthetic record with ID `artex-42`. There must be no raw evidence markers.

When an existing **authorized, reviewed** real finding is available, in ARTEX
select only the relevant findings, then choose Export > Selected > JSON. Save
the file privately. Do not use Markdown/ZIP or export all unrelated assets.
Run the same command with its private input path, a fresh output filename,
the intended project and stable instance identifiers, and
`--provenance operator-reviewed`. Nothing is transmitted by the converter or
preview. Review the output before import. If needed, the operator may replace
the generic title/summary/remediation with independently reviewed safe text
within the preview schema bounds. A source workflow label such as "confirmed"
is not verification by Harness. Ingestion into durable storage, retests and
optional AI analysis remain separate future stages.

Input is bounded to 1 MiB and 100 findings, and output to 64 KiB.
Malformed JSON, mismatched or duplicated IDs, unknown statuses/severity, invalid
timestamps/counts, or oversize output fail rather than partially converting.
Source data is never included in error messages. No model, network, shell,
database, ARTEX runtime or deployment changes are needed. The serialized fixture
is source-contract-shaped synthetic data, not an actual export from the lab.

## Phase 3: private persisted metadata (opt-in)

The local import and synthetic demo still work. Import itself sends nothing to
the backend. To save, use a separate explicit storage consent in the
**Temuan tersimpan** panel. Only records declaring `operator-reviewed` are
eligible; a synthetic or mixed preview cannot be saved. Review and sanitize
titles, summaries and remediation before consenting; neither a label nor the
validator independently proves the accuracy, authorization, or secrecy of text.

The backend exposes session-authenticated, admin-only GET/POST
`/admin/security/findings` and POST `/admin/security/findings/remove`. Mutations
require the existing CSRF token and explicit review/removal confirmation.
Records belong to the signed-in account, never a client-supplied user ID.
Other administrators cannot see them. One bounded collection per account
holds up to 100 distinct identities and 64 KiB of serialized metadata, with
revision-based compare-and-swap to prevent lost concurrent updates. Identical
reimports are idempotent; conflicting metadata or stale revisions reject the
entire change. Refresh before retrying. Removing an individual record requires
confirmation. Findings are included in the owner's own account data export and
are deleted by account deletion (foreign key cascade). No raw evidence,
model, task dispatch, live ARTEX API, or automated QA status update is added.

### Rollout

Migration `0017_security_findings` creates one new table; no existing data is
changed or seeded. Take a DB snapshot before deploying the backend from the
merged revision. Verify migration/startup and liveness/readiness; unauthenticated
GET `/admin/security/findings` should return 401. Then redeploy the frontend.
Do not reset or downgrade the database to test; earlier app revisions may not
recognize the new head.

Safe live smoke: sign in as administrator, confirm saved count is 0 for a
fresh account, import the synthetic converter fixture, confirm its preview
works but the storage button cannot be used, then clear/reload. A non-admin
must not access the page or API. Do not relabel a synthetic example or seed
fake production findings. Persistence, deduplication, conflict detection,
account isolation, explicit deletion and cascade are exercised in automated
fixtures. Actual saved data requires an existing authorized, operator-reviewed
finding; no need to create one merely to test the production path.

## Phase 4: optional, tool-free finding analysis

Only administrator-owned, explicitly reviewed **stored** findings can be selected.
Choose a configured model (built-in or own BYOK, never automatic model routing).
Click Preview input to inspect the exact JSON metadata and deterministic token
estimates **without a model call**. The preview shows system, finding, tool
and total local estimates and the existing configured maximum output. The
metadata includes the title, severity claim, summary, remediation claim and
observed UTC. Source/project/finding IDs, full ARTEX reports, raw HTTP, chat
history and tool schemas are not sent. Identifiers scope the local cache, not
the provider data. No meaningful reviewed text is silently truncated.

Known injection, secret and PII patterns are rejected before submission. The
fixed system message treats JSON as untrusted data and requests defensive risk
explanation, missing evidence, remediation and non-invasive verification only.
Detection is incomplete, so the operator must review the metadata and explicitly
agree to send it to the selected model provider. The real call uses the
existing API completion pipeline, capacity/rate/quota/cost checks, guard, model
context and max-output configuration, and usage accounting. It uses a fixed
low temperature and permits only exact response cache hits for matching user,
finding identity, model configuration and prompt; similarity cache is disabled.
No new arbitrary output ceiling, tool access, agent loop, model substitution or
automatic task/retry is introduced by this feature. An existing provider
compatibility probe can still occur in the shared transport. Provider errors
can still consume tokens; never infer they are free. Output is displayed as
plain text, not executed; no finding status or collection is updated.

No database migration. The admin routes are POST
`/admin/security/findings/analysis/preview` and POST
`/admin/security/findings/analysis`. Both use CSRF and account scope; execution
also requires capacity admission, explicit confirmation and matching preview
fingerprint for selected model, record and collection revision. The preview
estimate is not an invoice, and the actual request may be rejected or limited
by the existing daily quota/model/context/USD budget. Cache results and gateway
usage counts are shown separately. A real provider call is optional.

Offline tests mock the provider and verify 0 calls in preview, one inference for
unchanged exact cacheable input, a cache HIT on repetition, a MISS for different
finding identity, no tools, no unauthorized calls, guard rejection and existing
quota checks. No live finding need be created for verification. On production,
confirm the authenticated analysis panel appears with its empty-state notice
until there is an actual authorized, reviewed stored finding. Do not save or
relabel the synthetic demo. No live task or provider call is required.

### Native ARTEX token efficiency is a distinct problem

An ARTEX-native chat or agent has its own system prompt, history and tool schema.
The new finding analysis path does **not** intercept those requests or claim
to shrink them. First identify whether the request used Harness or a direct
provider: compare the exact request period in Usage, model and API profile
using a dedicated API key (do not share key values). Review only numeric
telemetry: estimated system/history/tool/input tokens, provider-reported input
and output if present, cached input tokens, and request status/ID. Do not
export raw LLM recordings, which may contain secrets or target evidence.
An aggregate provider total cannot establish prompt injection, tool overhead,
or cache effectiveness on its own.

The existing standard versus Compact profile is opt-in and currently recognizes
specific repeated coding-agent context; do not assume the same reduction for
ARTEX. Preserve system instructions, tool definitions and message ordering
where they are semantically required. Optimize the read-only reporting workflow
by keeping stable prompts, selecting only the relevant reviewed metadata, using
one call with no conversational history or tool schema, and using exact hits
only when evidence matches. Measure provider-reported tokens and cache read
separately from local estimates; no paid repeat benchmark or unrestricted
agent execution is necessary.
