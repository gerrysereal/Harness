import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { FindingAnalysisPanel } from "@/components/FindingAnalysisPanel";
import type { SecurityFinding } from "@/lib/security-preview";

const reviewed: SecurityFinding = {
  project: "lab", source_instance: "source", finding_id: "artex-42",
  provenance: "operator-reviewed", severity: "medium", title: "Reviewed fixture",
  summary: "Review", remediation: "Document", observed_at_utc: "2026-12-31T00:00:00.000Z",
};
describe("finding analysis panel", () => {
  it("has no analysis controls when no reviewed finding exists", () => {
    const html = renderToStaticMarkup(<FindingAnalysisPanel findings={[]} revision={0} csrf="csrf" locale="id" />);
    expect(html).toContain("Preview demo tidak memakai model");
    expect(html).not.toContain("Preview input (0 panggilan model)");
  });
  it("does not present a paid call until preview and explicit consent", () => {
    const fetcher = vi.fn();
    vi.stubGlobal("fetch", fetcher);
    try {
      const html = renderToStaticMarkup(<FindingAnalysisPanel findings={[reviewed]} revision={1} csrf="csrf" locale="id" />);
      expect(html).toContain("Reviewed fixture");
      expect(html).toContain("Preview input (0 panggilan model)");
      expect(html).not.toContain(">Analisis temuan</button>");
      expect(html).toContain("disabled");
      expect(fetcher).not.toHaveBeenCalled();
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
