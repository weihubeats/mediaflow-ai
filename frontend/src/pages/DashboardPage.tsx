import { useQuery } from "@tanstack/react-query";
import { FileText, Images, ListChecks, TrendingUp } from "lucide-react";
import { Link } from "react-router-dom";

import { api } from "@/lib/api";
import { formatBytes, formatTime, truncate } from "@/lib/utils";
import { Badge, Card, CardContent, CardHeader, CardTitle, EmptyState, Spinner } from "@/components/ui/Card";

export function DashboardPage() {
  const info = useQuery({ queryKey: ["system", "info"], queryFn: api.systemInfo, refetchInterval: 10_000 });
  const articles = useQuery({
    queryKey: ["articles", { limit: 5 }],
    queryFn: () => api.listArticles({ limit: 5 }),
  });
  const tasks = useQuery({
    queryKey: ["tasks", { limit: 100 }],
    queryFn: () => api.listTasks({ limit: 100 }),
    refetchInterval: 5_000,
  });

  const runningTasks = tasks.data?.items.filter((t) => t.status === "RUNNING").length ?? 0;
  const pendingTasks = tasks.data?.items.filter((t) => t.status === "PENDING").length ?? 0;

  const stats = [
    { label: "文章", value: info.data?.counts.articles, icon: FileText, to: "/articles" },
    { label: "素材图片", value: info.data?.counts.assets, icon: Images, to: "/assets" },
    { label: "热点话题", value: info.data?.counts.topics, icon: TrendingUp, to: "/trending" },
    { label: "任务（进行中/排队）", value: runningTasks + pendingTasks, icon: ListChecks, to: "/tasks" },
  ];

  return (
    <div className="mx-auto max-w-5xl p-6">
      <div className="mb-5 flex items-center justify-between">
        <div>
          <h1 className="text-lg font-bold">仪表盘</h1>
          <p className="mt-0.5 text-xs text-muted">
            v{info.data?.version ?? "…"} · 数据目录 {info.data?.data_home ?? "…"}
          </p>
        </div>
        {info.isFetching && <Spinner />}
      </div>

      <div className="grid grid-cols-4 gap-3">
        {stats.map(({ label, value, icon: Icon, to }) => (
          <Link key={label} to={to}>
            <Card className="transition-shadow hover:shadow-md">
              <CardContent className="flex items-center gap-3 py-4">
                <Icon size={20} className="text-primary" />
                <div>
                  <div className="text-xl font-bold leading-tight">{value ?? "-"}</div>
                  <div className="text-xs text-muted">{label}</div>
                </div>
              </CardContent>
            </Card>
          </Link>
        ))}
      </div>

      <div className="mt-6 grid grid-cols-2 gap-3">
        <Card>
          <CardHeader className="flex items-center justify-between">
            <CardTitle>最近文章</CardTitle>
            <Link className="text-xs text-primary" to="/articles">
              全部 →
            </Link>
          </CardHeader>
          <CardContent className="p-0">
            {articles.data?.items.length ? (
              <ul>
                {articles.data.items.map((article) => (
                  <li key={article.id} className="border-b border-border last:border-0">
                    <Link
                      to={`/articles/${article.id}`}
                      className="flex items-center justify-between px-4 py-2.5 hover:bg-muted-bg"
                    >
                      <span className="text-[13px]">{truncate(article.title, 28)}</span>
                      <span className="text-[11px] text-muted">
                        {formatTime(article.updated_at)}
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyState title="还没有文章" hint="到「文章」页创建第一篇" />
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>系统状态</CardTitle>
          </CardHeader>
          <CardContent className="grid grid-cols-2 gap-y-2 text-[13px]">
            <span className="text-muted">数据库大小</span>
            <span>{formatBytes(info.data?.database_size_bytes ?? 0)}</span>
            <span className="text-muted">素材文件</span>
            <span>
              {info.data?.storage.files ?? 0} 个（{formatBytes(info.data?.storage.bytes ?? 0)}）
            </span>
            <span className="text-muted">Worker</span>
            <span>
              {info.data?.worker.running ?? 0}/{info.data?.worker.concurrency ?? "-"} 运行中
            </span>
            <span className="text-muted">监听地址</span>
            <span>
              {info.data?.host}:{info.data?.port}
            </span>
            <span className="text-muted">任务状态</span>
            <span className="flex gap-1">
              {Object.entries(info.data?.tasks_by_status ?? {}).map(([status, count]) => (
                <Badge key={status} tone={status === "FAILED" ? "danger" : "muted"}>
                  {status} {count}
                </Badge>
              ))}
            </span>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
