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

const get = <T>(path: string) => request<T>(path);
const post = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
const patch = <T>(path: string, body: unknown) =>
  request<T>(path, { method: "PATCH", body: JSON.stringify(body) });
const del = <T>(path: string) => request<T>(path, { method: "DELETE" });

export const api = {
  // health / system
  health: () => get<{ status: string; version: string }>("/api/v1/health"),
  systemInfo: () => get<import("./types").SystemInfo>("/api/v1/system/info"),
  createBackup: () => post<{ filename: string; integrity: string }>("/api/v1/system/backup"),
  listBackups: () => get<import("./types").BackupInfo[]>("/api/v1/system/backups"),
  deleteBackup: (filename: string) => del(`/api/v1/system/backups/${filename}`),
  publish: (articleId: string) =>
    post<{ provider: string; location: string; url: string; images_copied: number }>(
      "/api/v1/system/publish",
      { article_id: articleId },
    ),

  // articles
  listArticles: (params: { q?: string; status?: string; limit?: number; offset?: number }) => {
    const search = new URLSearchParams();
    if (params.q) search.set("q", params.q);
    if (params.status) search.set("status", params.status);
    search.set("limit", String(params.limit ?? 20));
    search.set("offset", String(params.offset ?? 0));
    return get<import("./types").PagedResponse<import("./types").ArticleListItem>>(
      `/api/v1/articles?${search.toString()}`,
    );
  },
  getArticle: (id: string) => get<import("./types").ArticleDetail>(`/api/v1/articles/${id}`),
  createArticle: (body: { title: string; content?: string; tags?: string[] }) =>
    post<import("./types").ArticleDetail>("/api/v1/articles", body),
  updateArticle: (id: string, body: { title?: string; content?: string; status?: string; tags?: string[] }) =>
    patch<import("./types").ArticleDetail>(`/api/v1/articles/${id}`, body),
  deleteArticle: (id: string) => del<{ deleted: string }>(`/api/v1/articles/${id}`),
  saveVersion: (id: string, note?: string) => {
    const suffix = note ? `?note=${encodeURIComponent(note)}` : "";
    return post<import("./types").VersionItem>(`/api/v1/articles/${id}/versions${suffix}`);
  },
  listVersions: (id: string) =>
    get<import("./types").VersionItem[]>(`/api/v1/articles/${id}/versions`),
  restoreVersion: (id: string, versionNo: number) =>
    post<import("./types").ArticleDetail>(`/api/v1/articles/${id}/versions/${versionNo}/restore`),

  // assets
  listAssets: (params: { article_id?: string; limit?: number } = {}) => {
    const search = new URLSearchParams();
    if (params.article_id) search.set("article_id", params.article_id);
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
    opts: { timeoutMs?: number; intervalMs?: number; onTick?: (task: import("./types").TaskItem) => void } = {},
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

  // ai
  aiGenerate: (body: { article_id: string; instruction: string; mode: string }) =>
    post<import("./types").TaskItem>("/api/v1/ai/generate", body),
  aiProviders: () =>
    get<{ providers: import("./types").ProviderInfo[]; modes: string[] }>("/api/v1/ai/providers"),
  aiTest: (config?: unknown) => post<{ ok: boolean; message: string }>("/api/v1/ai/test", config ?? null),

  // trending
  listTrending: (params: { source?: string; limit?: number } = {}) => {
    const search = new URLSearchParams();
    if (params.source) search.set("source", params.source);
    search.set("limit", String(params.limit ?? 50));
    return get<import("./types").PagedResponse<import("./types").TopicItem>>(
      `/api/v1/trending?${search.toString()}`,
    );
  },
  trendingSources: () => get<import("./types").SourceInfo[]>("/api/v1/trending/sources"),
  trendingCollect: (source?: string) =>
    post<import("./types").TaskItem>("/api/v1/trending/collect", source ? { source } : {}),

  // settings
  getSettings: () => get<Record<string, unknown>>("/api/v1/settings"),
  updateSettings: (key: string, patch: Record<string, unknown>) =>
    put<Record<string, unknown>>(`/api/v1/settings/${key}`, patch),
};

const put = <T>(path: string, body: unknown) =>
  request<T>(path, { method: "PUT", body: JSON.stringify(body) });
