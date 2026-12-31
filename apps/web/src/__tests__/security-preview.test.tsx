import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { SecurityFindings, SecurityView } from "@/components/SecurityView";
import { MAX_SECURITY_BYTES, mergeSecurityFindings, parseSecurityPreview, readSecurityPreview } from "@/lib/security-preview";

const sample = readFileSync(new URL("../../../../docs/examples/security-preview.synthetic.json", import.meta.url), "utf8");
const doc = JSON.parse(sample);
const finding = doc.findings[0];
const parse = (records: unknown[]) => parseSecurityPreview(JSON.stringify({ ...doc, findings: records }));

describe("security metadata preview", () => {
  it("reads the documented synthetic fixture and deduplicates across imports", () => {
    const records = parseSecurityPreview(sample);
    expect(records).toHaveLength(1);
    expect(records[0]?.provenance).toBe("synthetic");
    expect(mergeSecurityFindings(records, records)).toEqual(records);
    expect(parse([finding, finding])).toHaveLength(1);
    expect(parse([finding, { ...finding, project: "different" }, { ...finding, source_instance: "other" }])).toHaveLength(3);
  });
  it("rejects conflicts atomically without editing previous observations", () => {
    const existing = parseSecurityPreview(sample);
    const incoming = parse([{ ...finding, severity: "high" }]);
    expect(() => mergeSecurityFindings(existing, incoming)).toThrow("Conflicting");
    expect(existing[0]?.severity).toBe("medium");
    expect(() => parse([finding, { ...finding, severity: "low" }])).toThrow();
  });
  it.each([
    { severity: "verified" }, { project: "https://example.org" }, { source_instance: "" },
    { provenance: "verified" }, { observed_at_utc: "2026-02-30T00:00:00Z" },
    { observed_at_utc: "2026-12-31T07:00:00+07:00" }, { title: "a".repeat(121) },
    { summary: "x\nsecret" }, { remediation: "\u202eabc" }, { headers: {} },
    { body: "private" }, { status: "retested_pass" },
  ])("rejects unsupported or unsafe metadata %#", changes => {
    expect(() => parse([{ ...finding, ...changes }])).toThrow();
  });
  it("rejects raw or wrong-version exports and excess records or bytes", () => {
    expect(() => parseSecurityPreview(JSON.stringify({ ...doc, schema_version: 2 }))).toThrow();
    expect(() => parseSecurityPreview(JSON.stringify({ ...doc, raw_traffic: [] }))).toThrow();
    expect(() => parseSecurityPreview(" ".repeat(MAX_SECURITY_BYTES + 1))).toThrow();
    expect(() => parse([])).toThrow();
    expect(() => parse(Array.from({ length: 101 }, (_, i) => ({ ...finding, finding_id: "f" + i })))).toThrow();
    const existing = parseSecurityPreview(sample);
    const hundred = parse(Array.from({ length: 100 }, (_, i) => ({ ...finding, finding_id: "f" + i })));
    expect(() => mergeSecurityFindings(existing, hundred)).toThrow("limit");
  });
  it("checks file size before reading it", async () => {
    const text = vi.fn().mockResolvedValue(sample);
    await expect(readSecurityPreview({ size: MAX_SECURITY_BYTES + 1, text })).rejects.toThrow();
    expect(text).not.toHaveBeenCalled();
    await expect(readSecurityPreview({ size: sample.length, text })).resolves.toHaveLength(1);
  });
  it("renders user text as text, makes mock provenance apparent, and has no confirmed/retest claim", () => {
    const records = parse([{ ...finding, title: '<script>alert("x")</script>' }]);
    const html = renderToStaticMarkup(<SecurityFindings findings={records} locale="id" />);
    expect(html).toContain("SINTETIS");
    expect(html).toContain("Belum diverifikasi Harness");
    expect(html).toContain("synthetic-lab");
    expect(html).toContain("&lt;script&gt;");
    expect(html).not.toContain("<script>");
    expect(html).not.toContain("retested_pass");
    const empty = renderToStaticMarkup(<SecurityFindings findings={[]} locale="en" />);
    expect(empty).toContain("not evidence of no vulnerabilities");
  });
  it("does not render import UI or findings before auth is loaded", () => {
    const html = renderToStaticMarkup(<SecurityView />);
    expect(html).not.toContain('type="file"');
    expect(html).not.toContain("Security Workspace");
  });
});
