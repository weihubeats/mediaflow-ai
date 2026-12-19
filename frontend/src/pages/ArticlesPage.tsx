import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Archive,
  ChevronLeft,
  ChevronRight,
  Download,
  LayoutGrid,
  List,
  Plus,
  Search,
  Send,
  Settings2,
  Trash2,
  WandSparkles,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { Badge, Card, CardContent, EmptyState, Spinner } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog, Dialog } from "@/components/ui/Dialog";
import { Checkbox, Input, Select } from "@/components/ui/Input";
import { api } from "@/lib/api";
import type {
  ArticleCategoryItem,
  ArticleListParams,
  ArticleListItem,
  ArticleTagItem,
} from "@/lib/types";
import { cn, formatTime } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

type StatusMeta = {
  label: string;
  tone: "muted" | "success" | "info" | "warning" | "primary";
  className: string;
};

const STATUS_META: Record<string, StatusMeta> = {
  collected: {
    label: "素材收集",
    tone: "muted",
    className: "border border-slate-300/70 bg-slate-100 text-slate-700",
  },
  to_create: {
    label: "待创作",
    tone: "info",
    className: "border border-sky-200 bg-sky-50 text-sky-700",
  },
  creating: {
    label: "创作中",
    tone: "warning",
    className: "border border-amber-200 bg-amber-50 text-amber-700",
  },
  draft: {
    label: "草稿",
    tone: "muted",
    className: "border border-slate-300/70 bg-slate-100 text-slate-700",
  },
  ready_to_publish: {
    label: "待发布",
    tone: "primary",
    className: "border border-indigo-200 bg-indigo-50 text-indigo-700",
  },
  published: {
    label: "已发布",
    tone: "success",
    className: "border border-green-200 bg-green-50 text-green-700",
  },
  archived: {
    label: "归档",
    tone: "info",
    className: "border border-blue-200 bg-blue-50 text-blue-700",
  },
};

const STATUS_OPTIONS = [
  "collected",
  "to_create",
  "creating",
  "draft",
  "ready_to_publish",
  "published",
  "archived",
];

const TYPE_LABELS: Record<string, string> = {
  project_intro: "技术项目介绍",
  github_deep_dive: "GitHub 开源项目深度分析",
  technical_explainer: "技术原理解释",
  product_comparison: "产品和竞品对比",
  industry_trend: "行业趋势分析",
  personal_opinion: "个人观点文章",
  tech_analysis: "技术解析",
  tutorial: "实战教程",
  deep_review: "深度评测",
  news_brief: "资讯简报",
  opinion: "观点评论",
};

const SOURCE_LABELS: Record<string, string> = {
  manual: "手工创建",
  ai: "AI 生成",
  pipeline: "生成管线",
  trending: "热点转文章",
  source: "素材创作",
  import: "外部导入",
};

const PLATFORM_LABELS: Record<string, string> = {
  wechat: "公众号",
  zhihu: "知乎",
  juejin: "掘金",
  blog: "博客",
  x: "X / Twitter",
  twitter: "X / Twitter",
  generic: "通用",
  markdown: "Markdown",
  local_markdown: "本地导出",
};

function statusMeta(status: string): StatusMeta {
  return (
    STATUS_META[status] ?? {
      label: status,
      tone: "muted",
      className: "border border-slate-300/70 bg-slate-100 text-slate-700",
    }
  );
}

