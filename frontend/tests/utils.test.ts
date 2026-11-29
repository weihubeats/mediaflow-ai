import { describe, expect, it } from "vitest";

import { formatBytes, formatTime, truncate } from "@/lib/utils";

describe("formatBytes", () => {
  it("formats bytes", () => {
    expect(formatBytes(0)).toBe("0 B");
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2 KB");
    expect(formatBytes(2048 + 512)).toBe("2.5 KB");
    expect(formatBytes(1024 * 1024 * 5)).toBe("5 MB");
  });
});

describe("formatTime", () => {
  it("returns dash for null", () => {
    expect(formatTime(null)).toBe("-");
    expect(formatTime(undefined)).toBe("-");
  });
  it("formats ISO with Z", () => {
    expect(formatTime("2026-11-29T04:10:00Z")).toMatch(/^2026-11-29 \d{2}:\d{2}:\d{2}$/);
  });
});

describe("truncate", () => {
  it("keeps short text", () => {
    expect(truncate("hello", 10)).toBe("hello");
  });
  it("truncates long text with ellipsis", () => {
    expect(truncate("a".repeat(100), 10)).toBe("aaaaaaaaa…");
    expect(truncate("a".repeat(100), 10).length).toBe(10);
  });
});
