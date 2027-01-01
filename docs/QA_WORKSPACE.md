# QA Workspace — Phase 1: CI evidence

This phase makes the existing Harness regression tests and synthetic compact
benchmark visible as reproducible evidence. It does **not** add a hosted
runner, dashboard endpoint, production database job, penetration-testing
tool or new service.

## How to use it

1. Open the [CI run list](https://github.com/gerrysereal/Harness/actions/workflows/ci.yml).
2. Select a pull request or main-branch run, and open its **Summary**.
3. Read the API and Web QA job summaries. Download the corresponding
   `qa-api-evidence` or `qa-web-evidence` artifact (14-day retention) for
   `qa-report.json` and `qa-report.md`.
4. Compare the tested revision (the checkout SHA, which can be a PR merge SHA)
   and CI run ID, check outcomes and regression counts. Both jobs must pass
   before interpreting the release as CI-green.

The API check runs Ruff, mypy, pytest (the existing mock/in-memory fixture
suite) and the structural compact benchmark. The Web check runs ESLint,
TypeScript and Vitest. Reports are emitted even after a failed check if the
job can still execute the reporter. Dependent checks may be skipped; a
cancelled job or runner failure may produce no report. No report is not a pass.

### Status semantics

- `passed`: required checks succeeded and at least one test passed.
- `passed_with_skips`: same, with skipped tests explicitly counted.
- `failed`: a required command failed or its successful output was invalid.
- `incomplete`: required work skipped/cancelled or no tests passed.

The JUnit counts are actual test cases (including error and skip counts).
A failure exit still fails CI; a missing/invalid successful report fails
the evidence step. Reports contain **aggregate** counts and allowlisted
synthetic benchmark measurements, not raw JUnit logs, prompts, API keys,
real usage data, environment values or failure messages. The ordinary CI
logs remain available separately for debugging.

The five benchmark scenarios compare cumulative local input estimates for
identical Standard/Compact histories. The benchmark makes zero provider
calls, so do not attribute its values to actual token billing, model
quality or real Cline performance. Do not use Admin → Run Eval to reproduce
this evidence: those evaluations can invoke a real provider.

## Local smoke check (PowerShell)

Run from a clean developer checkout with the normal development dependencies
installed (not on a production container or against a production database).
For a quick benchmark only:

```powershell
cd D:\harness\apps\api
python -m app.evals.compact_benchmark
python -m pytest -q tests/test_qa_evidence.py
```

For complete API and Web evidence, use the actual CI run and artifacts; this
avoids manually attributing statuses to command output.

## Next phase

The versioned JSON format (schema version 1) can become an input to a
read-only QA Workspace page with revision/run provenance. Any future
execution service should be separate, scoped to authorized test environments,
resource bounded, and never receive production provider keys. CI evidence
does not prove a production deployment, complete security or a CVE.

## QA dashboard (Phase 2)

Administrators can open **QA Workspace** (`/qa`) from the chat sidebar.
It automatically loads the newest CI **main push** through GitHub's public
read-only REST API, including a queued, failed or cancelled run instead of
looking for the last successful run. The page then reads the run's exact
attempt jobs and run-level artifact metadata. There is no polling; Refresh
does another bounded request, and failed refreshes visibly leave the previous
snapshot stale. GitHub may rate-limit unauthenticated requests.

The default public repository is `gerrysereal/Harness`. To operate a public
fork, set the frontend **build-time** variable
`NEXT_PUBLIC_QA_REPOSITORY=owner/repo` (Docker build argument supported).
Rebuild only the frontend. This variant uses the repository's `ci.yml`
workflow, main branch and push events. Private repositories are not supported
by this anonymous client. The requests come directly from the admin's
browser, without Harness cookies, API keys, a GitHub PAT, or a backend proxy.
No service, database, runner, or provider calls are added.

### View detailed reports

1. Open the latest run's API/Web artifact links (GitHub sign-in can be
   required for download), extract the archives.
2. Select their `qa-report.json` files in the QA Workspace. Up to two files
   (128 KiB each) are accepted. The JSON is validated against schema v1, the
   selected run ID and tested revision; unknown or inconsistent data is
   rejected. The browser keeps the imported aggregates only in memory;
   nothing is sent to the Harness API, GitHub, or persistent storage.
3. Read the actual pass/fail/error/skip counts and the compact benchmark
   estimates. Do not confuse the separately fetched GitHub job outcome with
   locally imported report status. Matching run and revision does not prove
   authenticity or a specific run attempt; artifacts are run-level and
   ambiguous duplicates are not selected. Refresh clears imported reports.

