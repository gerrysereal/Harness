import { parseSecurityPreview, SecurityFinding } from "@/lib/security-preview";

export type InboxResult = { state: "disabled" | "waiting" | "expired" } |
  { state: "available"; findings: SecurityFinding[] };

/** Refuse unknown, expired or disabled payloads; parse available metadata as a local preview. */
export function parseArtexInbox(value: unknown): InboxResult {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Invalid inbox");
  const inbox = value as Record<string, unknown>;
  if (inbox.state === "disabled" || inbox.state === "waiting" || inbox.state === "expired") {
    if (inbox.preview !== null) throw new Error("Unexpected preview");
    return { state: inbox.state };
  }
  if (inbox.state !== "available") throw new Error("Invalid inbox state");
  return { state: "available", findings: parseSecurityPreview(JSON.stringify(inbox.preview)) };
}

export type InboxEntry = {
  project: string;
  state: "waiting" | "available" | "expired";
  received_at: string | null;
  count: number;
};
export type InboxList = { mode: "disabled" | "legacy" | "registry"; projects: InboxEntry[] };

export function parseInboxList(value: unknown): InboxList {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Invalid list");
  const data = value as Record<string, unknown>;
  if ((data.mode !== "disabled" && data.mode !== "legacy" && data.mode !== "registry")
      || !Array.isArray(data.projects) || data.projects.length > 20
      || (data.mode === "disabled" && data.projects.length !== 0)
      || (data.mode === "legacy" && data.projects.length > 1)) throw new Error("Invalid inbox list");
  const seen = new Set<string>();
  const projects = data.projects.map((value: unknown): InboxEntry => {
    if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Invalid entry");
    const item = value as Record<string, unknown>;
    if (typeof item.project !== "string" || !/^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}$/.test(item.project)
        || seen.has(item.project)
        || (item.state !== "waiting" && item.state !== "available" && item.state !== "expired")
        || typeof item.count !== "number" || !Number.isInteger(item.count) || item.count < 0 || item.count > 100
        || (item.state === "waiting" ? item.received_at !== null : typeof item.received_at !== "string")
        || (item.state === "available" ? item.count === 0 : item.count !== 0)
        || "preview" in item) throw new Error("Invalid entry");
    seen.add(item.project);
    return {project: item.project, state: item.state, count: item.count, received_at: item.received_at as string | null};
  });
  return { mode: data.mode, projects };
}

export function requireInboxProject(findings: SecurityFinding[], project: string): SecurityFinding[] {
  if (!findings.length || findings.some(f => f.project !== project)) throw new Error("Project mismatch");
  return findings;
}
