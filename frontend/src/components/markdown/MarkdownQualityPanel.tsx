import { useState } from "react";

import { Badge } from "@/components/ui/Card";
import { DiffViewer } from "@/components/ui/DiffViewer";
import { SegmentedTabs } from "@/components/ui/Drawer";
import { findUnclosedBlocks } from "@/lib/blocks";
import { absolutizeAssetHtml } from "@/lib/render";
import { computeLineDiff } from "@/lib/diffUtils";
import { DEFAULT_RENDER_PREVIEW_DEBOUNCE_MS, useRenderPreview } from "@/lib/render";
import type {
  MarkdownImageReport,
  MarkdownNormalizationReport,
  MarkdownStructureReport,
} from "@/lib/types";
import { cn } from "@/lib/utils";

type QualityTab = "issues" | "source" | "wechat" | "diff";

/**
 * Markdown 质量面板：生成完成后集中展示源码、公众号最终效果、排版/图片异常、
 * 标题结构与规范化前后 Diff。所有数据来自后端同一份渲染结果，不在此重新解释 Markdown。
 */
export function MarkdownQualityPanel({
  markdown,
  renderMarkdown,
  title = "",
  platform,
  theme = null,
  themeFingerprint = null,
  articleType = null,
  articleId = null,
  authorBrand = null,
  imageMap = null,
  debounceMs = DEFAULT_RENDER_PREVIEW_DEBOUNCE_MS,
  normalization = null,
  structure = null,
  imageReport = null,
  errors = [],
  warnings = [],
  previewHtml,
  defaultOpen = true,
  className,
}: {
  markdown: string;
  renderMarkdown?: string;
  title?: string;
  platform: string;
  theme?: string | null;
  themeFingerprint?: string | null;
  articleType?: string | null;
  articleId?: string | null;
  authorBrand?: Record<string, unknown> | null;
  imageMap?: Record<string, string> | null;
  debounceMs?: number;
  normalization?: MarkdownNormalizationReport | null;
  structure?: MarkdownStructureReport | null;
  imageReport?: MarkdownImageReport | null;
  errors?: string[];
  warnings?: string[];
  previewHtml?: string;
  defaultOpen?: boolean;
  className?: string;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const [tab, setTab] = useState<QualityTab>("issues");

  const layoutErrors = errors.filter((item) => item.startsWith("排版："));
  const unclosedBlocks = findUnclosedBlocks(markdown);
  const imageErrors = [
    ...errors.filter((item) => item.startsWith("图片：")),
    ...warnings.filter((item) => item.startsWith("图片：")),
  ];
  const blockedImages = (imageReport?.findings ?? []).filter((item) => item.blocked);
  const diffSegments = normalization?.changed
    ? computeLineDiff(
        normalization.original ?? markdown,
        normalization.normalized ?? renderMarkdown ?? "",
      )
    : [];

  // 非公众号平台切到「公众号效果」时，用同一正文/主题单独请求公众号渲染，保证最终效果真实可核对
  const wechatQuery = useRenderPreview({
    markdown: renderMarkdown || markdown,
    title,
    platform: "wechat",
    theme,
    themeFingerprint,
    articleType,
    articleId,
    authorBrand,
    imageMap,
    debounceMs,
    enabled: open && tab === "wechat" && platform !== "wechat" && !previewHtml,
  });
  const wechatHtml =
    platform === "wechat"
      ? previewHtml
      : previewHtml || wechatQuery.data?.preview_html || "";

  return (
    <section
      data-testid="markdown-quality-panel"
      data-open={open ? "true" : "false"}
      className={cn(
        "@container flex min-h-0 flex-col rounded-lg border border-border bg-white text-[11px] text-foreground",
        className,
      )}
    >
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        className="flex w-full shrink-0 cursor-pointer flex-nowrap items-center gap-1.5 overflow-x-auto border-b border-border bg-slate-50 px-3 py-1.5 text-left whitespace-nowrap"
      >
        <span className="shrink-0 font-semibold">质量检查</span>
        <Badge tone={layoutErrors.length ? "danger" : "success"} className="shrink-0 px-1.5 text-[10px]">
          排版错误 {layoutErrors.length + unclosedBlocks.length}
        </Badge>
        <Badge
          tone={imageErrors.length || blockedImages.length ? "warning" : "success"}
          className="shrink-0 px-1.5 text-[10px]"
        >
          图片异常 {imageErrors.length + blockedImages.length}
        </Badge>
        <Badge tone="muted" className="shrink-0 px-1.5 text-[10px]">
          标题 {structure?.headings.length ?? 0}
        </Badge>
        {normalization?.changed ? (
          <Badge tone="info" className="shrink-0 px-1.5 text-[10px]">
            规范化 {normalization.changes.length} 处
          </Badge>
        ) : null}
        <span className="ml-auto shrink-0 pl-2 text-muted">{open ? "收起" : "展开"}</span>
      </button>

      {open && (
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3">
          <SegmentedTabs
            value={tab}
            onChange={setTab}
            className="max-w-full flex-nowrap overflow-x-auto"
            options={[
              { value: "issues", label: "校验提示" },
              { value: "source", label: "Markdown 源码" },
              { value: "wechat", label: "公众号最终效果" },
              { value: "diff", label: "规范化 Diff" },
            ]}
          />

          {tab === "issues" && (
            <div className="grid grid-cols-1 gap-3 @[32rem]:grid-cols-2 @[56rem]:grid-cols-3">
              <div data-testid="markdown-layout-errors" className="space-y-1">
                <div className="font-semibold text-slate-700">排版错误</div>
                {layoutErrors.length || unclosedBlocks.length ? (
                  <ul className="space-y-1 text-danger">
                    {layoutErrors.map((item) => (
                      <li key={item}>- {item}</li>
                    ))}
                    {unclosedBlocks.map((name, index) => (
                      <li key={`${name}-${index}`}>- 未闭合的结构化块 :::{name}（缺少结束行 :::）</li>
                    ))}
                  </ul>
                ) : (
                  <div className="text-muted">未发现排版错误</div>
                )}
              </div>
              <div data-testid="markdown-image-issues" className="space-y-1">
                <div className="font-semibold text-slate-700">图片异常</div>
                {imageErrors.length || blockedImages.length ? (
                  <ul className="space-y-1 text-warning">
                    {imageErrors.map((item) => (
                      <li key={item}>- {item}</li>
                    ))}
                    {blockedImages.map((item, index) => (
                      <li key={`${item.url}-${index}`}>
                        - 第 {item.line} 行「{item.alt || "无说明"}」：{item.message}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <div className="text-muted">未发现图片异常</div>
                )}
              </div>
              <div data-testid="markdown-heading-outline" className="space-y-1">
                <div className="font-semibold text-slate-700">标题结构</div>
                {structure?.headings.length ? (
                  <ul className="max-h-48 space-y-0.5 overflow-y-auto pr-1">
                    {structure.headings.map((heading, index) => (
                      <li key={`${heading.line}-${index}`} className="text-slate-600">
                        <span className="mr-1 font-mono text-muted">H{heading.level}</span>
                        {heading.text || "（空标题）"}
                        <span className="ml-1 text-muted">· 第 {heading.line} 行</span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <div className="text-muted">暂无标题（正文中没有 ## 标题）</div>
                )}
              </div>
            </div>
          )}

          {tab === "source" && (
            <pre
              data-testid="markdown-source-preview"
              className="max-h-[28rem] overflow-auto whitespace-pre-wrap rounded-md border border-border bg-slate-50 p-3 font-mono text-[11px] leading-relaxed"
            >
              {(normalization?.original ?? markdown) || "（暂无 Markdown 原文）"}
            </pre>
          )}

          {tab === "wechat" && (
            <div data-testid="markdown-wechat-preview">
              {wechatHtml ? (
                <div
                  data-testid="quality-wechat-preview"
                  data-viewport="mobile"
                  className="mx-auto w-full max-w-[375px] overflow-hidden rounded-[1.5rem] border-[6px] border-slate-900 bg-white shadow-lg"
                >
                  <div className="bg-slate-900 py-1 text-center text-[10px] text-white/80">
                    公众号阅读效果 · 375px 窄屏
                  </div>
                  <iframe
                    data-testid="quality-wechat-preview-iframe"
                    title="公众号最终效果"
                    srcDoc={absolutizeAssetHtml(wechatHtml)}
                    sandbox=""
                    className="h-[560px] w-full bg-white"
                  />
                </div>
              ) : (
                <div className="rounded-md border border-border bg-slate-50 p-4 text-muted">
                  {wechatQuery.isPending ? "正在生成公众号最终效果预览…" : "暂无公众号预览"}
                </div>
              )}
            </div>
          )}

          {tab === "diff" && (
            <div data-testid="markdown-normalization-diff">
              {diffSegments.length ? (
                <DiffViewer
                  segments={diffSegments}
                  leftLabel="规范化前"
                  rightLabel="规范化后"
                  maxHeight="22rem"
                />
              ) : (
                <div className="rounded-md border border-border bg-slate-50 p-4 text-muted">
                  规范化前后无差异，正文未被改写
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
