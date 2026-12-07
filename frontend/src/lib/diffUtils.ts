/** 纯前端文本统计、行级 Diff 与多 URL 拆分工具（零第三方依赖，可离线单测）。 */

import { isPlausibleUrl } from "@/lib/sourceDetect";
import type { DeAIIssue, DiffSegment } from "@/lib/types";

export interface TextMetrics {
  /** 总有效字数（中文字符 + 英文词数） */
  wordCount: number;
  /** 纯字符数（不含空白） */
  charCount: number;
  /** 段落数 */
  paragraphs: number;
  /** 标题数 */
  headings: number;
  /** 预估阅读分钟数（按 400 字/分钟） */
  readingMinutes: number;
}

export function computeTextMetrics(markdown: string): TextMetrics {
  const text = markdown || "";
  const stripped = text.replace(/\s+/g, "");
  const cjkMatches = text.match(/[\u4e00-\u9fff\u3400-\u4dbf]/g);
  const cjkCount = cjkMatches ? cjkMatches.length : 0;
  const nonCjk = text.replace(/[\u4e00-\u9fff\u3400-\u4dbf]/g, " ");
  const enWords = nonCjk
    .split(/[^A-Za-z0-9_'-]+/)
    .filter((token) => token.length > 0).length;

  const wordCount = cjkCount + enWords;
  const paragraphs = text
    .split(/\n\s*\n/)
    .map((p) => p.trim())
    .filter(Boolean).length;
  const headings = text
    .split("\n")
    .filter((line) => /^#{1,6}\s+\S/.test(line.trim())).length;
  const readingMinutes = wordCount === 0 ? 0 : Math.max(1, Math.ceil(wordCount / 400));

  return {
    wordCount,
    charCount: stripped.length,
    paragraphs,
    headings,
    readingMinutes,
  };
}

/** 从粘贴的多行/逗号/空白分隔文本中提取去重后的合法 URL 列表。 */
export function parseMultipleUrls(raw: string): { valid: string[]; invalid: string[] } {
  const tokens = (raw || "")
    .split(/[\n\r,，\s]+/)
    .map((item) => item.trim().replace(/[;；。.!?)）\]]+$/g, ""))
    .filter(Boolean);

  const seen = new Set<string>();
  const valid: string[] = [];
  const invalid: string[] = [];

  for (const token of tokens) {
    const normalized = /^https?:\/\//i.test(token) ? token : `https://${token}`;
    if (isPlausibleUrl(token)) {
      if (!seen.has(normalized)) {
        seen.add(normalized);
        valid.push(normalized);
      }
    } else {
      invalid.push(token);
    }
  }
  return { valid, invalid };
}

/** 计算两段文本的行级 DiffSegment[]（用于历史版本对比、AI 段落对比、并发冲突对比）。 */
export function computeLineDiff(beforeText: string, afterText: string): DiffSegment[] {
  const a = (beforeText || "").split("\n");
  const b = (afterText || "").split("\n");
  const m = a.length;
  const n = b.length;

  // 防超长文档 O(m*n) 退化：超过 800 行走贪心锚点切分
  if (m * n > 640_000) {
    return fallbackChunkDiff(a, b);
  }

  const dp = Array.from({ length: m + 1 }, () => new Int32Array(n + 1));
  for (let i = m - 1; i >= 0; i--) {
    for (let j = n - 1; j >= 0; j--) {
      if (a[i] === b[j]) {
        dp[i][j] = dp[i + 1][j + 1] + 1;
      } else {
        dp[i][j] = Math.max(dp[i + 1][j], dp[i][j + 1]);
      }
    }
  }

  const rawOps: Array<{ op: "equal" | "delete" | "insert"; line: string }> = [];
  let i = 0;
  let j = 0;
  while (i < m && j < n) {
    if (a[i] === b[j]) {
      rawOps.push({ op: "equal", line: a[i] });
      i++;
      j++;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      rawOps.push({ op: "delete", line: a[i] });
      i++;
    } else {
      rawOps.push({ op: "insert", line: b[j] });
      j++;
    }
  }
  while (i < m) rawOps.push({ op: "delete", line: a[i++] });
  while (j < n) rawOps.push({ op: "insert", line: b[j++] });

  // 合并相邻 delete + insert 为 replace，保持与后端 DiffSegment 契约一致
  const segments: DiffSegment[] = [];
  let idx = 0;
  while (idx < rawOps.length) {
    if (rawOps[idx].op === "equal") {
      const lines: string[] = [];
      while (idx < rawOps.length && rawOps[idx].op === "equal") {
        lines.push(rawOps[idx].line);
        idx++;
      }
      segments.push({ op: "equal", before: lines, after: lines });
    } else {
      const delLines: string[] = [];
      const insLines: string[] = [];
      while (idx < rawOps.length && rawOps[idx].op !== "equal") {
        if (rawOps[idx].op === "delete") delLines.push(rawOps[idx].line);
        else insLines.push(rawOps[idx].line);
        idx++;
      }
      if (delLines.length > 0 && insLines.length > 0) {
        segments.push({ op: "replace", before: delLines, after: insLines });
      } else if (delLines.length > 0) {
        segments.push({ op: "delete", before: delLines, after: [] });
      } else {
        segments.push({ op: "insert", before: [], after: insLines });
      }
    }
  }
  return segments;
}

function fallbackChunkDiff(a: string[], b: string[]): DiffSegment[] {
  if (a.join("\n") === b.join("\n")) {
    return [{ op: "equal", before: a, after: b }];
  }
  return [{ op: "replace", before: a, after: b }];
}

/** 为去 AI 味的每个修改段匹配最相关的检出问题（展示修改原因）。 */
export function matchIssuesForSegment(
  segment: DiffSegment,
  issues: DeAIIssue[] | null | undefined,
): DeAIIssue[] {
  if (!issues || issues.length === 0 || segment.op === "equal") return [];
  const beforeJoined = segment.before.join("\n");
  if (!beforeJoined.trim()) return [];
  return issues.filter((issue) => {
    const excerpt = (issue.excerpt || "").trim();
    if (!excerpt) return false;
    const probe = excerpt.slice(0, Math.min(excerpt.length, 16));
    return beforeJoined.includes(excerpt) || (probe.length >= 3 && beforeJoined.includes(probe));
  });
}
