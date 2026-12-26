import { describe, expect, it } from "vitest";

import { parseSseBlocks } from "@/lib/chat";
import { formatLatencyMs, formatUsd, quotaPercent } from "@/lib/usage";

describe("usage formatting & queued SSE events", () => {
  it("computes clamped quota percentage and latency strings", () => {
    expect(quotaPercent(250, 1000)).toBe(25);
    expect(quotaPercent(1500, 1000)).toBe(100);
    expect(formatLatencyMs(420)).toBe("420 ms");
    expect(formatLatencyMs(1850)).toBe("1.9 s");
  });

  it("does not display tiny positive estimates as zero", () => {
    expect(formatUsd(0)).toBe("$0.00");
    expect(formatUsd(0.00000001)).toBe("<$0.0001");
    expect(formatUsd(0.00123)).toBe("$0.0012");
  });

  it("parses queued position updates from SSE stream", () => {
    const raw =
      'event: queued\ndata: {"position":2,"model_id":"qwen"}\n\n' +
      'event: queued\ndata: {"position":0,"model_id":"qwen"}\n\n';
    const { events } = parseSseBlocks(raw);
    expect(events.map((e) => e.data.position)).toEqual([2, 0]);
  });
});
