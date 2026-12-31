import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ArtexStatusSummary, type ArtexStatus } from "@/components/ArtexStatusPanel";

describe("ARTEX status summary", () => {
  const render = (state: ArtexStatus["state"]) => renderToStaticMarkup(createElement(ArtexStatusSummary, {
    status: { state, received_at: state === "disabled" || state === "waiting" ? null : "2027-01-01T00:00:00Z", stale_after_seconds: 180 },
    locale: "en",
  }));
  it("labels healthy as reported, not independently verified", () => {
    expect(render("healthy")).toContain("Health reported OK");
    expect(render("healthy")).toContain("does not verify runners, models, tools, or assessment results");
    expect(render("healthy")).toContain("UTC");
  });
  it("distinguishes missing, unhealthy and stale", () => {
    expect(render("disabled")).toContain("Not configured for this account");
    expect(render("waiting")).toContain("Waiting for first heartbeat");
    expect(render("unavailable")).toContain("Health reported unavailable");
    expect(render("stale")).toContain("Heartbeat stale");
    expect(render("stale")).not.toContain("Health reported OK");
  });
});