GitHub artifacts require authenticated download in some cases: this page
does not invent counts from metadata or silently use a personal token.
Unimported data is explicitly unavailable. For future automated report
ingestion, first define a trusted authenticated read-only or signed evidence
channel. This phase does not execute arbitrary commands or test targets from
the dashboard.

## QA Runner (Phase 3 — registered HTTP contracts)

A separate, opt-in worker performs only operator-configured HTTPS GET
contract checks (HTTP status and optional top-level JSON string equality).
It does not scan, execute commands, discover endpoints, follow redirects,
send target credentials, use provider keys, or invoke a model. Start with
public health endpoints of a project you own or have explicit test permission
for. Private/internal network destinations, arbitrary ports and credentials
in URLs are rejected; a private-network test runner requires a separately
approved and isolated network design.

The worker pins public DNS results using the existing HTTPS-only transport,
preserves TLS/Host, uses no environment proxy, and caps checks at 6/project,
4 projects/worker, 8 seconds/check and 16 KiB JSON bodies. It sends only
sanitized outcomes, expected/observed status, latency and timestamps to
Harness over HTTPS. Raw responses, target URL, secrets and exception
messages never enter evidence. The receiver caps report bodies at 32 KiB.
A dedicated token authorizes report ingestion only, scoped to the configured
project IDs; it is not a Harness user or provider API key. The admin view
requires an active admin session. The latest report per project is stored
atomically; older or duplicate timestamps cannot overwrite newer reports.
The UI refreshes on page open/manual refresh, with no polling or inference.

### Rollout

1. Before deploying backend, take the Runara PostgreSQL snapshot and record
   the prior build. Migration `0015_qa_runner_latest` creates one new table,
   changes no existing table. Do not reset or downgrade the live database
   just to roll back. An older backend binary lacking the new migration may
   refuse to start against a newer schema; use a reviewed compatibility
   rollback or recovery plan.
