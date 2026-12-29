import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { QaRunSummary } from "@/components/QaView";
import { artifactUrl, fetchQaRun, parseQaEvidence, QaRun, repositoryName } from "@/lib/qa";

const revision = "a".repeat(40);
const run: QaRun = {
  id: 123, attempt: 1, revision, status: "completed", conclusion: "success",
  updatedAt: "2026-12-29T00:00:00Z",
  jobs: { api: { status: "completed", conclusion: "success" } },
  artifacts: { api: { id: 456, name: "qa-api-evidence", expired: false, expiresAt: "2027-01-12T00:00:00Z" } },
};
const report = {
  schema_version: 1, scope: "api", revision, ci_run_id: "123", status: "passed",
  generated_at_utc: "2026-12-29T00:00:00Z",
  checks: { lint: "success", typecheck: "success", tests: "success", benchmark: "success" },
  test_counts: { passed: 152, failed: 0, errors: 0, skipped: 0 },
  compact_benchmark: { provider_calls: 0, measurement: "synthetic_local_input_estimate",
    scenarios: [{ name: "repeated_workspace", request_count_per_profile: 4,
      standard_input_estimate: 5656, compact_input_estimate: 3586, saved_estimate: 2070 }] },
};

describe("QA evidence", () => {
  it("renders true counts but makes local provenance clear", () => {
    const parsed = parseQaEvidence(report, run);
    expect(parsed.scenarios?.[0]?.percent).toBe(36.6);
    const view = renderToStaticMarkup(<QaRunSummary run={run} reports={{ api: parsed }} locale="id" />);
    expect(view).toContain("152");
    expect(view).toContain("36.60%");
    expect(view).toContain("keaslian dan attempt tidak diverifikasi");
    expect(view).toContain("Jumlah tes belum diimpor");
    expect(view).toContain("/actions/runs/123/artifacts/456");
  });
  it("never presents missing evidence as zero tests", () => {
    const view = renderToStaticMarkup(<QaRunSummary run={{ ...run, conclusion: "failure" }} reports={{}} locale="en" />);
    expect(view).toContain("failure");
    expect(view).toContain("Test counts not imported");
    expect(view).not.toContain("152");
  });
  it.each([
    { revision: "b".repeat(40) }, { ci_run_id: "124" }, { schema_version: 2 },
    { scope: "bad" }, { test_counts: { passed: 0, failed: 0, errors: 0, skipped: 0 } },
    { compact_benchmark: { ...report.compact_benchmark, provider_calls: 1 } },
    { compact_benchmark: { ...report.compact_benchmark, scenarios: [{ ...report.compact_benchmark.scenarios[0], saved_estimate: 999 }] } },
    { checks: { ...report.checks, tests: "failure" } },
  ])("rejects malformed or mismatched evidence %#", (changes) => {
    expect(() => parseQaEvidence({ ...report, ...changes }, run)).toThrow();
  });
  it("rejects an invalid repository or artifact ID", () => {
    expect(() => repositoryName("https://evil.example/repo")).toThrow();
    expect(() => repositoryName("owner/..")).toThrow();
    expect(() => artifactUrl("owner/repo", 123, -1)).toThrow();
  });
});

describe("GitHub QA status", () => {
  const latest = { id: 123, run_attempt: 2, head_sha: revision, head_branch: "main",
    event: "push", status: "completed", conclusion: "failure", updated_at: run.updatedAt };

  it("reads latest failing main run, attempt-specific jobs and scoped artifacts without credentials", async () => {
    const fetcher = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(Response.json({ workflow_runs: [latest] }))
      .mockResolvedValueOnce(Response.json({ jobs: [{ name: "api", status: "completed", conclusion: "failure" }] }))
      .mockResolvedValueOnce(Response.json({ artifacts: [
        { id: 456, name: "qa-api-evidence", expired: false, expires_at: "2027-01-12T00:00:00Z" },
        { id: 999, name: "unrelated", expired: false, expires_at: "2027-01-12T00:00:00Z" },
      ] }));
    const result = await fetchQaRun("owner/repo", new AbortController().signal, fetcher);
    expect(result?.conclusion).toBe("failure");
    expect(result?.attempt).toBe(2);
    expect(result?.jobs.api?.conclusion).toBe("failure");
    expect(result?.artifacts.api?.id).toBe(456);
    expect(result?.artifacts.web).toBeUndefined();
    expect(fetcher).toHaveBeenCalledTimes(3);
    expect(fetcher.mock.calls[0]?.[0]).toContain("branch=main&event=push&per_page=1");
    expect(fetcher.mock.calls[1]?.[0]).toContain("/attempts/2/jobs");
    for (const [url, opts] of fetcher.mock.calls) {
      expect(url).toMatch(/^https:\/\/api\.github\.com\//);
      expect(opts?.credentials).toBe("omit");
      expect(opts?.referrerPolicy).toBe("no-referrer");
    }
  });

  it("returns no run and surfaces GitHub failure", async () => {
    const fetcher = vi.fn<typeof fetch>().mockResolvedValueOnce(Response.json({ workflow_runs: [] }));
    expect(await fetchQaRun("owner/repo", new AbortController().signal, fetcher)).toBeNull();
    expect(fetcher).toHaveBeenCalledTimes(1);
    fetcher.mockResolvedValueOnce(new Response(null, { status: 429 }));
    await expect(fetchQaRun("owner/repo", new AbortController().signal, fetcher)).rejects.toThrow("429");
  });

  it("does not pick an arbitrary duplicate artifact from a rerun", async () => {
    const a = { id: 456, name: "qa-api-evidence", expired: false, expires_at: "2027-01-12T00:00:00Z" };
    const fetcher = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(Response.json({ workflow_runs: [latest] }))
      .mockResolvedValueOnce(Response.json({ jobs: [] }))
      .mockResolvedValueOnce(Response.json({ artifacts: [a, { ...a, id: 457 }] }));
    expect((await fetchQaRun("owner/repo", new AbortController().signal, fetcher))?.artifacts.api).toBeUndefined();
  });
});