function downloadTextFile(filename: string, content: string, mime: string): void {
  if (typeof URL.createObjectURL !== "function") return;
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

function MetaManagerDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<"categories" | "tags">("categories");
  const [name, setName] = useState("");
  const [editing, setEditing] = useState<{ id: string; name: string } | null>(null);

  const categories = useQuery({
    queryKey: ["article-categories"],
    queryFn: api.listArticleCategories,
    enabled: open,
  });
  const tags = useQuery({
    queryKey: ["article-tags"],
    queryFn: api.listArticleTags,
    enabled: open,
  });

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["article-categories"] });
    queryClient.invalidateQueries({ queryKey: ["article-tags"] });
    queryClient.invalidateQueries({ queryKey: ["articles"] });
  };

  const createMutation = useMutation({
    mutationFn: (value: string) =>
      tab === "categories"
        ? api.createArticleCategory({ name: value })
        : api.createArticleTag({ name: value }),
    onSuccess: () => {
      setName("");
      refresh();
    },
  });

  const updateMutation = useMutation({
    mutationFn: (payload: { id: string; name: string }) =>
      tab === "categories"
        ? api.updateArticleCategory(payload.id, { name: payload.name })
        : api.updateArticleTag(payload.id, { name: payload.name }),
    onSuccess: () => {
      setEditing(null);
      refresh();
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) =>
      tab === "categories" ? api.deleteArticleCategory(id) : api.deleteArticleTag(id),
    onSuccess: refresh,
  });

  useEffect(() => {
    setEditing(null);
    setName("");
    createMutation.reset();
    updateMutation.reset();
    deleteMutation.reset();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, open]);

  const submit = () => {
    const clean = name.trim();
    if (!clean) return;
    createMutation.mutate(clean);
  };

  const errorMessage =
    (createMutation.error as Error | null)?.message ??
    (updateMutation.error as Error | null)?.message ??
    (deleteMutation.error as Error | null)?.message;

  const renderList = (items: ArticleCategoryItem[] | ArticleTagItem[] | undefined) => (
    <div className="mt-3 max-h-72 space-y-1.5 overflow-y-auto">
      {items?.map((item) => (
        <div
          key={item.id}
          className="flex items-center justify-between gap-2 rounded-md border border-border px-2.5 py-1.5 text-[13px]"
        >
          {editing?.id === item.id ? (
            <div className="flex flex-1 items-center gap-1.5">
              <Input
                value={editing.name}
                aria-label="重命名输入"
                onChange={(e) => setEditing({ id: item.id, name: e.target.value })}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && editing.name.trim()) {
                    updateMutation.mutate({ id: item.id, name: editing.name.trim() });
                  }
                }}
              />
              <Button
                size="sm"
                disabled={!editing.name.trim() || updateMutation.isPending}
                onClick={() =>
                  editing.name.trim() &&
                  updateMutation.mutate({ id: item.id, name: editing.name.trim() })
                }
              >
                保存
              </Button>
              <Button variant="ghost" size="sm" onClick={() => setEditing(null)}>
                取消
              </Button>
            </div>
          ) : (
            <>
              <span className="min-w-0 flex-1 truncate">
                {item.color && (
                  <span
                    className="mr-1.5 inline-block h-2 w-2 rounded-full align-middle"
                    style={{ backgroundColor: item.color }}
                  />
                )}
                {item.name}
                <span className="ml-1.5 text-[11px] text-muted">{item.article_count} 篇</span>
              </span>
              <div className="flex shrink-0 items-center gap-0.5">
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setEditing({ id: item.id, name: item.name })}
                >
                  重命名
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  aria-label={`删除${item.name}`}
                  disabled={deleteMutation.isPending}
                  onClick={() => deleteMutation.mutate(item.id)}
                >
                  <Trash2 size={13} className="text-danger" />
                </Button>
              </div>
            </>
          )}
        </div>
      ))}
      {items && items.length === 0 && (
        <div className="py-6 text-center text-xs text-muted">暂无数据</div>
      )}
    </div>
  );

  return (
    <Dialog open={open} onClose={onClose} title="分类与标签管理" width="34rem">
      <div className="mb-3 flex gap-1 rounded-lg border border-border bg-muted-bg/70 p-0.5">
        {(["categories", "tags"] as const).map((key) => (
          <button
            key={key}
            type="button"
            onClick={() => setTab(key)}
            className={cn(
              "flex-1 cursor-pointer rounded-md px-3 py-1 text-[12px] font-medium transition-colors",
              tab === key ? "bg-white text-primary shadow-xs" : "text-muted hover:text-foreground",
            )}
          >
            {key === "categories" ? "文章分类" : "文章标签"}
          </button>
        ))}
      </div>
      <div className="flex gap-1.5">
        <Input
          placeholder={tab === "categories" ? "输入新分类名称" : "输入新标签名称"}
          value={name}
          onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && submit()}
        />
        <Button disabled={!name.trim() || createMutation.isPending} onClick={submit}>
          <Plus size={14} /> 添加
        </Button>
      </div>
      {errorMessage && <div className="mt-2 text-xs text-danger">{errorMessage}</div>}
      <div className="mt-2 text-[11px] text-muted">
        {tab === "categories"
          ? "删除分类不会删除文章，只会清空文章分类；分类可按需重命名。"
          : "删除标签会解除文章与该标签的关联，不影响文章内容。"}
      </div>
      {renderList(tab === "categories" ? categories.data : tags.data)}
    </Dialog>
  );
}

