import { useMemo } from "react";

import { MarkdownQualityPanel } from "@/components/markdown/MarkdownQualityPanel";
import { ErrorState, Spinner } from "@/components/ui/Card";
import { DEFAULT_RENDER_PREVIEW_DEBOUNCE_MS, useRenderPreview } from "@/lib/render";
import type { RenderPreviewResult } from "@/lib/types";
import { absolutizeAssetHtml } from "@/lib/render";
import { cn } from "@/lib/utils";
import type { PreviewViewport } from "@/stores/render";

/**
 * 统一的渲染文档框：编辑器实时预览与发布中心预览共用。
 * iframe 以 sandbox="" 隔离脚本，只展示 Renderer 产出的 preview_html。
 */
export function RenderDocumentFrame({
  html,
  platform,
  viewport = "desktop",
  title,
  testId = "render-preview",
  fill = false,
  expanded = false,
  className,
}: {
  html: string;
  platform: string;
  viewport?: PreviewViewport;
  title?: string;
  testId?: string;
  fill?: boolean;
  /** 全屏放大模式：窄屏手机壳撑满可用高度、桌面 iframe 撑满，便于阅读完整长文。 */
  expanded?: boolean;
  className?: string;
}) {
  if (viewport === "mobile") {
    return (
      <div
        data-testid={testId}
        data-platform={platform}
        data-viewport="mobile"
        className={cn(
          "mx-auto flex w-full min-h-0 justify-center",
          expanded && "h-full",
          className,
        )}
      >
        <div
          data-testid={`${testId}-device`}
          className={cn(
            "flex w-[375px] max-w-full flex-col overflow-hidden rounded-[2rem] border-[7px] border-slate-900 bg-white shadow-xl",
            expanded ? "h-full rounded-none border-0" : "h-[680px]",
          )}
        >
          {!expanded && (
            <div className="flex shrink-0 items-center justify-center bg-slate-900 py-1 text-[10px] font-medium text-white/80">
              公众号阅读效果预览 · 375px 窄屏
            </div>
          )}
          <iframe
            data-testid={`${testId}-iframe`}
            title={title ?? "公众号阅读效果预览"}
            srcDoc={absolutizeAssetHtml(html)}
            sandbox=""
            className="min-h-0 w-full flex-1 bg-white"
          />
        </div>
      </div>
    );
  }
  return (
    <div
      data-testid={testId}
      data-platform={platform}
      data-viewport="desktop"
      className={cn(
        "mx-auto flex min-h-0 w-full max-w-[860px] flex-col overflow-hidden rounded-lg border border-border bg-white shadow-sm",
        fill && "h-full flex-1",
        className,
      )}
    >
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-border bg-slate-50 px-3 py-1 text-[10.5px] text-slate-500">
        <span className="font-medium text-slate-600">{title ?? "文章预览"}</span>
        <span>桌面阅读预览</span>
      </div>
      <iframe
        data-testid={`${testId}-iframe`}
        title={title ?? "文章预览"}
        srcDoc={absolutizeAssetHtml(html)}
        sandbox=""
        className={cn("w-full bg-white", fill ? "min-h-0 flex-1" : "h-[34rem]")}
      />
    </div>
  );
}

export interface ArticleRendererPreviewProps {
  markdown: string;
  title?: string;
  platform: string;
  /** null 表示跟随默认主题（作者品牌 / 目录默认） */
  theme?: string | null;
  themeFingerprint?: string | null;
  articleType?: string | null;
  articleId?: string | null;
  authorBrand?: Record<string, unknown> | null;
  imageMap?: Record<string, string> | null;
  viewport?: PreviewViewport;
  /** 停止输入后的渲染防抖，默认 400ms；传 0 可立即请求（如发布中心主动预览）。 */
  debounceMs?: number;
  enabled?: boolean;
  fill?: boolean;
  /** 全屏放大模式：仅影响显示尺寸，不改变渲染配置或正文。 */
  expanded?: boolean;
  className?: string;
  testId?: string;
  /** 已有渲染结果时直接复用（发布中心用 /publish/preview 的同一份渲染产物） */
  result?: RenderPreviewResult | null;
  /** 是否展示 Markdown 源码/公众号效果/校验与规范化 Diff 面板 */
  showQualityPanel?: boolean;
}

