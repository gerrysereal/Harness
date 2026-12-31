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
