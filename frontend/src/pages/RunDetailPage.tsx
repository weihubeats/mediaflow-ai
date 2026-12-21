import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  ArrowLeft,
  Bug,
  ChevronDown,
  ExternalLink,
  ListTree,
  PanelLeftClose,
  PanelLeftOpen,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Square,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import {
  ArticleEditorWorkspace,
  type ArticleEditorHandle,
} from "@/components/editor/ArticleEditorWorkspace";
import { TitleCandidatesPanel } from "@/components/editor/TitleCandidatesPanel";
import { MarkdownPreview } from "@/components/markdown/MarkdownPreview";
import { ContextDiagnosticsPanel } from "@/components/run/ContextDiagnosticsPanel";
import { RunFactCheckPanel } from "@/components/run/RunFactCheckPanel";
import { RunMaterialSidebar } from "@/components/run/RunMaterialSidebar";
import { RunPipelineSidebar, STAGE_LABELS } from "@/components/run/RunPipelineSidebar";
import { RunTraceWorkbench } from "@/components/run/RunTraceWorkbench";
import { Button } from "@/components/ui/Button";
import { Badge, ErrorState, Spinner } from "@/components/ui/Card";
import { Dialog } from "@/components/ui/Dialog";
import { Drawer } from "@/components/ui/Drawer";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import { activeProviderEntry, normalizeAiSettings } from "@/lib/aiConfig";
import type { FactEvidenceItem, TitleCandidate, WrittenSection } from "@/lib/types";
import { cn, truncate } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

const RUN_STATUS_LABELS: Record<string, string> = {
  PENDING: "排队中",
  RUNNING: "生成中",
  SUCCESS: "已完成",
  FAILED: "失败",
  CANCELLED: "已取消",
};

const REGEN_ARTICLE_TYPE_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "project_recommendation", label: "技术项目推荐" },
  { value: "tutorial", label: "技术教程" },
  { value: "deep_analysis", label: "技术深度分析" },
  { value: "hot_take", label: "行业热点解读" },
  { value: "opinion_commentary", label: "个人观点评论" },
  { value: "product_experience", label: "产品体验分享" },
  { value: "technical_explainer", label: "技术原理解释" },
  { value: "product_comparison", label: "产品/竞品对比" },
  { value: "", label: "自动判断类型" },
];