/**
 * 文章渲染预览：只消费统一 ArticleRenderer 的 preview_html（iframe srcDoc），
 * 不重新解释 Markdown，因此与发布中心/平台最终排版保持同一份渲染结果。
 */
export function ArticleRendererPreview({
  markdown,
  title = "",
  platform,
  theme = null,
  themeFingerprint = null,
  articleType = null,
  articleId = null,
  authorBrand = null,
  imageMap = null,
  viewport = "desktop",
  debounceMs = DEFAULT_RENDER_PREVIEW_DEBOUNCE_MS,
  enabled = true,
  fill = false,
  expanded = false,
  className,
  testId = "render-preview",
  result,
  showQualityPanel = true,
}: ArticleRendererPreviewProps) {
  const query = useRenderPreview({
    markdown,
    title,
    platform,
    theme,
    themeFingerprint,
    articleType,
    articleId,
    authorBrand,
    imageMap,
    debounceMs,
    enabled: enabled && !result,
  });
  const data = result ?? query.data;
  const isLoading = !result && query.isPending;
  const isError = !result && query.isError;
  // 占位数据来自上一份正文/平台/主题：明确提示“正在更新”，避免把旧预览当成最终结果。
  const isUpdating = !result && query.isFetching && Boolean(query.data);

  const degradations = useMemo(() => data?.degradations ?? [], [data]);

  return (
    <div
      data-testid={`${testId}-root`}
      data-theme={data?.theme ?? ""}
      data-platform={platform}
      data-render-updating={isUpdating ? "true" : "false"}
      aria-busy={isUpdating}
      className={cn("flex min-h-0 flex-col", fill && "h-full flex-1", className)}
    >
      {data && (
        <div
          data-testid={`${testId}-meta`}
          className="flex shrink-0 flex-wrap items-center gap-x-2 gap-y-0.5 border-b border-border bg-white px-3 py-1 text-[10.5px] text-slate-500"
        >
          <span className="font-medium text-slate-700">{data.capabilities?.label ?? platform}</span>
          <span>主题：{data.theme}</span>
          <span>
            输出：{data.capabilities?.html_mode ?? "document"} · {data.format}
          </span>
          {data.theme_source ? <span>来源：{data.theme_source}</span> : null}
        </div>
      )}
      {degradations.length > 0 && (
        <div
          data-testid={`${testId}-degradations`}
          className="shrink-0 border-b border-amber-200 bg-amber-50 px-3 py-1 text-[10.5px] leading-snug text-amber-800"
          title={degradations.join("；")}
        >
          降级说明：{degradations.join("；")}
        </div>
      )}
      {isUpdating && (
        <div
          data-testid={`${testId}-updating`}
          className="shrink-0 border-b border-sky-200 bg-sky-50 px-3 py-1 text-[10.5px] leading-snug text-sky-800"
        >
          正在更新预览…
        </div>
      )}
      {isLoading ? (
        <div className="flex flex-1 items-center justify-center gap-2 py-10 text-xs text-muted">
          <Spinner /> 正在按目标平台渲染预览…
        </div>
      ) : isError ? (
        <ErrorState
          message={`渲染预览失败：${(query.error as Error | null)?.message ?? "未知错误"}`}
        />
      ) : data ? (
        <div
          className={cn(
            "min-h-0 flex-1 overflow-auto bg-slate-100/60",
            expanded ? "p-0" : "p-3",
          )}
        >
          <RenderDocumentFrame
            html={data.preview_html}
            platform={platform}
            viewport={viewport}
            title={title || data.title || "文章预览"}
            testId={testId}
            fill={fill}
            expanded={expanded}
          />
        </div>
      ) : null}
      {data && showQualityPanel && (
        <MarkdownQualityPanel
          className="m-3 shrink-0"
          markdown={data.markdown_original ?? markdown}
          renderMarkdown={data.markdown}
          title={title || data.title}
          platform={platform}
          theme={theme}
          themeFingerprint={themeFingerprint}
          articleType={articleType}
          articleId={articleId}
          authorBrand={authorBrand}
          imageMap={imageMap}
          debounceMs={debounceMs}
          normalization={data.normalization}
          structure={data.structure}
          imageReport={data.image_report}
          errors={data.errors}
          warnings={data.warnings}
          previewHtml={platform === "wechat" ? data.preview_html : undefined}
        />
      )}
    </div>
  );
}
