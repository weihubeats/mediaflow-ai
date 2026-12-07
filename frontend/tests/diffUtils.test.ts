import { describe, expect, it } from "vitest";

import {
  computeLineDiff,
  computeTextMetrics,
  matchIssuesForSegment,
  parseMultipleUrls,
} from "@/lib/diffUtils";

describe("diffUtils", () => {
  it("computes word count, paragraphs, headings, and reading minutes", () => {
    const md = [
      "# 一级标题",
      "",
      "这是一段包含 SQLite 与 FastAPI 的中文技术说明。",
      "",
      "```python",
      "print('hello world')",
      "```",
      "",
      "## 二级标题",
      "![示意图](/files/images/demo.png)",
    ].join("\n");

    const metrics = computeTextMetrics(md);
    expect(metrics.wordCount).toBeGreaterThan(20);
    expect(metrics.charCount).toBeGreaterThan(25);
    expect(metrics.paragraphs).toBeGreaterThanOrEqual(4);
    expect(metrics.headings).toBe(2);
    expect(metrics.readingMinutes).toBe(1);
  });

  it("parses and deduplicates multiple URLs pasted across lines or spaces", () => {
    const raw = `
      https://github.com/fastapi/fastapi,
      https://example.com/blog/sqlite-wal
      https://github.com/fastapi/fastapi
      https://x.com/karpathy/status/1234567890。
    `;
    const parsed = parseMultipleUrls(raw);
    expect(parsed.valid).toEqual([
      "https://github.com/fastapi/fastapi",
      "https://example.com/blog/sqlite-wal",
      "https://x.com/karpathy/status/1234567890",
    ]);
    expect(parsed.invalid).toEqual([]);
  });

  it("computes line-level diff segments with equal, replace, insert, and delete ops", () => {
    const before = "第一段保持不变\n值得注意的是旧句子\n待删除行";
    const after = "第一段保持不变\n直接给结论的新句子";
    const segments = computeLineDiff(before, after);

    expect(segments[0].op).toBe("equal");
    expect(segments.some((s) => s.op !== "equal")).toBe(true);
    const rebuiltAfter = segments
      .flatMap((s) => (s.op === "equal" ? s.before : s.after))
      .join("\n");
    expect(rebuiltAfter).toBe(after);
  });

  it("matches De-AI issues against diff segment lines", () => {
    const seg = {
      op: "replace" as const,
      before: ["值得注意的是，这个架构在高并发下表现稳定。"],
      after: ["这个架构在高并发下表现稳定。"],
    };
    const matched = matchIssuesForSegment(seg, [
      {
        rule_key: "transition_worth_noting",
        category: "WORDING",
        severity: 3,
        location: 0,
        excerpt: "值得注意的是",
        message: "套话连接词",
        suggestion: "直奔事实删除套话",
        confidence: 0.9,
        source: "rule",
      },
      {
        rule_key: "summary_ending",
        category: "CLOSING",
        severity: 1,
        location: 120,
        excerpt: "未出现在本段的文本",
        message: "总结腔",
        suggestion: "删除",
        confidence: 0.8,
        source: "rule",
      },
    ]);

    expect(matched).toHaveLength(1);
    expect(matched[0].message).toBe("套话连接词");
  });
});
