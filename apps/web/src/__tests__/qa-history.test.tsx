import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { QaHistoryResults, type QaHistory } from "@/components/QaHistoryPanel";

describe("QA retained history and findings", () => {
  it("distinguishes an empty history from no failures", () => {
    const html = renderToStaticMarkup(<QaHistoryResults locale="en" data={{ project_id: "harness", retention_runs: 100, retained_runs: 0, reports: [], findings: [] }} />);
    expect(html).toContain("0/100");
    expect(html).toContain("No history yet.");
    expect(html).toContain("No evidence to assess findings yet.");
  });
  it("displays evidence, a missing retest and a real passing retest distinctly", () => {
    const t = "2026-12-30T15:00:00Z";
    const failed = { check_id: "health", outcome: "failed", code: "status_mismatch", expected_status: 200, actual_status: 503, latency_ms: 20 } as const;
    const finding = { check_id: "health", expected_status: 200, status: "open", regression: true, first_failure_at: t, last_failure_at: t, last_failure_run_id: "test-run", last_failure: failed, failure_count: 1, last_observed_at: t, retested_at: null, checked_in_latest_run: false } as const;
    const data: QaHistory = { project_id: "harness", retention_runs: 100, retained_runs: 2, reports: [{ received_at: t, report: { project_id: "harness", run_id: "test-run", started_at: t, finished_at: t, checks: [failed] } }], findings: [finding, { ...finding, check_id: "ready", status: "retested_pass", retested_at: t, checked_in_latest_run: true }] };
    const html = renderToStaticMarkup(<QaHistoryResults locale="en" data={data} />);
    expect(html).toContain("Observed regression");
    expect(html).toContain("Not checked in latest run");
    expect(html).toContain("Retest passed");
    expect(html).toContain("503/200");
    expect(html).toContain("0/1 passed");
  });
});