export function ArticlesPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);

  const [searchInput, setSearchInput] = useState("");
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [categoryId, setCategoryId] = useState("");
  const [selectedTagIds, setSelectedTagIds] = useState<string[]>([]);
  const [tagMatch, setTagMatch] = useState<"any" | "all">("any");
  const [createdFrom, setCreatedFrom] = useState("");
  const [createdTo, setCreatedTo] = useState("");
  const [sort, setSort] = useState("updated_at");
  const [order, setOrder] = useState<"asc" | "desc">("desc");
  const [viewMode, setViewMode] = useState<"list" | "cards">("list");
  const [pageSize, setPageSize] = useState(20);
  const [offset, setOffset] = useState(0);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [deleteIds, setDeleteIds] = useState<string[] | null>(null);
  const [deleteMode, setDeleteMode] = useState<"single" | "batch">("single");
  const [creating, setCreating] = useState(false);
  const [metaOpen, setMetaOpen] = useState(false);

  const params: ArticleListParams = useMemo(
    () => ({
      q: q || undefined,
      status: status || undefined,
      category_id: categoryId || undefined,
      tag_ids: selectedTagIds.length ? selectedTagIds : undefined,
      tag_match: selectedTagIds.length > 1 ? tagMatch : undefined,
      created_from: createdFrom || undefined,
      created_to: createdTo || undefined,
      sort,
      order,
      limit: pageSize,
      offset,
    }),
    [
      q,
      status,
      categoryId,
      selectedTagIds,
      tagMatch,
      createdFrom,
      createdTo,
      sort,
      order,
      pageSize,
      offset,
    ],
  );

  const paramsKey = JSON.stringify(params);

  const articles = useQuery({
    queryKey: ["articles", params],
    queryFn: () => api.listArticles(params),
  });
  const categories = useQuery({
    queryKey: ["article-categories"],
    queryFn: api.listArticleCategories,
  });
  const tags = useQuery({
    queryKey: ["article-tags"],
    queryFn: api.listArticleTags,
  });

  useEffect(() => {
    setSelectedIds([]);
  }, [paramsKey]);

  useEffect(() => {
    if (!q && sort === "relevance") setSort("updated_at");
  }, [q, sort]);

  const createMutation = useMutation({
    mutationFn: () =>
      api.createArticle({ title: `未命名文章 ${new Date().toLocaleString("zh-CN")}` }),
    onSuccess: (article) => {
      queryClient.invalidateQueries({ queryKey: ["articles"] });
      navigate(`/articles/${article.id}`);
    },
    onSettled: () => setCreating(false),
  });

  const archiveMutation = useMutation({
    mutationFn: (ids: string[]) => api.batchArchiveArticles(ids),
    onSuccess: (res) => {
      setSelectedIds([]);
      queryClient.invalidateQueries({ queryKey: ["articles"] });
      queryClient.invalidateQueries({ queryKey: ["article-categories"] });
      pushToast({
        tone: "success",
        title: `已归档 ${res.updated ?? 0} 篇文章`,
      });
    },
    onError: (err) => pushToast({ tone: "danger", title: "批量归档失败", description: err.message }),
  });

  const deleteMutation = useMutation({
    mutationFn: async (ids: string[]): Promise<void> => {
      if (deleteMode === "single" && ids.length === 1) {
        await api.deleteArticle(ids[0]);
      } else {
        await api.batchDeleteArticles(ids, true);
      }
    },
    onSuccess: (_res, ids) => {
      setSelectedIds([]);
      setDeleteIds(null);
      setDeleteMode("single");
      queryClient.invalidateQueries({ queryKey: ["articles"] });
      queryClient.invalidateQueries({ queryKey: ["article-categories"] });
      queryClient.invalidateQueries({ queryKey: ["article-tags"] });
      pushToast({
        tone: "success",
        title: ids.length === 1 ? "文章已删除" : `已删除 ${ids.length} 篇文章`,
      });
      if (ids.length === 1 && (articles.data?.items.length ?? 0) === 1 && offset > 0) {
        setOffset(Math.max(0, offset - pageSize));
      }
    },
    onError: (err) => pushToast({ tone: "danger", title: "删除失败", description: err.message }),
  });

  const exportMutation = useMutation({
    mutationFn: (ids: string[]) => api.batchExportArticles(ids, "markdown"),
    onSuccess: (res) => {
      if (res.count === 0) {
        pushToast({ tone: "warning", title: "没有可导出的文章" });
        return;
      }
      downloadTextFile(res.filename, res.content, "text/markdown;charset=utf-8");
      pushToast({ tone: "success", title: `已导出 ${res.count} 篇文章` });
    },
    onError: (err) => pushToast({ tone: "danger", title: "批量导出失败", description: err.message }),
  });

  const items: ArticleListItem[] = articles.data?.items ?? [];
  const total = articles.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const currentPage = Math.floor(offset / pageSize) + 1;
  const pageIds = items.map((a) => a.id);
  const allPageSelected = pageIds.length > 0 && pageIds.every((id) => selectedIds.includes(id));

  const hasFilters = Boolean(
    q || status || categoryId || selectedTagIds.length || createdFrom || createdTo,
  );

  const resetFilters = () => {
    setSearchInput("");
    setQ("");
    setStatus("");
    setCategoryId("");
    setSelectedTagIds([]);
    setTagMatch("any");
    setCreatedFrom("");
    setCreatedTo("");
    setSort("updated_at");
    setOrder("desc");
    setOffset(0);
  };

  const toggleTag = (tagId: string) => {
    setOffset(0);
    setSelectedTagIds((prev) =>
      prev.includes(tagId) ? prev.filter((id) => id !== tagId) : [...prev, tagId],
    );
  };

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id],
    );
  };

  const toggleSelectAllPage = () => {
    if (allPageSelected) {
      setSelectedIds((prev) => prev.filter((id) => !pageIds.includes(id)));
    } else {
      setSelectedIds((prev) => Array.from(new Set([...prev, ...pageIds])));
    }
  };

  const doSearch = () => {
    setQ(searchInput.trim());
    setOffset(0);
  };

  const renderMetaChips = (article: ArticleListItem) => (
    <div className="mt-1 flex flex-wrap items-center gap-1">
      {article.category_name && (
        <span className="rounded bg-primary/[0.06] px-1.5 py-0.5 text-[10.5px] font-medium text-primary">
          {article.category_name}
        </span>
      )}
      {article.article_type && (
        <span className="rounded bg-muted-bg px-1.5 py-0.5 text-[10.5px] text-muted">
          {TYPE_LABELS[article.article_type] ?? article.article_type}
        </span>
      )}
      {article.creation_source && (
        <span className="rounded bg-muted-bg px-1.5 py-0.5 text-[10.5px] text-muted">
          {SOURCE_LABELS[article.creation_source] ?? article.creation_source}
        </span>
      )}
      {article.publish_platform && (
        <span className="rounded bg-muted-bg px-1.5 py-0.5 text-[10.5px] text-muted">
          平台：{PLATFORM_LABELS[article.publish_platform] ?? article.publish_platform}
        </span>
      )}
      {article.tags.map((tag) => (
        <span
          key={tag}
          className="rounded border border-border px-1.5 py-0.5 text-[10.5px] text-slate-600"
        >
          #{tag}
        </span>
      ))}
    </div>
  );

  return (
    <div className="mx-auto max-w-6xl p-6">
      <div className="mb-4 flex items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold">文章管理</h1>
          <p className="mt-0.5 text-xs text-muted">
            内容资产中心：分类 / 标签 / 平台 / 来源链路，服务端分页与批量管理
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="outline" onClick={() => setMetaOpen(true)}>
            <Settings2 size={14} /> 分类与标签
          </Button>
          <Link to="/studio">
            <Button variant="outline">
              <WandSparkles size={14} /> AI 创作中心
            </Button>
          </Link>
          <Button
            disabled={creating}
            onClick={() => {
              setCreating(true);
              createMutation.mutate();
            }}
          >
            <Plus size={14} /> 新建空白文章
          </Button>
        </div>
      </div>

      <div className="flex gap-4">
        <aside className="hidden w-44 shrink-0 md:block">
          <Card>
            <CardContent className="p-2">
              <div className="px-2 py-1.5 text-[11px] font-semibold uppercase tracking-wide text-muted">
                分类导航
              </div>
              <button
                type="button"
                onClick={() => {
                  setCategoryId("");
                  setOffset(0);
                }}
                className={cn(
                  "flex w-full cursor-pointer items-center justify-between rounded-md px-2 py-1.5 text-left text-[13px] transition-colors",
                  !categoryId
                    ? "bg-primary/10 font-medium text-primary"
                    : "text-foreground hover:bg-muted-bg",
                )}
              >
                <span>全部文章</span>
                {!hasFilters && total > 0 && (
                  <span className="text-[11px] text-muted">{total}</span>
                )}
              </button>
              <div className="mt-0.5 space-y-0.5">
                {categories.data?.map((cat) => (
                  <button
                    key={cat.id}
                    type="button"
                    onClick={() => {
                      setCategoryId(cat.id);
                      setOffset(0);
                    }}
                    className={cn(
                      "flex w-full cursor-pointer items-center justify-between gap-1 rounded-md px-2 py-1.5 text-left text-[13px] transition-colors",
                      categoryId === cat.id
                        ? "bg-primary/10 font-medium text-primary"
                        : "text-foreground hover:bg-muted-bg",
                    )}
                  >
                    <span className="truncate">
                      {cat.color && (
                        <span
                          className="mr-1.5 inline-block h-2 w-2 rounded-full align-middle"
                          style={{ backgroundColor: cat.color }}
                        />
                      )}
                      {cat.name}
                    </span>
                    <span className="shrink-0 text-[11px] text-muted">{cat.article_count}</span>
                  </button>
                ))}
                {categories.data && categories.data.length === 0 && (
                  <div className="px-2 py-2 text-[11px] text-muted">暂无分类</div>
                )}
              </div>
            </CardContent>
          </Card>
        </aside>

        <div className="min-w-0 flex-1">
          <Card className="mb-3">
            <CardContent className="space-y-2.5 p-3">
              <div className="flex flex-wrap items-center gap-2">
                <div className="flex min-w-[200px] flex-1 gap-1.5">
                  <Input
                    placeholder="全文搜索标题 / 正文 / 标签（FTS5）"
                    value={searchInput}
                    onChange={(e) => setSearchInput(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && doSearch()}
                  />
                  <Button variant="outline" onClick={doSearch}>
                    <Search size={14} /> 搜索
                  </Button>
                  {q && (
                    <Button
                      variant="ghost"
                      onClick={() => {
                        setSearchInput("");
                        setQ("");
                        setOffset(0);
                      }}
                    >
                      清除
                    </Button>
                  )}
                </div>
                <Select
                  className="w-32"
                  value={status}
                  onChange={(e) => {
                    setStatus(e.target.value);
                    setOffset(0);
                  }}
                  aria-label="按状态筛选"
                >
                  <option value="">全部状态</option>
                  {STATUS_OPTIONS.map((key) => (
                    <option key={key} value={key}>
                      {STATUS_META[key]?.label ?? key}
                    </option>
                  ))}
                </Select>
                <Select
                  className="w-32"
                  value={sort}
                  onChange={(e) => {
                    setSort(e.target.value);
                    setOffset(0);
                  }}
                  aria-label="排序字段"
                >
                  <option value="updated_at">按更新时间</option>
                  <option value="created_at">按创建时间</option>
                  <option value="last_published_at">按最近发布</option>
                  <option value="title">按标题</option>
                  <option value="status">按状态</option>
                  {q && <option value="relevance">按相关度</option>}
                </Select>
                <Button
                  variant="outline"
                  size="sm"
                  title={order === "desc" ? "当前降序，点击切换升序" : "当前升序，点击切换降序"}
                  onClick={() => {
                    setOrder((prev) => (prev === "desc" ? "asc" : "desc"));
                    setOffset(0);
                  }}
                >
                  {order === "desc" ? "降序 ↓" : "升序 ↑"}
                </Button>
                <div className="flex rounded-md border border-border p-0.5">
                  <Button
                    variant={viewMode === "list" ? "subtle" : "ghost"}
                    size="icon"
                    aria-label="列表视图"
                    title="列表视图"
                    onClick={() => setViewMode("list")}
                  >
                    <List size={14} />
                  </Button>
                  <Button
                    variant={viewMode === "cards" ? "subtle" : "ghost"}
                    size="icon"
                    aria-label="卡片视图"
                    title="卡片视图"
                    onClick={() => setViewMode("cards")}
                  >
                    <LayoutGrid size={14} />
                  </Button>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[11px] text-muted">快速视图：</span>
                {(
                  [
                    { key: "edited", label: "最近编辑" },
                    { key: "published", label: "最近发布" },
                  ] as const
                ).map((quick) => {
                  const active =
                    quick.key === "edited"
                      ? sort === "updated_at" && order === "desc"
                      : sort === "last_published_at" && order === "desc";
                  return (
                    <button
                      key={quick.key}
                      type="button"
                      onClick={() => {
                        if (quick.key === "edited") {
                          setSort("updated_at");
                          setOrder("desc");
                        } else {
                          setSort("last_published_at");
                          setOrder("desc");
                        }
                        setOffset(0);
                      }}
                      className={cn(
                        "cursor-pointer rounded-full border px-2.5 py-0.5 text-[11.5px] transition-colors",
                        active
                          ? "border-primary/40 bg-primary/10 font-medium text-primary"
                          : "border-border text-muted hover:bg-muted-bg hover:text-foreground",
                      )}
                    >
                      {quick.label}
                    </button>
                  );
                })}
                <span className="ml-2 text-[11px] text-muted">创建时间：</span>
                <Input
                  type="date"
                  aria-label="创建时间起"
                  className="h-7 w-36"
                  value={createdFrom}
                  onChange={(e) => {
                    setCreatedFrom(e.target.value);
                    setOffset(0);
                  }}
                />
                <span className="text-[11px] text-muted">至</span>
                <Input
                  type="date"
                  aria-label="创建时间止"
                  className="h-7 w-36"
                  value={createdTo}
                  onChange={(e) => {
                    setCreatedTo(e.target.value);
                    setOffset(0);
                  }}
                />
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[11px] text-muted">标签筛选：</span>
                {tags.data?.map((tag) => {
                  const active = selectedTagIds.includes(tag.id);
                  return (
                    <button
                      key={tag.id}
                      type="button"
                      onClick={() => toggleTag(tag.id)}
                      className={cn(
                        "cursor-pointer rounded-full border px-2 py-0.5 text-[11.5px] transition-colors",
                        active
                          ? "border-primary bg-primary text-white"
                          : "border-border bg-white text-slate-600 hover:border-primary/40 hover:text-primary",
                      )}
                    >
                      {tag.name}
                      <span className={cn("ml-1 text-[10px]", active ? "text-white/80" : "text-muted")}>
                        {tag.article_count}
                      </span>
                    </button>
                  );
                })}
                {tags.data && tags.data.length === 0 && (
                  <span className="text-[11px] text-muted">暂无标签，可在「分类与标签」中创建</span>
                )}
                {selectedTagIds.length > 1 && (
                  <Select
                    className="ml-1 h-7 w-28 text-[11.5px]"
                    aria-label="多标签匹配方式"
                    value={tagMatch}
                    onChange={(e) => {
                      setTagMatch(e.target.value as "any" | "all");
                      setOffset(0);
                    }}
                  >
                    <option value="any">匹配任意标签</option>
                    <option value="all">同时包含全部</option>
                  </Select>
                )}
                {hasFilters && (
                  <Button variant="ghost" size="sm" onClick={resetFilters}>
                    清空筛选
                  </Button>
                )}
              </div>
            </CardContent>
          </Card>

          {selectedIds.length > 0 && (
            <div className="mb-3 flex flex-wrap items-center gap-2 rounded-lg border border-primary/25 bg-primary/[0.04] px-3 py-2 text-[12.5px]">
              <span className="font-medium text-primary">已选择 {selectedIds.length} 篇</span>
              <Button
                variant="outline"
                size="sm"
                disabled={archiveMutation.isPending}
                onClick={() => archiveMutation.mutate(selectedIds)}
              >
                <Archive size={13} /> 批量归档
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={exportMutation.isPending}
                onClick={() => exportMutation.mutate(selectedIds)}
              >
                <Download size={13} /> 批量导出
              </Button>
              <Button
                variant="danger"
                size="sm"
                onClick={() => {
                  setDeleteMode("batch");
                  setDeleteIds(selectedIds);
                }}
              >
                <Trash2 size={13} /> 批量删除
              </Button>
              <Button variant="ghost" size="sm" onClick={() => setSelectedIds([])}>
                取消选择
              </Button>
            </div>
          )}

          {articles.isPending ? (
            <div className="flex justify-center py-16">
              <Spinner />
            </div>
          ) : items.length > 0 ? (
            viewMode === "list" ? (
              <Card className="overflow-hidden">
                <CardContent className="p-0">
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[860px] border-collapse text-sm">
                      <thead>
                        <tr className="border-b border-border bg-slate-50 text-left text-xs text-slate-600">
                          <th className="w-px px-3 py-2.5">
                            <Checkbox
                              aria-label="选择当前页全部文章"
                              checked={allPageSelected}
                              onChange={toggleSelectAllPage}
                            />
                          </th>
                          <th className="px-3 py-2.5 font-semibold">标题 / 分类 / 标签</th>
                          <th className="w-px whitespace-nowrap px-3 py-2.5 font-semibold">状态</th>
                          <th className="w-px whitespace-nowrap px-3 py-2.5 font-semibold">版本</th>
                          <th className="w-px whitespace-nowrap px-3 py-2.5 font-semibold">最近编辑</th>
                          <th className="w-px whitespace-nowrap px-3 py-2.5 font-semibold">最近发布</th>
                          <th className="w-px px-3 py-2.5" />
                        </tr>
                      </thead>
                      <tbody>
                        {items.map((article) => {
                          const meta = statusMeta(article.status);
                          const checked = selectedIds.includes(article.id);
                          return (
                            <tr
                              key={article.id}
                              className={cn(
                                "border-b border-border last:border-0 hover:bg-slate-50/80",
                                checked && "bg-primary/[0.03]",
                              )}
                            >
                              <td className="w-px px-3 py-3 align-top">
                                <Checkbox
                                  aria-label={`选择文章 ${article.title}`}
                                  checked={checked}
                                  onChange={() => toggleSelect(article.id)}
                                />
                              </td>
                              <td className="w-full px-3 py-3 align-top">
                                <Link
                                  to={`/articles/${article.id}`}
                                  title={article.title}
                                  className="line-clamp-2 break-words text-[14px] font-medium leading-snug text-foreground transition-colors hover:text-primary hover:underline"
                                >
                                  {article.title}
                                </Link>
                                {renderMetaChips(article)}
                              </td>
                              <td className="w-px whitespace-nowrap px-3 py-3 align-top">
                                <Badge tone={meta.tone} className={meta.className}>
                                  {meta.label}
                                </Badge>
                              </td>
                              <td className="w-px whitespace-nowrap px-3 py-3 align-top tabular-nums text-slate-600">
                                v{article.current_version_no}
                              </td>
                              <td className="w-px whitespace-nowrap px-3 py-3 align-top tabular-nums text-slate-600">
                                {formatTime(article.updated_at)}
                              </td>
                              <td className="w-px whitespace-nowrap px-3 py-3 align-top tabular-nums text-slate-600">
                                {article.last_published_at
                                  ? formatTime(article.last_published_at)
                                  : "-"}
                              </td>
                              <td className="w-px whitespace-nowrap px-3 py-3 align-top">
                                <div className="flex items-center justify-end gap-1">
                                  <Link to={`/publish?article_id=${article.id}`}>
                                    <Button
                                      variant="ghost"
                                      size="icon"
                                      aria-label="前往发布中心"
                                      title="前往发布中心"
                                    >
                                      <Send size={13} className="text-muted" />
                                    </Button>
                                  </Link>
                                  <Button
                                    variant="ghost"
                                    size="icon"
                                    aria-label="删除文章"
                                    onClick={() => {
                                      setDeleteMode("single");
                                      setDeleteIds([article.id]);
                                    }}
                                  >
                                    <Trash2 size={14} className="text-danger" />
                                  </Button>
                                </div>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </CardContent>
              </Card>
            ) : (
              <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
                {items.map((article) => {
                  const meta = statusMeta(article.status);
                  const checked = selectedIds.includes(article.id);
                  return (
                    <Card
                      key={article.id}
                      className={cn("transition-shadow hover:shadow-md", checked && "border-primary/40")}
                    >
                      <CardContent className="p-3">
                        <div className="flex items-start gap-2">
                          <Checkbox
                            aria-label={`选择文章 ${article.title}`}
                            checked={checked}
                            onChange={() => toggleSelect(article.id)}
                            className="mt-0.5"
                          />
                          <div className="min-w-0 flex-1">
                            <Link
                              to={`/articles/${article.id}`}
                              className="line-clamp-2 text-[14px] font-medium leading-snug hover:text-primary hover:underline"
                            >
                              {article.title}
                            </Link>
                            {renderMetaChips(article)}
                          </div>
                        </div>
                        <div className="mt-3 flex items-center justify-between text-[11px] text-muted">
                          <Badge tone={meta.tone} className={meta.className}>
                            {meta.label}
                          </Badge>
                          <span className="tabular-nums">v{article.current_version_no}</span>
                        </div>
                        <div className="mt-2 space-y-0.5 text-[11px] text-muted">
                          <div>编辑：{formatTime(article.updated_at)}</div>
                          <div>发布：{article.last_published_at ? formatTime(article.last_published_at) : "-"}</div>
                        </div>
                        <div className="mt-2.5 flex justify-end gap-1">
                          <Link to={`/publish?article_id=${article.id}`}>
                            <Button variant="outline" size="sm">
                              <Send size={12} /> 发布
                            </Button>
                          </Link>
                          <Button
                            variant="ghost"
                            size="icon"
                            aria-label="删除文章"
                            onClick={() => {
                              setDeleteMode("single");
                              setDeleteIds([article.id]);
                            }}
                          >
                            <Trash2 size={14} className="text-danger" />
                          </Button>
                        </div>
                      </CardContent>
                    </Card>
                  );
                })}
              </div>
            )
          ) : (
            <div>
              <EmptyState
                title={hasFilters ? "没有匹配的文章" : "还没有文章"}
                hint={hasFilters ? "调整筛选条件或清空筛选后重试" : "点击右上角「新建空白文章」开始创作"}
              />
              {hasFilters && (
                <div className="flex justify-center">
                  <Button variant="outline" onClick={resetFilters}>
                    清空筛选
                  </Button>
                </div>
              )}
            </div>
          )}

          <div className="mt-4 flex flex-wrap items-center justify-between gap-2 text-[12px] text-muted">
            <div>
              共 {total} 篇{total > 0 ? ` · 第 ${currentPage} / ${totalPages} 页` : ""}
            </div>
            <div className="flex items-center gap-2">
              <Select
                className="h-7 w-24 text-[12px]"
                aria-label="每页数量"
                value={String(pageSize)}
                onChange={(e) => {
                  setPageSize(Number(e.target.value));
                  setOffset(0);
                }}
              >
                <option value="10">10 / 页</option>
                <option value="20">20 / 页</option>
                <option value="50">50 / 页</option>
              </Select>
              <Button
                variant="outline"
                size="sm"
                disabled={offset <= 0}
                onClick={() => setOffset(Math.max(0, offset - pageSize))}
              >
                <ChevronLeft size={13} /> 上一页
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={offset + pageSize >= total}
                onClick={() => setOffset(offset + pageSize)}
              >
                下一页 <ChevronRight size={13} />
              </Button>
            </div>
          </div>
        </div>
      </div>

      <ConfirmDialog
        open={deleteIds !== null}
        onClose={() => setDeleteIds(null)}
        onConfirm={() => deleteIds && deleteMutation.mutate(deleteIds)}
        title={deleteMode === "batch" ? `批量删除 ${deleteIds?.length ?? 0} 篇文章` : "删除文章"}
        message={
          deleteMode === "batch"
            ? "将删除所选文章及其版本、标签关联与发布状态（发布历史保留）。此操作不可撤销，确定删除？"
            : "文章及其版本将一并删除，已下载的素材文件会保留。确定删除？"
        }
        confirmLabel={deleteMode === "batch" ? "确认批量删除" : "删除"}
      />

      <MetaManagerDialog open={metaOpen} onClose={() => setMetaOpen(false)} />
    </div>
  );
}
