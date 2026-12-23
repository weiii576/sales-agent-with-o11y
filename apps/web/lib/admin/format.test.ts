import { describe, expect, it } from "vitest";

import {
  elapsedBetween,
  formatDays,
  formatDuration,
  formatPercent,
  formatTaipeiTime,
  shortId,
} from "./format";

describe("admin formatting", () => {
  it("shows times in Taipei time", () => {
    expect(formatTaipeiTime("2026-12-23T07:47:27.342600Z")).toBe("2026-12-23 15:47");
    expect(formatTaipeiTime("2026-12-31T18:05:00Z")).toBe("2027-01-01 02:05");
  });

  it.each([
    [0, "不到 1 分鐘"],
    [59_999, "不到 1 分鐘"],
    [60_000, "1 分鐘"],
    [45 * 60_000, "45 分鐘"],
    [60 * 60_000, "1 小時"],
    [(2 * 60 + 5) * 60_000, "2 小時 5 分鐘"],
    [24 * 60 * 60_000, "1 天"],
    [(3 * 24 + 4) * 60 * 60_000 + 59 * 60_000, "3 天 4 小時"],
  ])("formats %i ms as %s", (milliseconds, text) => {
    expect(formatDuration(milliseconds)).toBe(text);
  });

  it("measures the time between two steps and never goes negative", () => {
    expect(elapsedBetween("2026-12-20T05:00:00Z", "2026-12-20T05:30:00Z")).toBe("30 分鐘");
    expect(elapsedBetween("2026-12-20T05:30:00Z", "2026-12-20T05:00:00Z")).toBe("不到 1 分鐘");
  });

  it("formats a lead time in days as a duration", () => {
    expect(formatDays(0.5)).toBe("12 小時");
    expect(formatDays(2.25)).toBe("2 天 6 小時");
  });

  it("formats a rate as a whole percent", () => {
    expect(formatPercent(0)).toBe("0%");
    expect(formatPercent(1 / 3)).toBe("33%");
  });

  it("keeps enough of a run id to tell same-minute cases apart", () => {
    expect(shortId("01a29e25-87e8-76c7-85ef-d5e432cecfcd")).toBe("01a29e25-87e8");
  });
});
