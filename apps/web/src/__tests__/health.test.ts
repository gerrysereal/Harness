import { describe, expect, it } from "vitest";

import { GET } from "@/app/api/health/route";
import { getMessages } from "@/lib/i18n";

describe("web health & i18n", () => {
  it("returns ok from /api/health", async () => {
    const res = await GET();
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ status: "ok", service: "harness-web" });
  });

  it("defaults to Indonesian and supports English", () => {
    expect(getMessages().statusReady).toBe("Sistem siap digunakan");
    expect(getMessages("id").appName).toBe("Harness");
    expect(getMessages("en").statusReady).toBe("System ready");
  });
});
