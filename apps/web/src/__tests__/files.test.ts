import { describe, expect, it } from "vitest";

import { parseSseBlocks } from "@/lib/chat";
import { SeenFileRecord, formatChunkSummary } from "@/lib/files";

describe("file transparency & context_files SSE parsing", () => {
  it("formats chunk and token coverage clearly", () => {
    const rec: SeenFileRecord = {
      file_id: "f1",
      filename: "laporan.pdf",
      chunks_shown: [0, 1],
      total_chunks: 5,
      tokens_shown: 720,
      total_tokens: 1800,
      truncated: true,
      preview: "Ringkasan...",
      via: "attached",
    };
    expect(formatChunkSummary(rec)).toBe("2/5 bagian · 720/1800 tok");
  });

  it("parses context_files and tool_result SSE events", () => {
    const payload =
      'event: context_files\ndata: {"files":[{"filename":"a.csv","truncated":false}]}\n\n' +
      'event: tool_result\ndata: {"name":"read_file","seen":[{"filename":"a.csv"}]}\n\n';
    const { events } = parseSseBlocks(payload);
    expect(events).toHaveLength(2);
    expect(events[0]?.event).toBe("context_files");
    expect(events[1]?.event).toBe("tool_result");
  });
});
