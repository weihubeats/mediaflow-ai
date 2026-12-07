import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bookmark, FilePlus2, Flame, RefreshCw, WandSparkles } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { Button } from "@/components/ui/Button";
import { Badge, Card, CardContent, EmptyState, Spinner } from "@/components/ui/Card";
import { api, ApiError } from "@/lib/api";
import type { TopicItem } from "@/lib/types";
import { formatTime } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

export function TrendingPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);
  const [source, setSource] = useState("");
  const [onlyBookmarked, setOnlyBookmarked] = useState(false);

  const sources = useQuery({ queryKey: ["trending", "sources"], queryFn: api.trendingSources });
  const topics = useQuery({
    queryKey: ["trending", { source, onlyBookmarked }],
    queryFn: () =>
      api.listTrending({
        source: source || undefined,
        bookmarked: onlyBookmarked ? true : undefined,
        limit: 80,
      }),
    refetchInterval: 10_000,
  });

  const collectMutation = useMutation({
    mutationFn: (src?: string) => api.trendingCollect(src || undefined),
    onSuccess: async (task) => {
      pushToast({ tone: "info", title: "热点采集任务已提交…" });
      const finished = await api.waitTask(task.id, { timeoutMs: 200_000, intervalMs: 1200 });
      if (finished.status === "SUCCESS") {
        const results = (finished.result?.results ?? []) as Array<{
          inserted: number;
          fetched: number;
        }>;
        const inserted = results.reduce((sum, r) => sum + (r.inserted ?? 0), 0);
        queryClient.invalidateQueries({ queryKey: ["trending"] });
        pushToast({
          tone: "success",
          title: "热点采集完成",
          description: `本次新增 ${inserted} 条热点话题`,
        });
      } else {
        pushToast({
          tone: "danger",
          title: "热点采集失败",
          description: finished.last_error ?? finished.status,
        });
      }
    },
    onError: (error) =>
      pushToast({ tone: "danger", title: "提交失败", description: (error as ApiError).message }),
  });

  const bookmarkMutation = useMutation({
    mutationFn: (topic: TopicItem) =>
      api.toggleTrendingBookmark(topic.id, !topic.bookmarked),
    onSuccess: (updated) => {
      queryClient.invalidateQueries({ queryKey: ["trending"] });
      pushToast({
        tone: "success",
        title: updated.bookmarked ? "已收藏热点（可在创作中心直接选用）" : "已取消收藏",
      });
    },
  });

  const sendToStudioMutation = useMutation({
    mutationFn: async (topic: TopicItem) => {
      const content = [
        `热点标题：${topic.title}`,
        `来源渠道：${topic.source}${topic.metric !== null ? `（热度 ${topic.metric}）` : ""}`,
        topic.url ? `原文链接：${topic.url}` : "",
        topic.summary ? `\n核心摘要：\n${topic.summary}` : "",
      ]
        .filter(Boolean)
        .join("\n");
      return api.submitManualSource({
        url: topic.url || undefined,
        title: topic.title,
        content,
      });
    },
    onSuccess: (savedSource) => {
      queryClient.invalidateQueries({ queryKey: ["sources"] });
      navigate(`/studio?source_id=${savedSource.id}`);
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "导入创作中心失败", description: (err as ApiError).message }),
  });

  const toArticleMutation = useMutation({
    mutationFn: (topic: TopicItem) =>
      api.createArticle({
        title: topic.title,
        content: `> 热点来源：${topic.url}\n\n${topic.summary ?? ""}\n`,
        tags: ["热点"],
      }),
    onSuccess: (article) => {
      queryClient.invalidateQueries({ queryKey: ["articles"] });
      navigate(`/articles/${article.id}`);
    },
  });

  const currentSourceLabel = (name: string) =>
    sources.data?.find((s) => s.name === name)?.label ?? name;

  return (
    <div className="mx-auto max-w-5xl p-6">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-xl font-bold">热点探索</h1>
          <p className="mt-0.5 text-xs text-muted">
            汇聚技术社区热点，支持一键收藏到「创作中心」或直接启动多阶段解读创作
          </p>
        </div>
        <Button
          onClick={() => collectMutation.mutate(undefined)}
          disabled={collectMutation.isPending}
        >
          <RefreshCw size={14} className={collectMutation.isPending ? "animate-spin" : undefined} />
          采集全部来源
        </Button>
      </div>

      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap gap-1.5">
          <Button
            size="sm"
            variant={!onlyBookmarked && source === "" ? "default" : "outline"}
            onClick={() => {
              setOnlyBookmarked(false);
              setSource("");
            }}
          >
            全部话题
          </Button>
          <Button
            size="sm"
            variant={onlyBookmarked ? "default" : "outline"}
            onClick={() => setOnlyBookmarked((v) => !v)}
          >
            <Bookmark size={13} className={onlyBookmarked ? "fill-current" : ""} /> 已收藏热点
          </Button>
          {sources.data?.map((s) => (
            <Button
              key={s.name}
              size="sm"
              variant={!onlyBookmarked && source === s.name ? "default" : "outline"}
              onClick={() => {
                setOnlyBookmarked(false);
                setSource(s.name);
              }}
            >
              {s.label}
            </Button>
          ))}
        </div>
      </div>

      {topics.isPending ? (
        <div className="flex justify-center py-16">
          <Spinner />
        </div>
      ) : topics.data?.items.length ? (
        <Card>
          <CardContent className="p-0">
            <ul className="divide-y divide-border">
              {topics.data.items.map((topic) => (
                <li
                  key={topic.id}
                  className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 hover:bg-muted-bg/40"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <Badge tone="info">{currentSourceLabel(topic.source)}</Badge>
                      {topic.metric !== null && (
                        <span className="inline-flex items-center gap-0.5 text-xs text-warning">
                          <Flame size={12} /> {topic.metric}
                        </span>
                      )}
                      <a
                        href={topic.url}
                        target="_blank"
                        rel="noreferrer"
                        className="truncate text-[13.5px] font-medium text-foreground hover:text-primary"
                      >
                        {topic.title}
                      </a>
                    </div>
                    {topic.summary && (
                      <div className="mt-0.5 line-clamp-1 text-xs text-muted">{topic.summary}</div>
                    )}
                    <div className="mt-0.5 text-[11px] text-muted">
                      {formatTime(topic.collected_at)} · {topic.url}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    <Button
                      variant={topic.bookmarked ? "subtle" : "ghost"}
                      size="sm"
                      onClick={() => bookmarkMutation.mutate(topic)}
                      disabled={bookmarkMutation.isPending}
                    >
                      <Bookmark
                        size={13}
                        className={topic.bookmarked ? "fill-primary text-primary" : "text-muted"}
                      />
                      {topic.bookmarked ? "已收藏" : "收藏"}
                    </Button>
                    <Button
                      size="sm"
                      onClick={() => sendToStudioMutation.mutate(topic)}
                      disabled={sendToStudioMutation.isPending}
                    >
                      <WandSparkles size={13} /> 深度创作
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => toArticleMutation.mutate(topic)}
                      disabled={toArticleMutation.isPending}
                    >
                      <FilePlus2 size={13} /> 建草稿
                    </Button>
                  </div>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      ) : (
        <EmptyState
          title={onlyBookmarked ? "还没有收藏的热点" : "还没有热点数据"}
          hint={
            onlyBookmarked
              ? "在全部话题中点击「收藏」，即可在创作中心随时取用"
              : "点击右上角「采集全部来源」获取最新社区热点"
          }
        />
      )}
    </div>
  );
}
