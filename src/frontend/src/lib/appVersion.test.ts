import { describe, expect, it } from "vitest";
import { APP_VERSION, BUILD_ID, shortBuildId, versionLine } from "./appVersion";

describe("appVersion (#271)", () => {
  it("always reports a non-empty version and build id", () => {
    expect(APP_VERSION.length).toBeGreaterThan(0);
    expect(BUILD_ID.length).toBeGreaterThan(0);
  });

  it("shortens a full commit SHA to 7 chars", () => {
    expect(shortBuildId("51ddd7e9c67b186b34455530a2cec41fce56c9e4")).toBe("51ddd7e");
  });

  it("keeps short ids and the honest local marker as-is", () => {
    expect(shortBuildId("abc1234")).toBe("abc1234");
    expect(shortBuildId("local")).toBe("local");
    expect(shortBuildId("")).toBe("local");
  });

  it("builds a copyable version line", () => {
    expect(versionLine("1.0.0", "51ddd7e9c67b186b34455530a2cec41fce56c9e4"))
      .toBe("Alcove 1.0.0 (build 51ddd7e)");
  });
});
