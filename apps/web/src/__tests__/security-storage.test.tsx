import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { StoredSecurityPanel } from "@/components/StoredSecurityPanel";
import {
  canSavePreview, loadFindingCollection, parseFindingCollection, removeStoredFinding, saveFindingCollection,
} from "@/lib/security-storage";
import type { SecurityFinding } from "@/lib/security-preview";

const reviewed: SecurityFinding = {
  project: "lab", source_instance: "source", finding_id: "artex-42",
  provenance: "operator-reviewed", severity: "medium", title: "Test",
  summary: "Reviewed test fixture", remediation: "Review", observed_at_utc: "2026-12-31T00:00:00.000Z",
};
const synthetic: SecurityFinding = { ...reviewed, provenance: "synthetic" };
const result = { revision: 1, updated_at: "2026-12-31T00:00:00Z", findings: [reviewed] };

describe("private stored security metadata", () => {
  const fetcher = vi.fn<typeof fetch>();
  beforeEach(() => {
    fetcher.mockReset();
    vi.stubGlobal("fetch", fetcher);
  });
  it("never sends synthetic or mixed records", async () => {
    expect(canSavePreview([synthetic])).toBe(false);
    expect(canSavePreview([reviewed, synthetic])).toBe(false);
    await expect(saveFindingCollection([synthetic], 0, "csrf")).rejects.toThrow();
    expect(fetcher).not.toHaveBeenCalled();
  });
  it("loads only from own session endpoint with no-store", async () => {
    fetcher.mockResolvedValueOnce(Response.json(result));
    expect(await loadFindingCollection()).toEqual(result);
    const [url, opts] = fetcher.mock.calls[0]!;
    expect(url).toMatch(/\/admin\/security\/findings$/);
    expect(opts?.credentials).toBe("include");
    expect(opts?.cache).toBe("no-store");
  });
  it("explicit save sends only normalized metadata and csrf, no model calls", async () => {
    fetcher.mockResolvedValueOnce(Response.json(result));
    expect(await saveFindingCollection([reviewed], 0, "csrf")).toEqual(result);
    const [url, opts] = fetcher.mock.calls[0]!;
    expect(url).toMatch(/\/admin\/security\/findings$/);
    expect(opts?.method).toBe("POST");
    expect(new Headers(opts?.headers).get("X-CSRF-Token")).toBe("csrf");
    expect(JSON.parse(String(opts?.body))).toEqual({
      expected_revision: 0, reviewed: true, findings: [reviewed],
    });
  });
  it("remove identifies exact record and expected revision, not arbitrary project", async () => {
    const empty = { revision: 2, updated_at: result.updated_at, findings: [] };
    fetcher.mockResolvedValueOnce(Response.json(empty));
    expect(await removeStoredFinding(reviewed, 1, "csrf")).toEqual(empty);
    const [url, opts] = fetcher.mock.calls[0]!;
    expect(url).toMatch(/\/admin\/security\/findings\/remove$/);
    expect(JSON.parse(String(opts?.body))).toEqual({
      project: "lab", source_instance: "source", finding_id: "artex-42",
      expected_revision: 1, confirm: true,
    });
  });
  it("rejects malformed stored collection and synthetic provenance", () => {
    expect(() => parseFindingCollection({ ...result, findings: [synthetic] })).toThrow();
    expect(() => parseFindingCollection({ ...result, revision: -1 })).toThrow();
    expect(() => parseFindingCollection({ ...result, findings: [reviewed, reviewed] })).toThrow();
  });
  it("shows separate storage consent and does not enable save initially", () => {
    const html = renderToStaticMarkup(<StoredSecurityPanel findings={[reviewed]} locale="id" csrf="csrf" />);
    expect(html).toContain("Simpan preview ke database");
    expect(html).toContain("Demo sintetis tidak bisa disimpan");
    expect(html).toContain("disabled");
    expect(fetcher).not.toHaveBeenCalled();
  });
});
