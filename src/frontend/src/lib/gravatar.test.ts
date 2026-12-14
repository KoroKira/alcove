import { describe, expect, it } from "vitest";
import { gravatarUrl } from "./gravatar";

describe("gravatarUrl", () => {
  it("hashes the normalized email with SHA-256", async () => {
    await expect(gravatarUrl("  Test@Example.com ", 64)).resolves.toBe(
      "https://www.gravatar.com/avatar/973dfe463ec85785f5f95af5ba3906eedb2d931c24e69824a89ea65dba4e813b?s=64&d=identicon",
    );
  });
});
