import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  ExternalLink,
  PanelLeftClose,
  PanelLeftOpen,
  RotateCcw,
  Square,
} from "lucide-react";
import { useEffect, useRef } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import {
  ArticleEditorWorkspace,
  type ArticleEditorHandle,
} from "@/components/editor/ArticleEditorWorkspace";
import { TitleCandidatesPanel } from "@/components/editor/TitleCandidatesPanel";
import { MarkdownPreview } from "@/components/markdown/MarkdownPreview";
import { RunMaterialSidebar } from "@/components/run/RunMaterialSidebar";
import { RunPipelineSidebar, STAGE_LABELS } from "@/components/run/RunPipelineSidebar";
import { Button } from "@/components/ui/Button";
import { Badge, ErrorState, Spinner } from "@/components/ui/Card";
import { Select } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import type { TitleCandidate, WrittenSection } from "@/lib/types";
import { truncate } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

/** 独立创作任务详情页（三栏自适应工作台，支持侧栏收起、任务切换状态恢复、页面刷新不丢状态）。 */
export function RunDetailPage() {
  const { runId = "" } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const editorRef = useRef<ArticleEditorHandle | null>(null);

  const leftOpen = useUiStore((s) => s.runLeftOpen);
  const centerOpen = useUiStore((s) => s.runCenterOpen);
  const toggleLeft = useUiStore((s) => s.toggleRunLeft);
  const toggleCenter = useUiStore((s) => s.toggleRunCenter);
  const setLastActiveRunId = useUiStore((s) => s.setLastActiveRunId);
  const pushToast = useUiStore((s) => s.pushToast);

  useEffect(() => {
    if (runId) setLastActiveRunId(runId);
  }, [runId, setLastActiveRunId]);

  const runQuery = useQuery({
    queryKey: ["pipeline-run", runId],
    queryFn: () => api.getRun(runId),
    enabled: Boolean(runId),
    refetchInterval: (query) =>
      query.state.data && ["SUCCESS", "FAILED", "CANCELLED"].includes(query.state.data.status)
        ? false
        : 1600,
  });

  const recentRuns = useQuery({
    queryKey: ["pipeline-runs", "switcher"],
    queryFn: () => api.listRuns({ limit: 30 }),
  });

  const cancelMutation = useMutation({
    mutationFn: () => api.cancelRun(runId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["pipeline-run", runId] });
      pushToast({ tone: "info", title: "任务已取消，已完成阶段已保留" });
    },
  });

  const resumeMutation = useMutation({
    mutationFn: () => api.resumeRun(runId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["pipeline-run", runId] });
      pushToast({ tone: "success", title: "已从断点阶段继续执行" });
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "恢复失败", description: (err as ApiError).message }),
  });

  if (runQuery.isPending) {
    return (
      <div className="flex h-full items-center justify-center">
        <Spinner />
      </div>
    );
  }

  if (runQuery.isError || !runQuery.data) {
    return (
      <div className="p-8">
        <ErrorState
          message={((runQuery.error as ApiError) ?? new Error("加载运行详情失败")).message}
        />
      </div>
    );
  }

  const run = runQuery.data;
  const isRunning = run.status === "RUNNING" || run.status === "PENDING";
  const titleCandidates =
    (run.stage_outputs?.title_generation?.titles as TitleCandidate[] | undefined) ?? [];
  const writtenSections =
    ((run.stage_outputs?.writing as { sections?: WrittenSection[] } | undefined)?.sections) ?? [];
  const assembledDraft =
    (run.stage_outputs?.final_validation?.content as string | undefined) ||
    (run.stage_outputs?.deai?.content as string | undefined) ||
    (run.stage_outputs?.article_assembly?.content as string | undefined) ||
    writtenSections.map((s) => s.content).join("\n\n");

  return (
    <div className="flex h-full min-h-0 flex-col bg-background">
      {/* 顶栏：返回创作中心 + 任务切换器 + 状态控制 + 三栏折叠控制 */}
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-white px-4 py-2">
        <div className="flex flex-wrap items-center gap-2">
          <Link
            to="/studio"
            className="inline-flex items-center gap-1 text-xs font-medium text-muted hover:text-primary"
          >
            <ArrowLeft size={14} /> 创作中心
          </Link>

          {/* 任务切换下拉框（切换后 URL 与全部三栏状态同步恢复） */}
          {recentRuns.data && recentRuns.data.items.length > 0 && (
            <Select
              className="w-64"
              value={run.id}
              onChange={(e) => navigate(`/studio/runs/${e.target.value}`)}
              aria-label="切换生成任务"
            >
              {recentRuns.data.items.map((r) => (
                <option key={r.id} value={r.id}>
                  [{r.status}] {truncate(r.selected_title || r.instruction || `${r.mode} 任务`, 26)}
                </option>
              ))}
            </Select>
          )}

          <Badge
            tone={
              run.status === "SUCCESS"
                ? "success"
                : run.status === "FAILED"
                  ? "danger"
                  : isRunning
                    ? "warning"
                    : "info"
            }
          >
            {run.status}
          </Badge>
          {isRunning && run.current_stage && (
            <span className="text-xs text-primary">
              正在执行：{STAGE_LABELS[run.current_stage] ?? run.current_stage}
            </span>
          )}
          <span className="hidden text-[11px] text-muted xl:inline">
            {run.model || "默认模型"} · Tokens {run.total_input_tokens}/{run.total_output_tokens}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <Button size="sm" variant="ghost" onClick={toggleLeft}>
            {leftOpen ? <PanelLeftClose size={13} /> : <PanelLeftOpen size={13} />}
            {leftOpen ? "收起素材栏" : "展开素材栏"}
          </Button>
          <Button size="sm" variant="ghost" onClick={toggleCenter}>
            {centerOpen ? <PanelLeftClose size={13} /> : <PanelLeftOpen size={13} />}
            {centerOpen ? "收起阶段栏" : "展开阶段栏"}
          </Button>

          {isRunning && (
            <Button
              size="sm"
              variant="outline"
              onClick={() => cancelMutation.mutate()}
              disabled={cancelMutation.isPending}
            >
              <Square size={12} /> 取消任务
            </Button>
          )}

          {(run.status === "FAILED" || run.status === "CANCELLED") && (
            <Button
              size="sm"
              onClick={() => resumeMutation.mutate()}
              disabled={resumeMutation.isPending}
            >
              <RotateCcw size={12} /> 从断点继续
            </Button>
          )}

          {run.article_id && (
            <Link to={`/articles/${run.article_id}`}>
              <Button size="sm" variant="outline">
                <ExternalLink size={12} /> 独立全屏编辑器
              </Button>
            </Link>
          )}
        </div>
      </header>

      {/* 三栏主工作区（小屏自动纵向堆叠，桌面端三栏自适应收起） */}
      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        {/* 左栏：素材与仓库结构 */}
        {leftOpen && (
          <aside className="h-80 w-full shrink-0 border-b border-border lg:h-full lg:w-76 lg:border-r lg:border-b-0 xl:w-84">
            <RunMaterialSidebar
              run={run}
              onInsertImage={(url, alt) => editorRef.current?.insertImageMarkdown(url, alt)}
            />
          </aside>
        )}

        {/* 中栏：阶段进度 / 大纲 / 章节 */}
        {centerOpen && (
          <section className="h-80 w-full shrink-0 border-b border-border lg:h-full lg:w-76 lg:border-r lg:border-b-0 xl:w-84">
            <RunPipelineSidebar
              run={run}
              onJumpToSection={(heading) => editorRef.current?.scrollToSection(heading)}
            />
          </section>
        )}

        {/* 右栏：文章编辑器 + 实时预览 + 标题候选 + AI 辅助 + 去 AI 味 + 确认终稿 */}
        <section className="flex min-h-0 min-w-0 flex-1 flex-col bg-white">
          {run.article_id ? (
            <ArticleEditorWorkspace
              ref={editorRef}
              articleId={run.article_id}
              runId={run.id}
              sourceId={run.source_id}
              initialTitleCandidates={titleCandidates}
              embedded
            />
          ) : (
            <div className="flex h-full min-h-0 flex-col overflow-y-auto p-5">
              {titleCandidates.length > 0 && (
                <div className="mb-4 rounded-lg border border-border bg-muted-bg/20 p-3">
                  <div className="mb-2 text-xs font-semibold">标题候选已就绪</div>
                  <TitleCandidatesPanel
                    runId={run.id}
                    initialCandidates={titleCandidates}
                    currentTitle={run.selected_title ?? ""}
                    onSelectTitle={() =>
                      queryClient.invalidateQueries({ queryKey: ["pipeline-run", run.id] })
                    }
                  />
                </div>
              )}

              {assembledDraft ? (
                <div className="rounded-lg border border-border bg-white p-4">
                  <div className="mb-3 flex items-center justify-between border-b border-border pb-2">
                    <span className="text-xs font-semibold text-primary">
                      实时生成草稿预览（全部阶段落盘后将自动切换为可编辑工作区）
                    </span>
                    <Spinner className="h-3.5 w-3.5" />
                  </div>
                  <MarkdownPreview content={assembledDraft} />
                </div>
              ) : (
                <div className="flex flex-1 flex-col items-center justify-center gap-2 py-20 text-center">
                  {isRunning && <Spinner className="h-6 w-6" />}
                  <div className="text-sm font-medium text-foreground">
                    {isRunning
                      ? `正在执行「${STAGE_LABELS[run.current_stage] ?? "准备阶段"}」…`
                      : "尚未生成文章正文"}
                  </div>
                  <div className="max-w-md text-xs text-muted">
                    左侧可随时查阅原始素材、技术栈与核心观点；中间栏可实时查看阶段输出并调整大纲。文章生成落库后，此处将无缝进入分屏 Markdown 编辑器。
                  </div>
                </div>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
