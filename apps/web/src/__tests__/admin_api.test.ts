import { describe, expect, it } from "vitest";

import { maskKeyPrefix } from "@/lib/admin";
import { getMessages } from "@/lib/i18n";

describe("admin & API key UI helpers", () => {
  it("masks API key prefixes cleanly", () => {
    expect(maskKeyPrefix("hrn_abcd1234")).toBe("hrn_abcd1234••••••••");
  });

  it("includes Indonesian and English admin/API key and tool toggle labels", () => {
    expect(getMessages("id").keysTitle).toBe("Kunci API Pribadi");
    expect(getMessages("id").toolsTab).toBe("Alat");
    expect(getMessages("en").adminTitle).toBe("Admin Panel");
    expect(getMessages("en").toolWebFetch).toBe("Web Fetch (SSRF-safe)");
  });
});
