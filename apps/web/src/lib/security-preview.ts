/** Local-only, normalized metadata. Not an ARTEX-native export or verified evidence. */
export const MAX_SECURITY_BYTES = 64 * 1024;
export const MAX_SECURITY_FINDINGS = 100;
export const SEVERITIES = ["critical", "high", "medium", "low", "info"] as const;
type Severity = typeof SEVERITIES[number];
export type Provenance = "synthetic" | "operator-reviewed";
export interface SecurityFinding {
  project: string;
  source_instance: string;
  finding_id: string;
  provenance: Provenance;
  severity: Severity;
  title: string;
  summary: string;
  remediation: string;
  observed_at_utc: string;
}

function invalid(): never {
  throw new Error("Invalid security preview metadata");
}
function exactObject(value: unknown, fields: readonly string[]): Record<string, unknown> {
  if (typeof value !== "object" || !value || Array.isArray(value)) invalid();
  const obj = value as Record<string, unknown>;
  if (Object.keys(obj).length !== fields.length ||
      fields.some((key) => !Object.prototype.hasOwnProperty.call(obj, key))) invalid();
  return obj;
}

function identifier(value: unknown): string {
  if (typeof value !== "string" || !/^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}$/.test(value)) invalid();
  return value;
}
function plainText(value: unknown, max: number): string {
  if (typeof value !== "string" || !value.trim() || value.length > max ||
      /[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/u.test(value)) invalid();
  return value;
}
function utc(value: unknown): string {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{3})?Z$/.test(value)) invalid();
  const time = new Date(value);
  if (!Number.isFinite(time.getTime()) || time.toISOString() !== (value.length === 20 ? value.slice(0, -1) + ".000Z" : value)) invalid();
  return time.toISOString();
}

export function findingKey(f: SecurityFinding): string {
  return JSON.stringify([f.project, f.source_instance, f.finding_id]);
}

/** Reject unknown fields, including raw requests, headers, bodies, and credentials. */
export function parseSecurityPreview(raw: string): SecurityFinding[] {
  if (new TextEncoder().encode(raw).length > MAX_SECURITY_BYTES) invalid();
  let data: unknown;
  try { data = JSON.parse(raw); } catch { invalid(); }
  const obj = exactObject(data, ["schema_version", "format", "findings"]);
  if (obj.schema_version !== 1 || obj.format !== "harness-security-preview" ||
      !Array.isArray(obj.findings) || obj.findings.length < 1 ||
      obj.findings.length > MAX_SECURITY_FINDINGS) invalid();
  const records: SecurityFinding[] = obj.findings.map((value: unknown) => {
    const f = exactObject(value, ["project", "source_instance", "finding_id", "provenance", "severity", "title", "summary", "remediation", "observed_at_utc"]);
    if (f.provenance !== "synthetic" && f.provenance !== "operator-reviewed") invalid();
    if (!SEVERITIES.some((s) => s === f.severity)) invalid();
    return {
      project: identifier(f.project), source_instance: identifier(f.source_instance),
      finding_id: identifier(f.finding_id), provenance: f.provenance,
      severity: f.severity as Severity, title: plainText(f.title, 120),
      summary: plainText(f.summary, 500), remediation: plainText(f.remediation, 500),
      observed_at_utc: utc(f.observed_at_utc),
    };
  });
  return mergeSecurityFindings([], records);
}

/** Deduplicate identical observations; conflicting identities need review, not overwrite. */
export function mergeSecurityFindings(existing: SecurityFinding[], incoming: SecurityFinding[]): SecurityFinding[] {
  const byKey = new Map(existing.map((f) => [findingKey(f), f]));
  for (const f of incoming) {
    const key = findingKey(f);
    const prior = byKey.get(key);
    if (prior && JSON.stringify(prior) !== JSON.stringify(f)) throw new Error("Conflicting finding identity");
    if (!prior) byKey.set(key, f);
    if (byKey.size > MAX_SECURITY_FINDINGS) throw new Error("Finding limit exceeded");
  }
  return [...byKey.values()];
}

export async function readSecurityPreview(file: Pick<File, "size" | "text">): Promise<SecurityFinding[]> {
  if (file.size > MAX_SECURITY_BYTES) invalid();
  return parseSecurityPreview(await file.text());
}
