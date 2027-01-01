import { describe, expect, it } from "vitest";
import { parseArtexInbox, parseInboxList, requireInboxProject } from "@/lib/artex-preview";

const waiting = {project: "demo-a", state: "waiting", received_at: null, count: 0};
const received = {project: "demo-b", state: "available", received_at: "2027-01-01T00:00:00Z", count: 1};

describe("ARTEX project inbox selector", () => {
  it("accepts bounded independent statuses without preview content", () => {
    const list = parseInboxList({mode: "registry", projects: [waiting, received]});
    expect(list.projects).toEqual([waiting, received]);
    expect(parseInboxList({mode: "disabled", projects: []}).projects).toHaveLength(0);
    expect(() => parseInboxList({mode: "registry", projects: [waiting, waiting]})).toThrow();
    expect(() => parseInboxList({mode: "disabled", projects: [received]})).toThrow();
    expect(() => parseInboxList({mode: "registry", projects: [{...received, preview: {}}]})).toThrow();
  });
  it("rejects a different project's preview rather than merging", () => {
    const response = parseArtexInbox({state: "available", preview: {
      schema_version: 1, format: "harness-security-preview", findings: [{
        project: "demo-a", source_instance: "artex-demo", finding_id: "artex-42",
        provenance: "synthetic", severity: "medium", title: "ARTEX finding #42",
        summary: "Synthetic-only", remediation: "Review config", observed_at_utc: "2027-01-01T00:00:00Z",
      }],
    }});
    if (response.state !== "available") throw new Error("Unexpected");
    expect(requireInboxProject(response.findings, "demo-a")).toHaveLength(1);
    expect(() => requireInboxProject(response.findings, "demo-b")).toThrow();
  });
});
