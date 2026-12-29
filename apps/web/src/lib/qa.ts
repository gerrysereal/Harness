export type QaScope = "api" | "web";
export type QaArtifact = { id: number; name: string; expired: boolean; expiresAt: string };
export type QaJob = { status: string; conclusion: string | null };
export type QaRun = {
  id: number;
  attempt: number;
  revision: string;
  status: string;
  conclusion: string | null;
  updatedAt: string;
  jobs: Partial<Record<QaScope, QaJob>>;
  artifacts: Partial<Record<QaScope, QaArtifact>>;
};
export type QaCounts = { passed: number; failed: number; errors: number; skipped: number };
export type QaScenario = {
  name: string;
  requests: number;
  standard: number;
  compact: number;
  saved: number;
  percent: number;
};
export type QaEvidence = {
  scope: QaScope;
  status: string;
  revision: string;
  runId: string;
  generatedAt: string;
  checks: Record<string, string>;
  counts: QaCounts | null;
  scenarios: QaScenario[] | null;
};
export const MAX_EVIDENCE_BYTES = 128 * 1024;
export const QA_REPOSITORY = process.env.NEXT_PUBLIC_QA_REPOSITORY ?? "gerrysereal/Harness";
const SCOPES = ["api", "web"] as const;

function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Invalid QA data");
  return value as Record<string, unknown>;
}
function list(value: unknown, max: number): unknown[] {
  if (!Array.isArray(value) || value.length > max) throw new Error("Invalid QA list");
  return value;
}
function count(value: unknown): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0) throw new Error("Invalid count");
  return value;
}
function positive(value: unknown): number {
  const n = count(value);
  if (n === 0) throw new Error("Invalid positive count");
  return n;
}
function token(value: unknown): string {
  if (typeof value !== "string" || !/^[a-zA-Z0-9_-]{1,80}$/.test(value)) throw new Error("Invalid QA status");
  return value;
}
function sha(value: unknown): string {
  if (typeof value !== "string" || !/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(value)) throw new Error("Invalid revision");
  return value;
}
function timestamp(value: unknown): string {
  if (typeof value !== "string" || value.length > 48 || !/^\d{4}-\d\d-\d\dT/.test(value) || !Number.isFinite(Date.parse(value))) throw new Error("Invalid timestamp");
  return value;
}
function conclusion(value: unknown): string | null {
  return value === null ? null : token(value);
}
export function repositoryName(value: string): string {
  if (!/^[A-Za-z0-9_-]{1,39}\/[A-Za-z0-9_.-]{1,100}$/.test(value) || value.endsWith("/.") || value.endsWith("/..")) {
    throw new Error("Invalid QA repository");
  }
  return value;
}
export function runUrl(repository: string, runId: number): string {
  return `https://github.com/${repositoryName(repository)}/actions/runs/${positive(runId)}`;
}
export function artifactUrl(repository: string, runId: number, artifactId: number): string {
  return `${runUrl(repository, runId)}/artifacts/${positive(artifactId)}`;
}

async function github(path: string, signal: AbortSignal, request: typeof fetch): Promise<unknown> {
  const res = await request(`https://api.github.com${path}`, {
    signal, credentials: "omit", redirect: "error", referrerPolicy: "no-referrer",
    cache: "no-store", headers: { Accept: "application/vnd.github+json" },
  });
  if (!res.ok) throw new Error(`GitHub HTTP ${res.status}`);
  return res.json();
}

