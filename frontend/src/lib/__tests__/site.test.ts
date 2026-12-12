import { describe, expect, it } from "vitest";
import { copyrightYears } from "../site";

describe("copyrightYears", () => {
  it("shows only 2026 in the first year", () => {
    expect(copyrightYears(new Date(2026, 11, 10))).toBe("2026");
  });
  it("shows a range from 2026 afterwards", () => {
    expect(copyrightYears(new Date(2027, 0, 1))).toBe("2026–2027");
    expect(copyrightYears(new Date(2031, 5, 1))).toBe("2026–2031");
  });
});
