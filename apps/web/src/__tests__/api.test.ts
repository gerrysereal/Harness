import { describe, expect, it } from "vitest";

import { chatApiBaseUrls, readCsrfCookie } from "@/lib/api";
import { getMessages } from "@/lib/i18n";

describe("api helpers & i18n auth copy", () => {
  it("extracts harness_csrf token from cookie header", () => {
    expect(readCsrfCookie("foo=1; harness_csrf=abc%2D123; bar=2")).toBe("abc-123");
    expect(readCsrfCookie("other=value")).toBe("");
  });

  it("derives both profiles from the configured API origin and handles trailing slashes", () => {
    expect(chatApiBaseUrls("https://api.example.test/")).toEqual({
      standard: "https://api.example.test/v1",
      compact: "https://api.example.test/v1/compact",
    });
    expect(chatApiBaseUrls("https://api.example.test")).toEqual(chatApiBaseUrls("https://api.example.test/"));
    expect(chatApiBaseUrls("http://localhost:8000").standard).toBe("http://localhost:8000/v1");
  });

  it("provides Indonesian default and English auth labels", () => {
    expect(getMessages().loginTitle).toBe("Masuk ke Harness");
    expect(getMessages("en").loginTitle).toBe("Sign in to Harness");
  });
});
