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

## ARTEX Connector — phase 1 (health only)

ARTEX remains inside its separate private VPS; no shell, task dispatch, target,
tool, model, traffic, evidence or finding API is exposed through this connector.
The only integration in this phase is a one-way status receipt. The sender
reads the pinned ARTEX Core loopback health endpoint
(`http://127.0.0.1:8787/api/health`) and sends the two-field JSON
`{"version":1,"health":"ok"}` or `{"version":1,"health":"unavailable"}`.
It does not forward the health response body, network addresses, or credentials.

1. On the Harness backend only, configure `ARTEX_STATUS_OWNER_ID` with the UUID
   from the intended administrator's own account export (`user.id`), and
   `ARTEX_STATUS_TOKEN` with a **new, dedicated, random** token (e.g. generate
   privately with `python -c "import secrets; print(secrets.token_urlsafe(32))"`).
   Do not use a Harness model key, ARTEX account password, or QA token.
   The connector is disabled unless both settings are valid. No migration.
2. After deploying backend and frontend, copy only
   `apps/api/app/evals/artex_status.py` to the authorized ARTEX VPS.
   Python standard library is sufficient; no package install, Docker socket,
   or database access is required. Keep the ARTEX panel private.
3. In the VPS shell, set `ARTEX_STATUS_INGEST_URL` to your Harness HTTPS endpoint
   ending in `/security/artex/status`. Read the same dedicated token into the
   environment without echoing it. Run once, for example:

   ```bash
   export ARTEX_STATUS_INGEST_URL='https://api.conduplex.my.id/security/artex/status'
   read -rsp 'ARTEX status token: ' ARTEX_STATUS_TOKEN
   export ARTEX_STATUS_TOKEN
   printf '\n'
   python3 artex_status.py --once
   unset ARTEX_STATUS_TOKEN
   ```

   Expected on a healthy local console: `ARTEX health=ok delivered=true`.
   No AI tokens or assessment operations are used.
4. Open Security Workspace as the configured owner and click Refresh status.
   It should show a connector-reported healthy state and server receipt time;
   another administrator sees disabled. A receipt older than 180 seconds shows
   stale, not healthy. The receipt is process-local; backend restarts and
   multi-worker routing can lose it. Once the one-shot test is verified, an
   operator may explicitly use `--loop` in the same dedicated VPS session to
   send once per minute (Ctrl+C stops it). The sender never accepts commands.
   For persistent multi-worker status, storage can be added separately.

The ingress accepts only the exact version and health enum, 256 bytes max,
rejects extra fields/duplicate keys, and rate-limits accepted heartbeats.
Operator-configured HTTPS is required; neither URL follows redirects and
the local GET never receives the connector token. The admin read requires
a session and is scoped to the configured owner. The status is **not** proof
that the ARTEX runner, model integration, tools or assessment actually work.
Reviewed findings still use the existing explicit import/review workflow.

### ARTEX reviewed metadata inbox (connector phase 2)

Optional one-way transfer of the canonical, already-reviewed metadata produced
by the offline ARTEX converter above. No ARTEX endpoint, task dispatch, tool
control, raw export, evidence content, target URL, or model request is involved.
The receiver accepts only the converter's fixed title, workflow/count summary,
remediation text, stable ID, timestamp and severity. It verifies a single
configured project and source-instance identifier; those labels are operator
claims, not proof of authorization or verification.

Configure backend only: reuse the existing `ARTEX_STATUS_OWNER_ID` admin UUID;
set `ARTEX_FINDINGS_TOKEN` to a new random token distinct from health and QA
tokens, `ARTEX_FINDINGS_PROJECT=synthetic-lab`, and
`ARTEX_FINDINGS_SOURCE_INSTANCE=artex-demo` for the synthetic smoke test.
No DB migration. Keep the ARTEX console private. Reconfigure the project/source
only after deciding the authorized scope.

Example from a trusted checkout on the VPS, using synthetic data (no model calls):

