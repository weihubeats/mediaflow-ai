import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bookmark,
  ChevronDown,
  ChevronRight,
  Eye,
  EyeOff,
  Flame,
  FolderOpen,
  Languages,
  Loader2,
  Radar,
  RefreshCw,
  Settings2,
  Sparkles,
  Tag,
  WandSparkles,
} from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { Button } from "@/components/ui/Button";
import { Badge, Card, CardContent, EmptyState, Spinner } from "@/components/ui/Card";
import { Dialog } from "@/components/ui/Dialog";
import { api, ApiError } from "@/lib/api";
import type { SourceInfo, TaskItem, TopicItem } from "@/lib/types";
import { formatTime } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

const VIEWS = [
  { id: "today", label: "今日热点" },
  { id: "github", label: "GitHub 热榜" },
  { id: "news", label: "技术资讯" },
  { id: "ai", label: "AI 话题" },
  { id: "saved", label: "我的选题" },
  { id: "created", label: "已生成文章" },
] as const;

const CATEGORIES = [
  { id: "", label: "全部分类" },
  { id: "ai", label: "AI" },
  { id: "opensource", label: "开源项目" },
  { id: "devtools", label: "开发者工具" },
  { id: "language", label: "编程语言" },
  { id: "database", label: "数据库" },
  { id: "cloudnative", label: "云原生" },
  { id: "tech_macro", label: "宏观科技" },
  { id: "other", label: "其他" },
];

const CATEGORY_LABELS: Record<string, string> = Object.fromEntries(
  CATEGORIES.filter((item) => item.id).map((item) => [item.id, item.label]),
);

const STATUS_LABELS: Record<string, string> = {
  saved: "我的选题",
  ignored: "已忽略",
  created: "已创作",
};

type ViewId = (typeof VIEWS)[number]["id"];

function categoryLabel(category: string): string {
  return CATEGORY_LABELS[category] ?? category;
}

function formatHotScore(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return "0";
  return value >= 10 ? value.toFixed(0) : value.toFixed(1);
}

function collectSummary(task: TaskItem): string {
  const results = (task.result?.results ?? []) as Array<{
    source?: string;
    fetched?: number;
    inserted?: number;
    errors?: string[];
  }>;
  if (results.length) {
    return results
      .map((item) => {
        const inserted = item.inserted ?? 0;
        const fetched = item.fetched ?? 0;
        return `${item.source ?? "来源"} +${inserted}/${fetched}`;
      })
      .join(" · ");
  }
  if (task.result?.source_id) return `已采集素材 ${task.result.source_id}`;
  if (task.result?.content_chars !== undefined) return `原文 ${task.result.content_chars} 字`;
  const zh = task.result?.summary_zh as { updated?: number } | undefined;
  if (zh?.updated) return `中文简介 +${zh.updated}`;
  return task.last_error || task.progress_message || "查看详情";
}

