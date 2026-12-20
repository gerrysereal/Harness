export type MarkdownBlock =
  | { type: "code"; lang: string; code: string }
  | { type: "text"; content: string };

export function parseMarkdown(source: string): MarkdownBlock[] {
  const blocks: MarkdownBlock[] = [];
  const fenceRe = /```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;

  while ((match = fenceRe.exec(source)) !== null) {
    if (match.index > lastIndex) {
      blocks.push({ type: "text", content: source.slice(lastIndex, match.index) });
    }
    blocks.push({
      type: "code",
      lang: match[1] || "text",
      code: (match[2] ?? "").replace(/\n$/, ""),
    });
    lastIndex = fenceRe.lastIndex;
  }
  if (lastIndex < source.length) {
    blocks.push({ type: "text", content: source.slice(lastIndex) });
  }
  return blocks;
}

export function isSafeHref(raw: string): boolean {
  try {
    const parsed = new URL(raw);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}
