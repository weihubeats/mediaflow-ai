import { marked } from "marked";
import DOMPurify from "dompurify";
import { useMemo } from "react";

import { splitMarkdownBlocks } from "@/lib/blocks";
import { cn } from "@/lib/utils";

marked.setOptions({ gfm: true, breaks: true });

const BRAND_AUTHOR_MARKERS = ["大家好，这里是", "点个赞和关注", "欢迎关注", "这里是**"];

/** 品牌版式装饰：只添加展示性 class / 装饰节点，不改写正文文本与事实。 */
function decorateBrandHtml(sanitized: string, brandLabel = "小奏技术"): string {
  if (typeof DOMParser === "undefined") return sanitized;
  const doc = new DOMParser().parseFromString(sanitized, "text/html");
  let sectionNo = 0;
  let authorSeen = false;

  for (const child of Array.from(doc.body.children)) {
    if (child.tagName === "H2") {
      sectionNo += 1;
      child.classList.add("mf-brand-section");
      child.setAttribute("data-brand-index", String(sectionNo).padStart(2, "0"));
    } else if (child.tagName === "H3") {
      child.classList.add("mf-brand-sub");
    } else if (
      !authorSeen &&
      child.tagName === "BLOCKQUOTE" &&
      BRAND_AUTHOR_MARKERS.some((marker) => (child.textContent || "").includes(marker))
    ) {
      authorSeen = true;
      child.classList.add("mf-brand-author");
      const divider = doc.createElement("div");
      divider.className = "mf-brand-divider";
      divider.setAttribute("aria-hidden", "true");
      divider.textContent = "◆ ◆ ◆";
      child.after(divider);
    }
  }

  const ending = doc.createElement("section");
  ending.className = "mf-brand-ending";
  const title = doc.createElement("p");
  title.className = "mf-brand-ending-title";
  title.textContent = brandLabel;
  const hint = doc.createElement("p");
  hint.className = "mf-brand-ending-hint";
  hint.textContent = "觉得文章有用，欢迎点赞、在看与关注 · 持续分享工具实测与效率工作流";
  ending.append(title, hint);
  doc.body.append(ending);
  return doc.body.innerHTML;
}

/** 渲染结构化排版块（:::callout/opinion/info/warning/takeaway）与普通 Markdown。
 * 块名来自白名单，块内内容按普通 Markdown 渲染后整体经 DOMPurify 消毒。 */
function renderMarkdownWithBlocks(content: string, branded = false): string {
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
  const clean = DOMPurify.sanitize(html);
  return branded ? decorateBrandHtml(clean) : clean;
}

export function MarkdownPreview({
  content,
  className,
  branded = false,
}: {
  content: string;
  className?: string;
  branded?: boolean;
}) {
  const html = useMemo(
    () => renderMarkdownWithBlocks(content || "", branded),
    [content, branded],
  );

  return (
    <div
      className={cn("md-preview", branded && "mf-branded", className)}
      // 内容经 DOMPurify 消毒
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}
