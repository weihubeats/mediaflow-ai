import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";

import { api } from "@/lib/api";
import type {
  RenderCatalog,
  RenderPlatformCapability,
  RenderPreviewRequest,
  RenderPreviewResult,
  RenderThemeOption,
} from "@/lib/types";

/** 渲染目录缺失时的最小回退（后端不可用时仍可操作，但不伪造平台能力）。 */
export const FALLBACK_THEMES: RenderThemeOption[] = [
  { key: "default", label: "默认", description: "" },
];

export const FALLBACK_PLATFORMS: RenderPlatformCapability[] = [
  {
    platform: "generic",
    label: "通用文章（完整文档）",
    html_mode: "document",
    supports: {},
    degradations: [],
  },
  {
    platform: "wechat",
    label: "微信公众号",
    html_mode: "inline_html",
    supports: {},
    degradations: [],
  },
  {
    platform: "zhihu",
    label: "知乎",
    html_mode: "inline_html",
    supports: {},
    degradations: [],
  },
  {
    platform: "wordpress",
    label: "WordPress",
    html_mode: "semantic_html",
    supports: {},
    degradations: [],
  },
  {
    platform: "x",
    label: "X / Twitter",
    html_mode: "plain_text",
    supports: {},
    degradations: [],
  },
];

/** 发布平台 key → 渲染平台 key（twitter → x，local_markdown → generic）。 */
export function toRenderPlatform(platform: string): string {
  if (platform === "twitter") return "x";
  if (platform === "local_markdown") return "generic";
  return platform || "generic";
}

export function useRenderCatalog() {
  return useQuery<RenderCatalog>({
    queryKey: ["render", "catalog"],
    queryFn: api.getRenderCatalog,
    staleTime: 5 * 60_000,
    retry: false,
  });
}

export function useDebouncedValue<T>(value: T, delayMs: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    if (delayMs <= 0) {
      setDebounced(value);
      return;
    }
    const timer = window.setTimeout(() => setDebounced(value), delayMs);
    return () => window.clearTimeout(timer);
  }, [value, delayMs]);
  return debounced;
}

export interface UseRenderPreviewOptions {
  markdown: string;
  title?: string;
  platform: string;
  /** null/undefined = 跟随默认主题（由后端按作者品牌/目录默认解析） */
  theme?: string | null;
  authorBrand?: Record<string, unknown> | null;
  imageMap?: Record<string, string> | null;
  enabled?: boolean;
  debounceMs?: number;
}

export function useRenderPreview(options: UseRenderPreviewOptions) {
  const {
    markdown,
    title = "",
    platform,
    theme = null,
    authorBrand = null,
    imageMap = null,
    enabled = true,
    debounceMs = 0,
  } = options;
  const debouncedMarkdown = useDebouncedValue(markdown, debounceMs);
  const debouncedTitle = useDebouncedValue(title, debounceMs);

  const body = useMemo<RenderPreviewRequest>(() => {
    const payload: RenderPreviewRequest = {
      markdown: debouncedMarkdown,
      title: debouncedTitle,
      platform,
    };
    if (theme) payload.theme = theme;
    if (authorBrand && Object.keys(authorBrand).length > 0) {
      payload.author_brand = authorBrand;
    }
    if (imageMap && Object.keys(imageMap).length > 0) {
      payload.image_map = imageMap;
    }
    return payload;
  }, [debouncedMarkdown, debouncedTitle, platform, theme, authorBrand, imageMap]);

  return useQuery<RenderPreviewResult>({
    queryKey: [
      "render",
      "preview",
      body.platform,
      body.theme ?? "__default__",
      body.title ?? "",
      body.markdown,
      JSON.stringify(body.author_brand ?? null),
      JSON.stringify(body.image_map ?? null),
    ],
    queryFn: () => api.renderPreview(body),
    enabled,
    placeholderData: keepPreviousData,
    staleTime: 30_000,
    retry: false,
  });
}
