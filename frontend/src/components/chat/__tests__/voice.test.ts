import { describe, expect, it } from "vitest";
import { speakableText } from "@/components/chat/voice";

describe("speakableText", () => {
  it("drops markdown, citation markers and code blocks", () => {
    expect(speakableText("**Total** is 5 [1, 2].\n\n```js\nx()\n```\nSee [the doc](/documents/1).")).toBe("Total is 5 . See the doc.");
  });
});