export function TrendingPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);
  const [view, setView] = useState<ViewId>("today");
  const [category, setCategory] = useState("");
  const [customCategory, setCustomCategory] = useState("");
  const [logTaskId, setLogTaskId] = useState<string | null>(null);
  const [logsOpen, setLogsOpen] = useState(false);
  const [collectingSource, setCollectingSource] = useState<string | null>(null);
  const [exploringTopicId, setExploringTopicId] = useState<string | null>(null);
  const [summarizingTopicId, setSummarizingTopicId] = useState<string | null>(null);
  const [enablingSource, setEnablingSource] = useState<string | null>(null);
  const [analysisTopic, setAnalysisTopic] = useState<TopicItem | null>(null);
  const [categoryTopic, setCategoryTopic] = useState<TopicItem | null>(null);
  const [categoryDraft, setCategoryDraft] = useState("");

  const sources = useQuery({ queryKey: ["trending", "sources"], queryFn: api.trendingSources });
  const topics = useQuery({
    queryKey: ["trending", { view, category }],
    queryFn: () =>
      api.listTrending({
        view,
        category: category || undefined,
        limit: 80,
      }),
    refetchInterval: 10_000,
  });
  const tasks = useQuery({
    queryKey: ["tasks", { type: "trending" }],
    queryFn: async () => {
      const page = await api.listTasks({ limit: 12 });
      return { ...page, items: page.items.filter((item) => item.type.startsWith("trending_")) };
    },
    refetchInterval: 10_000,
  });
  const logs = useQuery({
    queryKey: ["task-logs", logTaskId],
    queryFn: () => api.getTaskLogs(logTaskId || ""),
    enabled: Boolean(logTaskId) && logsOpen,
  });

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["trending"] });
    queryClient.invalidateQueries({ queryKey: ["tasks"] });
  };

  const collectMutation = useMutation({
    mutationFn: (source?: string) => api.trendingCollect(source),
    onSuccess: async (task, source) => {
      setLogTaskId(task.id);
      setCollectingSource(source ?? "全部来源");
      pushToast({ tone: "info", title: source ? `开始采集 ${sourceLabel(source)}` : "开始刷新全部来源" });
      try {
        const finished = await api.waitTask(task.id, { timeoutMs: 200_000, intervalMs: 1200 });
        refresh();
        if (finished.status === "SUCCESS") {
          const results = (finished.result?.results ?? []) as Array<{ inserted?: number }>;
          const inserted = results.reduce((sum, item) => sum + (item.inserted ?? 0), 0);
          const errors = (finished.result?.errors ?? []) as string[];
          pushToast({
            tone: errors.length ? "info" : "success",
            title: "采集完成",
            description: errors.length
              ? `新增 ${inserted} 条，${errors.length} 个来源失败（见采集日志）`
              : `新增 ${inserted} 条`,
          });
        } else {
          pushToast({
            tone: "danger",
            title: "采集失败",
            description: finished.last_error ?? finished.status,
          });
          setLogsOpen(true);
        }
      } finally {
        setCollectingSource(null);
      }
    },
    onError: (error) =>
      pushToast({ tone: "danger", title: "提交失败", description: (error as ApiError).message }),
  });

  const enableSourceMutation = useMutation({
    mutationFn: async (source: SourceInfo) => {
      const all = await api.getSettings();
      const current = (all.trending && typeof all.trending === "object" ? all.trending : {}) as Record<
        string,
        unknown
      >;
      const existing = Array.isArray(current.sources)
        ? current.sources.filter((item): item is string => typeof item === "string")
        : [];
      return api.updateSettings("trending", {
        sources: existing.includes(source.name) ? existing : [...existing, source.name],
      });
    },
    onSuccess: (_data, source) => {
      refresh();
      pushToast({ tone: "success", title: `已启用 ${source.label}`, description: "现在可以点击该来源开始采集" });
    },
    onError: (error) =>
      pushToast({ tone: "danger", title: "启用来源失败", description: (error as ApiError).message }),
  });

  const exploreMutation = useMutation({
    mutationFn: (topic: TopicItem) => api.exploreTrending(topic.id),
    onSuccess: async (task, topic) => {
      setLogTaskId(task.id);
      setExploringTopicId(topic.id);
      pushToast({ tone: "info", title: "正在单独采集该热点原文" });
      try {
        const finished = await api.waitTask(task.id, { timeoutMs: 240_000, intervalMs: 1000 });
        refresh();
        if (finished.status === "SUCCESS") {
          const chars = Number(finished.result?.content_chars ?? 0);
          pushToast({
            tone: "success",
            title: "原文已存入素材",
            description: chars > 0 ? `共 ${chars} 字，可在素材中心查看` : undefined,
          });
        } else {
          pushToast({
            tone: "danger",
            title: "单独采集失败",
            description: finished.last_error ?? finished.status,
          });
          setLogsOpen(true);
        }
      } finally {
        setExploringTopicId(null);
      }
    },
    onError: (error) =>
      pushToast({ tone: "danger", title: "提交失败", description: (error as ApiError).message }),
  });

  const summarizeMutation = useMutation({
    mutationFn: (topicIds?: string[]) => api.summarizeTrending(topicIds),
    onSuccess: async (task, topicIds) => {
      setLogTaskId(task.id);
      setSummarizingTopicId(topicIds?.length === 1 ? topicIds[0] : null);
      try {
        const finished = await api.waitTask(task.id, { timeoutMs: 180_000, intervalMs: 1000 });
        refresh();
        const updated = Number(finished.result?.updated ?? 0);
        const failed = Number(finished.result?.failed ?? 0);
        pushToast({
          tone: finished.status === "SUCCESS" ? "success" : "danger",
          title: finished.status === "SUCCESS" ? "中文简介已更新" : "中文简介生成失败",
          description:
            finished.status === "SUCCESS"
              ? `更新 ${updated} 条${failed ? `，${failed} 条失败` : ""}`
              : finished.last_error ?? finished.status,
        });
      } finally {
        setSummarizingTopicId(null);
      }
    },
    onError: (error) =>
      pushToast({ tone: "danger", title: "提交失败", description: (error as ApiError).message }),
  });

  const statusMutation = useMutation({
    mutationFn: (input: { topic: TopicItem; status: string; category?: string }) =>
      api.setTrendingStatus(input.topic.id, input.status, input.category),
    onSuccess: (topic, input) => {
      refresh();
      const label = input.category
        ? `分类已改为「${categoryLabel(topic.category)}」`
        : topic.status === "saved"
          ? "已收入我的选题"
          : topic.status === "ignored"
            ? "已忽略"
            : topic.status === "created"
              ? "已标记为已创作"
              : "状态已更新";
      pushToast({ tone: "success", title: label });
      if (input.category !== undefined) setCategoryTopic(null);
    },
  });

  const analyzeMutation = useMutation({
    mutationFn: (topic: TopicItem) => api.analyzeTrending(topic.id),
    onSuccess: async (task) => {
      setLogTaskId(task.id);
      const finished = await api.waitTask(task.id, { timeoutMs: 90_000, intervalMs: 800 });
      refresh();
      pushToast({
        tone: finished.status === "SUCCESS" ? "success" : "danger",
        title: finished.status === "SUCCESS" ? "AI 分析完成" : "AI 分析失败",
        description: finished.status === "SUCCESS" ? "推断内容已和来源原文分开" : finished.last_error ?? "",
      });
    },
  });

  const composeMutation = useMutation({
    mutationFn: (topic: TopicItem) => api.composeTrending(topic.id),
    onSuccess: async (task) => {
      setLogTaskId(task.id);
      pushToast({ tone: "info", title: "正在采集原文并生成文章" });
      const finished = await api.waitTask(task.id, { timeoutMs: 240_000, intervalMs: 1200 });
      refresh();
      if (finished.status === "SUCCESS") {
        const runId = String(finished.result?.job_id ?? finished.result?.run_id ?? "");
        pushToast({ tone: "success", title: "文章已生成" });
        if (runId) navigate(`/studio/runs/${runId}`);
      } else {
        pushToast({
          tone: "danger",
          title: "没能生成文章",
          description: finished.last_error ?? finished.status,
        });
      }
    },
  });

  const sourceLabel = (name: string) => sources.data?.find((item) => item.name === name)?.label ?? name;
  const enabledSources = sources.data?.filter((item) => item.enabled) ?? [];
  const viewSuggestedSource = view === "github" ? "github" : undefined;
  const viewSuggestedSourceInfo = sources.data?.find((item) => item.name === viewSuggestedSource);

  const openCategoryDialog = (topic: TopicItem) => {
    setCategoryTopic(topic);
    setCategoryDraft(topic.category || "other");
  };

  const inference = analysisTopic?.ai_analysis?.inference;
  const origin = analysisTopic?.ai_analysis?.origin as Record<string, unknown> | undefined;

  return (
    <div className="mx-auto max-w-5xl p-6">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold">热点探索</h1>
          <p className="mt-0.5 text-xs text-muted">
            采集社区热点并自动翻译/归纳为中文简介，区分来源事实和 AI 推断。每条热点可单独采集原文进素材中心。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {Boolean(topics.data?.items.length) && (
            <Button
              variant="outline"
              onClick={() => summarizeMutation.mutate(undefined)}
              disabled={Boolean(summarizingTopicId)}
              title="为还没有中文简介的热点批量生成 AI 中文简介"
            >
              <Languages size={14} /> 补全中文简介
            </Button>
          )}
          <Button
            onClick={() => collectMutation.mutate(undefined)}
            disabled={collectMutation.isPending}
          >
            <RefreshCw size={14} className={collectMutation.isPending ? "animate-spin" : undefined} />
            {collectMutation.isPending ? "采集中…" : "刷新全部来源"}
          </Button>
        </div>
      </div>

      {collectingSource && (
        <div className="mb-3 flex items-center gap-2 rounded-lg border border-info/30 bg-info-bg px-3 py-2 text-xs text-info">
          <Loader2 size={14} className="animate-spin" />
          正在采集 {collectingSource === "全部来源" ? "全部已启用来源" : sourceLabel(collectingSource)}…
        </div>
      )}

      <Card className="mb-4">
        <CardContent className="space-y-3 py-3.5">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="mr-1 w-14 shrink-0 text-[11px] font-semibold text-muted">视图</span>
            {VIEWS.map((item) => (
              <Button
                key={item.id}
                size="sm"
                variant={view === item.id ? "default" : "ghost"}
                onClick={() => setView(item.id)}
              >
                {item.label}
              </Button>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-1.5 border-t border-border/60 pt-3">
            <span className="mr-1 w-14 shrink-0 text-[11px] font-semibold text-muted">分类</span>
            {CATEGORIES.map((item) => (
              <Button
                key={item.id || "all"}
                size="sm"
                variant={category === item.id ? "subtle" : "ghost"}
                onClick={() => setCategory(item.id)}
              >
                {item.label}
              </Button>
            ))}
            <input
              value={customCategory}
              placeholder="自定义分类，回车筛选"
              className="h-7 w-40 rounded-md border border-border bg-white px-2 text-xs"
              onChange={(event) => setCustomCategory(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && customCategory.trim()) setCategory(customCategory.trim());
              }}
            />
            {category && !CATEGORIES.some((item) => item.id === category) && (
              <Button size="sm" variant="ghost" onClick={() => setCategory("")}>
                清除自定义分类
              </Button>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-1.5 border-t border-border/60 pt-3">
            <span className="mr-1 w-14 shrink-0 text-[11px] font-semibold text-muted">来源</span>
            {sources.data?.map((source) =>
              source.enabled ? (
                <Button
                  key={source.name}
                  size="sm"
                  variant="outline"
                  disabled={collectMutation.isPending}
                  onClick={() => collectMutation.mutate(source.name)}
                  title="单独刷新这个来源"
                  className="gap-1.5"
                >
                  <span className="h-1.5 w-1.5 rounded-full bg-success" />
                  {source.label}
                </Button>
              ) : source.configurable ? (
                <Link
                  key={source.name}
                  to="/settings"
                  className="inline-flex h-7 items-center gap-1 rounded-md border border-dashed border-border px-2 text-xs text-muted hover:bg-muted-bg hover:text-foreground"
                  title="需要先到设置里配置"
                >
                  {source.label}
                  <Settings2 size={11} />
                </Link>
              ) : (
                <Button
                  key={source.name}
                  size="sm"
                  variant="ghost"
                  disabled={enablingSource === source.name || enableSourceMutation.isPending}
                  onClick={() => {
                    setEnablingSource(source.name);
                    enableSourceMutation.mutate(source);
                  }}
                  title="点击启用该来源"
                  className="border border-dashed border-border text-muted"
                >
                  {enablingSource === source.name ? (
                    <Loader2 size={11} className="animate-spin" />
                  ) : (
                    <span className="h-1.5 w-1.5 rounded-full bg-muted" />
                  )}
                  {source.label} · 启用
                </Button>
              ),
            )}
            <Link to="/settings" className="ml-auto text-[11px] text-muted hover:text-primary">
              来源设置 →
            </Link>
          </div>
        </CardContent>
      </Card>

      {topics.isPending ? (
        <div className="flex justify-center py-16">
          <Spinner />
        </div>
      ) : topics.data?.items.length ? (
        <div className="space-y-3">
          <div className="flex items-center justify-between px-1 text-xs text-muted">
            <span>共 {topics.data.total} 条热点</span>
            <span>已启用 {enabledSources.length} 个来源</span>
          </div>
          {topics.data.items.map((topic) => {
            const angle = topic.ai_analysis?.inference?.article_angles?.[0];
            const articleId = String(topic.source_metadata?.article_id ?? "");
            const exploredSourceId = String(topic.source_metadata?.explored_source_id ?? "");
            const exploredChars = Number(topic.source_metadata?.explored_content_chars ?? 0);
            const exploring = exploringTopicId === topic.id;
            return (
              <Card key={topic.id} className="transition-colors hover:border-primary/40">
                <CardContent className="space-y-2.5 py-3.5">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge tone="info">{sourceLabel(topic.source)}</Badge>
                      <Badge>{categoryLabel(topic.category)}</Badge>
                      {topic.status !== "new" && (
                        <Badge tone={topic.status === "created" ? "success" : "muted"}>
                          {STATUS_LABELS[topic.status] ?? topic.status}
                        </Badge>
                      )}
                      {exploredSourceId && (
                        <Badge tone="success">已采集原文</Badge>
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted">
                      <span className="inline-flex items-center gap-0.5 font-medium text-warning">
                        <Flame size={12} /> 热度 {formatHotScore(topic.hot_score)}
                      </span>
                      {topic.metric !== null && topic.metric !== undefined && (
                        <span>原始指标 {topic.metric}</span>
                      )}
                      <span>
                        {topic.published_at
                          ? `发布 ${formatTime(topic.published_at)}`
                          : `采集 ${formatTime(topic.collected_at)}`}
                      </span>
                    </div>
                  </div>

                  <a
                    href={topic.url}
                    target="_blank"
                    rel="noreferrer"
                    className="block text-sm font-semibold leading-5 hover:text-primary"
                  >
                    {topic.title}
                  </a>
                  {topic.summary_zh ? (
                    <div className="space-y-1">
                      <p className="text-xs leading-5 text-foreground">
                        <span className="mr-1.5 inline-flex items-center rounded bg-info-bg px-1.5 py-0.5 align-middle text-[10px] font-medium text-info">
                          AI 中文简介
                        </span>
                        {topic.summary_zh}
                      </p>
                      {topic.summary && topic.summary !== topic.summary_zh && (
                        <p className="line-clamp-2 text-[11px] leading-4 text-muted">
                          来源原文：{topic.summary}
                        </p>
                      )}
                    </div>
                  ) : topic.ai_summary ? (
                    <p className="text-xs leading-5 text-muted">AI 摘要（推断）：{topic.ai_summary}</p>
                  ) : topic.summary ? (
                    <p className="text-xs leading-5 text-muted">来源摘要：{topic.summary}</p>
                  ) : (
                    <p className="text-xs leading-5 text-muted">
                      暂无来源摘要，可生成 AI 中文简介或做 AI 分析。
                    </p>
                  )}
                  {angle && (
                    <p className="text-xs text-foreground">
                      推荐创作角度：{angle.name}
                      {angle.reason ? ` · ${angle.reason}` : ""}
                    </p>
                  )}
                  {topic.ai_analysis?.disclaimer && (
                    <p className="text-[11px] text-muted">{topic.ai_analysis.disclaimer}</p>
                  )}

                  <div className="flex flex-wrap items-center gap-1.5 border-t border-border/60 pt-2.5">
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => exploreMutation.mutate(topic)}
                      disabled={exploring}
                      title="只采集这条热点的原文到本地素材，不生成文章"
                    >
                      {exploring ? <Loader2 size={13} className="animate-spin" /> : <Radar size={13} />}
                      {exploring ? "正在采集原文…" : exploredSourceId ? "重新探索采集" : "单独探索采集"}
                    </Button>
                    <Button
                      size="sm"
                      onClick={() => composeMutation.mutate(topic)}
                      disabled={composeMutation.isPending}
                    >
                      <WandSparkles size={13} /> 一键生成文章
                    </Button>
                    {!topic.summary_zh && (
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => summarizeMutation.mutate([topic.id])}
                        disabled={summarizingTopicId === topic.id}
                        title="把来源简介 AI 翻译/归纳为中文简介，不改写来源标题"
                      >
                        {summarizingTopicId === topic.id ? (
                          <Loader2 size={13} className="animate-spin" />
                        ) : (
                          <Languages size={13} />
                        )}
                        {summarizingTopicId === topic.id ? "生成中…" : "AI 中文简介"}
                      </Button>
                    )}
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => analyzeMutation.mutate(topic)}
                      disabled={analyzeMutation.isPending}
                    >
                      <Sparkles size={13} /> AI 分析
                    </Button>
                    {topic.ai_analysis?.inference && (
                      <Button size="sm" variant="ghost" onClick={() => setAnalysisTopic(topic)}>
                        <Eye size={13} /> 查看 AI 分析
                      </Button>
                    )}
                    {exploredSourceId && (
                      <Link
                        to={`/sources?source_id=${exploredSourceId}`}
                        className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs font-medium text-primary hover:bg-info-bg"
                      >
                        <FolderOpen size={13} /> 查看素材{exploredChars > 0 ? ` (${exploredChars} 字)` : ""}
                      </Link>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-1">
                    <Button
                      size="sm"
                      variant={topic.status === "saved" ? "subtle" : "ghost"}
                      onClick={() => statusMutation.mutate({ topic, status: topic.status === "saved" ? "new" : "saved" })}
                    >
                      <Bookmark size={13} /> {topic.status === "saved" ? "已收藏" : "收藏"}
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => statusMutation.mutate({ topic, status: "ignored" })}>
                      <EyeOff size={13} /> 忽略
                    </Button>
                    {topic.status !== "created" && (
                      <Button size="sm" variant="ghost" onClick={() => statusMutation.mutate({ topic, status: "created" })}>
                        标记已创作
                      </Button>
                    )}
                    <Button size="sm" variant="ghost" onClick={() => openCategoryDialog(topic)}>
                      <Tag size={13} /> 分类
                    </Button>
                    {articleId && (
                      <Link to={`/articles/${articleId}`} className="self-center px-2 text-xs text-primary">
                        查看文章
                      </Link>
                    )}
                  </div>
                </CardContent>
              </Card>
            );
          })}
        </div>
      ) : viewSuggestedSourceInfo && !viewSuggestedSourceInfo.enabled ? (
        <Card>
          <CardContent className="flex flex-col items-center gap-3 py-14 text-center">
            <div className="rounded-full bg-muted-bg p-3 text-muted">
              <Flame size={20} />
            </div>
            <div>
              <div className="text-sm font-semibold">{viewSuggestedSourceInfo.label} 尚未启用</div>
              <p className="mt-1 text-xs text-muted">启用后点击该来源即可采集热点，无需改动设置页。</p>
            </div>
            <Button
              size="sm"
              onClick={() => enableSourceMutation.mutate(viewSuggestedSourceInfo)}
              disabled={enableSourceMutation.isPending}
            >
              启用 {viewSuggestedSourceInfo.label}
            </Button>
          </CardContent>
        </Card>
      ) : (
        <Card>
          <CardContent className="flex flex-col items-center gap-3 py-14 text-center">
            <EmptyState title="这个视图还没有热点" hint="点击下方按钮采集，或切换视图 / 分类" />
            <Button
              size="sm"
              onClick={() => collectMutation.mutate(viewSuggestedSource)}
              disabled={collectMutation.isPending}
            >
              <RefreshCw size={13} /> {viewSuggestedSource ? `采集 ${sourceLabel(viewSuggestedSource)}` : "立即采集"}
            </Button>
          </CardContent>
        </Card>
      )}

      <Card className="mt-5">
        <CardContent className="py-3">
          <button
            type="button"
            className="flex w-full items-center justify-between text-left"
            onClick={() => setLogsOpen((prev) => !prev)}
          >
            <span className="flex items-center gap-1.5 text-sm font-semibold">
              {logsOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
              采集日志
            </span>
            <span className="text-[11px] text-muted">
              {tasks.data?.items.length ? `最近 ${tasks.data.items.length} 条任务` : "还没有采集任务"}
            </span>
          </button>
          {logsOpen && (
            <div className="mt-2 space-y-1.5">
              {tasks.data?.items.length ? (
                tasks.data.items.map((task) => (
                  <div key={task.id} className="rounded-md border border-border/60">
                    <button
                      type="button"
                      className="flex w-full flex-wrap items-center justify-between gap-2 px-2.5 py-1.5 text-left text-xs hover:bg-muted-bg"
                      onClick={() => setLogTaskId(task.id)}
                    >
                      <span className="flex items-center gap-2">
                        <Badge tone={task.status === "SUCCESS" ? "success" : task.status === "FAILED" ? "danger" : "muted"}>
                          {task.status}
                        </Badge>
                        <span className="text-muted">{collectSummary(task)}</span>
                      </span>
                      <span className="flex items-center gap-3 text-[11px] text-muted">
                        {formatTime(task.created_at)}
                        {task.status === "FAILED" && (
                          <span
                            className="text-primary"
                            onClick={(event) => {
                              event.stopPropagation();
                              api.retryTrendingCollect(task.id).then(() => refresh());
                            }}
                          >
                            重试
                          </span>
                        )}
                      </span>
                    </button>
                    {logTaskId === task.id && logs.data && (
                      <pre className="max-h-40 overflow-auto whitespace-pre-wrap border-t border-border/60 bg-muted-bg/40 p-2 text-[11px]">
                        {logs.data.map((item) => `[${item.level}] ${item.message}`).join("\n")}
                      </pre>
                    )}
                  </div>
                ))
              ) : (
                <p className="text-xs text-muted">还没有采集任务</p>
              )}
            </div>
          )}
        </CardContent>
      </Card>

      <Dialog
        open={Boolean(analysisTopic)}
        onClose={() => setAnalysisTopic(null)}
        title={`AI 热点分析 · ${analysisTopic?.title ?? ""}`}
        width="40rem"
      >
        {analysisTopic && inference && (
          <div className="max-h-[70vh] space-y-3 overflow-y-auto text-xs leading-5">
            <div className="rounded-md border border-border bg-muted-bg/40 p-2.5">
              <div className="mb-1 text-[11px] font-semibold text-muted">原始来源信息（事实，不经模型改写）</div>
              <div className="space-y-0.5 text-foreground">
                <div>
                  标题：{String(origin?.title ?? analysisTopic.title)} · 来源：{sourceLabel(String(origin?.source ?? analysisTopic.source))}
                </div>
                <div className="break-all text-muted">链接：{String(origin?.url ?? analysisTopic.url)}</div>
                <div className="text-muted">
                  来源摘要：{String(origin?.summary ?? analysisTopic.summary ?? "（无）")}
                </div>
                <div className="text-muted">
                  发布时间：{formatTime(analysisTopic.published_at)} · 原始指标：
                  {String(origin?.metric ?? analysisTopic.metric ?? "无")}
                </div>
              </div>
            </div>

            <div className="space-y-2">
              <div className="text-[11px] font-semibold text-muted">AI 推断（模型判断，非来源已证实事实）</div>
              <AnalysisRow label="中文摘要" value={inference.summary_zh} />
              <AnalysisRow label="热点背景" value={inference.background} />
              <AnalysisRow label="核心事件" value={inference.core_event} />
              <AnalysisRow label="技术价值" value={inference.technical_value} />
              <AnalysisRow label="潜在影响" value={inference.potential_impact} />
              <div>
                <div className="text-[11px] font-semibold text-muted">适合的文章方向</div>
                {inference.article_angles?.length ? (
                  <ul className="mt-1 list-disc space-y-0.5 pl-4">
                    {inference.article_angles.map((item, index) => (
                      <li key={`${item.name}-${index}`}>
                        {item.name}
                        {item.reason ? `：${item.reason}` : ""}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <div className="text-muted">（未给出）</div>
                )}
              </div>
              <div>
                <div className="text-[11px] font-semibold text-muted">推荐标题</div>
                {inference.titles?.length ? (
                  <ul className="mt-1 list-disc space-y-0.5 pl-4">
                    {inference.titles.map((item, index) => (
                      <li key={`${item}-${index}`}>{item}</li>
                    ))}
                  </ul>
                ) : (
                  <div className="text-muted">（未给出）</div>
                )}
              </div>
              {typeof inference.relevance_score === "number" && (
                <div className="text-muted">
                  相关度评分：{Math.round(inference.relevance_score * 100)}%（模型辅助判断，不代表 AI 检测结果）
                </div>
              )}
            </div>
            {analysisTopic.ai_analysis?.disclaimer && (
              <p className="text-[11px] text-muted">{analysisTopic.ai_analysis.disclaimer}</p>
            )}
            <div className="flex justify-end pt-1">
              <Button size="sm" variant="outline" onClick={() => setAnalysisTopic(null)}>
                关闭
              </Button>
            </div>
          </div>
        )}
      </Dialog>

      <Dialog
        open={Boolean(categoryTopic)}
        onClose={() => setCategoryTopic(null)}
        title={`设置选题分类 · ${categoryTopic?.title ?? ""}`}
      >
        {categoryTopic && (
          <div className="space-y-3 text-xs">
            <div className="flex flex-wrap gap-1.5">
              {CATEGORIES.filter((item) => item.id).map((item) => (
                <Button
                  key={item.id}
                  size="sm"
                  variant={categoryDraft === item.id ? "default" : "outline"}
                  onClick={() => setCategoryDraft(item.id)}
                >
                  {item.label}
                </Button>
              ))}
            </div>
            <div>
              <div className="mb-1 text-[11px] text-muted">或输入自定义分类（最多 32 字）</div>
              <input
                value={categoryDraft}
                maxLength={32}
                className="h-8 w-full rounded-md border border-border bg-white px-2 text-xs"
                onChange={(event) => setCategoryDraft(event.target.value)}
                placeholder="例如：前端工程化"
              />
            </div>
            <div className="flex justify-end gap-2">
              <Button size="sm" variant="outline" onClick={() => setCategoryTopic(null)}>
                取消
              </Button>
              <Button
                size="sm"
                disabled={!categoryDraft.trim() || statusMutation.isPending}
                onClick={() =>
                  statusMutation.mutate({
                    topic: categoryTopic,
                    status: categoryTopic.status,
                    category: categoryDraft.trim(),
                  })
                }
              >
                保存分类
              </Button>
            </div>
          </div>
        )}
      </Dialog>
    </div>
  );
}

function AnalysisRow({ label, value }: { label: string; value?: string }) {
  return (
    <div>
      <div className="text-[11px] font-semibold text-muted">{label}</div>
      <div>{value?.trim() ? value : <span className="text-muted">（未给出）</span>}</div>
    </div>
  );
}
