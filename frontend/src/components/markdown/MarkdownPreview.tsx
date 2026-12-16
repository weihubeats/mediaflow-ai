import { marked } from "marked";
import DOMPurify from "dompurify";
import { useMemo } from "react";

import { splitMarkdownBlocks } from "@/lib/blocks";
import { cn } from "@/lib/utils";

marked.setOptions({ gfm: true, breaks: true });

/** 渲染结构化排版块（:::callout/opinion/info/warning/takeaway）与普通 Markdown。
 * 块名来自白名单，块内内容按普通 Markdown 渲染后整体经 DOMPurify 消毒。 */
function renderMarkdownWithBlocks(content: string): string {
  const segments = splitMarkdownBlocks(content || "");
  const html = segments
    .map((segment) => {
      const inner = marked.parse(segment.content || "", { async: false }) as string;
      if (segment.type === "block" && segment.variant) {
        const variant = segment.variant;
        const labelMap: Record<string, string> = {
          important: "重点提示",
          opinion: "作者观点",
          info: "信息卡片",
          warning: "风险提示",
          takeaway: "数据结论",
        };
        const label = labelMap[variant] ?? "提示";
        return (
          `<aside class="mf-block mf-block-${variant}" data-block="${variant}" role="note">` +
          `<p class="mf-block-title">${label}</p>` +
          `<div class="mf-block-body">${inner}</div>` +
          `</aside>`
        );
      }
      return inner;
    })
    .join("\n");
  return DOMPurify.sanitize(html);
}

export function MarkdownPreview({ content, className }: { content: string; className?: string }) {
  const html = useMemo(() => renderMarkdownWithBlocks(content || ""), [content]);

  return (
    <div
      className={cn("md-preview", className)}
      // 内容经 DOMPurify 消毒
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}
