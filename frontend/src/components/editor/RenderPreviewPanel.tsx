import { useQuery } from "@tanstack/react-query";
import { Eye, Maximize2, Minimize2, RotateCcw, Smartphone } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";

import { ArticleRendererPreview } from "@/components/markdown/ArticleRendererPreview";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Input";
import { api } from "@/lib/api";
import {
  DEFAULT_RENDER_PREVIEW_DEBOUNCE_MS,
  FALLBACK_PLATFORMS,
  FALLBACK_THEMES,
  useRenderCatalog,
} from "@/lib/render";
import { cn } from "@/lib/utils";
import { useRenderStore } from "@/stores/render";

/**
 * 编辑器实时预览面板：主题切换 / 目标平台切换 / 桌面或窄屏 / 公众号阅读效果 / 恢复默认主题。
 *
 * 预览配置只存在渲染偏好 store 里，只读正文与标题，不提供任何修改正文的回调，
 * 因此切换主题或平台绝不会改动文章内容。
 */
export function EditorRenderPreviewPanel({
  title,
  markdown,
  articleType = null,
  articleId = null,
  debounceMs = DEFAULT_RENDER_PREVIEW_DEBOUNCE_MS,
  className,
}: {
  title: string;
  markdown: string;
  /** 文章类型/文章 ID：供后端解析文章类型专属与单篇主题作用域 */
  articleType?: string | null;
  articleId?: string | null;
  /** 实时预览防抖毫秒数，默认 400ms；测试或宿主可显式覆盖。 */
  debounceMs?: number;
  className?: string;
}) {
  const theme = useRenderStore((s) => s.theme);
  const setTheme = useRenderStore((s) => s.setTheme);
  const platform = useRenderStore((s) => s.editorPlatform);
  const setPlatform = useRenderStore((s) => s.setEditorPlatform);
  const viewport = useRenderStore((s) => s.previewViewport);
  const setViewport = useRenderStore((s) => s.setPreviewViewport);
  const activateWechatReading = useRenderStore((s) => s.activateWechatReading);
  const [expanded, setExpanded] = useState(false);

  // 全屏放大：Esc 退出 + 锁定背景滚动，避免长预览时父容器滚动干扰阅读
  useEffect(() => {
    if (!expanded) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setExpanded(false);
    };
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [expanded]);

  const catalog = useRenderCatalog();
  const branding = useQuery({
    queryKey: ["branding"],
    queryFn: api.getBranding,
    staleTime: 60_000,
    retry: false,
  });

  const themes = catalog.data?.themes?.length ? catalog.data.themes : FALLBACK_THEMES;
  const platforms = catalog.data?.platforms?.length
    ? catalog.data.platforms
    : FALLBACK_PLATFORMS;
  const defaultThemeKey =
    branding.data?.default_theme || catalog.data?.default_theme || "default";
  const defaultThemeLabel =
    themes.find((item) => item.key === defaultThemeKey)?.label ?? defaultThemeKey;
  const selectedThemeOption = theme ? themes.find((item) => item.key === theme) : undefined;

  // 主题被删除后本地偏好回退默认，避免下拉框停留在不存在的主题上
  useEffect(() => {
    if (!theme || !catalog.data?.themes?.length) return;
    if (!catalog.data.themes.some((item) => item.key === theme)) setTheme(null);
  }, [theme, catalog.data, setTheme]);

  const authorBrand = useMemo(() => {
    if (!branding.data) return null;
    return {
      author_name: branding.data.author_name,
      author_signature: branding.data.author_signature,
      default_platform: branding.data.default_platform,
      default_theme: branding.data.default_theme,
    };
  }, [branding.data]);

  const wechatReading = platform === "wechat" && viewport === "mobile";

  return (
    <>
    <div className={cn("flex h-full min-h-0 flex-col bg-background/40", className)}>
      <div
        data-testid="editor-render-toolbar"
        className="flex shrink-0 flex-wrap items-center gap-x-2 gap-y-1 border-b border-border bg-white px-3 py-1.5 text-[11px]"
      >
        <span className="inline-flex items-center gap-1 font-medium text-muted">
          <Eye size={12} /> 实时预览
        </span>

        <label className="inline-flex items-center gap-1 text-muted">
          平台
          <Select
            aria-label="目标平台"
            className="!h-7 !w-auto !text-[11px]"
            value={platform}
            onChange={(e) => setPlatform(e.target.value)}
          >
            {platforms.map((item) => (
              <option key={item.platform} value={item.platform}>
                {item.label}
              </option>
            ))}
          </Select>
        </label>

        <label className="inline-flex items-center gap-1 text-muted">
          主题
          <Select
            aria-label="排版主题"
            className="!h-7 !w-auto !text-[11px]"
            value={theme ?? ""}
            onChange={(e) => setTheme(e.target.value || null)}
          >
            <option value="">跟随默认（{defaultThemeLabel}）</option>
            <optgroup label="内置主题">
              {themes
                .filter((item) => item.builtin !== false)
                .map((item) => (
                  <option key={item.key} value={item.key}>
                    {item.label}
                  </option>
                ))}
            </optgroup>
            {themes.some((item) => item.builtin === false) && (
              <optgroup label="自定义主题">
                {themes
                  .filter((item) => item.builtin === false)
                  .map((item) => (
                    <option key={item.key} value={item.key}>
                      {item.label}
                    </option>
                  ))}
              </optgroup>
            )}
          </Select>
        </label>

        <div
          className="inline-flex items-center gap-0.5 rounded-lg border border-border bg-muted-bg/40 p-0.5"
          role="group"
          aria-label="阅读宽度"
        >
          <button
            type="button"
            aria-pressed={viewport === "desktop"}
            onClick={() => setViewport("desktop")}
            className={cn(
              "cursor-pointer rounded-md px-2 py-0.5 text-[11px] transition-colors",
              viewport === "desktop"
                ? "bg-white font-semibold text-primary shadow-xs"
                : "text-slate-600 hover:text-foreground",
            )}
          >
            桌面
          </button>
          <button
            type="button"
            aria-pressed={viewport === "mobile"}
            onClick={() => setViewport("mobile")}
            className={cn(
              "inline-flex cursor-pointer items-center gap-1 rounded-md px-2 py-0.5 text-[11px] transition-colors",
              viewport === "mobile"
                ? "bg-white font-semibold text-primary shadow-xs"
                : "text-slate-600 hover:text-foreground",
            )}
          >
            <Smartphone size={11} /> 窄屏
          </button>
        </div>

        <Button
          size="sm"
          variant={wechatReading ? "default" : "outline"}
          className="h-7 px-2 text-[11px]"
          aria-pressed={wechatReading}
          title="按公众号阅读场景预览（内联样式 + 375px 窄屏）"
          onClick={activateWechatReading}
        >
          公众号阅读效果
        </Button>

        <Button
          size="sm"
          variant="ghost"
          className="h-7 px-2 text-[11px]"
          title="恢复默认主题（作者品牌默认 / 目录默认主题）"
          onClick={() => setTheme(null)}
          disabled={theme === null}
        >
          <RotateCcw size={11} /> 恢复默认主题
        </Button>

        <Button
          size="sm"
          variant="outline"
          className="h-7 px-2 text-[11px]"
          aria-label="放大预览"
          title="全屏放大预览（按 Esc 退出）"
          onClick={() => setExpanded(true)}
        >
          <Maximize2 size={11} /> 放大
        </Button>

        <span className="ml-auto hidden text-[10px] text-muted xl:inline">
          预览配置只影响显示，不会修改正文
        </span>
      </div>

      <ArticleRendererPreview
        markdown={markdown}
        title={title}
        platform={platform}
        theme={theme}
        themeFingerprint={selectedThemeOption?.updated_at ?? null}
        articleType={articleType}
        articleId={articleId}
        authorBrand={authorBrand}
        viewport={viewport}
        debounceMs={debounceMs}
        fill
        testId="render-preview"
        className="min-h-0 flex-1"
      />
    </div>

    {expanded &&
      createPortal(
        <div
          data-testid="render-preview-expanded"
          role="dialog"
          aria-modal="true"
          aria-label="全屏预览"
          className="fixed inset-0 z-[100] flex flex-col bg-slate-100"
        >
          <div className="flex shrink-0 items-center gap-3 border-b border-border bg-white px-4 py-2">
            <Eye size={14} className="text-muted" />
            <span className="min-w-0 flex-1 truncate text-[13px] font-semibold text-foreground">
              {title || "文章预览"}
            </span>
            <span className="hidden text-[11px] text-muted sm:inline">
              {platform} · {theme || "默认主题"}
            </span>
            <Button
              size="sm"
              variant="outline"
              className="h-7 px-2 text-[11px]"
              aria-label="退出全屏"
              title="退出全屏（Esc）"
              onClick={() => setExpanded(false)}
            >
              <Minimize2 size={12} /> 退出全屏
            </Button>
          </div>
          <div className="min-h-0 flex-1">
            <ArticleRendererPreview
              markdown={markdown}
              title={title}
              platform={platform}
              theme={theme}
              themeFingerprint={selectedThemeOption?.updated_at ?? null}
              articleType={articleType}
              articleId={articleId}
              authorBrand={authorBrand}
              viewport={viewport}
              debounceMs={debounceMs}
              fill
              expanded
              testId="render-preview-expanded-frame"
              showQualityPanel={false}
              className="h-full"
            />
          </div>
        </div>,
        document.body,
      )}
    </>
  );
}
