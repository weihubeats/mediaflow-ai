/** 统一 API 客户端：JSON 请求、错误规整、类型化调用。 */

export class ApiError extends Error {
  code: string;
  status: number;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
    this.name = "ApiError";
  }
}

export interface ApiRequestOptions {
  /** 取消信号：请求中取消会让浏览器中止连接，后端可通过断开检测停止无用工作。 */
  signal?: AbortSignal;
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const resp = await fetch(path, {
    headers: { "Content-Type": "application/json", ...options.headers },
    ...options,
  });

  const contentType = resp.headers.get("content-type") ?? "";
  const body: unknown = contentType.includes("application/json")
    ? await resp.json().catch(() => null)
    : await resp.text();

  if (!resp.ok) {
    if (body && typeof body === "object" && "message" in (body as Record<string, unknown>)) {
      const err = body as { code?: string; message?: string };
      throw new ApiError(resp.status, err.code ?? "error", err.message ?? resp.statusText);
    }
    if (body && typeof body === "object" && "detail" in (body as Record<string, unknown>)) {
      throw new ApiError(resp.status, "http_error", String((body as { detail: unknown }).detail));
    }
    throw new ApiError(resp.status, "http_error", `${resp.status} ${resp.statusText}`);
  }
  return body as T;
}

const get = <T>(path: string, options: ApiRequestOptions = {}) =>
  request<T>(path, options.signal ? { signal: options.signal } : {});
const post = <T>(path: string, body?: unknown, options: ApiRequestOptions = {}) =>
  request<T>(path, {
    method: "POST",
    body: body === undefined ? undefined : JSON.stringify(body),
    ...(options.signal ? { signal: options.signal } : {}),
  });
const patch = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: "PATCH", body: body === undefined ? undefined : JSON.stringify(body) });
const put = <T>(path: string, body: unknown) =>
  request<T>(path, { method: "PUT", body: JSON.stringify(body) });
const del = <T>(path: string) => request<T>(path, { method: "DELETE" });

