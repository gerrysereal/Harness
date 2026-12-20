import { describe, expect, it } from "vitest";

import { parseSseBlocks } from "@/lib/chat";
import { isSafeHref, parseMarkdown } from "@/lib/markdown";

describe("SSE parser & markdown renderer helpers", () => {
  it("parses SSE events and ignores keepalive comments", () => {
    const raw =
      ': keepalive\n\nevent: delta\ndata: {"content":"Halo"}\n\nevent: done\ndata: {"token_count":3}\n\nevent: partial';
    const { events, rest } = parseSseBlocks(raw);
    expect(events).toEqual([
      { event: "delta", data: { content: "Halo" } },
      { event: "done", data: { token_count: 3 } },
    ]);
    expect(rest).toBe("event: partial");
  });

  it("extracts fenced code blocks and blocks unsafe link schemes", () => {
    const blocks = parseMarkdown("Intro\n```ts\nconst x = 1;\n```\nOutro");
    expect(blocks).toHaveLength(3);
    expect(blocks[1]).toEqual({ type: "code", lang: "ts", code: "const x = 1;" });

    expect(isSafeHref("https://example.com")).toBe(true);
    expect(isSafeHref("javascript:alert(1)")).toBe(false);
  });
});
