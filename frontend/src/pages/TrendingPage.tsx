import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bookmark,
  Eye,
  EyeOff,
  Flame,
  RefreshCw,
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
import type { TopicItem } from "@/lib/types";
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

export function TrendingPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);
  const [view, setView] = useState<ViewId>("today");
  const [category, setCategory] = useState("");
  const [customCategory, setCustomCategory] = useState("");
  const [logTaskId, setLogTaskId] = useState<string | null>(null);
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
    queryKey: ["tasks", { type: "trending_collect" }],
    queryFn: () => api.listTasks({ type: "trending_collect", limit: 6 }),
  });
  const logs = useQuery({
    queryKey: ["task-logs", logTaskId],
    queryFn: () => api.getTaskLogs(logTaskId || ""),
    enabled: Boolean(logTaskId),
  });

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["trending"] });
    queryClient.invalidateQueries({ queryKey: ["tasks"] });
  };

  const collectMutation = useMutation({
    mutationFn: (source?: string) => api.trendingCollect(source),
    onSuccess: async (task) => {
      setLogTaskId(task.id);
      pushToast({ tone: "info", title: "热点采集已提交" });
      const finished = await api.waitTask(task.id, { timeoutMs: 200_000, intervalMs: 1200 });
      refresh();
      if (finished.status === "SUCCESS") {
        const results = (finished.result?.results ?? []) as Array<{ inserted: number }>;
        const inserted = results.reduce((sum, item) => sum + (item.inserted ?? 0), 0);
        pushToast({ tone: "success", title: "采集完成", description: `新增 ${inserted} 条` });
      } else {
        pushToast({
          tone: "danger",
          title: "采集失败",
          description: finished.last_error ?? finished.status,
        });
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
      const finished = await api.waitTask(task.id, { timeoutMs: 180_000, intervalMs: 1200 });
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

  const openCategoryDialog = (topic: TopicItem) => {
    setCategoryTopic(topic);
    setCategoryDraft(topic.category || "other");
  };

  const inference = analysisTopic?.ai_analysis?.inference;
  const origin = analysisTopic?.ai_analysis?.origin as Record<string, unknown> | undefined;

  return (
    <div className="mx-auto max-w-5xl p-6">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-xl font-bold">热点探索</h1>
          <p className="mt-0.5 text-xs text-muted">
            采集社区热点，区分来源事实和 AI 推断。生成文章前会先抓取原文。
          </p>
        </div>
        <div className="flex gap-2">
          <Button
            variant="outline"
            onClick={() => collectMutation.mutate(undefined)}
            disabled={collectMutation.isPending}
          >
            <RefreshCw size={14} className={collectMutation.isPending ? "animate-spin" : undefined} />
            刷新全部来源
          </Button>
        </div>
      </div>

      <div className="mb-3 flex flex-wrap gap-1.5">
        {VIEWS.map((item) => (
          <Button
            key={item.id}
            size="sm"
            variant={view === item.id ? "default" : "outline"}
            onClick={() => setView(item.id)}
          >
            {item.label}
          </Button>
        ))}
      </div>
      <div className="mb-4 flex flex-wrap items-center gap-1.5">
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
          className="h-7 rounded-md border border-border bg-white px-2 text-xs"
          onChange={(event) => setCustomCategory(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && customCategory.trim()) setCategory(customCategory.trim());
          }}
        />
      </div>

      <div className="mb-4 flex flex-wrap gap-1.5">
        {sources.data?.map((source) => (
          <Button
            key={source.name}
            size="sm"
            variant="outline"
            disabled={!source.enabled || collectMutation.isPending}
            onClick={() => collectMutation.mutate(source.name)}
            title={source.enabled ? "只刷新这个来源" : "先到设置里启用"}
          >
            {source.label}
          </Button>
        ))}
      </div>

      {topics.isPending ? (
        <div className="flex justify-center py-16">
          <Spinner />
        </div>
      ) : topics.data?.items.length ? (
        <div className="space-y-3">
          {topics.data.items.map((topic) => {
            const angle = topic.ai_analysis?.inference?.article_angles?.[0];
            const articleId = String(topic.source_metadata?.article_id ?? "");
            return (
              <Card key={topic.id}>
                <CardContent className="space-y-2 py-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge tone="info">{sourceLabel(topic.source)}</Badge>
                    <Badge>{categoryLabel(topic.category)}</Badge>
                    {topic.status !== "new" && (
                      <Badge tone={topic.status === "created" ? "success" : "muted"}>
                        {STATUS_LABELS[topic.status] ?? topic.status}
                      </Badge>
                    )}
                    <span className="inline-flex items-center gap-0.5 text-xs text-warning">
                      <Flame size={12} /> 热度 {formatHotScore(topic.hot_score)}
                    </span>
                    {topic.metric !== null && topic.metric !== undefined && (
                      <span className="text-[11px] text-muted">原始指标 {topic.metric}</span>
                    )}
                    <span className="text-[11px] text-muted">
                      {topic.published_at
                        ? `发布 ${formatTime(topic.published_at)}`
                        : `采集 ${formatTime(topic.collected_at)}`}
                    </span>
                  </div>
                  <a href={topic.url} target="_blank" rel="noreferrer" className="block text-sm font-semibold hover:text-primary">
                    {topic.title}
                  </a>
                  <p className="text-xs leading-5 text-muted">
                    {topic.ai_summary
                      ? `AI 摘要（推断）：${topic.ai_summary}`
                      : topic.summary
                        ? `来源摘要：${topic.summary}`
                        : "还没有摘要。可以先做 AI 分析，分析不会改写来源标题。"}
                  </p>
                  {angle && (
                    <p className="text-xs text-foreground">
                      推荐创作角度：{angle.name}
                      {angle.reason ? ` · ${angle.reason}` : ""}
                    </p>
                  )}
                  {topic.ai_analysis?.disclaimer && (
                    <p className="text-[11px] text-muted">{topic.ai_analysis.disclaimer}</p>
                  )}
                  <div className="flex flex-wrap gap-1.5">
                    <Button size="sm" onClick={() => composeMutation.mutate(topic)} disabled={composeMutation.isPending}>
                      <WandSparkles size={13} /> 一键生成文章
                    </Button>
                    <Button size="sm" variant="outline" onClick={() => analyzeMutation.mutate(topic)} disabled={analyzeMutation.isPending}>
                      <Sparkles size={13} /> AI 分析
                    </Button>
                    {topic.ai_analysis?.inference && (
                      <Button size="sm" variant="outline" onClick={() => setAnalysisTopic(topic)}>
                        <Eye size={13} /> 查看 AI 分析
                      </Button>
                    )}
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
                      <Link to={`/articles/${articleId}`} className="self-center text-xs text-primary">
                        查看文章
                      </Link>
                    )}
                  </div>
                </CardContent>
              </Card>
            );
          })}
        </div>
      ) : (
        <EmptyState title="这个视图还没有热点" hint="刷新来源，或换一个分类" />
      )}

      <Card className="mt-5">
        <CardContent className="space-y-2 py-3">
          <div className="text-sm font-semibold">采集日志</div>
          {tasks.data?.items.length ? (
            tasks.data.items.map((task) => (
              <button
                key={task.id}
                type="button"
                className="flex w-full items-center justify-between rounded px-2 py-1 text-left text-xs hover:bg-muted-bg"
                onClick={() => setLogTaskId(task.id)}
              >
                <span>
                  {task.status} · {formatTime(task.created_at)}
                </span>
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
              </button>
            ))
          ) : (
            <p className="text-xs text-muted">还没有采集任务</p>
          )}
          {logs.data && (
            <pre className="max-h-40 overflow-auto whitespace-pre-wrap rounded bg-muted p-2 text-[11px]">
              {logs.data.map((item) => `[${item.level}] ${item.message}`).join("\n")}
            </pre>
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
