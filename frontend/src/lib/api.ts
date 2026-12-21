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
  saveVersion: (id: string, note?: string, source?: string) => {
    const search = new URLSearchParams();
    if (note) search.set("note", note);
    if (source) search.set("source", source);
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
    post<{
      titles: import("./types").TitleCandidate[];
      template_version: string;
      model: string;
      provider: string;
    }>(`/api/v1/articles/${id}/titles`, instruction ? { instruction } : {}),

  // assets
  listAssets: (params: { article_id?: string; source_id?: string; limit?: number } = {}) => {
    const search = new URLSearchParams();
    if (params.article_id) search.set("article_id", params.article_id);
    if (params.source_id) search.set("source_id", params.source_id);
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

  // settings
  getSettings: () => get<Record<string, unknown>>("/api/v1/settings"),
  updateSettings: (key: string, patchBody: Record<string, unknown>) =>
    put<Record<string, unknown>>(`/api/v1/settings/${key}`, patchBody),

  // 作者品牌（Author Branding）
  getBranding: () => get<import("./types").AuthorBrandSettings>("/api/v1/branding"),
  updateBranding: (patch: Record<string, unknown>) =>
    put<import("./types").AuthorBrandSettings>("/api/v1/branding", patch),
  validateBrandTemplate: (template: string) =>
    post<import("./types").AuthorBrandValidation>("/api/v1/branding/validate", { template }),
  previewBrandTemplate: (payload: {
    template: string;
    article_title?: string;
    article_category?: string;
  }) => post<import("./types").AuthorBrandPreview>("/api/v1/branding/preview", payload),
  applyBranding: (payload: Record<string, unknown>) =>
    post<import("./types").AuthorBrandApplyResult>("/api/v1/branding/apply", payload),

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

  // pipeline（多阶段生成）
  createRun: (body: import("./types").CreateRunRequest) =>
    post<{ run: import("./types").GenerationRunItem; task: import("./types").TaskItem }>(
      "/api/v1/pipeline/runs",
      body,
    ),
  listRuns: (params: { status?: string; limit?: number } = {}) => {
    const search = new URLSearchParams();
    if (params.status) search.set("status", params.status);
    search.set("limit", String(params.limit ?? 30));
    return get<import("./types").PagedResponse<import("./types").GenerationRunItem>>(
      `/api/v1/pipeline/runs?${search.toString()}`,
    );
  },
  getRun: (id: string) => get<import("./types").GenerationRunItem>(`/api/v1/pipeline/runs/${id}`),
  articleTypeCatalog: () =>
    get<import("./types").ArticleTypeCatalog>("/api/v1/article-types"),
  getArticleCost: (articleId: string) =>
    get<import("./types").ArticleCostSummary>(`/api/v1/pipeline/articles/${articleId}/cost`),
  cancelRun: (id: string) =>
    post<import("./types").GenerationRunItem>(`/api/v1/pipeline/runs/${id}/cancel`),
  resumeRun: (id: string, fromStage?: string) =>
    post<{ run: import("./types").GenerationRunItem; task: import("./types").TaskItem }>(
      `/api/v1/pipeline/runs/${id}/resume`,
      fromStage ? { from_stage: fromStage } : {},
    ),
  regenerateRun: (
    id: string,
    body: {
      instruction?: string;
      target_words?: number;
      interrupt?: boolean;
      article_type?: string;
    } = {},
  ) =>
    post<{
      run: import("./types").GenerationRunItem;
      task: import("./types").TaskItem;
      from_run_id: string;
    }>(`/api/v1/pipeline/runs/${id}/regenerate`, body),
  editOutline: (id: string, outline: { sections: import("./types").OutlineSection[] }) =>
    put<import("./types").GenerationRunItem>(`/api/v1/pipeline/runs/${id}/outline`, outline),
  regenerateSection: (id: string, sectionId: string) =>
    post<{ run: import("./types").GenerationRunItem; task: import("./types").TaskItem }>(
      `/api/v1/pipeline/runs/${id}/sections/${sectionId}/regenerate`,
    ),
  selectTitle: (id: string, title: string) =>
    post<import("./types").GenerationRunItem>(`/api/v1/pipeline/runs/${id}/title`, { title }),
  regenerateRunTitles: (id: string, instruction?: string) =>
    post<import("./types").GenerationRunItem>(
      `/api/v1/pipeline/runs/${id}/titles/regenerate`,
      instruction ? { instruction } : {},
    ),
  getRunFacts: (id: string) =>
    get<{
      run_id: string;
      facts: import("./types").FactEvidenceItem[];
      summary: import("./types").FactVerificationSummary;
      coverage: import("./types").FactCoverage | Record<string, never>;
      unsupported_claims: import("./types").UnsupportedClaim[];
    }>(`/api/v1/pipeline/runs/${id}/facts`),
  recheckRunFacts: (id: string) =>
    post<import("./types").GenerationRunItem>(`/api/v1/pipeline/runs/${id}/facts/recheck`),
  updateRunFact: (id: string, factId: string, manualOverride: "" | "confirmed" | "speculation") =>
    patch<import("./types").GenerationRunItem>(
      `/api/v1/pipeline/runs/${id}/facts/${encodeURIComponent(factId)}`,
      { manual_override: manualOverride },
    ),
  stageCatalog: () =>
    get<{ stages: import("./types").PipelineStage[] }>("/api/v1/pipeline/stages"),
  listPrompts: () =>
    get<import("./types").PromptListResponse>("/api/v1/prompts"),
  getPrompt: (key: string) =>
    get<import("./types").PromptTemplateInfo>(
      `/api/v1/prompts/${encodeURIComponent(key)}`,
    ),
  validatePrompt: (content: string) =>
    post<import("./types").PromptValidateResult>("/api/v1/prompts/validate", { content }),
  updatePrompt: (key: string, content: string, note?: string) =>
    put<import("./types").PromptSaveResult>(
      `/api/v1/prompts/${encodeURIComponent(key)}`,
      note ? { content, note } : { content },
    ),
  getPromptSyncStatus: (key: string) =>
    get<import("./types").PromptSyncStatus>(
      `/api/v1/prompts/${encodeURIComponent(key)}/sync-status`,
    ),
  syncPromptFromFile: (key: string) =>
    post<import("./types").PromptTemplateInfo & { changed?: boolean; restored_from?: number }>(
      `/api/v1/prompts/${encodeURIComponent(key)}/sync-from-file`,
    ),
  syncSystemPrompts: (forceLegacy = false) =>
    post<{
      scanned: number;
      seeded: string[];
      auto_updated: string[];
      skipped_user_modified: string[];
      skipped_legacy: string[];
      skipped_dirty: string[];
      unchanged: string[];
      file_missing: string[];
      errors: Array<{ key: string; error: string }>;
    }>("/api/v1/prompts/sync-system", forceLegacy ? { force_legacy: true } : {}),
  listPromptVersions: (key: string) =>
    get<import("./types").PromptVersionInfo[]>(
      `/api/v1/prompts/${encodeURIComponent(key)}/versions`,
    ),
  getPromptVersionDiff: (key: string, fromVersion: number, toVersion: number) =>
    get<import("./types").PromptVersionDiffResult>(
      `/api/v1/prompts/${encodeURIComponent(key)}/versions/diff?from_version=${fromVersion}&to_version=${toVersion}`,
    ),
  restorePromptVersion: (key: string, version: number) =>
    post<import("./types").PromptSaveResult & { restored_from: number }>(
      `/api/v1/prompts/${encodeURIComponent(key)}/versions/${version}/restore`,
    ),
  debugRenderPrompt: (
    key: string,
    body: {
      variables?: Record<string, unknown>;
      style_rules?: string;
      style_context?: string;
    } = {},
  ) =>
    post<import("./types").PromptDebugResult>(
      `/api/v1/prompts/${encodeURIComponent(key)}/debug-render`,
      body,
    ),
  debugRunPrompt: (
    key: string,
    body: {
      variables?: Record<string, unknown>;
      style_rules?: string;
      style_context?: string;
      model?: string;
      temperature?: number;
      max_tokens?: number;
      json_mode?: boolean;
      system?: string;
    } = {},
  ) =>
    post<import("./types").PromptDebugRunResult>(
      `/api/v1/prompts/${encodeURIComponent(key)}/debug-run`,
      body,
    ),
  saveStyleRules: (rules: string) =>
    put<{ rules: string }>("/api/v1/prompts/style-rules", { rules }),

  // deai（去 AI 味）
  deaiAnalyze: (articleId: string, intensity: string) =>
    post<import("./types").DeAIPass>(`/api/v1/deai/articles/${articleId}/analyze`, {
      intensity,
    }),
  deaiRewrite: (passId: string) =>
    post<import("./types").DeAIPass>(`/api/v1/deai/passes/${passId}/rewrite`),
  deaiListPasses: (articleId: string) =>
    get<import("./types").DeAIPass[]>(`/api/v1/deai/articles/${articleId}/passes`),
  deaiApply: (passId: string, acceptedIndexes?: number[]) =>
    post<import("./types").DeAIPass>(`/api/v1/deai/passes/${passId}/apply`, {
      accepted_indexes: acceptedIndexes ?? null,
    }),
  deaiReject: (passId: string) =>
    post<import("./types").DeAIPass>(`/api/v1/deai/passes/${passId}/reject`),
  deaiUndo: (passId: string) =>
    post<import("./types").DeAIPass>(`/api/v1/deai/passes/${passId}/undo`),
  deaiRules: () =>
    get<{
      categories: string[];
      rules: import("./types").DeAIRuleInfo[];
      custom_rules: Array<Record<string, unknown>>;
    }>("/api/v1/deai/rules"),
  updateDeaiRules: (body: {
    disabled_keys?: string[];
    custom_rules?: Array<Record<string, unknown>>;
  }) => put<Record<string, unknown>>("/api/v1/deai/rules", body),

  // quality（Prompt 02：深度文章质量评估引擎）
  evaluateArticleQuality: (
    articleId: string,
    opts?: { run_id?: string; use_ai?: boolean; target_words?: number },
  ) =>
    post<import("./types").QualityReport>(
      `/api/v1/quality/articles/${articleId}/evaluate`,
      opts ?? {},
    ),
  listQualityReports: (articleId: string) =>
    get<import("./types").QualityReport[]>(`/api/v1/quality/articles/${articleId}/reports`),
  getQualityReport: (reportId: string) =>
    get<import("./types").QualityReport>(`/api/v1/quality/reports/${reportId}`),
  reviseQualityReport: (
    reportId: string,
    opts?: { issue_ids?: string[]; instructions?: string; use_ai?: boolean },
  ) =>
    post<import("./types").QualityReport>(
      `/api/v1/quality/reports/${reportId}/revise`,
      opts ?? {},
    ),
  fixQualityIssue: (
    reportId: string,
    issueId: string,
    opts?: { instructions?: string; use_ai?: boolean },
  ) =>
    post<import("./types").QualityReport>(
      `/api/v1/quality/reports/${reportId}/issues/${encodeURIComponent(issueId)}/fix`,
      opts ?? {},
    ),
  acceptQualityReport: (reportId: string, opts?: { force?: boolean }) =>
    post<import("./types").QualityReport>(
      `/api/v1/quality/reports/${reportId}/accept`,
      opts ?? {},
    ),
  rejectQualityReport: (reportId: string) =>
    post<import("./types").QualityReport>(`/api/v1/quality/reports/${reportId}/reject`),

  // style（风格工场 & 终稿确认）
  styleRules: (params: { category?: string; platform?: string; enabled?: boolean } = {}) => {
    const search = new URLSearchParams();
    if (params.category) search.set("category", params.category);
    if (params.platform) search.set("platform", params.platform);
    if (params.enabled !== undefined) search.set("enabled", String(params.enabled));
    return get<import("./types").StyleRuleItem[]>(`/api/v1/style/rules?${search.toString()}`);
  },
  styleProfile: () => get<import("./types").StyleProfile>("/api/v1/style/profile"),
  addStyleRule: (body: { category: string; rule: string; platform?: string }) =>
    post<{ created: boolean; rule: import("./types").StyleRuleItem }>("/api/v1/style/rules", body),
  updateStyleRule: (id: string, changes: { enabled?: boolean; weight?: number; rule?: string }) =>
    patch<import("./types").StyleRuleItem>(`/api/v1/style/rules/${id}`, changes),
  deleteStyleRule: (id: string) => del(`/api/v1/style/rules/${id}`),
  styleConflicts: () => get<import("./types").StyleConflict[]>("/api/v1/style/conflicts"),
  mergeStyleRules: (keepId: string, dropId: string) =>
    post<import("./types").StyleRuleItem>(`/api/v1/style/rules/${keepId}/merge/${dropId}`),
  recordRuleContradiction: (id: string, body: { note?: string; article_id?: string }) =>
    post<import("./types").StyleRuleItem>(`/api/v1/style/rules/${id}/contradiction`, body),
  styleArticleRules: (articleId: string) =>
    get<import("./types").StyleArticleRuleUsage>(`/api/v1/style/articles/${articleId}/rules`),
  previewFinalDraft: (articleId: string) =>
    get<import("./types").FinalDraftPreview>(`/api/v1/style/final-drafts/preview/${articleId}`),
  confirmFinalDraft: (body: {
    article_id: string;
    platform?: string;
    article_type?: string;
    note?: string;
  }) =>
    post<{
      draft: import("./types").FinalDraftItem;
      proposals_created: number;
      evolution_id: string | null;
      brand_proposals_created?: number;
      brand_learning_run_id?: string | null;
    }>("/api/v1/style/final-drafts", body),
  // 作者品牌学习（Prompt 05）：建议审核 / 历史版本 / 学习记录
  brandOverview: () =>
    get<import("./types").BrandOverview>("/api/v1/style/brand/overview"),
  brandProposals: (status: string = "PENDING") =>
    get<import("./types").BrandProposalItem[]>(
      `/api/v1/style/brand/proposals?status=${status}`,
    ),
  updateBrandProposal: (
    id: string,
    body: { value?: string; description?: string },
  ) =>
    patch<import("./types").BrandProposalItem>(
      `/api/v1/style/brand/proposals/${id}`,
      body,
    ),
  approveBrandProposal: (id: string) =>
    post<{
      approved: boolean;
      proposal: import("./types").BrandProposalItem;
      config: import("./types").AuthorBrandSettings;
      revision: import("./types").BrandRevision | null;
    }>(`/api/v1/style/brand/proposals/${id}/approve`),
  rejectBrandProposal: (id: string) =>
    post<import("./types").BrandProposalItem>(
      `/api/v1/style/brand/proposals/${id}/reject`,
    ),
  disableBrandProposal: (id: string) =>
    post<import("./types").BrandProposalItem>(
      `/api/v1/style/brand/proposals/${id}/disable`,
    ),
  learnBrand: (body: {
    platform?: string;
    article_type?: string;
    limit?: number;
    force?: boolean;
    reanalyze_history?: boolean;
  } = {}) =>
    post<import("./types").BrandLearnResult>("/api/v1/style/brand/learn", body),
  brandRuns: (limit = 30) =>
    get<import("./types").BrandLearningRun[]>(
      `/api/v1/style/brand/runs?limit=${limit}`,
    ),
  brandRevisions: (limit = 30) =>
    get<import("./types").BrandRevision[]>(
      `/api/v1/style/brand/revisions?limit=${limit}`,
    ),
  restoreBrandRevision: (id: string) =>
    post<{
      restored: boolean;
      revision: import("./types").BrandRevision;
      config: import("./types").AuthorBrandSettings;
    }>(`/api/v1/style/brand/revisions/${id}/restore`),
  listFinalDrafts: () =>
    get<import("./types").FinalDraftItem[]>("/api/v1/style/final-drafts"),
  styleProposals: (status: string = "PENDING") =>
    get<import("./types").StyleProposalItem[]>(`/api/v1/style/proposals?status=${status}`),
  approveProposal: (id: string) =>
    post<{ approved: boolean; rule: import("./types").StyleRuleItem }>(
      `/api/v1/style/proposals/${id}/approve`,
    ),
  rejectProposal: (id: string) =>
    post<import("./types").StyleProposalItem>(`/api/v1/style/proposals/${id}/reject`),
  runEvolution: (limit = 5) =>
    post<{
      evolution_id: string;
      articles_analyzed: number;
      proposals_created: number;
      rules_boosted: number;
    }>("/api/v1/style/evolution/run", { limit }),
  evolutionHistory: () => get<import("./types").EvolutionItem[]>("/api/v1/style/evolution/history"),
  undoEvolution: (id: string) => post<{ undone: boolean }>(`/api/v1/style/evolution/${id}/undo`),
  importArticles: (body: {
    urls?: string[];
    markdowns?: Array<{ title: string; content: string }>;
    texts?: Array<{ title?: string; content: string; author?: string; url?: string }>;
    articles?: Array<{
      title?: string;
      content: string;
      author?: string;
      url?: string;
      source_kind?: string;
    }>;
    files?: Array<{ filename?: string; title?: string; content: string }>;
    platform?: string;
    article_type?: string;
  }) => post<import("./types").StyleReferenceImportResult>("/api/v1/style/import", body),
  listImported: () => get<import("./types").StyleImportedSummary[]>("/api/v1/style/imported"),
  getImportedReference: (id: string) =>
    get<import("./types").StyleReferenceArticle>(`/api/v1/style/imported/${id}`),
  deleteImportedReference: (id: string) =>
    del<{
      deleted: string;
      proposals_updated: number;
      proposals_removed: number;
      rules_updated: number;
      rules_removed: number;
    }>(`/api/v1/style/imported/${id}`),
  referenceProfile: (params: { platform?: string; article_type?: string } = {}) => {
    const search = new URLSearchParams();
    if (params.platform) search.set("platform", params.platform);
    if (params.article_type) search.set("article_type", params.article_type);
    const query = search.toString();
    return get<import("./types").StyleReferenceProfile>(
      `/api/v1/style/reference-profile${query ? `?${query}` : ""}`,
    );
  },
  corpusSearch: (q: string) =>
    get<
      Array<{
        draft_id: string;
        title: string;
        snippet: string;
        platform: string;
        score: number;
      }>
    >(`/api/v1/style/corpus/search?q=${encodeURIComponent(q)}`),
  contextPreview: (params: { platform?: string; article_type?: string; q?: string }) => {
    const search = new URLSearchParams();
    search.set("platform", params.platform ?? "generic");
    if (params.article_type) search.set("article_type", params.article_type);
    if (params.q) search.set("q", params.q);
    return get<import("./types").StyleContextPreview>(
      `/api/v1/style/context-preview?${search.toString()}`,
    );
  },
  styleTest: (body: { topic: string; platform?: string; article_type?: string }) =>
    post<import("./types").StyleABTestItem>("/api/v1/style/test", body),
  styleABRun: (body: {
    topic: string;
    platform?: string;
    article_type?: string;
    reference_article_id?: string;
  }) => post<import("./types").StyleABTestItem>("/api/v1/style/ab/run", body),
  styleABHistory: () => get<import("./types").StyleABTestItem[]>("/api/v1/style/ab/history"),
  styleABGet: (id: string) => get<import("./types").StyleABTestItem>(`/api/v1/style/ab/${id}`),
  styleABChoose: (id: string, choice: "A" | "B") =>
    post<{
      test: import("./types").StyleABTestItem;
      updated_rules: import("./types").StyleRuleItem[];
    }>(`/api/v1/style/ab/${id}/choose`, { choice }),

  // ---- 作者风格生成效果对比 A/B/C（Prompt 05） ----
  styleCompareMeta: () =>
    get<import("./types").StyleCompareOptions>("/api/v1/style/compare/meta"),
  styleCompareEstimate: (body: import("./types").StyleComparePayload) =>
    post<import("./types").StyleCompareEstimate>("/api/v1/style/compare/estimate", body),
  styleCompareCreate: (body: import("./types").StyleComparePayload) =>
    post<import("./types").StyleCompareRunItem>("/api/v1/style/compare/runs", body),
  styleCompareList: (limit = 30) =>
    get<import("./types").StyleCompareRunItem[]>(`/api/v1/style/compare/runs?limit=${limit}`),
  styleCompareGet: (id: string) =>
    get<import("./types").StyleCompareRunItem>(`/api/v1/style/compare/runs/${id}`),
  styleCompareCancel: (id: string) =>
    post<import("./types").StyleCompareRunItem>(`/api/v1/style/compare/runs/${id}/cancel`),
  styleCompareResume: (id: string) =>
    post<import("./types").StyleCompareRunItem>(`/api/v1/style/compare/runs/${id}/resume`),
  styleCompareFeedback: (
    id: string,
    body: import("./types").StyleCompareFeedbackPayload,
  ) =>
    post<import("./types").StyleCompareFeedbackResponse>(
      `/api/v1/style/compare/runs/${id}/feedback`,
      body,
    ),
  styleCompareFeedbackToLearning: (id: string) =>
    post<import("./types").StyleCompareLearningResult>(
      `/api/v1/style/compare/runs/${id}/feedback/to-learning`,
    ),
};