```bash
python3 apps/api/app/evals/artex_metadata.py \
  --input docs/examples/artex-findings.synthetic.json \
  --output /tmp/artex-sync-demo.json --project synthetic-lab \
  --source-instance artex-demo --provenance synthetic
python3 apps/api/app/evals/artex_findings_sync.py \
  --input /tmp/artex-sync-demo.json --project synthetic-lab \
  --source-instance artex-demo --check
export ARTEX_FINDINGS_INGEST_URL='https://api.conduplex.my.id/security/artex/preview'
read -rsp 'ARTEX preview token: ' ARTEX_FINDINGS_TOKEN
export ARTEX_FINDINGS_TOKEN
printf '\n'
python3 apps/api/app/evals/artex_findings_sync.py \
  --input /tmp/artex-sync-demo.json --project synthetic-lab \
  --source-instance artex-demo --send-reviewed
unset ARTEX_FINDINGS_TOKEN
```

For real reviewed defensive metadata, the operator selects the local export,
runs the existing converter offline, examines the complete normalized preview
and explicitly chooses `--send-reviewed` using the configured scope. Do not
send raw exports or secrets. No automatic export collection or repeating job.
In Security Workspace, select **Load ARTEX preview**. It merges with the local
preview using the existing identity/conflict rules. Existing explicit consent
is required to persist; synthetic records cannot be saved. No upload writes
a findings collection. A successful delivery replaces the single pending batch
per process, accessible for 15 minutes; expired data is discarded on access.
It is not a durable queue; restarts and multiple workers may lose the batch.
Review and save before replacing it; a stale or missing inbox is not proof that
there are no findings. Limits: 64 KiB, 100 records, 10 seconds between accepted
uploads. Separate token rotation and scope changes invalidate the old receipt.

### Project Registry (connector phase 3)

The registry controls **only the intake of reviewed metadata labels**; it has
no target addresses, scan configuration, job execution, model calls or network
access. An operator's registration is an intake consent claim, not verification
of authorization to test an asset. Keep ARTEX private and independently scoped.

Migration `0018_security_projects` adds owner-scoped records with a DB-enforced
20-label cap, unique project/source pair, provenance, timestamp and immutable ID.
Account export includes the registry; account deletion cascades. Only the
configured connector owner can list/add/remove entries; writes require the
existing session and CSRF token. Source instance remains fixed by the VPS config.
Removing a registration revokes future inbox deliveries and access to its pending
receipt, but does not erase previously loaded browser previews or saved findings.

Existing deployments remain in legacy ENV mode by default. After backing up the
database and deploying both services:

1. Open Security Workspace and register `synthetic-lab` with Synthetic/demo provenance.
   In legacy mode labels can be prepared without impacting existing delivery.
2. Set `ARTEX_FINDINGS_REGISTRY_ENABLED=true` on the backend and rebuild/redeploy
   once. Keep the distinct token, admin UUID and configured source instance.
   The legacy project ENV is ignored while registry mode is enabled; no fallback.
3. Update the standalone `artex_findings_sync.py` sender to this release so it
   includes the explicit project label header. Repeat the synthetic transfer
   above; the dashboard must load the demo preview but refuse persistence.
4. Revoke the demo label; later deliveries for that label must be rejected.
   Register labels from the dashboard without changing project ENV again.
   Only use explicitly reviewed defensive metadata, not raw findings or traffic.

The same one-batch process-local inbox, TTL, upload size and review-before-save
semantics apply across all registered projects. The sender never accesses the
ARTEX API. Multiple workers and restarts can lose the pending preview.

### Per-project metadata inbox (connector phase 4)

Registry mode now retains up to 20 independent pending batches (one latest batch
per registered project, max 64 KiB/100 entries each; at most 1.25 MiB serialized
metadata per backend process, plus object overhead). The legacy ENV mode retains
one inbox. No migration, extra service, model calls or automatic tool execution.

The inbox list returns only project labels, reported counts and receipt state.
In Security Workspace, refresh inboxes, select a project and load its preview.
A different project's data is rejected before merging into the local preview.
The existing explicit storage consent, 100-record preview cap, deduplication and
synthetic persistence prohibition still apply. Clear the local preview when
testing separate projects independently.

Expiry is per batch (15 minutes); on access the server drops expired payloads and
keeps only timestamps to show the expired state. Revoking registration or changing
connector owner/token/source/mode discards corresponding pending data. The
10-second acceptance interval remains connector-wide, not per project. Restarts
and multi-worker routing can lose the in-memory batches. No additional environment
variables or sender changes are required after connector phase 3.
