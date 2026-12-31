import { apiFetch } from "@/lib/api";
import { MAX_SECURITY_FINDINGS, parseSecurityPreview, SecurityFinding } from "@/lib/security-preview";

const PATH = "/admin/security/findings";
export interface FindingCollection {
  revision: number;
  updated_at: string | null;
  findings: SecurityFinding[];
}

export function parseFindingCollection(value: unknown): FindingCollection {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Invalid collection");
  const row = value as Record<string, unknown>;
  if (typeof row.revision !== "number" || !Number.isSafeInteger(row.revision) || row.revision < 0 ||
    (row.updated_at !== null && (typeof row.updated_at !== "string" ||
      !Number.isFinite(Date.parse(row.updated_at)))) ||
    !Array.isArray(row.findings) || row.findings.length > MAX_SECURITY_FINDINGS ||
    (row.revision === 0 ? row.updated_at !== null || row.findings.length !== 0 : row.updated_at === null)) {
    throw new Error("Invalid collection");
  }
  const findings = row.findings.length === 0 ? [] : parseSecurityPreview(JSON.stringify({
    schema_version: 1, format: "harness-security-preview", findings: row.findings,
  }));
  if (findings.length !== row.findings.length || findings.some(f => f.provenance !== "operator-reviewed")) {
    throw new Error("Invalid stored metadata");
  }
  return { revision: row.revision, updated_at: row.updated_at, findings };
}

export function canSavePreview(findings: SecurityFinding[]): boolean {
  return findings.length > 0 && findings.every(f => f.provenance === "operator-reviewed");
}

export async function loadFindingCollection(signal?: AbortSignal): Promise<FindingCollection> {
  return parseFindingCollection(await apiFetch<unknown>(PATH, { cache: "no-store", signal }));
}

export async function saveFindingCollection(
  findings: SecurityFinding[], expectedRevision: number, csrf: string,
): Promise<FindingCollection> {
  if (!canSavePreview(findings) || !csrf) throw new Error("Reviewed metadata required");
  return parseFindingCollection(await apiFetch<unknown>(PATH, {
    method: "POST", csrfToken: csrf, body: JSON.stringify({
      expected_revision: expectedRevision, reviewed: true, findings,
    }),
  }));
}

export async function removeStoredFinding(
  finding: SecurityFinding, expectedRevision: number, csrf: string,
): Promise<FindingCollection> {
  if (!csrf) throw new Error("Authentication required");
  return parseFindingCollection(await apiFetch<unknown>(PATH + "/remove", {
    method: "POST", csrfToken: csrf, body: JSON.stringify({
      expected_revision: expectedRevision, confirm: true,
      project: finding.project, source_instance: finding.source_instance, finding_id: finding.finding_id,
    }),
  }));
}
