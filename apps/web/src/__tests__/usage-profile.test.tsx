import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { UsageProfileBreakdown } from "@/components/UsageProfileBreakdown";
import { formatUtcTimestamp, ProfileUsageItem } from "@/lib/usage";

describe("Usage profile summary", () => {
  it("distinguishes a backend not yet upgraded from an empty day", () => {
    const render = (profiles: ProfileUsageItem[] | undefined) =>
      renderToStaticMarkup(createElement(UsageProfileBreakdown, { profiles, locale: "en" }));
    expect(render(undefined)).toContain("Profile summary unavailable from backend");
    expect(render([])).toContain("No API requests recorded in this period");
  });

  it("renders logged outcomes and distinct estimates without pretending they are bills", () => {
    const profiles: ProfileUsageItem[] = [{
      profile: "compact", requests: 5, tokens_in: 20, tokens_out: 10,
      cost_usd: 0.001, cached_tokens: 3, cache_hit_saved_estimate: 12,
      context_saved_estimate: 7, context_other_estimate: 9,
      outcomes: {
        error: { requests: 1, tokens: 30 },
        retry_blocked: { requests: 1, tokens: 0 },
        upstream_rejected: { requests: 1, tokens: 0 },
        local_rejected: { requests: 1, tokens: 0 },
        rejected: { requests: 1, tokens: 0 },
      },
      usage_kind_tokens: { mixed: 30, rejected: 0 },
    }];
    const html = renderToStaticMarkup(createElement(UsageProfileBreakdown, { profiles, locale: "en" }));
    for (const text of ["Compact", "Error:", "1 / 30", "Retry blocked:", "Rejected: local budget",
      "Rejected: upstream", "Rejected: unspecified", "Mixed", "Provider cached",
      "Cache-hit savings est.", "Compact est. (success)", "Compact est. (other)", "not additive or invoices"]) {
      expect(html).toContain(text);
    }
    const translated = renderToStaticMarkup(createElement(UsageProfileBreakdown, { profiles, locale: "id" }));
    expect(translated).toContain("Retry diblokir");
    expect(translated).toContain("Ditolak: tidak pasti");
  });

  it("formats the UTC day boundary and offset-less legacy rows consistently", () => {
    expect(formatUtcTimestamp("2026-12-29T00:00:00Z", "en")).toContain("00:00:00 UTC");
    expect(formatUtcTimestamp("2026-12-29T07:00:00+07:00", "en"))
      .toBe(formatUtcTimestamp("2026-12-29T00:00:00", "en"));
    expect(formatUtcTimestamp("2026-12-28T23:59:59Z", "en")).toContain("23:59:59 UTC");
    expect(formatUtcTimestamp(undefined, "en")).toBe("—");
  });
});
