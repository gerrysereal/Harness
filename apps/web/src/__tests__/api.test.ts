import { describe, expect, it } from "vitest";

import { readCsrfCookie } from "@/lib/api";
import { getMessages } from "@/lib/i18n";

describe("api helpers & i18n auth copy", () => {
  it("extracts harness_csrf token from cookie header", () => {
    expect(readCsrfCookie("foo=1; harness_csrf=abc%2D123; bar=2")).toBe("abc-123");
    expect(readCsrfCookie("other=value")).toBe("");
  });

  it("provides Indonesian default and English auth labels", () => {
    expect(getMessages().loginTitle).toBe("Masuk ke Harness");
    expect(getMessages("en").loginTitle).toBe("Sign in to Harness");
  });
});
