import { describe, expect, it } from "vitest";

import { detectLabel, detectSourceType, isPlausibleUrl } from "@/lib/sourceDetect";

describe("detectSourceType", () => {
  it("detects github urls", () => {
    expect(detectSourceType("https://github.com/o/r")).toBe("github");
    expect(detectSourceType("github.com/o/r/blob/main/x.py")).toBe("github");
    expect(detectSourceType("https://gist.github.com/o/abc")).toBe("github");
  });

  it("detects twitter urls", () => {
    expect(detectSourceType("https://x.com/user/status/1")).toBe("twitter");
    expect(detectSourceType("https://twitter.com/user/status/2")).toBe("twitter");
  });

  it("detects blog hosts and article-like paths", () => {
    expect(detectSourceType("https://juejin.cn/post/123")).toBe("blog");
    expect(detectSourceType("https://medium.com/@u/post")).toBe("blog");
    expect(detectSourceType("https://blog.example.com/post")).toBe("blog");
    expect(detectSourceType("https://example.com/blog/hello-world")).toBe("blog");
    expect(detectSourceType("https://example.com/2026/12/hello")).toBe("blog");
  });

  it("falls back to web", () => {
    expect(detectSourceType("https://example.com/about")).toBe("web");
    expect(detectSourceType("")).toBe("empty");
    expect(detectSourceType("not a url at all")).toBe("web");
  });
});

describe("detectLabel", () => {
  it("maps types to labels", () => {
    expect(detectLabel("github")).toBe("GitHub 仓库");
    expect(detectLabel("twitter")).toBe("X / Twitter");
    expect(detectLabel("empty")).toBe("");
  });
});

describe("isPlausibleUrl", () => {
  it("accepts urls with host", () => {
    expect(isPlausibleUrl("https://github.com/o/r")).toBe(true);
    expect(isPlausibleUrl("github.com/o/r")).toBe(true);
  });
  it("rejects garbage", () => {
    expect(isPlausibleUrl("")).toBe(false);
    expect(isPlausibleUrl("hello world")).toBe(false);
    expect(isPlausibleUrl("http://nohost")).toBe(false);
  });
});
