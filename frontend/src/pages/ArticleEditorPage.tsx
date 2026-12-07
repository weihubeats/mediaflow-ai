import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, ExternalLink } from "lucide-react";
import { useEffect, useRef } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";

import {
  ArticleEditorWorkspace,
  type ArticleEditorHandle,
  type AssistDrawerTab,
} from "@/components/editor/ArticleEditorWorkspace";
import { api } from "@/lib/api";
import type { TitleCandidate } from "@/lib/types";

export function ArticleEditorPage() {
  const { id = "" } = useParams();
  const [searchParams] = useSearchParams();
  const editorHandle = useRef<ArticleEditorHandle | null>(null);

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

  const initialTab = searchParams.get("panel") as Exclude<AssistDrawerTab, null> | null;
  useEffect(() => {
    if (
      initialTab &&
      ["titles", "paragraph", "deai", "versions", "final"].includes(initialTab)
    ) {
      editorHandle.current?.openDrawer(initialTab);
    }
  }, [initialTab]);

  const titleCandidates =
    (runDetail.data?.stage_outputs?.title_generation?.titles as TitleCandidate[] | undefined) ??
    [];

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
          </div>
        }
      />
    </div>
  );
}
