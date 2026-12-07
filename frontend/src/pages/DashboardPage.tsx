import { useQuery } from "@tanstack/react-query";
import {
  ArrowRight,
  Compass,
  FileText,
  FolderKanban,
  Images,
  ListChecks,
  Palette,
  Send,
  WandSparkles,
} from "lucide-react";
import { Link } from "react-router-dom";

import {
  Badge,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  Spinner,
} from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { api } from "@/lib/api";
import { formatBytes, formatTime, truncate } from "@/lib/utils";

export function DashboardPage() {
  const info = useQuery({
    queryKey: ["system", "info"],
    queryFn: api.systemInfo,
    refetchInterval: 10_000,
  });
  const articles = useQuery({
    queryKey: ["articles", { limit: 6 }],
    queryFn: () => api.listArticles({ limit: 6 }),
  });
  const runs = useQuery({
    queryKey: ["pipeline-runs", { dashboard: true }],
    queryFn: () => api.listRuns({ limit: 5 }),
    refetchInterval: 5_000,
  });
  const proposals = useQuery({
    queryKey: ["style", "proposals"],
    queryFn: () => api.styleProposals("PENDING"),
  });

  const runningTasks =
    (info.data?.tasks_by_status?.RUNNING ?? 0) + (info.data?.tasks_by_status?.PENDING ?? 0);

  const stats = [
    { label: "文章总数", value: info.data?.counts.articles, icon: FileText, to: "/articles" },
    { label: "图片资产", value: info.data?.counts.assets, icon: Images, to: "/assets" },
    { label: "热点话题", value: info.data?.counts.topics, icon: Compass, to: "/trending" },
    {
      label: "待审风格提案",
      value: proposals.data?.length ?? 0,
      icon: Palette,
      to: "/style",
    },
  ];

  return (
    <div className="mx-auto max-w-6xl space-y-5 p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-foreground">创作工作台</h1>
          <p className="mt-0.5 text-xs text-muted">
            MediaFlow AI v{info.data?.version ?? "…"} · 本地数据目录 {info.data?.data_home ?? "…"}
          </p>
        </div>
        <div className="flex items-center gap-2">
          {info.isFetching && <Spinner />}
          <Link to="/sources">
            <Button variant="outline" size="sm">
              <FolderKanban size={13} /> 采集素材
            </Button>
          </Link>
          <Link to="/studio">
            <Button size="sm">
              <WandSparkles size={13} /> 开始 AI 创作
            </Button>
          </Link>
        </div>
      </div>

      {/* 快捷数据指标卡 */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {stats.map(({ label, value, icon: Icon, to }) => (
          <Link key={label} to={to}>
            <Card className="transition-all hover:border-primary/40 hover:shadow-sm">
              <CardContent className="flex items-center gap-3 py-4">
                <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-primary/10 text-primary">
                  <Icon size={19} />
                </div>
                <div>
                  <div className="text-xl leading-tight font-bold">{value ?? "-"}</div>
                  <div className="text-xs text-muted">{label}</div>
                </div>
              </CardContent>
            </Card>
          </Link>
        ))}
      </div>

      {/* 连续创作流引导条 */}
      <Card className="border-primary/20 bg-primary/[0.02]">
        <CardContent className="flex flex-wrap items-center justify-between gap-2 py-3 text-xs">
          <div className="flex flex-wrap items-center gap-2 text-muted">
            <Badge tone="primary">全链路工作流</Badge>
            <Link to="/sources" className="font-medium text-foreground hover:text-primary">
              1. 素材中心采集
            </Link>
            <span>→</span>
            <Link to="/studio" className="font-medium text-foreground hover:text-primary">
              2. 创作中心生成大纲与初稿
            </Link>
            <span>→</span>
            <Link to="/articles" className="font-medium text-foreground hover:text-primary">
              3. 分屏精修与去 AI 味
            </Link>
            <span>→</span>
            <Link to="/style" className="font-medium text-foreground hover:text-primary">
              4. 确认终稿进化风格
            </Link>
            <span>→</span>
            <Link to="/publish" className="font-medium text-foreground hover:text-primary">
              5. 发布中心导出
            </Link>
          </div>
          <Link to="/publish" className="inline-flex items-center gap-1 text-primary hover:underline">
            <Send size={12} /> 发布中心
          </Link>
        </CardContent>
      </Card>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        {/* 最近创作任务 */}
        <Card>
          <CardHeader className="flex items-center justify-between">
            <CardTitle>最近创作管线</CardTitle>
            <Link className="text-xs text-primary hover:underline" to="/studio">
              创作中心 →
            </Link>
          </CardHeader>
          <CardContent className="p-0">
            {runs.data?.items.length ? (
              <ul className="divide-y divide-border">
                {runs.data.items.map((run) => (
                  <li key={run.id}>
                    <Link
                      to={`/studio/runs/${run.id}`}
                      className="flex items-center justify-between gap-2 px-4 py-2.5 text-xs hover:bg-muted-bg/60"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5">
                          <Badge
                            tone={
                              run.status === "SUCCESS"
                                ? "success"
                                : run.status === "FAILED"
                                  ? "danger"
                                  : run.status === "RUNNING"
                                    ? "warning"
                                    : "muted"
                            }
                          >
                            {run.status}
                          </Badge>
                          <span className="truncate font-medium text-foreground">
                            {truncate(run.selected_title || run.instruction || `${run.mode} 创作`, 22)}
                          </span>
                        </div>
                        <div className="mt-0.5 text-[10.5px] text-muted">
                          {run.completed_stages.length}/12 阶段 · {formatTime(run.created_at)}
                        </div>
                      </div>
                      <ArrowRight size={13} className="shrink-0 text-muted" />
                    </Link>
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyState title="暂无创作记录" hint="前往「创作中心」发起多阶段生成" />
            )}
          </CardContent>
        </Card>

        {/* 最近文章 */}
        <Card>
          <CardHeader className="flex items-center justify-between">
            <CardTitle>最近编辑文章</CardTitle>
            <Link className="text-xs text-primary hover:underline" to="/articles">
              文章管理 →
            </Link>
          </CardHeader>
          <CardContent className="p-0">
            {articles.data?.items.length ? (
              <ul className="divide-y divide-border">
                {articles.data.items.map((article) => (
                  <li key={article.id}>
                    <Link
                      to={`/articles/${article.id}`}
                      className="flex items-center justify-between px-4 py-2.5 hover:bg-muted-bg/60"
                    >
                      <div className="min-w-0">
                        <div className="truncate text-[13px] font-medium text-foreground">
                          {truncate(article.title, 26)}
                        </div>
                        <div className="text-[11px] text-muted">
                          v{article.current_version_no} · {formatTime(article.updated_at)}
                        </div>
                      </div>
                      <Badge tone={article.status === "published" ? "success" : "muted"}>
                        {article.status}
                      </Badge>
                    </Link>
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyState title="还没有文章" hint="到「创作中心」或「文章管理」新建" />
            )}
          </CardContent>
        </Card>

        {/* 本地引擎状态 */}
        <Card>
          <CardHeader className="flex items-center justify-between">
            <CardTitle>本地系统与队列状态</CardTitle>
            <Link className="inline-flex items-center gap-1 text-xs text-primary" to="/tasks">
              <ListChecks size={12} /> 任务队列 ({runningTasks})
            </Link>
          </CardHeader>
          <CardContent className="grid grid-cols-2 gap-y-2.5 text-[12.5px]">
            <span className="text-muted">SQLite 数据库</span>
            <span>{formatBytes(info.data?.database_size_bytes ?? 0)}</span>
            <span className="text-muted">本地存储资产</span>
            <span>
              {info.data?.storage.files ?? 0} 个（{formatBytes(info.data?.storage.bytes ?? 0)}）
            </span>
            <span className="text-muted">任务 Worker</span>
            <span>
              {info.data?.worker.running ?? 0}/{info.data?.worker.concurrency ?? "-"} 并发运行
            </span>
            <span className="text-muted">服务监听</span>
            <span>
              {info.data?.host}:{info.data?.port}
            </span>
            <span className="text-muted">任务分布</span>
            <span className="flex flex-wrap gap-1">
              {Object.entries(info.data?.tasks_by_status ?? {}).map(([st, cnt]) => (
                <Badge key={st} tone={st === "FAILED" ? "danger" : "muted"}>
                  {st} {cnt}
                </Badge>
              ))}
            </span>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
