import { describe, expect, it } from "vitest";
import { parseArtexInbox } from "@/lib/artex-preview";
import { mergeSecurityFindings } from "@/lib/security-preview";
import { canSavePreview } from "@/lib/security-storage";

const fixture = {
  schema_version: 1, format: "harness-security-preview", findings: [{
    project: "synthetic-lab", source_instance: "artex-demo", finding_id: "artex-42",
    provenance: "synthetic", severity: "medium", title: "ARTEX finding #42",
    summary: "Synthetic metadata only", remediation: "Review configuration",
    observed_at_utc: "2026-12-31T00:00:00Z",
  }],
};
describe("ARTEX metadata inbox", () => {
  it("loads only available metadata and never makes synthetic preview savable", () => {
    const result = parseArtexInbox({state: "available", preview: fixture});
    expect(result.state).toBe("available");
    if (result.state !== "available") throw new Error("unexpected");
    expect(result.findings).toHaveLength(1);
    expect(canSavePreview(result.findings)).toBe(false);
    expect(mergeSecurityFindings(result.findings, result.findings)).toHaveLength(1);
    expect(() => mergeSecurityFindings(result.findings, [{...result.findings[0]!, severity: "high"}])).toThrow();
  });
  it("does not load missing, disabled or expired metadata", () => {
    for (const state of ["waiting", "disabled", "expired"]) {
      expect(parseArtexInbox({state, preview: null})).toEqual({state});
      expect(() => parseArtexInbox({state, preview: fixture})).toThrow();
    }
    expect(() => parseArtexInbox({state: "available", preview: null})).toThrow();
    expect(() => parseArtexInbox({state: "unknown", preview: fixture})).toThrow();
    expect(() => parseArtexInbox({state: "available", preview: {...fixture, raw: "SECRET"}})).toThrow();
  });
});