/** 独立创作任务详情页（三栏自适应工作台，支持侧栏收起、任务切换状态恢复、页面刷新不丢状态）。 */
export function RunDetailPage() {
  const { runId = "" } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const editorRef = useRef<ArticleEditorHandle | null>(null);
  const [factsOpen, setFactsOpen] = useState(false);
  const [contextOpen, setContextOpen] = useState(false);
  const [traceOpen, setTraceOpen] = useState(false);
  const [regenerateOpen, setRegenerateOpen] = useState(false);
  const [regenInstruction, setRegenInstruction] = useState("");
  const [regenWords, setRegenWords] = useState(3000);
  const [regenArticleType, setRegenArticleType] = useState("");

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

  // 当前 AI 配置（重新生成将使用设置里的当前模型）
  const settingsQuery = useQuery({
    queryKey: ["settings"],
    queryFn: () => api.getSettings(),
    enabled: regenerateOpen,
    staleTime: 30_000,
  });

  const regenerateMutation = useMutation({
    mutationFn: (vars: { interrupt?: boolean }) =>
      api.regenerateRun(runId, {
        instruction: regenInstruction.trim() || undefined,
        target_words: regenWords,
        interrupt: vars.interrupt,
        article_type: regenArticleType || undefined,
      }),
    onSuccess: (data) => {
      setRegenerateOpen(false);
      queryClient.invalidateQueries({ queryKey: ["pipeline-run", runId] });
      queryClient.invalidateQueries({ queryKey: ["pipeline-runs"] });
      pushToast({
        tone: "success",
        title: "已开始重新生成",
        description: "新版本生成后将写回同一篇文章，历史版本可对比/回退。",
      });
      if (data?.run?.id) navigate(`/studio/runs/${data.run.id}`);
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "重新生成失败", description: (err as ApiError).message }),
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
  // 解析设置里的当前生效供应商与模型，供重新生成弹窗提示（切换供应商/模型后此处随之变化）
  const aiSettings = normalizeAiSettings(settingsQuery.data?.ai);
  const activeProvider = activeProviderEntry(aiSettings);
  const currentModel = activeProvider
    ? `${activeProvider.name} / ${activeProvider.model || "默认模型"}`
    : "Mock 离线演示";
  const titleCandidates =
    (run.stage_outputs?.title_generation?.titles as TitleCandidate[] | undefined) ?? [];
  const writtenSections =
    ((run.stage_outputs?.writing as { sections?: WrittenSection[] } | undefined)?.sections) ?? [];
  const assembledDraft =
    (run.stage_outputs?.final_validation?.content as string | undefined) ||
    (run.stage_outputs?.deai?.content as string | undefined) ||
    (run.stage_outputs?.article_assembly?.content as string | undefined) ||
    writtenSections.map((s) => s.content).join("\n\n");
  const runTitle =
    run.selected_title || run.instruction || (run.mode === "creative" ? "创作任务" : "生成任务");
  const statusLabel = RUN_STATUS_LABELS[run.status] ?? run.status;
  const facts =
    ((run.stage_outputs?.fact_extraction as { facts?: FactEvidenceItem[] } | undefined)?.facts) ??
    [];
  const factSummary = (
    run.stage_outputs?.fact_extraction as
      | { verification_summary?: { verified?: number; total?: number } }
      | undefined
  )?.verification_summary;
  const factRisk = facts.filter(
    (f) => f.verification_status === "UNVERIFIED" || f.verification_status === "CONFLICTED",
  ).length;

  return (
    <div className="flex h-full min-h-0 flex-col bg-background">
      {/* 顶栏：返回 + 任务标题/状态 + 任务切换 + 折叠与主操作 */}
      <header className="flex h-11 shrink-0 items-center gap-2 border-b border-border bg-white px-3">
        <Link
          to="/studio"
          title="返回创作中心"
          className="inline-flex h-7 items-center gap-1 rounded-md px-1.5 text-xs font-medium text-muted transition-colors hover:bg-muted-bg hover:text-foreground"
        >
          <ArrowLeft size={14} />
          <span className="hidden xl:inline">创作中心</span>
        </Link>
        <span className="h-4 w-px shrink-0 bg-border" />

        <div className="flex min-w-0 flex-1 items-center gap-2">
          <span className="truncate text-[13px] font-semibold text-foreground" title={runTitle}>
            {runTitle}
          </span>
          <Badge
            tone={
              run.status === "SUCCESS"
                ? "success"
                : run.status === "FAILED"
                  ? "danger"
                  : isRunning
                    ? "warning"
                    : "muted"
            }
            className="shrink-0"
          >
            {statusLabel}
          </Badge>
          {isRunning && run.current_stage && (
            <span className="hidden shrink-0 text-[11px] text-primary md:inline">
              正在执行：{STAGE_LABELS[run.current_stage] ?? run.current_stage}
            </span>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {recentRuns.data && recentRuns.data.items.length > 0 && (
            <label
              className="relative inline-flex h-7 cursor-pointer items-center gap-1 rounded-md px-1.5 text-[11.5px] text-muted transition-colors hover:bg-muted-bg hover:text-foreground"
              title="切换最近生成任务"
            >
              <ChevronDown size={13} />
              切换任务
              <Select
                className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
                value={run.id}
                onChange={(e) => navigate(`/studio/runs/${e.target.value}`)}
                aria-label="切换生成任务"
              >
                {recentRuns.data.items.map((r) => (
                  <option key={r.id} value={r.id}>
                    [{RUN_STATUS_LABELS[r.status] ?? r.status}]{" "}
                    {truncate(r.selected_title || r.instruction || `${r.mode} 任务`, 34)}
                  </option>
                ))}
              </Select>
            </label>
          )}

          <span className="mx-0.5 h-4 w-px bg-border" />

          <Button
            size="sm"
            variant="ghost"
            className={cn("h-7 px-2 text-[11.5px]", leftOpen ? "text-foreground" : "text-muted")}
            onClick={toggleLeft}
            title={leftOpen ? "收起素材栏" : "展开素材栏"}
          >
            {leftOpen ? <PanelLeftClose size={13} /> : <PanelLeftOpen size={13} />}
            素材栏
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className={cn("h-7 px-2 text-[11.5px]", centerOpen ? "text-foreground" : "text-muted")}
            onClick={toggleCenter}
            title={centerOpen ? "收起阶段栏" : "展开阶段栏"}
          >
            <ListTree size={13} />
            阶段栏
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className={cn(
              "h-7 px-2 text-[11.5px]",
              factsOpen ? "text-foreground" : "text-muted",
              factRisk > 0 && "text-danger",
            )}
            onClick={() => setFactsOpen(true)}
            title="事实核查与来源证据链"
          >
            <ShieldCheck size={13} />
            事实核查
            {facts.length > 0 && (
              <span
                className={cn(
                  "rounded px-1 text-[10px] tabular-nums",
                  factRisk > 0 ? "bg-danger-bg text-danger" : "bg-muted-bg text-muted",
                )}
              >
                {factSummary?.verified ?? 0}/{factSummary?.total ?? facts.length}
              </span>
            )}
          </Button>

          <Button
            size="sm"
            variant="ghost"
            className={cn("h-7 px-2 text-[11.5px]", contextOpen ? "text-foreground" : "text-muted")}
            onClick={() => setContextOpen(true)}
            title="上下文诊断与证据追溯"
          >
            <Activity size={13} />
            上下文诊断
          </Button>

          <Button
            size="sm"
            variant="ghost"
            className={cn("h-7 px-2 text-[11.5px]", traceOpen ? "text-foreground" : "text-muted")}
            onClick={() => setTraceOpen(true)}
            title="阶段 AI 调试：Prompt / Input / Output 与阶段前后对比"
          >
            <Bug size={13} />
            AI 调试
          </Button>

          {isRunning && (
            <Button
              size="sm"
              variant="outline"
              className="h-7"
              onClick={() => cancelMutation.mutate()}
              disabled={cancelMutation.isPending}
            >
              <Square size={11} /> 取消
            </Button>
          )}

          {(run.status === "FAILED" || run.status === "CANCELLED") && (
            <Button
              size="sm"
              className="h-7"
              onClick={() => resumeMutation.mutate()}
              disabled={resumeMutation.isPending}
            >
              <RotateCcw size={11} /> 从断点继续
            </Button>
          )}

          <Button
            size="sm"
            variant="outline"
            className="h-7"
            onClick={() => {
              setRegenInstruction(run.instruction ?? "");
              setRegenWords(run.target_words ?? 3000);
              setRegenArticleType(String(run.config_snapshot?.article_type ?? ""));
              setRegenerateOpen(true);
            }}
            title={
              isRunning
                ? "中断当前任务并重新生成整篇文章"
                : "用相同素材全链路重新生成，产出写回同一篇文章"
            }
          >
            <Sparkles size={11} /> {isRunning ? "中断并重新生成" : "重新生成"}
          </Button>

          {run.article_id && (
            <Link to={`/articles/${run.article_id}`} title="在独立全屏编辑器中打开">
              <Button size="sm" variant="outline" className="h-7">
                <ExternalLink size={12} /> 全屏编辑器
              </Button>
            </Link>
          )}
        </div>
      </header>

      {/* 三栏主工作区（小屏自动纵向堆叠，桌面端三栏自适应收起） */}
      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        {/* 左栏：素材与仓库结构 */}
        {leftOpen && (
          <aside className="h-80 w-full shrink-0 border-b border-border lg:h-full lg:w-64 lg:border-r lg:border-b-0 xl:w-72">
            <RunMaterialSidebar
              run={run}
              onInsertImage={(url, alt) => editorRef.current?.insertImageMarkdown(url, alt)}
            />
          </aside>
        )}

        {/* 中栏：阶段进度 / 大纲 / 章节 */}
        {centerOpen && (
          <section className="h-80 w-full shrink-0 border-b border-border lg:h-full lg:w-64 lg:border-r lg:border-b-0 xl:w-72">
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

      {/* 事实核查与来源证据链面板 */}
      <Drawer
        open={factsOpen}
        onClose={() => setFactsOpen(false)}
        title="事实核查与来源证据链"
        subtitle={
          facts.length > 0
            ? `${facts.length} 条事实 · ${factSummary?.verified ?? 0} 条已验证 · ${factRisk} 条未验证/冲突`
            : "事实提取完成后可查看证据链"
        }
        width="42rem"
      >
        <RunFactCheckPanel
          run={run}
          onLocate={(fact) => {
            if (fact.source_url) {
              window.open(fact.source_url, "_blank", "noopener,noreferrer");
            }
          }}
        />
      </Drawer>

      {/* 上下文诊断：采集→入选→Prompt 注入→引用漏斗、预算截断与章节证据完整性 */}
      <Drawer
        open={contextOpen}
        onClose={() => setContextOpen(false)}
        title="上下文诊断"
        subtitle="依据本次运行的真实 Prompt 注入记录与预算统计，确定性审计每个 AI 阶段与章节的证据覆盖"
        width="58rem"
      >
        <ContextDiagnosticsPanel run={run} />
      </Drawer>

      {/* AI 调试工作台：阶段详情 + Prompt/Input/Output 三视图 + 阶段前后对比 */}
      <Drawer
        open={traceOpen}
        onClose={() => setTraceOpen(false)}
        title="Run 全链路 AI 调试"
        subtitle="回放历史调用的完整 Prompt、注入上下文、原始输出与阶段变化（不调用模型）"
        width="68rem"
      >
        <RunTraceWorkbench run={run} />
      </Drawer>

      {/* 重新生成：全链路重跑，写回同一篇文章；模型取设置里的当前配置 */}
      <Dialog
        open={regenerateOpen}
        onClose={() => setRegenerateOpen(false)}
        title="重新生成文章"
        width="30rem"
      >
        <div className="space-y-3">
          <p className="text-[12px] leading-relaxed text-muted">
            使用相同素材从头重新生成整篇文章。新内容将作为新版本写回同一篇文章，历史版本可随时对比与回退；原任务记录保持不变。
          </p>
          {isRunning && (
            <div className="flex items-start gap-1.5 rounded-md border border-warning/30 bg-warning-bg/50 px-2.5 py-2 text-[12px] leading-relaxed text-foreground">
              <span className="mt-0.5 shrink-0 text-warning">●</span>
              <span>
                当前任务仍在运行（
                {STAGE_LABELS[run.current_stage] ?? run.current_stage ?? "准备阶段"}）。
                开始重新生成会先中断当前任务，已完成阶段的产出保留在原任务记录中，不会写入文章。
              </span>
            </div>
          )}
          <div className="flex items-center gap-2 rounded-md border border-border bg-muted-bg px-2.5 py-2 text-[12px]">
            <span className="text-muted">本次模型</span>
            <span className="font-medium text-foreground">
              {currentModel || (run.model ? `${run.provider_name || ""} ${run.model}` : "设置中的当前模型")}
            </span>
            <Link to="/settings" className="ml-auto text-primary hover:underline" onClick={() => setRegenerateOpen(false)}>
              去设置更换模型
            </Link>
          </div>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">创作指令</span>
            <Textarea
              rows={3}
              value={regenInstruction}
              onChange={(e) => setRegenInstruction(e.target.value)}
              placeholder="想让 AI 这次重点突出什么？留空则沿用原指令"
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">目标字数</span>
            <Input
              type="number"
              min={300}
              max={20000}
              value={regenWords}
              onChange={(e) => setRegenWords(Number(e.target.value))}
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">文章类型</span>
            <Select
              aria-label="重新生成文章类型"
              value={regenArticleType}
              onChange={(e) => setRegenArticleType(e.target.value)}
            >
              {REGEN_ARTICLE_TYPE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </Select>
            <span className="mt-1 block text-[11px] text-muted">
              默认沿用当前文章类型；选择「自动判断类型」会由管线根据素材重新判定。
            </span>
          </label>
          <div className="flex justify-end gap-2 pt-1">
            <Button size="sm" variant="ghost" onClick={() => setRegenerateOpen(false)}>
              取消
            </Button>
            <Button
              size="sm"
              onClick={() => regenerateMutation.mutate({ interrupt: isRunning })}
              disabled={regenerateMutation.isPending || regenWords < 300 || regenWords > 20000}
            >
              <Sparkles size={11} />
              {regenerateMutation.isPending
                ? "正在创建…"
                : isRunning
                  ? "中断并重新生成"
                  : "开始重新生成"}
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
