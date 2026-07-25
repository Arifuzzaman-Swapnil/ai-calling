import { describe, expect, it } from "vitest";

import { budgetRange, formatDate, initials, timeAgo } from "./format";

describe("formatDate", () => {
  it("renders an em dash for missing values rather than an empty string", () => {
    // The house convention: never render a blank cell (see the theme contract).
    expect(formatDate(null)).toBe("—");
    expect(formatDate(undefined)).toBe("—");
    expect(formatDate("")).toBe("—");
  });

  it("formats a real ISO timestamp", () => {
    expect(formatDate("2026-07-26T14:30:00Z")).not.toBe("—");
  });
});

describe("budgetRange", () => {
  it("covers all four min/max combinations", () => {
    expect(budgetRange(100000, 250000)).toBe("$100,000 – $250,000");
    expect(budgetRange(100000, null)).toBe("$100,000+");
    expect(budgetRange(null, 250000)).toBe("up to $250,000");
    expect(budgetRange(null, null)).toBe("—");
  });
});

describe("initials", () => {
  it("takes the first letter of the first two words, uppercased", () => {
    expect(initials("ada lovelace")).toBe("AL");
    expect(initials("Prince")).toBe("P");
  });

  it("falls back to ? rather than throwing on empty input", () => {
    expect(initials("")).toBe("?");
    expect(initials("   ")).toBe("?");
  });
});

describe("timeAgo", () => {
  it("bucketises by minute, hour and day", () => {
    const ago = (ms: number) => timeAgo(new Date(Date.now() - ms).toISOString());
    expect(ago(10_000)).toBe("just now");
    expect(ago(5 * 60_000)).toBe("5m ago");
    expect(ago(3 * 3_600_000)).toBe("3h ago");
    expect(ago(2 * 86_400_000)).toBe("2d ago");
  });
});
