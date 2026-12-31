import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { GatewayDiagnostics } from "@/components/GatewayDiagnostics";
import { catalogStatus } from "@/components/ModelCatalogStatus";
import type { GatewayDiagnosticItem } from "@/lib/usage";
import type { ModelPublic } from "@/lib/chat";

describe("Gateway diagnostics", () => {
  it("distinguishes absent backend, empty buffer, and uncertain billing", () => {
    const render = (items?: GatewayDiagnosticItem[]) =>
      renderToStaticMarkup(createElement(GatewayDiagnostics, { items, locale: "en" }));
    expect(render()).toContain("Diagnostics unavailable from backend");
    expect(render([])).toContain("does not guarantee billing is reconciled");
    const base = {
      request_id: "chatcmpl-fixture", route: "standard", tokens_in: 0, tokens_out: 0,
      cached_tokens: 0, created_at: "2027-01-01T00:00:00Z",
    };
    const result = render([
      { ...base, kind: "local_rejection", code: "concurrency_busy", http_status: 429, usage_kind: "rejected" },
      { ...base, request_id: "chatcmpl-accounting", kind: "accounting_uncertain", code: "usage_persist_failed",
        http_status: null, tokens_in: 100, tokens_out: 10, usage_kind: "reported" },
    ]);
    expect(result).toContain("not dispatched to provider");
    expect(result).toContain("HTTP 429");
    expect(result).toContain("Usage recording uncertain");
    expect(result).toContain("not an invoice");
    expect(result).toContain("Not included in quota totals");
  });

  it("checks an exact model ID only against the loaded account catalog", () => {
    const models: ModelPublic[] = [{
      id: "fixture", display_name: "Fixture", context_limit: 8192, max_output: 512,
      supports_tools: false, concurrency_limit: 1,
    }];
    expect(catalogStatus(null, "fixture")).toBe("unknown");
    expect(catalogStatus(models, "")).toBe("unknown");
    expect(catalogStatus(models, "fixture")).toBe("available");
    expect(catalogStatus(models, "Fixture")).toBe("unavailable");
    expect(catalogStatus(models, "fixture ")).toBe("unavailable");
    expect(catalogStatus([], "fixture")).toBe("unavailable");
  });
});
