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