/** Latest main push, including a queued or failed run; never cherry-pick green. */
export async function fetchQaRun(
  repository: string, signal: AbortSignal, request = fetch,
): Promise<QaRun | null> {
  const root = `/repos/${repositoryName(repository)}/actions`;
  const response = object(await github(
    `${root}/workflows/ci.yml/runs?branch=main&event=push&per_page=1`, signal, request,
  ));
  const runs = list(response.workflow_runs, 1);
  if (!runs.length) return null;
  const raw = object(runs[0]);
  if (raw.head_branch !== "main" || raw.event !== "push") throw new Error("Unexpected CI run");
  const run: QaRun = {
    id: positive(raw.id), attempt: positive(raw.run_attempt), revision: sha(raw.head_sha),
    status: token(raw.status), conclusion: conclusion(raw.conclusion),
    updatedAt: timestamp(raw.updated_at), jobs: {}, artifacts: {},
  };
  const [jobsRaw, artifactsRaw] = await Promise.all([
    github(`${root}/runs/${run.id}/attempts/${run.attempt}/jobs?per_page=30`, signal, request),
    github(`${root}/runs/${run.id}/artifacts?per_page=30`, signal, request),
  ]);
  const jobsResponse = object(jobsRaw);
  const artifactsResponse = object(artifactsRaw);
  const jobs = list(jobsResponse.jobs, 30).map(object);
  const artifacts = list(artifactsResponse.artifacts, 30).map(object);
  for (const scope of SCOPES) {
    const matchingJobs = (typeof jobsResponse.total_count === "number" && jobsResponse.total_count > jobs.length)
      ? [] : jobs.filter((entry) => entry.name === scope);
    const job = matchingJobs.length === 1 ? matchingJobs[0] : undefined;
    if (job) {
      run.jobs[scope] = { status: token(job.status), conclusion: conclusion(job.conclusion) };
    }
    // Artifact listing is run-level, not attempt-level. Never call an artifact
    // proof of a specific rerun; ambiguous duplicates stay unavailable.
    const matchingArtifacts = (typeof artifactsResponse.total_count === "number" && artifactsResponse.total_count > artifacts.length)
      ? [] : artifacts.filter((entry) => entry.name === `qa-${scope}-evidence`);
    const a = matchingArtifacts.length === 1 ? matchingArtifacts[0] : undefined;
    if (a) {
      if (typeof a.expired !== "boolean") throw new Error("Invalid artifact");
      run.artifacts[scope] = {
        id: positive(a.id), name: `qa-${scope}-evidence`,
        expired: a.expired, expiresAt: timestamp(a.expires_at),
      };
    }
  }
  return run;
}

/** An imported file is untrusted; validate schema and run association, not authenticity. */
export function parseQaEvidence(data: unknown, run: QaRun): QaEvidence {
  const raw = object(data);
  if (raw.schema_version !== 1 || (raw.scope !== "api" && raw.scope !== "web")) throw new Error("Unsupported evidence schema");
  const scope = raw.scope;
  if (raw.revision !== run.revision || raw.ci_run_id !== String(run.id)) throw new Error("Evidence belongs to a different CI run or revision");
  const status = token(raw.status);
  if (!["passed", "passed_with_skips", "failed", "incomplete"].includes(status)) throw new Error("Invalid evidence result");
  const rawChecks = object(raw.checks);
  const keys = scope === "api" ? ["lint", "typecheck", "tests", "benchmark"] : ["lint", "typecheck", "tests"];
  const checks: Record<string, string> = {};
  for (const name of keys) {
    const value = token(rawChecks[name]);
    if (!["success", "failure", "skipped", "cancelled", "invalid_evidence", "no_passing_tests"].includes(value)) throw new Error("Invalid check");
    checks[name] = value;
  }
  let counts: QaCounts | null = null;
  if (raw.test_counts !== null) {
    const c = object(raw.test_counts);
    counts = { passed: count(c.passed), failed: count(c.failed), errors: count(c.errors), skipped: count(c.skipped) };
    if (!Number.isSafeInteger(Object.values(counts).reduce((a, b) => a + b, 0))) throw new Error("Invalid test counts");
  }
  let scenarios: QaScenario[] | null = null;
  if (raw.compact_benchmark !== null) {
    if (scope !== "api") throw new Error("Unexpected web benchmark");
    const b = object(raw.compact_benchmark);
    if (b.provider_calls !== 0 || b.measurement !== "synthetic_local_input_estimate") throw new Error("Not offline benchmark evidence");
    const seen = new Set<string>();
    scenarios = list(b.scenarios, 50).map((item) => {
      const s = object(item);
      const name = token(s.name);
      if (seen.has(name)) throw new Error("Duplicate scenario");
      seen.add(name);
      const standard = positive(s.standard_input_estimate);
      const compact = count(s.compact_input_estimate);
      const saved = count(s.saved_estimate);
      if (standard - compact !== saved) throw new Error("Inconsistent estimate");
      return { name, requests: positive(s.request_count_per_profile), standard, compact, saved, percent: Math.round(10000 * saved / standard) / 100 };
    });
    if (!scenarios.length) throw new Error("Empty benchmark");
  }
  if (status === "passed" || status === "passed_with_skips") {
    if (!counts || !counts.passed || counts.failed || counts.errors
        || Boolean(counts.skipped) !== (status === "passed_with_skips")
        || Object.values(checks).some((v) => v !== "success")
        || (scope === "api" && !scenarios)) throw new Error("Inconsistent passing report");
  }
  if (checks.tests === "success" && (!counts || counts.failed || counts.errors || !counts.passed)) throw new Error("Inconsistent test evidence");
  if (scope === "api" && (checks.benchmark === "success") !== Boolean(scenarios)) throw new Error("Inconsistent benchmark evidence");
  return { scope, status, revision: run.revision, runId: String(run.id), generatedAt: timestamp(raw.generated_at_utc), checks, counts, scenarios };
}
