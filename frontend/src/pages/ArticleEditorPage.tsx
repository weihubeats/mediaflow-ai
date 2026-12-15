import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, ExternalLink, Link2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";

import {
  ArticleEditorWorkspace,
  type ArticleEditorHandle,
  type AssistDrawerTab,
} from "@/components/editor/ArticleEditorWorkspace";
import { Badge } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Drawer } from "@/components/ui/Drawer";
import { api } from "@/lib/api";
import type { TitleCandidate } from "@/lib/types";
import { formatTime } from "@/lib/utils";

const PUBLICATION_STATUS_LABELS: Record<string, string> = {
  pending: "待发布",
  published: "已发布",
  partial: "部分成功",
  failed: "发布失败",
  unknown: "状态未知",
};

function publicationTone(status: string): "success" | "danger" | "warning" | "muted" {
  if (status === "published") return "success";
  if (status === "failed") return "danger";
  if (status === "pending" || status === "partial" || status === "unknown") return "warning";
  return "muted";
}

export function ArticleEditorPage() {
  const { id = "" } = useParams();
  const [searchParams] = useSearchParams();
  const editorHandle = useRef<ArticleEditorHandle | null>(null);
  const [lineageOpen, setLineageOpen] = useState(false);

  // 自动查找关联的生成运行（如有，可直接在独立编辑器内复用该运行的标题候选与可靠素材）
  const runsQuery = useQuery({
    queryKey: ["pipeline-runs", "for-article", id],
    queryFn: () => api.listRuns({ limit: 30 }),
    enabled: Boolean(id),
  });

  const matchedRun = runsQuery.data?.items.find((r) => r.article_id === id) ?? null;
  const runDetail = useQuery({
    queryKey: ["pipeline-run", matchedRun?.id ?? "none"],
    queryFn: () => api.getRun(matchedRun!.id),
    enabled: Boolean(matchedRun?.id),
  });

  const lineageQuery = useQuery({
    queryKey: ["article-lineage", id],
    queryFn: () => api.getArticleLineage(id),
    enabled: Boolean(id) && lineageOpen,
  });
  const lineageArticle = useQuery({
    queryKey: ["article", id, "lineage-meta"],
    queryFn: () => api.getArticle(id),
    enabled: Boolean(id) && lineageOpen,
  });

  const initialTab = searchParams.get("panel") as Exclude<AssistDrawerTab, null> | null;
  useEffect(() => {
    if (
      initialTab &&
      ["titles", "paragraph", "deai", "quality", "versions", "final", "full_ai"].includes(
        initialTab,
      )
    ) {
      editorHandle.current?.openDrawer(initialTab);
    }
  }, [initialTab]);

  const titleCandidates =
    (runDetail.data?.stage_outputs?.title_generation?.titles as TitleCandidate[] | undefined) ??
    [];
  const lineage = lineageQuery.data;
  const meta = lineageArticle.data;

  return (
    <div className="flex h-full flex-col">
      <ArticleEditorWorkspace
        ref={editorHandle}
        articleId={id}
        runId={matchedRun?.id ?? null}
        sourceId={matchedRun?.source_id ?? null}
        initialTitleCandidates={titleCandidates}
        headerLeft={
          <div className="flex items-center gap-2">
            <Link
              to="/articles"
              className="inline-flex items-center gap-1 text-xs font-medium text-muted hover:text-primary"
            >
              <ArrowLeft size={13} /> 文章管理
            </Link>
            {matchedRun && (
              <Link
                to={`/studio/runs/${matchedRun.id}`}
                className="inline-flex items-center gap-1 rounded bg-primary/10 px-2 py-0.5 text-[11px] font-medium text-primary hover:bg-primary/15"
              >
                <ExternalLink size={11} /> 关联任务详情
              </Link>
            )}
            <Button variant="ghost" size="sm" onClick={() => setLineageOpen((prev) => !prev)}>
              <Link2 size={13} /> 内容链路
            </Button>
          </div>
        }
      />

      <Drawer
        open={lineageOpen}
        onClose={() => setLineageOpen(false)}
        title="内容生产链路"
        subtitle="从素材、热点、仓库到管线与各平台发布状态"
        width="30rem"
      >
        {lineageQuery.isPending ? (
          <div className="py-8 text-center text-xs text-muted">加载链路信息…</div>
        ) : !lineage ? (
          <div className="py-8 text-center text-xs text-muted">暂无链路数据</div>
        ) : (
          <div className="space-y-4 text-[12.5px]">
            {meta && (
              <section>
                <div className="mb-1.5 text-xs font-semibold text-foreground">文章信息</div>
                <div className="space-y-1 rounded-md border border-border bg-muted-bg/30 p-2.5">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Badge tone="info">{meta.status_label || meta.status}</Badge>
                    {meta.category_name && <Badge tone="primary">{meta.category_name}</Badge>}
                    {meta.tags.map((tag) => (
                      <Badge key={tag}>#{tag}</Badge>
                    ))}
                  </div>
                  <div className="text-[11px] text-muted">
                    类型：{meta.article_type || "-"} ｜ 目标平台：{meta.publish_platform || "-"} ｜
                    来源：{meta.creation_source || "-"}
                  </div>
                  <div className="text-[11px] text-muted">
                    创建：{formatTime(meta.created_at)} ｜ 更新：{formatTime(meta.updated_at)}
                  </div>
                </div>
              </section>
            )}

            <section>
              <div className="mb-1.5 text-xs font-semibold">平台发布状态（独立保存）</div>
              {lineage.publications.length === 0 ? (
                <div className="text-[11.5px] text-muted">尚未发布或导出</div>
              ) : (
                <div className="space-y-1.5">
                  {lineage.publications.map((pub) => (
                    <div
                      key={pub.id}
                      className="flex items-start justify-between gap-2 rounded-md border border-border p-2"
                    >
                      <div className="min-w-0">
                        <div className="font-medium">{pub.platform}</div>
                        {pub.url && (
                          <a
                            href={pub.url}
                            target="_blank"
                            rel="noreferrer"
                            className="block truncate text-[11px] text-primary hover:underline"
                          >
                            {pub.url}
                          </a>
                        )}
                        {pub.error_message && (
                          <div className="text-[11px] text-danger">{pub.error_message}</div>
                        )}
                        <div className="text-[10.5px] text-muted">
                          v{pub.version_no} ｜ 发布：{formatTime(pub.published_at)}
                        </div>
                      </div>
                      <Badge tone={publicationTone(pub.status)}>
                        {PUBLICATION_STATUS_LABELS[pub.status] ?? pub.status_label ?? pub.status}
                      </Badge>
                    </div>
                  ))}
                </div>
              )}
            </section>

            <section>
              <div className="mb-1.5 text-xs font-semibold">来源素材</div>
              {lineage.sources.length === 0 ? (
                <div className="text-[11.5px] text-muted">暂无关联素材</div>
              ) : (
                <ul className="space-y-1">
                  {lineage.sources.map((source) => (
                    <li key={source.id} className="rounded-md border border-border p-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate font-medium">{source.title || source.url}</span>
                        <Badge>{source.source_type}</Badge>
                      </div>
                      {source.url && (
                        <a
                          href={source.url}
                          target="_blank"
                          rel="noreferrer"
                          className="block truncate text-[11px] text-primary hover:underline"
                        >
                          {source.url}
                        </a>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section>
              <div className="mb-1.5 text-xs font-semibold">GitHub 仓库</div>
              {lineage.github_repos.length === 0 ? (
                <div className="text-[11.5px] text-muted">暂无关联仓库</div>
              ) : (
                <ul className="space-y-1">
                  {lineage.github_repos.map((repo) => (
                    <li
                      key={repo.full_name}
                      className="flex items-center justify-between gap-2 rounded-md border border-border p-2"
                    >
                      <a
                        href={repo.url}
                        target="_blank"
                        rel="noreferrer"
                        className="truncate text-primary hover:underline"
                      >
                        {repo.full_name}
                      </a>
                      {repo.derived && <Badge>由来源推导</Badge>}
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section>
              <div className="mb-1.5 text-xs font-semibold">热点选题</div>
              {lineage.trending_topics.length === 0 ? (
                <div className="text-[11.5px] text-muted">暂无关联选题</div>
              ) : (
                <ul className="space-y-1">
                  {lineage.trending_topics.map((topic) => (
                    <li key={topic.id} className="rounded-md border border-border p-2">
                      <div className="truncate font-medium">{topic.title}</div>
                      <div className="text-[11px] text-muted">
                        {topic.source} ｜ {topic.category} ｜ 热度 {Math.round(topic.hot_score)}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section>
              <div className="mb-1.5 text-xs font-semibold">图片资产</div>
              {lineage.assets.length === 0 ? (
                <div className="text-[11.5px] text-muted">暂无关联图片</div>
              ) : (
                <ul className="space-y-1">
                  {lineage.assets.map((asset) => (
                    <li
                      key={asset.id}
                      className="flex items-center justify-between gap-2 rounded-md border border-border p-2"
                    >
                      <span className="truncate">{asset.filename}</span>
                      <span className="shrink-0 text-[11px] text-muted">
                        {asset.width && asset.height ? `${asset.width}×${asset.height} ` : ""}
                        {asset.format}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section>
              <div className="mb-1.5 text-xs font-semibold">生成管线</div>
              {lineage.pipeline_runs.length === 0 ? (
                <div className="text-[11.5px] text-muted">暂无生成运行</div>
              ) : (
                <ul className="space-y-1">
                  {lineage.pipeline_runs.map((run) => (
                    <li
                      key={run.id}
                      className="flex items-center justify-between gap-2 rounded-md border border-border p-2"
                    >
                      <div className="min-w-0">
                        <div className="truncate font-medium">{run.mode}</div>
                        <div className="text-[11px] text-muted">
                          {run.status} ｜ {formatTime(run.created_at)}
                        </div>
                      </div>
                      <Link
                        to={`/studio/runs/${run.id}`}
                        className="shrink-0 text-[11px] text-primary hover:underline"
                      >
                        查看运行
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section>
              <div className="mb-1.5 text-xs font-semibold">发布记录</div>
              {lineage.publish_records.length === 0 ? (
                <div className="text-[11.5px] text-muted">暂无发布/导出记录</div>
              ) : (
                <ul className="space-y-1">
                  {lineage.publish_records.map((rec) => (
                    <li
                      key={rec.id}
                      className="flex items-center justify-between gap-2 rounded-md border border-border p-2"
                    >
                      <div className="min-w-0">
                        <div className="truncate">
                          {rec.platform} · {rec.format}
                        </div>
                        <div className="text-[11px] text-muted">
                          {formatTime(rec.created_at)}
                        </div>
                      </div>
                      <Badge tone={rec.status === "SUCCESS" ? "success" : "danger"}>
                        {rec.status}
                      </Badge>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
        )}
      </Drawer>
    </div>
  );
}