2. Enable only if desired: set backend secret `QA_RUNNER_TOKEN` to a
   dedicated random URL-safe token, and `QA_RUNNER_PROJECTS=harness`.
   Generate privately with `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
   Do not paste the generated token in chat/GitHub or use a shared account
   API key. Without a valid token plus project list the receiver is disabled.
   The UI still shows existing GitHub CI.
3. Deploy backend, confirm `/healthz` and `/readyz`, then deploy frontend.
   Use the same dedicated token on the worker; never give it DB credentials,
   production encryption keys, model credentials or admin session cookies.
4. Start a one-shot worker **only** after confirming permission and exact
   test endpoints. The example below is for your own Harness deployment.
   Run from an installed dev checkout:

```powershell
cd D:\harness\apps\api
$secret = Read-Host 'Dedicated QA runner token' -AsSecureString
$env:QA_RUNNER_TOKEN = [pscredential]::new('qa',$secret).GetNetworkCredential().Password
$env:QA_INGEST_URL = 'https://api.conduplex.my.id/qa/runner/report'
$env:QA_RUNNER_CONFIG = @'
{"interval_seconds":300,"projects":[{"id":"harness","checks":[{"id":"health","url":"https://api.conduplex.my.id/healthz","expected_status":200,"json_key":"status","json_value":"ok"},{"id":"ready","url":"https://api.conduplex.my.id/readyz","expected_status":200,"json_key":"status","json_value":"ready"}]}]}
'@
try {
  python -m app.evals.qa_runner --once
} finally {
  Remove-Item Env:QA_RUNNER_TOKEN -ErrorAction SilentlyContinue
  Remove-Variable secret -ErrorAction SilentlyContinue
}
```

5. Open QA Workspace as admin and refresh; inspect the last accepted report.
   A failed check exits nonzero but still submits its failure evidence if
   delivery works. A missing report is not a pass. A 202 indicates the
   receiver accepted the submission; duplicate/older reports are ignored.
   A report only shows the named check at its recorded time.
6. Once the one-shot succeeds, optionally deploy the worker as a separate
   background service with the platform owner's permission. Build from the
   repository root using `docker build -f apps/qa-runner/Dockerfile -t harness-qa-runner .`.
   The image installs only HTTPX + Pydantic, runs non-root, and starts a
   sequential loop with minimum 60-second sleep between batches. It does
   not listen on a public port; use a background worker/cron if supported,
   not a web health-probed project. Give it only the three QA variables.
   Default interval is 300 seconds. Keep one worker for each project,
   not parallel replicas. If PaaS outbound HTTPS or same-platform public
   ingress is unavailable, stop and report the connection failure; don't
   weaken TLS, access private networks, or bypass platform restrictions.
   Use authorized local execution as a separate deployment option.

Project registration in this phase is explicitly configured by the operator:
the backend `QA_RUNNER_PROJECTS` contains up to 20 approved IDs, and the
worker configuration specifies exact endpoints for those IDs. Adding a
project requires permission for the target and updating both configurations.
Use a separate scoped installation if different trust domains need isolation;
one configured token can report for its allowed project list. Removing IDs
hides retired reports; nothing deletes historical DB data automatically.
There is no web UI to run arbitrary checks or set target URLs.

## QA History & Findings (Phase 4)

Migration `0016_qa_runner_history` creates a separate indexed table and copies the
previously saved latest report for each project. Earlier overwritten reports
cannot be reconstructed. The existing latest-report API and runner configuration
are unchanged. Each newly accepted, strictly newer report is appended and the
oldest rows beyond **100 runs per project** are pruned in the same transaction.
Duplicate timestamps and older reports are ignored, as before. This is a rolling
count limit, not a guaranteed time span; at a five-minute interval it is roughly
eight hours. Retired project histories remain stored but are not exposed; remove
them only through a separately reviewed data-maintenance operation.

The admin-only History & Findings panel loads one registered project at a time,
on page load, selection, or manual refresh. It shows up to 20 recent runs
with expandable check details and derives findings from the retained 100 runs.
No model/provider request, polling, new worker, or extra runtime dependency is used.

- **Open:** the last observed outcome for a check was failed or error.
- **Retest passed:** a subsequent observed pass followed the failure episode.
  This demonstrates a successful check only, not that a root cause was fixed.
- A regression requires a prior observed pass within retained history.
  Missing checks never close findings; the panel identifies checks omitted in
  the most recent run. Contracts are grouped by check ID and expected HTTP
  status; operators must use a new check ID when changing the target or JSON
  expectation so unrelated contracts are not compared.
- Finding episodes are derived, not permanent tickets; retention can remove
  earlier failures or previous passes. No claim is made about unretained evidence.

Rollout: snapshot the database and record the active compatible build before
redeploying the backend; verify migration 0016 and readiness, then deploy web.
Do not downgrade/reset the production database. Older backend images lacking
0016 may fail to start against a migrated schema. No new environment variables
or runner changes are required. The existing one-shot command still works.
After deployment, the previous latest report should appear in history; run
one fresh authorized health/ready check, refresh and verify both records.
Failure/retest examples are tested offline with synthetic API fixtures; do not
deliberately make production unhealthy or submit fabricated production reports.

## Optional security-header regression contract

The existing HTTPS GET QA runner now supports the fixed
`header_policy: "api-security-v1"` on a check. It is a narrow expected-response
contract, not a security scanner, and does not establish absence or presence
of exploitable vulnerabilities. The profile requires nonempty CSP, a
`nosniff` X-Content-Type-Options value, positive HSTS max-age, and unambiguous
DENY or SAMEORIGIN X-Frame-Options. It checks expected HTTP status first;
no response body is downloaded for this policy. CSP presence is not CSP
strength evaluation, and this profile is only for endpoints where those
headers are an explicitly expected contract.

Use a distinct check ID for every endpoint/policy (and whenever expectations
change). JSON checks and the header policy are mutually exclusive. One
single GET checks all four headers; no discovery, redirects, credentials,
raw response values, model calls, or added runtime dependencies.
Only a fixed profile ID and enumerated failure codes are reported.
A legacy status-only check with the same name cannot close a header-policy
failure. Old reports still decode; no database schema migration.

Add this check to the existing approved `harness` project's runner configuration
(do not remove the health and ready checks):

```json
{"id":"headers-v1","url":"https://api.conduplex.my.id/healthz","expected_status":200,"header_policy":"api-security-v1"}
```

Deploy the updated backend and web, then update the runner code from the
same commit. Reuse the existing dedicated QA runner token; no new ENV is
required. On a subsequent authorized QA run, the header results appear in
QA Workspace and History & Findings. A mismatch is a QA finding requiring
review, not a verified vulnerability. Validate failures and retests using
offline fixtures; never intentionally disable production security headers.
