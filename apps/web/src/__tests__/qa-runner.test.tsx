import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { QaRunnerResults } from "@/components/QaRunnerPanel";

describe("QA runner reports", () => {
  it("distinguishes disabled runner and registered project without a result", () => {
    expect(renderToStaticMarkup(<QaRunnerResults data={{ enabled: false, projects: [], reports: [] }} locale="id" />)).toContain("belum diaktifkan");
    expect(renderToStaticMarkup(<QaRunnerResults data={{ enabled: true, projects: ["fixture"], reports: [] }} locale="en" />)).toContain("No report received");
  });
  it("renders actual code and outcome separately, including a transport error", () => {
    const t = "2026-12-29T20:00:00Z";
    const html = renderToStaticMarkup(<QaRunnerResults locale="id" data={{
      enabled: true, projects: ["fixture"],
      reports: [{ received_at: t, report: { project_id: "fixture", run_id: "fixture-run",
        started_at: t, finished_at: t, checks: [
          { check_id: "health", outcome: "passed", code: "ok", expected_status: 200, actual_status: 200, latency_ms: 10 },
          { check_id: "ready", outcome: "error", code: "timeout", expected_status: 200, actual_status: null, latency_ms: 8000 },
        ] } }],
    }} />);
    expect(html).toContain("1/2");
    expect(html).toContain("timeout");
    expect(html).toContain("Diterima");
  });
  it("shows fixed policy and enumerated header evidence, not raw header values", () => {
    const t = "2027-01-01T00:00:00Z";
    const html = renderToStaticMarkup(<QaRunnerResults locale="id" data={{
      enabled: true, projects: ["fixture"],
      reports: [{ received_at: t, report: { project_id: "fixture", run_id: "fixture-run",
        started_at: t, finished_at: t, checks: [
          { check_id: "headers-v1", outcome: "failed", code: "header_policy_mismatch", expected_status: 200,
            actual_status: 200, latency_ms: 1, header_policy: "api-security-v1", header_issues: ["csp_missing"] },
        ] } }],
    }} />);
    expect(html).toContain("api-security-v1");
    expect(html).toContain("csp_missing");
    expect(html).toContain("0/1");
  });
});
