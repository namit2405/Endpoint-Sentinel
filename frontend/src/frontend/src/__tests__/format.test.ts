import { securityHealthScoreBg, securityHealthScoreColor } from "@/lib/format";
import { describe, expect, it } from "vitest";

describe("securityHealthScoreBg", () => {
  it("colors scores of 75 and above green", () => {
    expect(securityHealthScoreBg(75)).toBe("bg-success/15 text-success");
    expect(securityHealthScoreBg(100)).toBe("bg-success/15 text-success");
  });

  it("colors scores from 50 to 74 yellow and scores below 50 red", () => {
    expect(securityHealthScoreBg(74)).toBe("bg-warning/15 text-warning");
    expect(securityHealthScoreBg(50)).toBe("bg-warning/15 text-warning");
    expect(securityHealthScoreBg(49)).toBe(
      "bg-destructive/15 text-destructive",
    );
  });

  it("uses the same green threshold for chart colors", () => {
    expect(securityHealthScoreColor(75)).toBe("text-success");
    expect(securityHealthScoreColor(74)).toBe("text-warning");
  });
});
