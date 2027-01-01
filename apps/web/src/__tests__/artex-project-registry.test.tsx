import { describe, expect, it } from "vitest";
import { registryCanAdd } from "@/components/ArtexProjectRegistry";

describe("ARTEX metadata project label registration", () => {
  it("requires a bounded identifier, consent and capacity", () => {
    expect(registryCanAdd("project-lab", true, 19)).toBe(true);
    expect(registryCanAdd("project-lab", false, 19)).toBe(false);
    expect(registryCanAdd("https://example.invalid", true, 0)).toBe(false);
    expect(registryCanAdd("a".repeat(81), true, 0)).toBe(false);
    expect(registryCanAdd("", true, 0)).toBe(false);
    expect(registryCanAdd("project-lab", true, 20)).toBe(false);
  });
});
