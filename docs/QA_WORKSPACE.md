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
