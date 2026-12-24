import { keepPreviousData, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";

import { api } from "@/lib/api";
import type {
  RenderBlockOption,
  RenderCatalog,
  RenderPlatformCapability,
  RenderPreviewRequest,
  RenderPreviewResult,
  RenderThemeOption,
} from "@/lib/types";

export {
  BLOCK_TYPES,
  BLOCK_VARIANTS,
  buildBlockMarkdown,
  getBlockDefinition,
  parseBlockFenceLine,
  splitMarkdownBlocks,
  type BlockSegment,
  type BlockTypeDefinition,
  type BlockVariant,
} from "@/lib/blocks";
import { BLOCK_TYPES } from "@/lib/blocks";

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

/** 渲染目录缺失时的结构化块能力回退（与后端 BLOCK_VARIANTS 保持一致）。 */
export const FALLBACK_BLOCKS: RenderBlockOption[] = BLOCK_TYPES.map((def) => ({
  variant: def.variant,
  label: def.label,
  syntax: `${def.opening}\n${def.placeholder}\n:::`,
}));

/** 发布平台 key → 渲染平台 key（twitter → x，local_markdown → generic）。 */
export function toRenderPlatform(platform: string): string {
  if (platform === "twitter") return "x";
  if (platform === "local_markdown") return "generic";
  return platform || "generic";
}

/** 编辑器实时预览默认防抖：用户停止输入 400ms 后才请求渲染（可配置）。 */
export const DEFAULT_RENDER_PREVIEW_DEBOUNCE_MS = 400;
/** 相同正文指纹/平台/主题/作者品牌在 30s 内复用缓存结果，避免来回切换重复渲染。 */
export const RENDER_PREVIEW_STALE_TIME_MS = 30_000;
/** 预览结果只保留 30s 即回收，不把正文快照长期留在 Query 缓存里。 */
export const RENDER_PREVIEW_GC_TIME_MS = 30_000;
/** 预览缓存最多保留的条目数（仅回收无组件订阅的旧条目）。 */
export const RENDER_PREVIEW_MAX_CACHE_ENTRIES = 12;

/**
 * 渲染内容指纹（cyrb53 变体 + 原文长度）：只把定长指纹放进 Query Key，
 * 不把完整正文作为长期缓存键，避免大量正文快照常驻内存。
 */
export function hashRenderText(value: string): string {
  const text = value ?? "";
  let h1 = 0xdeadbeef ^ text.length;
  let h2 = 0x41c6ce57 ^ text.length;
  for (let i = 0; i < text.length; i += 1) {
    const ch = text.charCodeAt(i);
    h1 = Math.imul(h1 ^ ch, 2654435761);
    h2 = Math.imul(h2 ^ ch, 1597334677);
  }
  h1 = Math.imul(h1 ^ (h1 >>> 16), 2246822507) ^ Math.imul(h2 ^ (h2 >>> 13), 3266489909);
  h2 = Math.imul(h2 ^ (h2 >>> 16), 2246822507) ^ Math.imul(h1 ^ (h1 >>> 13), 3266489909);
  return `${(h2 >>> 0).toString(16).padStart(8, "0")}${(h1 >>> 0)
    .toString(16)
    .padStart(8, "0")}:${text.length.toString(16)}`;
}

function stableStringify(value: unknown): string {
  if (value === null || typeof value !== "object") {
    return JSON.stringify(value) ?? "null";
  }
  if (Array.isArray(value)) {
    return `[${value.map((item) => stableStringify(item)).join(",")}]`;
  }
  const record = value as Record<string, unknown>;
  const keys = Object.keys(record).sort();
  return `{${keys
    .map((key) => `${JSON.stringify(key)}:${stableStringify(record[key])}`)
    .join(",")}}`;
}

export interface RenderPreviewKeyInput {
  markdown: string;
  title?: string;
  platform: string;
  theme?: string | null;
  /** 主题版本指纹（自定义主题编辑后 updated_at 变化，避免复用旧样式缓存） */
  themeFingerprint?: string | null;
  articleType?: string | null;
  articleId?: string | null;
  authorBrand?: Record<string, unknown> | null;
  imageMap?: Record<string, string> | null;
}

/**
 * 预览 Query Key：平台 / 主题 / 作者品牌指纹 / 图片映射指纹 / 标题指纹 / 正文指纹。
 * 不同平台、主题、作者品牌互不复用；正文只以定长指纹参与，不进入缓存键。
 */
export function renderPreviewQueryKey(input: RenderPreviewKeyInput): readonly unknown[] {
  const brand =
    input.authorBrand && Object.keys(input.authorBrand).length > 0 ? input.authorBrand : null;
  const images =
    input.imageMap && Object.keys(input.imageMap).length > 0 ? input.imageMap : null;
  return [
    "render",
    "preview",
    "fp1",
    input.platform || "generic",
    input.theme
      ? `${input.theme}@${input.themeFingerprint ?? ""}`
      : "__default__",
    input.articleType ?? "",
    input.articleId ?? "",
    hashRenderText(stableStringify(brand)),
    hashRenderText(stableStringify(images)),
    hashRenderText(input.title ?? ""),
    hashRenderText(input.markdown ?? ""),
  ];
}

/** 回收超出上限的旧预览缓存条目（只清理当前没有组件订阅且不在请求中的条目）。 */
export function pruneRenderPreviewCache(
  queryClient: QueryClient,
  maxEntries: number = RENDER_PREVIEW_MAX_CACHE_ENTRIES,
): number {
  const queries = queryClient
    .getQueryCache()
    .findAll({ queryKey: ["render", "preview"] });
  let excess = queries.length - maxEntries;
  if (excess <= 0) return 0;
  const removable = queries
    .filter(
      (query) =>
        query.getObserversCount() === 0 && query.state.fetchStatus !== "fetching",
    )
    .sort((a, b) => a.state.dataUpdatedAt - b.state.dataUpdatedAt);
  let removed = 0;
  for (const query of removable) {
    if (excess <= 0) break;
    queryClient.removeQueries({ queryKey: query.queryKey, exact: true });
    excess -= 1;
    removed += 1;
  }
  return removed;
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
  /** null/undefined = 跟随默认主题（由后端按作者品牌/作用域解析） */
  theme?: string | null;
  themeFingerprint?: string | null;
  articleType?: string | null;
  articleId?: string | null;
  authorBrand?: Record<string, unknown> | null;
  imageMap?: Record<string, string> | null;
  enabled?: boolean;
  /** 防抖毫秒数：默认 400ms，0 表示立即请求（发布中心等主动预览场景）。 */
  debounceMs?: number;
}

/** 预览 HTML（iframe srcDoc）里的本地图片同样要补站点前缀，否则显示为裂图。 */
export function absolutizeAssetHtml(html: string): string {
  if (!html) return html;
  const origin =
    typeof window !== "undefined" && window.location?.origin
      ? window.location.origin
      : "";
  if (!origin) return html;
  return html.replace(
    /(<img\b[^>]*?\bsrc=["'])(\/files\/[^"']+)(["'])/g,
    (_match, head: string, path: string, tail: string) => `${head}${origin}${path}${tail}`,
  );
}

interface RenderPreviewSnapshot {
  markdown: string;
  title: string;
  platform: string;
  theme: string | null;
  themeFingerprint: string | null;
  articleType: string | null;
  articleId: string | null;
  authorBrand: Record<string, unknown> | null;
  imageMap: Record<string, string> | null;
}

export function useRenderPreview(options: UseRenderPreviewOptions) {
  const {
    markdown,
    title = "",
    platform,
    theme = null,
    themeFingerprint = null,
    articleType = null,
    articleId = null,
    authorBrand = null,
    imageMap = null,
    enabled = true,
    debounceMs = DEFAULT_RENDER_PREVIEW_DEBOUNCE_MS,
  } = options;

  // 作者品牌 / 图片映射可能是新对象实例但内容相同：用稳定指纹避免重置防抖。
  const authorBrandSignature = useMemo(
    () =>
      hashRenderText(
        stableStringify(
          authorBrand && Object.keys(authorBrand).length > 0 ? authorBrand : null,
        ),
      ),
    [authorBrand],
  );
  const imageMapSignature = useMemo(
    () =>
      hashRenderText(
        stableStringify(imageMap && Object.keys(imageMap).length > 0 ? imageMap : null),
      ),
    [imageMap],
  );

  const snapshot = useMemo<RenderPreviewSnapshot>(
    () => ({
      markdown,
      title,
      platform,
      theme,
      themeFingerprint: theme ? themeFingerprint : null,
      articleType: articleType || null,
      articleId: articleId || null,
      authorBrand: authorBrand && Object.keys(authorBrand).length > 0 ? authorBrand : null,
      imageMap: imageMap && Object.keys(imageMap).length > 0 ? imageMap : null,
    }),
    [
      markdown,
      title,
      platform,
      theme,
      themeFingerprint,
      articleType,
      articleId,
      authorBrandSignature,
      imageMapSignature,
    ],
  );
  const debounced = useDebouncedValue(snapshot, Math.max(0, debounceMs));
  const queryClient = useQueryClient();

  const queryKey = useMemo(
    () =>
      renderPreviewQueryKey({
        markdown: debounced.markdown,
        title: debounced.title,
        platform: debounced.platform,
        theme: debounced.theme,
        themeFingerprint: debounced.themeFingerprint,
        articleType: debounced.articleType,
        articleId: debounced.articleId,
        authorBrand: debounced.authorBrand,
        imageMap: debounced.imageMap,
      }),
    [debounced],
  );

  const body = useMemo<RenderPreviewRequest>(() => {
    const payload: RenderPreviewRequest = {
      markdown: debounced.markdown,
      title: debounced.title,
      platform: debounced.platform,
    };
    if (debounced.theme) payload.theme = debounced.theme;
    if (debounced.articleType) payload.article_type = debounced.articleType;
    if (debounced.articleId) payload.article_id = debounced.articleId;
    if (debounced.authorBrand) payload.author_brand = debounced.authorBrand;
    if (debounced.imageMap) payload.image_map = debounced.imageMap;
    return payload;
  }, [debounced]);

  const debouncing = snapshot !== debounced;

  // 还在连续输入/切换时，当前展示的旧查询若仍在请求中则立刻取消（AbortSignal 通知后端）。
  useEffect(() => {
    if (!debouncing) return;
    void queryClient.cancelQueries({ queryKey, exact: true });
  }, [debouncing, queryClient, queryKey]);

  const query = useQuery<RenderPreviewResult>({
    queryKey,
    queryFn: ({ signal }) => api.renderPreview(body, { signal }),
    enabled,
    // 请求新版本期间保留上一份预览做占位（带“正在更新”提示），新结果回来立即替换；
    // 每个版本是独立 Query Key，旧响应不会覆盖新预览，获得最终展示权的始终是最新一次请求。
    placeholderData: keepPreviousData,
    staleTime: RENDER_PREVIEW_STALE_TIME_MS,
    gcTime: RENDER_PREVIEW_GC_TIME_MS,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });

  // 防抖结束后若此前请求被取消且没有任何数据（例如输入后又改回原文），补发一次。
  useEffect(() => {
    if (debouncing || !enabled) return;
    const state = queryClient.getQueryState(queryKey);
    if (
      state &&
      state.fetchStatus === "idle" &&
      state.data === undefined &&
      state.status !== "error"
    ) {
      void query.refetch();
    }
    // refetch 引用每次渲染变化，但只需要在防抖结束/启用/内容指纹变化时检查一次。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncing, enabled, queryClient, queryKey]);

  // 缓存规模有上限：只保留最近使用过的少量预览快照。
  useEffect(() => {
    if (!query.isSuccess || !query.dataUpdatedAt) return;
    pruneRenderPreviewCache(queryClient);
  }, [query.isSuccess, query.dataUpdatedAt, queryClient]);

  return query;
}
