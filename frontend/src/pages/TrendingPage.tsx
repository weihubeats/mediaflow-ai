import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FilePlus2, RefreshCw } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { Badge, Card, CardContent, EmptyState, Spinner } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { api, ApiError } from "@/lib/api";
import { formatTime } from "@/lib/utils";

export function TrendingPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [source, setSource] = useState("");
  const [message, setMessage] = useState<string | null>(null);

  const sources = useQuery({ queryKey: ["trending", "sources"], queryFn: api.trendingSources });
  const topics = useQuery({
    queryKey: ["trending", { source }],
    queryFn: () => api.listTrending({ source: source || undefined }),
    refetchInterval: 10_000,
  });

  const collectMutation = useMutation({
    mutationFn: (src?: string) => api.trendingCollect(src || undefined),
    onSuccess: async (task) => {
      setMessage("采集任务已提交…");
      const finished = await api.waitTask(task.id, { timeoutMs: 200_000, intervalMs: 1500 });
      if (finished.status === "SUCCESS") {
        const results = (finished.result?.results ?? []) as Array<{ inserted: number; fetched: number }>;
        const inserted = results.reduce((sum, r) => sum + (r.inserted ?? 0), 0);
        const errors = (finished.result?.errors ?? []) as string[];
        setMessage(
          `采集完成：新增 ${inserted} 条${errors.length ? `（${errors.length} 个来源失败）` : ""}`,
        );
        queryClient.invalidateQueries({ queryKey: ["trending"] });
      } else {
        setMessage(`采集失败：${finished.last_error ?? finished.status}`);
      }
    },
    onError: (error) => setMessage(`提交失败：${(error as ApiError).message}`),
  });

  const toArticleMutation = useMutation({
    mutationFn: (topic: { title: string; url: string }) =>
      api.createArticle({
        title: topic.title,
        content: `素材链接：${topic.url}\n\n\n`,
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
      <div className="mb-4 flex items-center justify-between">
        <h1 className="text-lg font-bold">热点搜集</h1>
        <Button
          onClick={() => collectMutation.mutate(undefined)}
          disabled={collectMutation.isPending}
        >
          <RefreshCw size={14} className={collectMutation.isPending ? "animate-spin" : undefined} />
          采集全部来源
        </Button>
      </div>

      <div className="mb-4 flex gap-1.5">
        <Button variant={source === "" ? "default" : "outline"} onClick={() => setSource("")}>
          全部
        </Button>
        {sources.data?.map((s) => (
          <Button
            key={s.name}
            variant={source === s.name ? "default" : "outline"}
            onClick={() => setSource(s.name)}
          >
            {s.label}
          </Button>
        ))}
      </div>
      {message && <div className="mb-4 text-xs text-muted">{message}</div>}

      {topics.isPending ? (
        <div className="flex justify-center py-16">
          <Spinner />
        </div>
      ) : topics.data?.items.length ? (
        <Card>
          <CardContent className="p-0">
            <ul>
              {topics.data.items.map((topic) => (
                <li
                  key={topic.id}
                  className="flex items-center justify-between gap-3 border-b border-border px-4 py-3 last:border-0"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <Badge tone="info">{currentSourceLabel(topic.source)}</Badge>
                      {topic.metric !== null && <span className="text-xs text-warning">🔥 {topic.metric}</span>}
                      <a
                        href={topic.url}
                        target="_blank"
                        rel="noreferrer"
                        className="truncate text-[13px] hover:text-primary"
                      >
                        {topic.title}
                      </a>
                    </div>
                    <div className="mt-0.5 text-[11px] text-muted">
                      {formatTime(topic.collected_at)} · {topic.url}
                    </div>
                  </div>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => toArticleMutation.mutate(topic)}
                    disabled={toArticleMutation.isPending}
                  >
                    <FilePlus2 size={13} /> 转文章
                  </Button>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      ) : (
        <EmptyState title="还没有热点数据" hint="点击「采集全部来源」或等待定时采集" />
      )}
    </div>
  );
}