export const api = {
  // health / system / publish
  health: () => get<{ status: string; version: string }>("/api/v1/health"),

  // 指令直达出稿（Brief-to-WeChat）
  parseBrief: (raw_instruction: string) =>
    post<import("./types").ParsedBriefData>("/api/v1/briefs/parse", { raw_instruction }),
  createBrief: (raw_instruction: string, auto_start = true) =>
    post<import("./types").BriefData>("/api/v1/briefs", { raw_instruction, auto_start }),
  getBrief: (id: string) =>
    get<import("./types").BriefData>(`/api/v1/briefs/${encodeURIComponent(id)}`),
  getBriefDefaults: () => get<import("./types").BriefDefaultsData>("/api/v1/briefs/defaults"),
  saveBriefDefaults: (body: {
    style_reference_id?: string;
    style_reference_url?: string;
    title_count?: number;
    platform?: string;
    clear_style_anchor?: boolean;
  }) => put<import("./types").BriefDefaultsData>("/api/v1/briefs/defaults", body),
  startBrief: (id: string, parsed?: import("./types").ParsedBriefData) =>
    post<import("./types").BriefData>(
      `/api/v1/briefs/${encodeURIComponent(id)}/start`,
      parsed ? { parsed } : {},
    ),
  systemInfo: () => get<import("./types").SystemInfo>("/api/v1/system/info"),
  createBackup: () => post<{ filename: string; integrity: string }>("/api/v1/system/backup"),
  listBackups: () => get<import("./types").BackupInfo[]>("/api/v1/system/backups"),
  deleteBackup: (filename: string) => del(`/api/v1/system/backups/${filename}`),
  publish: (
    articleId: string,
    opts?: { platform?: string; mark_published?: boolean },
  ) =>
    post<{
      id?: string;
      provider: string;
      platform?: string;
      location: string;
      url: string;
      images_copied: number;
      word_count?: number;
    }>("/api/v1/system/publish", {
      article_id: articleId,
      platform: opts?.platform ?? "markdown",
      mark_published: opts?.mark_published ?? false,
    }),
  listExports: (params: { article_id?: string; limit?: number } = {}) => {
    const search = new URLSearchParams();
    if (params.article_id) search.set("article_id", params.article_id);
    if (params.limit) search.set("limit", String(params.limit));
    const q = search.toString();
    return get<import("./types").ExportRecordItem[]>(
      `/api/v1/system/exports${q ? `?${q}` : ""}`,
    );
  },

  // 统一文章渲染（编辑器预览 / 发布中心共用同一 ArticleRenderer）
  getRenderCatalog: () =>
    get<import("./types").RenderCatalog>("/api/v1/render/catalog"),
  renderPreview: (
    body: import("./types").RenderPreviewRequest,
    options: ApiRequestOptions = {},
  ) =>
    post<import("./types").RenderPreviewResult>(
      "/api/v1/render/preview",
      body,
      options,
    ),

  // 自定义排版主题（Prompt 04：安全 JSON Token，内置主题只读）
  getThemes: () => get<import("./types").ThemeListResponse>("/api/v1/themes"),
  getTheme: (key: string) =>
    get<import("./types").RenderThemeDetail>(`/api/v1/themes/${encodeURIComponent(key)}`),
  createTheme: (body: Record<string, unknown>) =>
    post<import("./types").RenderThemeDetail>("/api/v1/themes", body),
  updateTheme: (key: string, body: Record<string, unknown>) =>
    put<import("./types").RenderThemeDetail>(
      `/api/v1/themes/${encodeURIComponent(key)}`,
      body,
    ),
  duplicateTheme: (key: string, body: Record<string, unknown> = {}) =>
    post<import("./types").RenderThemeDetail>(
      `/api/v1/themes/${encodeURIComponent(key)}/duplicate`,
      body,
    ),
  deleteTheme: (key: string) =>
    del<{
      deleted: string;
      fallback_theme: string;
      reset_scopes: string[];
      assignments: import("./types").ThemeAssignments;
    }>(`/api/v1/themes/${encodeURIComponent(key)}`),
  restoreTheme: (key: string) =>
    post<import("./types").RenderThemeDetail & { restored?: boolean; builtin_protected?: boolean }>(
      `/api/v1/themes/${encodeURIComponent(key)}/restore`,
    ),
  setDefaultTheme: (key: string) =>
    post<{
      default_theme: string;
      theme: import("./types").RenderThemeDetail;
      assignments: import("./types").ThemeAssignments;
    }>(`/api/v1/themes/${encodeURIComponent(key)}/default`),
  setThemeScope: (body: {
    scope: "global" | "platform" | "article_type" | "article" | string;
    target?: string | null;
    theme?: string | null;
  }) =>
    post<{
      scope: string;
      target: string;
      theme: string | null;
      assignments: import("./types").ThemeAssignments;
    }>("/api/v1/themes/scope", body),
  previewThemeDraft: (
    body: import("./types").ThemeDraftPreviewRequest,
    options: ApiRequestOptions = {},
  ) =>
    post<import("./types").RenderPreviewResult>(
      "/api/v1/themes/preview",
      body,
      options,
    ),

  // 发布中心（Prompt 07）：平台能力、预览、六种本地导出与真实平台发布
  listPublishProviders: () =>
    get<import("./types").PublishProvidersResponse>("/api/v1/publish/providers"),
  previewPublish: (
    body: {
      article_id: string;
      platform?: string;
      format?: string;
      options?: Record<string, unknown>;
    },
    options: ApiRequestOptions = {},
  ) => post<import("./types").PublishPreviewResponse>("/api/v1/publish/preview", body, options),
  exportArticle: (
    articleId: string,
    format: import("./types").ExportFormat | string,
    opts?: { platform?: string; mark_published?: boolean },
  ) =>
    post<import("./types").PublishActionResult>("/api/v1/publish/export", {
      article_id: articleId,
      format,
      platform: opts?.platform,
      mark_published: opts?.mark_published ?? false,
    }),
  publishToPlatform: (
    platform: string,
    articleId: string,
    opts?: {
      options?: Record<string, unknown>;
      mark_published?: boolean;
      request_id?: string;
    },
  ) =>
    post<import("./types").PublishActionResult>(
      `/api/v1/publish/platform/${encodeURIComponent(platform)}`,
      {
        article_id: articleId,
        request_id: opts?.request_id,
        options: opts?.options ?? {},
        mark_published: opts?.mark_published ?? false,
      },
    ),
  composeThread: (
    articleId: string,
    options?: {
      first_tweet?: string;
      ending?: string;
      numbering?: boolean;
      include_title?: boolean;
    },
  ) =>
    post<import("./types").ThreadPreviewResponse>("/api/v1/publish/thread/preview", {
      article_id: articleId,
      options: options ?? {},
    }),
  publishThread: (body: {
    article_id: string;
    request_id?: string;
    platform?: string;
    tweets?: Array<{ text: string; source?: unknown }>;
    options?: Record<string, unknown>;
    mark_published?: boolean;
  }) =>
    post<import("./types").PublishRequestItem>("/api/v1/publish/thread", {
      platform: "twitter",
      ...body,
    }),
  listPublishRequests: (
    params: { article_id?: string; platform?: string; limit?: number } = {},
  ) => {
    const search = new URLSearchParams();
    if (params.article_id) search.set("article_id", params.article_id);
    if (params.platform) search.set("platform", params.platform);
    if (params.limit) search.set("limit", String(params.limit));
    const q = search.toString();
    return get<import("./types").PublishRequestItem[]>(
      `/api/v1/publish/requests${q ? `?${q}` : ""}`,
    );
  },
  getPublishRequest: (requestPk: string) =>
    get<import("./types").PublishRequestItem>(
      `/api/v1/publish/requests/${encodeURIComponent(requestPk)}`,
    ),
  retryPublishRequest: (requestPk: string) =>
    post<import("./types").PublishRequestItem>(
      `/api/v1/publish/requests/${encodeURIComponent(requestPk)}/retry`,
      {},
    ),
  confirmPublishTweet: (
    requestPk: string,
    position: number,
    body: { action: "published" | "not_published"; tweet_id?: string; url?: string },
  ) =>
    post<import("./types").PublishRequestItem>(
      `/api/v1/publish/requests/${encodeURIComponent(requestPk)}/tweets/${position}/confirm`,
      body,
    ),
  listPublishRecords: (params: { article_id?: string; limit?: number } = {}) => {
    const search = new URLSearchParams();
    if (params.article_id) search.set("article_id", params.article_id);
    if (params.limit) search.set("limit", String(params.limit));
    const q = search.toString();
    return get<import("./types").ExportRecordItem[]>(
      `/api/v1/publish/records${q ? `?${q}` : ""}`,
    );
  },

  // articles & versions
  listArticles: (params: import("./types").ArticleListParams = {}) => {
    const search = new URLSearchParams();
    if (params.q) search.set("q", params.q);
    if (params.status) search.set("status", params.status);
    if (params.category_id) search.set("category_id", params.category_id);
    for (const tagId of params.tag_ids ?? []) search.append("tag_ids", tagId);
    if (params.tag_match) search.set("tag_match", params.tag_match);
    if (params.created_from) search.set("created_from", params.created_from);
    if (params.created_to) search.set("created_to", params.created_to);
    if (params.updated_from) search.set("updated_from", params.updated_from);
    if (params.updated_to) search.set("updated_to", params.updated_to);
    if (params.sort) search.set("sort", params.sort);
    if (params.order) search.set("order", params.order);
    search.set("limit", String(params.limit ?? 20));
    search.set("offset", String(params.offset ?? 0));
    return get<import("./types").PagedResponse<import("./types").ArticleListItem>>(
      `/api/v1/articles?${search.toString()}`,
    );
  },
  getArticle: (id: string) => get<import("./types").ArticleDetail>(`/api/v1/articles/${id}`),
  createArticle: (body: {
    title: string;
    content?: string;
    tags?: string[];
    tag_ids?: string[];
    status?: string;
    category_id?: string | null;
    article_type?: string;
    publish_platform?: string;
    creation_source?: string;
  }) => post<import("./types").ArticleDetail>("/api/v1/articles", body),
  updateArticle: (id: string, body: import("./types").ArticleUpdatePayload) =>
    patch<import("./types").ArticleDetail>(`/api/v1/articles/${id}`, body),
  deleteArticle: (id: string) => del<{ deleted: string }>(`/api/v1/articles/${id}`),
  batchArchiveArticles: (ids: string[]) =>
    post<import("./types").BatchOperationResult>("/api/v1/articles/batch/archive", { ids }),
  batchDeleteArticles: (ids: string[], confirm: boolean) =>
    post<import("./types").BatchOperationResult>("/api/v1/articles/batch/delete", {
      ids,
      confirm,
    }),
  batchExportArticles: (ids: string[], format: "markdown" | "json" | "txt" = "markdown") =>
    post<import("./types").BatchExportResult>("/api/v1/articles/batch/export", { ids, format }),
  getArticleLineage: (id: string) =>
    get<import("./types").ArticleLineage>(`/api/v1/articles/${id}/lineage`),
  linkArticleSource: (id: string, sourceId: string, role = "primary") =>
    post<{ article_id: string; source_id: string; linked: boolean }>(
      `/api/v1/articles/${id}/sources`,
      { source_id: sourceId, role },
    ),
  unlinkArticleSource: (id: string, sourceId: string) =>
    del<{ unlinked: string }>(`/api/v1/articles/${id}/sources/${sourceId}`),
  linkArticleTopic: (id: string, topicId: string) =>
    post<{ article_id: string; topic_id: string; linked: boolean }>(
      `/api/v1/articles/${id}/topics`,
      { topic_id: topicId },
    ),
  unlinkArticleTopic: (id: string, topicId: string) =>
    del<{ unlinked: string }>(`/api/v1/articles/${id}/topics/${topicId}`),
  linkArticleRepo: (id: string, body: { full_name: string; url?: string; source_id?: string }) =>
    post<import("./types").ArticleLineageRepo>(`/api/v1/articles/${id}/repos`, body),
  unlinkArticleRepo: (id: string, repoId: string) =>
    del<{ unlinked: string }>(`/api/v1/articles/${id}/repos/${repoId}`),
  updateArticlePublication: (
    id: string,
    platform: string,
    body: { status: string; url?: string; version_no?: number; error_message?: string },
  ) =>
    put<import("./types").ArticlePublicationItem>(
      `/api/v1/articles/${id}/publications/${encodeURIComponent(platform)}`,
      body,
    ),

  // article categories / tags（独立管理）
  listArticleCategories: () =>
    get<import("./types").ArticleCategoryItem[]>("/api/v1/article-categories"),
  createArticleCategory: (body: { name: string; color?: string; sort_order?: number }) =>
    post<import("./types").ArticleCategoryItem>("/api/v1/article-categories", body),
  updateArticleCategory: (
    id: string,
    body: { name?: string; color?: string; sort_order?: number },
  ) =>
    patch<import("./types").ArticleCategoryItem>(
      `/api/v1/article-categories/${encodeURIComponent(id)}`,
      body,
    ),
  deleteArticleCategory: (id: string) =>
    del<{ deleted: string }>(`/api/v1/article-categories/${encodeURIComponent(id)}`),
  listArticleTags: () => get<import("./types").ArticleTagItem[]>("/api/v1/article-tags"),
  createArticleTag: (body: { name: string; color?: string }) =>
    post<import("./types").ArticleTagItem>("/api/v1/article-tags", body),
  updateArticleTag: (id: string, body: { name?: string; color?: string }) =>
    patch<import("./types").ArticleTagItem>(
      `/api/v1/article-tags/${encodeURIComponent(id)}`,
      body,
    ),
  deleteArticleTag: (id: string) =>
    del<{ deleted: string }>(`/api/v1/article-tags/${encodeURIComponent(id)}`),
  saveVersion: (id: string, note?: string, source?: string, confirmStyleSample?: boolean) => {
    const search = new URLSearchParams();
    if (note) search.set("note", note);
    if (source) search.set("source", source);
    if (confirmStyleSample) search.set("confirm_style_sample", "true");
    const suffix = search.toString() ? `?${search.toString()}` : "";
    return post<import("./types").VersionItem>(`/api/v1/articles/${id}/versions${suffix}`);
  },
  listVersions: (id: string) =>
    get<import("./types").VersionItem[]>(`/api/v1/articles/${id}/versions`),
  getVersion: (id: string, versionNo: number) =>
    get<import("./types").VersionDetail>(`/api/v1/articles/${id}/versions/${versionNo}`),
  restoreVersion: (id: string, versionNo: number) =>
    post<import("./types").ArticleDetail>(`/api/v1/articles/${id}/versions/${versionNo}/restore`),
  generateArticleTitles: (id: string, instruction?: string) =>
    post<import("./types").TitleSet>(
      `/api/v1/articles/${id}/titles`,
      instruction ? { instruction } : {},
    ),

  // assets
  listAssets: (params: {
    article_id?: string;
    source_id?: string;
    category?: "auto" | "manual";
    limit?: number;
  } = {}) => {
    const search = new URLSearchParams();
    if (params.article_id) search.set("article_id", params.article_id);
    if (params.source_id) search.set("source_id", params.source_id);
    if (params.category) search.set("category", params.category);
    search.set("limit", String(params.limit ?? 100));
    return get<import("./types").PagedResponse<import("./types").AssetItem>>(
      `/api/v1/assets?${search.toString()}`,
    );
  },
  downloadAsset: (url: string, articleId?: string | null) =>
    post<import("./types").TaskItem>("/api/v1/assets/download", {
      url,
      article_id: articleId ?? null,
    }),
  deleteAsset: (id: string) => del(`/api/v1/assets/${id}`),

  // tasks
  listTasks: (params: { status?: string; type?: string; limit?: number } = {}) => {
    const search = new URLSearchParams();
    if (params.status) search.set("status", params.status);
    if (params.type) search.set("type", params.type);
    search.set("limit", String(params.limit ?? 100));
    return get<import("./types").PagedResponse<import("./types").TaskItem>>(
      `/api/v1/tasks?${search.toString()}`,
    );
  },
  getTask: (id: string) => get<import("./types").TaskItem>(`/api/v1/tasks/${id}`),
  getTaskLogs: (id: string) => get<import("./types").TaskLogItem[]>(`/api/v1/tasks/${id}/logs`),
  cancelTask: (id: string) => post<import("./types").TaskItem>(`/api/v1/tasks/${id}/cancel`),
  retryTask: (id: string) => post<import("./types").TaskItem>(`/api/v1/tasks/${id}/retry`),
  waitTask: async (
    id: string,
    opts: {
      timeoutMs?: number;
      intervalMs?: number;
      onTick?: (task: import("./types").TaskItem) => void;
    } = {},
  ): Promise<import("./types").TaskItem> => {
    const timeoutMs = opts.timeoutMs ?? 300_000;
    const intervalMs = opts.intervalMs ?? 1000;
    const start = Date.now();
    for (;;) {
      const task = await api.getTask(id);
      opts.onTick?.(task);
      if (["SUCCESS", "FAILED", "CANCELLED"].includes(task.status)) return task;
      if (Date.now() - start > timeoutMs) return task;
      await new Promise((resolve) => setTimeout(resolve, intervalMs));
    }
  },

  // ai & paragraph assist
  aiGenerate: (body: { article_id: string; instruction: string; mode: string }) =>
    post<import("./types").TaskItem>("/api/v1/ai/generate", body),
  aiParagraph: (body: {
    selection: string;
    action: import("./types").ParagraphAction;
    article_id?: string | null;
    source_id?: string | null;
    context_before?: string;
    context_after?: string;
    tone?: string;
    instruction?: string;
  }) => post<import("./types").ParagraphAssistResult>("/api/v1/ai/paragraph", body),
  aiProviders: () =>
    get<{
      providers: import("./types").ProviderInfo[];
      modes: string[];
      paragraph_actions?: Array<{ key: string; label: string }>;
    }>("/api/v1/ai/providers"),
  aiTest: (config?: unknown) =>
    post<{
      ok: boolean;
      message: string;
      provider?: string;
      provider_id?: string;
      provider_name?: string;
      model?: string;
      latency_ms?: number;
    }>("/api/v1/ai/test", config ?? null),
  aiModels: (config?: unknown) =>
    post<{ provider: string; provider_id?: string; provider_name?: string; models: string[] }>(
      "/api/v1/ai/models",
      config ?? null,
    ),

  // trending
  listTrending: (
    params: {
      source?: string;
      bookmarked?: boolean;
      view?: string;
      category?: string;
      status?: string;
      limit?: number;
    } = {},
  ) => {
    const search = new URLSearchParams();
    if (params.source) search.set("source", params.source);
    if (params.bookmarked !== undefined) search.set("bookmarked", String(params.bookmarked));
    if (params.view) search.set("view", params.view);
    if (params.category) search.set("category", params.category);
    if (params.status) search.set("status", params.status);
    search.set("limit", String(params.limit ?? 50));
    return get<import("./types").PagedResponse<import("./types").TopicItem>>(
      `/api/v1/trending?${search.toString()}`,
    );
  },
  trendingSources: () => get<import("./types").SourceInfo[]>("/api/v1/trending/sources"),
  trendingCollect: (source?: string) =>
    post<import("./types").TaskItem>("/api/v1/trending/collect", source ? { source } : {}),
  retryTrendingCollect: (taskId: string) =>
    post<import("./types").TaskItem>("/api/v1/trending/collect/retry", { task_id: taskId }),
  toggleTrendingBookmark: (topicId: string, bookmarked?: boolean) =>
    patch<import("./types").TopicItem>(
      `/api/v1/trending/${topicId}/bookmark`,
      bookmarked === undefined ? {} : { bookmarked },
    ),
  setTrendingStatus: (topicId: string, status: string, category?: string) =>
    patch<import("./types").TopicItem>(`/api/v1/trending/${topicId}/status`, {
      status,
      category,
    }),
  analyzeTrending: (topicId: string) =>
    post<import("./types").TaskItem>(`/api/v1/trending/${topicId}/analyze`),
  composeTrending: (topicId: string) =>
    post<import("./types").TaskItem>(`/api/v1/trending/${topicId}/compose`),
  exploreTrending: (topicId: string) =>
    post<import("./types").TaskItem>(`/api/v1/trending/${topicId}/explore`),
  summarizeTrending: (topicIds?: string[], force?: boolean) =>
    post<import("./types").TaskItem>("/api/v1/trending/summarize", {
      topic_ids: topicIds ?? [],
      force: Boolean(force),
    }),

  // settings
  getSettings: () => get<Record<string, unknown>>("/api/v1/settings"),
  updateSettings: (key: string, patchBody: Record<string, unknown>) =>
    put<Record<string, unknown>>(`/api/v1/settings/${key}`, patchBody),

  // sources（多来源采集）
  inspectSource: (url: string) =>
    post<import("./types").SourceInspectResult>("/api/v1/sources/inspect", { url }),
  fetchSource: (url: string, force = false) =>
    post<{
      reused: boolean;
      source: import("./types").SourceItem;
      task: import("./types").TaskItem | null;
    }>("/api/v1/sources/fetch", { url, force }),
  submitManualSource: (body: { url?: string; title: string; content: string }) =>
    post<import("./types").SourceItem>("/api/v1/sources", body),
  listSources: (params: { status?: string; source_type?: string; limit?: number } = {}) => {
    const search = new URLSearchParams();
    if (params.status) search.set("status", params.status);
    if (params.source_type) search.set("source_type", params.source_type);
    search.set("limit", String(params.limit ?? 50));
    return get<import("./types").PagedResponse<import("./types").SourceItem>>(
      `/api/v1/sources?${search.toString()}`,
    );
  },
  getSource: (id: string) => get<import("./types").SourceItem>(`/api/v1/sources/${id}`),
  refetchSource: (id: string) =>
    post<{ source: import("./types").SourceItem; task: import("./types").TaskItem }>(
      `/api/v1/sources/${id}/refetch`,
    ),
  getSourceAnalysis: (id: string) =>
    get<import("./types").RepositoryAnalysis>(`/api/v1/sources/${id}/analysis`),
  getSourceSections: (id: string) =>
    get<import("./types").SourceSectionsResponse>(`/api/v1/sources/${id}/sections`),
  updateSourceSections: (id: string, body: Partial<import("./types").MaterialFilterPreferences>) =>
    put<import("./types").SourceSectionsResponse>(
      `/api/v1/sources/${id}/sections/preferences`,
      body,
    ),
  deleteSource: (id: string) => del(`/api/v1/sources/${id}`),

  // 生成中心（新 16 阶段 Pipeline）
  articleTypeCatalog: () =>
    get<import("./types").ArticleTypeCatalog>("/api/v1/article-types"),
  generationCatalog: () =>
    get<import("./types").GenerationCatalog>("/api/v1/generation/stages"),
  createGenerationJob: (body: import("./types").GenerationCreatePayload) =>
    post<{ job: import("./types").GenerationJob; task_id: string }>(
      "/api/v1/generation/jobs",
      body,
    ),
  listGenerationJobs: (
    params: { status?: string; article_id?: string; limit?: number; offset?: number } = {},
  ) => {
    const search = new URLSearchParams();
    if (params.status) search.set("status", params.status);
    if (params.article_id) search.set("article_id", params.article_id);
    if (params.limit !== undefined) search.set("limit", String(params.limit));
    if (params.offset !== undefined) search.set("offset", String(params.offset));
    const q = search.toString();
    return get<import("./types").GenerationJobListResponse>(
      `/api/v1/generation/jobs${q ? `?${q}` : ""}`,
    );
  },
  getGenerationJob: (id: string) =>
    get<import("./types").GenerationJobDetail>(
      `/api/v1/generation/jobs/${encodeURIComponent(id)}`,
    ),
  getGenerationJobTitles: (id: string) =>
    get<{
      job_id: string;
      title_set: import("./types").TitleSet | null;
      title_plan_set: import("./types").TitleSet | null;
    }>(`/api/v1/generation/jobs/${encodeURIComponent(id)}/titles`),
  regenerateGenerationJobTitles: (id: string, body: { instruction?: string } = {}) =>
    post<{
      job: import("./types").GenerationJobDetail;
      title_set: import("./types").TitleSet;
    }>(`/api/v1/generation/jobs/${encodeURIComponent(id)}/titles/regenerate`, body),
  selectGenerationJobTitle: (
    id: string,
    body: { candidate_id?: string; title?: string },
  ) =>
    post<{
      job: import("./types").GenerationJobDetail;
      title_set: import("./types").TitleSet;
    }>(`/api/v1/generation/jobs/${encodeURIComponent(id)}/titles/select`, body),
  cancelGenerationJob: (id: string) =>
    post<{ job: import("./types").GenerationJob }>(
      `/api/v1/generation/jobs/${encodeURIComponent(id)}/cancel`,
    ),
  retryGenerationJob: (id: string, fromStage?: string | null) =>
    post<{ job: import("./types").GenerationJob; task_id: string }>(
      `/api/v1/generation/jobs/${encodeURIComponent(id)}/retry`,
      fromStage ? { from_stage: fromStage } : {},
    ),
  regenerateGenerationJob: (
    id: string,
    body: import("./types").RegenerationPayload = { mode: "inherit" },
  ) =>
    post<{
      job: import("./types").GenerationJobDetail;
      task_id: string;
      mode?: string;
      diff?: import("./types").RegenerationDiff;
      preflight?: import("./types").RegenerationPreflight;
      config_snapshot?: import("./types").RegenerationConfigSnapshot;
    }>(`/api/v1/generation/jobs/${encodeURIComponent(id)}/regenerate`, body),
  previewGenerationJobRegeneration: (
    id: string,
    body: import("./types").RegenerationPayload = { mode: "inherit" },
    options: { signal?: AbortSignal } = {},
  ) =>
    post<import("./types").RegenerationPreviewResponse>(
      `/api/v1/generation/jobs/${encodeURIComponent(id)}/regenerate/preview`,
      body,
      options,
    ),
  listCreationTemplates: () =>
    get<import("./types").CreationTemplateList>("/api/v1/generation/templates"),
  saveCreationTemplate: (body: {
    id?: string;
    name: string;
    description?: string;
    config: Record<string, unknown>;
  }) =>
    post<{ template: import("./types").CreationTemplate }>(
      "/api/v1/generation/templates",
      body,
    ),
  deleteCreationTemplate: (id: string) =>
    del<{ deleted: string }>(
      `/api/v1/generation/templates/${encodeURIComponent(id)}`,
    ),
  getGenerationTrace: (id: string) =>
    get<import("./types").GenerationTrace>(
      `/api/v1/generation/jobs/${encodeURIComponent(id)}/trace`,
    ),
  getGenerationEvidenceTrace: (id: string) =>
    get<import("./types").EvidenceTrace>(
      `/api/v1/generation/jobs/${encodeURIComponent(id)}/evidence-trace`,
    ),
  compareGenerationJobs: (leftId: string, rightId: string) => {
    const search = new URLSearchParams({ left_id: leftId, right_id: rightId });
    return get<import("./types").RunComparison>(
      `/api/v1/generation/compare?${search.toString()}`,
    );
  },
  getExperimentMeta: () =>
    get<import("./types").ExperimentMeta>("/api/v1/generation/experiments/meta"),
  listGenerationExperiments: (params: { limit?: number; offset?: number } = {}) => {
    const search = new URLSearchParams();
    if (params.limit !== undefined) search.set("limit", String(params.limit));
    if (params.offset !== undefined) search.set("offset", String(params.offset));
    const q = search.toString();
    return get<{ items: import("./types").GenerationExperiment[]; total: number }>(
      `/api/v1/generation/experiments${q ? `?${q}` : ""}`,
    );
  },
  createGenerationExperiment: (body: import("./types").ExperimentCreatePayload) =>
    post<import("./types").GenerationExperiment>("/api/v1/generation/experiments", body),
  getGenerationExperiment: (id: string) =>
    get<import("./types").GenerationExperiment>(
      `/api/v1/generation/experiments/${encodeURIComponent(id)}`,
    ),
  cancelGenerationExperiment: (id: string) =>
    post<import("./types").GenerationExperiment>(
      `/api/v1/generation/experiments/${encodeURIComponent(id)}/cancel`,
    ),

  // Prompt Studio（仅 gen_* 模板）
  listPrompts: (stage?: string) =>
    get<import("./types").PromptCatalogResponse>(
      `/api/v1/prompts${stage ? `?stage=${encodeURIComponent(stage)}` : ""}`,
    ),
  getPrompt: (key: string) =>
    get<import("./types").PromptCatalogItem>(`/api/v1/prompts/${encodeURIComponent(key)}`),
  updatePrompt: (key: string, content: string, note?: string) =>
    put<import("./types").PromptCatalogItem>(
      `/api/v1/prompts/${encodeURIComponent(key)}`,
      note ? { content, note } : { content },
    ),
  listPromptVersions: (key: string) =>
    get<import("./types").PromptVersionsResponse>(
      `/api/v1/prompts/${encodeURIComponent(key)}/versions`,
    ),
  diffPrompt: (key: string, fromVersion?: string, toVersion?: string) => {
    const search = new URLSearchParams();
    if (fromVersion) search.set("from_version", fromVersion);
    if (toVersion) search.set("to_version", toVersion);
    const q = search.toString();
    return get<import("./types").PromptDiffResult>(
      `/api/v1/prompts/${encodeURIComponent(key)}/diff${q ? `?${q}` : ""}`,
    );
  },
  renderPrompt: (
    key: string,
    body: { variables?: Record<string, unknown>; content?: string } = {},
  ) =>
    post<import("./types").PromptRenderResult>(
      `/api/v1/prompts/${encodeURIComponent(key)}/render`,
      body,
    ),
  testPrompt: (
    key: string,
    body: {
      variables?: Record<string, unknown>;
      content?: string;
      temperature?: number;
      max_tokens?: number;
      json_mode?: boolean;
      model_override?: string;
    } = {},
  ) =>
    post<import("./types").PromptTestResult>(
      `/api/v1/prompts/${encodeURIComponent(key)}/test`,
      body,
    ),
  publishPrompt: (key: string, version: string | number) =>
    post<import("./types").PromptCatalogItem>(
      `/api/v1/prompts/${encodeURIComponent(key)}/publish`,
      { version },
    ),
  rollbackPrompt: (key: string, version: string | number) =>
    post<import("./types").PromptCatalogItem>(
      `/api/v1/prompts/${encodeURIComponent(key)}/rollback`,
      { version },
    ),
  listPromptTestRuns: (key?: string) =>
    get<import("./types").PromptTestRunListResponse>(
      `/api/v1/prompts/test-runs${key ? `?key=${encodeURIComponent(key)}` : ""}`,
    ),
  getPromptRunReplay: (jobId: string) =>
    get<import("./types").PromptRunReplay>(
      `/api/v1/prompts/runs/${encodeURIComponent(jobId)}`,
    ),

  // Style Engine / 范文学习
  listStyleReferences: () =>
    get<import("./types").StyleReferenceListResponse>("/api/v1/style/references"),
  createStyleReference: (body: {
    title?: string;
    content: string;
    source?: string;
    platform?: string;
    metadata?: Record<string, unknown>;
  }) => post<import("./types").StyleReferenceData>("/api/v1/style/references", body),
  getStyleReference: (id: string) =>
    get<import("./types").StyleReferenceData>(
      `/api/v1/style/references/${encodeURIComponent(id)}`,
    ),
  updateStyleReference: (id: string, body: Record<string, unknown>) =>
    patch<import("./types").StyleReferenceData>(
      `/api/v1/style/references/${encodeURIComponent(id)}`,
      body,
    ),
  deleteStyleReference: (id: string) =>
    del<{ deleted: boolean; id: string }>(
      `/api/v1/style/references/${encodeURIComponent(id)}`,
    ),
  analyzeStyleReference: (id: string) =>
    post<import("./types").StyleReferenceData>(
      `/api/v1/style/references/${encodeURIComponent(id)}/analyze`,
    ),
  compareStyleReference: (
    id: string,
    body: { article_id?: string; content?: string; title?: string },
  ) =>
    post<import("./types").StyleCompareResult>(
      `/api/v1/style/references/${encodeURIComponent(id)}/compare`,
      body,
    ),
  listStyleRules: (params: { status?: string; reference_id?: string } = {}) => {
    const search = new URLSearchParams();
    if (params.status) search.set("status", params.status);
    if (params.reference_id) search.set("reference_id", params.reference_id);
    const q = search.toString();
    return get<import("./types").StyleRuleListResponse>(
      `/api/v1/style/rules${q ? `?${q}` : ""}`,
    );
  },
  updateStyleRule: (id: string, body: Record<string, unknown>) =>
    patch<import("./types").StyleRuleData>(
      `/api/v1/style/rules/${encodeURIComponent(id)}`,
      body,
    ),
  approveStyleRule: (id: string) =>
    post<import("./types").StyleRuleData>(
      `/api/v1/style/rules/${encodeURIComponent(id)}/approve`,
    ),
  disableStyleRule: (id: string) =>
    post<import("./types").StyleRuleData>(
      `/api/v1/style/rules/${encodeURIComponent(id)}/disable`,
    ),
  deleteStyleRule: (id: string) =>
    del<{ deleted: boolean; id: string }>(`/api/v1/style/rules/${encodeURIComponent(id)}`),
  getStyleProfiles: () =>
    get<import("./types").StyleProfilesResponse>("/api/v1/style/profiles"),

  // Author Style Learning：人工终稿样本与学习规则
  listStyleLearningSamples: (
    params: {
      confirmed?: boolean;
      article_id?: string;
      article_type?: string;
      platform?: string;
    } = {},
  ) => {
    const search = new URLSearchParams();
    if (params.confirmed !== undefined) search.set("confirmed", String(params.confirmed));
    if (params.article_id) search.set("article_id", params.article_id);
    if (params.article_type) search.set("article_type", params.article_type);
    if (params.platform) search.set("platform", params.platform);
    const q = search.toString();
    return get<import("./types").StyleLearningSampleListResponse>(
      `/api/v1/style/learning/samples${q ? `?${q}` : ""}`,
    );
  },
  createStyleLearningSample: (body: {
    article_id?: string;
    run_id?: string;
    ai_title?: string;
    final_title?: string;
    ai_content?: string;
    final_content?: string;
    article_type?: string;
    platform?: string;
    confirmed?: boolean;
    modified_at?: string;
  }) => post<import("./types").StyleLearningSampleData>("/api/v1/style/learning/samples", body),
  getStyleLearningSample: (id: string) =>
    get<import("./types").StyleLearningSampleData>(
      `/api/v1/style/learning/samples/${encodeURIComponent(id)}`,
    ),
  confirmStyleLearningSample: (id: string) =>
    post<import("./types").StyleLearningSampleData>(
      `/api/v1/style/learning/samples/${encodeURIComponent(id)}/confirm`,
    ),
  deleteStyleLearningSample: (id: string) =>
    del<{ deleted: boolean; id: string }>(
      `/api/v1/style/learning/samples/${encodeURIComponent(id)}`,
    ),
  analyzeStyleLearning: () =>
    post<{ analyzed_samples: number; proposed: number; updated: number }>(
      "/api/v1/style/learning/analyze",
    ),
  listLearnedStyleRules: (
    params: {
      status?: string;
      category?: string;
      article_type?: string;
      platform?: string;
      min_confidence?: number;
    } = {},
  ) => {
    const search = new URLSearchParams();
    if (params.status) search.set("status", params.status);
    if (params.category) search.set("category", params.category);
    if (params.article_type !== undefined) search.set("article_type", params.article_type);
    if (params.platform !== undefined) search.set("platform", params.platform);
    if (params.min_confidence !== undefined) {
      search.set("min_confidence", String(params.min_confidence));
    }
    const q = search.toString();
    return get<import("./types").LearnedStyleRuleListResponse>(
      `/api/v1/style/learning/rules${q ? `?${q}` : ""}`,
    );
  },
  getLearnedStyleRule: (id: string) =>
    get<import("./types").LearnedStyleRuleData>(
      `/api/v1/style/learning/rules/${encodeURIComponent(id)}`,
    ),
  updateLearnedStyleRule: (id: string, body: Record<string, unknown>) =>
    patch<import("./types").LearnedStyleRuleData>(
      `/api/v1/style/learning/rules/${encodeURIComponent(id)}`,
      body,
    ),
  approveLearnedStyleRule: (id: string, body: Record<string, unknown> = {}) =>
    post<import("./types").LearnedStyleRuleData>(
      `/api/v1/style/learning/rules/${encodeURIComponent(id)}/approve`,
      body,
    ),
  disableLearnedStyleRule: (id: string, body: Record<string, unknown> = {}) =>
    post<import("./types").LearnedStyleRuleData>(
      `/api/v1/style/learning/rules/${encodeURIComponent(id)}/disable`,
      body,
    ),
  deleteLearnedStyleRule: (id: string) =>
    del<{ deleted: boolean; id: string }>(
      `/api/v1/style/learning/rules/${encodeURIComponent(id)}`,
    ),
  listLearnedStyleRuleVersions: (id: string) =>
    get<import("./types").LearnedStyleRuleVersionListResponse>(
      `/api/v1/style/learning/rules/${encodeURIComponent(id)}/versions`,
    ),
  listLearnedStyleRuleSamples: (id: string) =>
    get<import("./types").StyleLearningSampleListResponse>(
      `/api/v1/style/learning/rules/${encodeURIComponent(id)}/samples`,
    ),
};
