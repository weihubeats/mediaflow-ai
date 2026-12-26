import { marked } from "marked";
import DOMPurify from "dompurify";
import { useMemo } from "react";

import { splitMarkdownBlocks } from "@/lib/blocks";
import { cn } from "@/lib/utils";

marked.setOptions({ gfm: true, breaks: true });

export interface BrandPreviewTokens {
  accent: string;
  headingColor: string;
  textColor: string;
  mutedColor: string;
  borderColor: string;
  quoteBackground: string;
  headingSpacing: string;
  headingStyle: "plain" | "hairline" | "accent_rule" | "numbered";
  endingStyle: "none" | "signature" | "follow" | "card";
  endingText: string;
  brandLabel: string;
}

/** 默认与后端 THEMES["brand"] 保持一致；可由主题 Token 覆盖。 */
export const DEFAULT_BRAND_PREVIEW_TOKENS: BrandPreviewTokens = {
  accent: "#d95f2b",
  headingColor: "#14161a",
  textColor: "#333333",
  mutedColor: "#6b7280",
  borderColor: "#e7e5e1",
  quoteBackground: "#f8f7f4",
  headingSpacing: "34px",
  headingStyle: "plain",
  endingStyle: "none",
  endingText: "",
  brandLabel: "小奏技术",
};

/** 品牌版式装饰：只按结构化 Token 添加展示样式，不识别正文自然语言，不改写正文文本。 */
function decorateBrandHtml(sanitized: string, tokens: BrandPreviewTokens): string {
  if (typeof DOMParser === "undefined") return sanitized;
  const doc = new DOMParser().parseFromString(sanitized, "text/html");
  let sectionNo = 0;
  const headingStyleMap: Record<string, string> = {
    plain: "border:0;padding:0;",
    hairline: `border:0;border-bottom:1px solid ${tokens.borderColor};padding:0 0 8px 0;`,
    accent_rule: `border:0;border-bottom:2px solid ${tokens.accent};padding:0 0 8px 0;`,
    numbered: "border:0;padding:0;",
  };

  for (const child of Array.from(doc.body.children)) {
    if (child.tagName === "H2") {
      const isReference = (child.textContent || "").trim().replace(/[：:]$/, "") === "参考来源";
      if (isReference) {
        child.classList.add("mf-brand-references");
        child.setAttribute(
          "style",
          `margin:${tokens.headingSpacing} 0 14px;padding:12px 0 0;border-top:1px solid ${tokens.borderColor};color:${tokens.mutedColor};font-size:17px;font-weight:700;`,
        );
        continue;
      }
      sectionNo += 1;
      child.classList.add("mf-brand-section");
      child.setAttribute("data-brand-style", tokens.headingStyle);
      if (tokens.headingStyle === "numbered") {
        child.setAttribute("data-brand-index", String(sectionNo).padStart(2, "0"));
      }
      child.setAttribute(
        "style",
        `margin:${tokens.headingSpacing} 0 14px;color:${tokens.headingColor};${headingStyleMap[tokens.headingStyle] ?? headingStyleMap.plain}`,
      );
    } else if (child.tagName === "H3") {
      child.classList.add("mf-brand-sub");
      child.setAttribute("style", `color:${tokens.headingColor};border:0;padding:0;`);
    }
  }

  if (tokens.endingStyle !== "none") {
    const ending = doc.createElement("section");
    ending.className = "mf-brand-ending";
    ending.setAttribute("data-mf-brand", "ending");
    const text = tokens.endingText || "觉得文章有用，欢迎点赞、在看与关注";
    if (tokens.endingStyle === "card") {
      ending.setAttribute(
        "style",
        `margin:${tokens.headingSpacing} 0 0;padding:14px 16px;background:${tokens.quoteBackground};border:1px solid ${tokens.borderColor};`,
      );
    } else {
      ending.setAttribute(
        "style",
        `margin:${tokens.headingSpacing} 0 0;padding:12px 0 0;border-top:1px solid ${tokens.borderColor};color:${tokens.mutedColor};`,
      );
    }
    const title = doc.createElement("p");
    title.className = "mf-brand-ending-title";
    title.setAttribute("style", `color:${tokens.headingColor};font-weight:700;`);
    title.textContent = tokens.brandLabel;
    const hint = doc.createElement("p");
    hint.className = "mf-brand-ending-hint";
    hint.textContent = tokens.endingStyle === "signature" ? "" : text;
    ending.append(title, hint);
    const reference = Array.from(doc.body.children).find((el) =>
      el.classList.contains("mf-brand-references"),
    );
    if (reference) {
      reference.before(ending);
    } else {
      doc.body.append(ending);
    }
  }
  return doc.body.innerHTML;
}

/** 渲染结构化排版块（:::callout/opinion/info/warning/takeaway）与普通 Markdown。
 * 块名来自白名单，块内内容按普通 Markdown 渲染后整体经 DOMPurify 消毒。 */
function renderMarkdownWithBlocks(
  content: string,
  branded = false,
  brandTokens: BrandPreviewTokens = DEFAULT_BRAND_PREVIEW_TOKENS,
): string {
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
  return branded ? decorateBrandHtml(clean, brandTokens) : clean;
}

export function MarkdownPreview({
  content,
  className,
  branded = false,
  brandTokens,
}: {
  content: string;
  className?: string;
  branded?: boolean;
  brandTokens?: Partial<BrandPreviewTokens>;
}) {
  const tokens = useMemo(
    () => ({ ...DEFAULT_BRAND_PREVIEW_TOKENS, ...brandTokens }),
    [brandTokens],
  );
  const html = useMemo(
    () => renderMarkdownWithBlocks(content || "", branded, tokens),
    [content, branded, tokens],
  );

  return (
    <div
      className={cn("md-preview", branded && "mf-branded", className)}
      // 内容经 DOMPurify 消毒
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}
