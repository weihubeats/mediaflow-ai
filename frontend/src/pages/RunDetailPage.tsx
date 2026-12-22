import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  ChevronRight,
  FileText,
  GitCompare,
  History,
  RefreshCw,
  RotateCcw,
  Square,
  XCircle,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { MarkdownPreview } from "@/components/markdown/MarkdownPreview";
import { Button } from "@/components/ui/Button";
import {
  Badge,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  ErrorState,
  Spinner,
} from "@/components/ui/Card";
import { Dialog } from "@/components/ui/Dialog";
import { Checkbox, Input, Select, Textarea } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import type {
  AuthorProfileData,
  EvidenceTrace,
  EvidenceTraceEvidence,
  EvidenceTraceFact,
  GenerationDiagnostic,
  GenerationJob,
  GenerationJobDetail,
  GenerationStageRun,
  GenerationStageTimelineEntry,
  GenerationTrace,
  GenerationTraceCall,
  PlatformProfileData,
  StyleResolution,
  ValidationIssueItem,
} from "@/lib/types";
import { cn, formatDuration, formatTime } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

const JOB_STATUS_LABEL: Record<string, string> = {
  PENDING: "排队中",
  RUNNING: "生成中",
  SUCCEEDED: "已完成",
  FAILED: "失败",
  CANCELLED: "已取消",
};

const STAGE_STATUS_TONE: Record<
  string,
  "success" | "danger" | "warning" | "muted" | "info"
> = {
  SUCCESS: "success",
  FAILED: "danger",
  RUNNING: "warning",
  SKIPPED: "muted",
  PENDING: "muted",
};

const STAGE_STATUS_LABEL: Record<string, string> = {
  SUCCESS: "成功",
  FAILED: "失败",
  RUNNING: "执行中",
  SKIPPED: "跳过",
  PENDING: "待执行",
};

const VALIDATION_TONE: Record<string, "success" | "warning" | "danger" | "muted"> = {
  PASSED: "success",
  WARNING: "warning",
  BLOCKED: "danger",
  PASS: "success",
  WARN: "warning",
  FAIL: "danger",
};

const QUALITY_CATEGORY_LABELS: Record<string, string> = {
  factual: "事实质量",
  editorial: "编辑质量",
  structural: "结构质量",
  platform: "平台质量",
};

function pretty(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

function isTerminal(status: string): boolean {
  return ["SUCCEEDED", "FAILED", "CANCELLED"].includes(status);
}

type DetailTab =
  | "stage"
  | "trace"
  | "evidence"
  | "style"
  | "artifacts"
  | "validation"
  | "final";

/** 单条生成任务详情：13 阶段状态、stage_runs 调用追踪、产物、校验报告与终稿。 */
export function RunDetailPage() {
  const { runId = "" } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const setLastActiveRunId = useUiStore((s) => s.setLastActiveRunId);
  const pushToast = useUiStore((s) => s.pushToast);

  const [activeStage, setActiveStage] = useState("");
  const [activeAttemptId, setActiveAttemptId] = useState("");
  const [tab, setTab] = useState<DetailTab>("stage");
  const [retryOpen, setRetryOpen] = useState(false);
  const [retryFromStage, setRetryFromStage] = useState("");
  const [regenOpen, setRegenOpen] = useState(false);
  const [regenInstruction, setRegenInstruction] = useState("");
  const [regenWords, setRegenWords] = useState(3000);
  const [regenArticleType, setRegenArticleType] = useState("");
  const [regenInterrupt, setRegenInterrupt] = useState(false);

  useEffect(() => {
    if (runId) setLastActiveRunId(runId);
  }, [runId, setLastActiveRunId]);

  const jobQuery = useQuery({
    queryKey: ["generation-job", runId],
    queryFn: () => api.getGenerationJob(runId),
    enabled: Boolean(runId),
    refetchInterval: (query) => {
      const data = query.state.data;
      if (!data) return 1500;
      return isTerminal(data.status) ? false : 1500;
    },
  });

  const recentJobs = useQuery({
    queryKey: ["generation-jobs", { switcher: true }],
    queryFn: () => api.listGenerationJobs({ limit: 30 }),
    refetchInterval: 4000,
  });

  const catalog = useQuery({
    queryKey: ["generation", "catalog"],
    queryFn: api.generationCatalog,
    enabled: regenOpen || retryOpen,
    staleTime: 60_000,
  });

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["generation-job", runId] });
    queryClient.invalidateQueries({ queryKey: ["generation-jobs"] });
  };

  const cancelMutation = useMutation({
    mutationFn: () => api.cancelGenerationJob(runId),
    onSuccess: () => {
      invalidate();
      pushToast({ tone: "info", title: "已请求取消生成任务，已完成阶段产物保留" });
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "取消失败", description: (err as ApiError).message }),
  });

  const retryMutation = useMutation({
    mutationFn: () => api.retryGenerationJob(runId, retryFromStage || null),
    onSuccess: () => {
      setRetryOpen(false);
      invalidate();
      pushToast({
        tone: "success",
        title: retryFromStage ? `已从 ${retryFromStage} 阶段重试` : "已从失败阶段重试",
      });
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "重试失败", description: (err as ApiError).message }),
  });

  const regenMutation = useMutation({
    mutationFn: () =>
      api.regenerateGenerationJob(runId, {
        custom_instruction: regenInstruction.trim() || undefined,
        target_words: regenWords,
        article_type: regenArticleType || undefined,
        interrupt: regenInterrupt || undefined,
      }),
    onSuccess: (res) => {
      setRegenOpen(false);
      queryClient.invalidateQueries({ queryKey: ["generation-jobs"] });
      pushToast({
        tone: "success",
        title: "已创建新生成任务",
        description: "完成后将写回同一篇文章的新版本，历史版本可对比/回退",
      });
      if (res?.job?.id) navigate(`/studio/runs/${res.job.id}`);
    },
    onError: (err) =>
      pushToast({
        tone: "danger",
        title: "重新生产失败",
        description: (err as ApiError).message,
      }),
  });

  const job = jobQuery.data;

  const stageRunsByStage = useMemo(() => {
    const map = new Map<string, GenerationStageRun[]>();
    for (const row of job?.stage_runs ?? []) {
      const list = map.get(row.stage_key) ?? [];
      list.push(row);
      map.set(row.stage_key, list);
    }
    for (const list of map.values()) {
      list.sort((a, b) => a.attempt - b.attempt);
    }
    return map;
  }, [job?.stage_runs]);

  // 默认选中：失败阶段 > 执行中阶段 > 第一个有执行记录的阶段 > 第一个非待执行阶段
  useEffect(() => {
    if (!job || activeStage) return;
    const failed = job.stages.find((s) => s.status === "FAILED");
    const running = job.stages.find((s) => s.status === "RUNNING");
    const withRuns = job.stages.find((s) => (stageRunsByStage.get(s.key)?.length ?? 0) > 0);
    const anyRun = job.stages.find((s) => s.status !== "PENDING");
    const fallback = job.stages[0];
    setActiveStage((failed ?? running ?? withRuns ?? anyRun ?? fallback)?.key ?? "");
  }, [job, activeStage, stageRunsByStage]);

  const attempts = activeStage ? (stageRunsByStage.get(activeStage) ?? []) : [];
  const currentRun = useMemo(() => {
    if (!attempts.length) return null;
    return attempts.find((a) => a.id === activeAttemptId) ?? attempts[attempts.length - 1];
  }, [attempts, activeAttemptId]);

  // 切换阶段时重置 attempt 选择
  useEffect(() => {
    setActiveAttemptId("");
  }, [activeStage]);

  // 打开重新生产弹窗时带入当前配置
  useEffect(() => {
    if (!regenOpen || !job) return;
    setRegenInstruction(job.custom_instruction || "");
    setRegenWords(job.target_words || 3000);
    setRegenArticleType(job.article_type || "");
  }, [regenOpen, job]);

  if (jobQuery.isPending) {
    return (
      <div className="flex h-full items-center justify-center">
        <Spinner />
      </div>
    );
  }

  if (jobQuery.isError || !job) {
    return (
      <div className="p-8">
        <ErrorState
          message={((jobQuery.error as ApiError) ?? new Error("加载生成任务失败")).message}
        />
      </div>
    );
  }

  const running = job.status === "PENDING" || job.status === "RUNNING";
  const canRetry = job.status === "FAILED" || job.status === "CANCELLED";
  const activeStageInfo = job.stages.find((s) => s.key === activeStage);
  const validation = job.validation;
  const finalArticle = job.final_article;
  const artifacts = job.artifacts ?? {};
  const artifactKeys = Object.keys(artifacts);

  const tabButton = (key: DetailTab, label: string) => (
    <button
      key={key}
      type="button"
      onClick={() => setTab(key)}
      className={cn(
        "cursor-pointer border-b-2 px-3 py-2 text-xs font-medium transition-colors",
        tab === key
          ? "border-primary text-primary"
          : "border-transparent text-muted hover:text-foreground",
      )}
    >
      {label}
    </button>
  );

  return (
    <div className="flex h-full min-h-0">
      {/* 左侧任务切换 */}
      <aside className="hidden w-60 shrink-0 flex-col overflow-y-auto border-r border-border bg-white p-3 lg:flex">
        <div className="mb-2 flex items-center justify-between">
          <span className="text-xs font-semibold text-foreground">生成任务</span>
          <Link to="/studio" className="inline-flex items-center gap-0.5 text-[11px] text-primary">
            <ArrowLeft size={11} /> 创作中心
          </Link>
        </div>
        <div className="space-y-1">
          {(recentJobs.data?.items ?? []).map((item: GenerationJob) => (
            <Link
              key={item.id}
              to={`/studio/runs/${item.id}`}
              className={cn(
                "block rounded-md border px-2.5 py-2 text-[11.5px] transition-colors",
                item.id === runId
                  ? "border-primary/50 bg-primary/[0.05]"
                  : "border-transparent hover:bg-muted-bg/60",
              )}
            >
              <div className="flex items-center gap-1.5">
                <Badge
                  tone={
                    item.status === "SUCCEEDED"
                      ? "success"
                      : item.status === "FAILED"
                        ? "danger"
                        : item.status === "RUNNING" || item.status === "PENDING"
                          ? "warning"
                          : "muted"
                  }
                >
                  {JOB_STATUS_LABEL[item.status] ?? item.status}
                </Badge>
                <span className="truncate text-[10.5px] text-muted">{item.article_type}</span>
              </div>
              <div className="mt-1 truncate font-medium text-foreground">
                {item.custom_instruction || `目标 ${item.target_words} 字`}
              </div>
              <div className="mt-0.5 truncate text-[10.5px] text-muted">
                {item.current_stage || "—"} · {formatTime(item.created_at)}
              </div>
            </Link>
          ))}
        </div>
      </aside>

      {/* 主区域 */}
      <div className="min-w-0 flex-1 overflow-y-auto p-6">
        <div className="mx-auto max-w-5xl space-y-4">
          {/* 头部 */}
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-lg font-bold text-foreground">
                  生成任务 <span className="font-mono text-sm text-muted">{job.id}</span>
                </h1>
                <Badge tone={running ? "warning" : job.status === "SUCCEEDED" ? "success" : "muted"}>
                  {JOB_STATUS_LABEL[job.status] ?? job.status}
                </Badge>
              </div>
              <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted">
                <span>文章类型：{job.article_type}</span>
                <span>平台：{job.platform}</span>
                <span>字数：{job.target_words}</span>
                {job.model ? <span>模型：{job.model}</span> : null}
                {job.provider_name ? <span>供应商：{job.provider_name}</span> : null}
                {job.retry_count > 0 ? <span>重试次数：{job.retry_count}</span> : null}
              </div>
              {job.custom_instruction ? (
                <p className="mt-1 text-xs text-foreground">创作要求：{job.custom_instruction}</p>
              ) : null}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Link to={`/studio/compare?left=${job.id}`}>
                <Button variant="outline" size="sm">
                  <GitCompare size={13} /> 对比此 Run
                </Button>
              </Link>
              {job.article_id ? (
                <Link to={`/articles/${job.article_id}`}>
                  <Button variant="outline" size="sm">
                    <FileText size={13} /> 打开文章
                  </Button>
                </Link>
              ) : null}
              {running ? (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={cancelMutation.isPending}
                  onClick={() => cancelMutation.mutate()}
                >
                  <Square size={13} /> 取消任务
                </Button>
              ) : null}
              {canRetry ? (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={retryMutation.isPending}
                  onClick={() => {
                    setRetryFromStage(job.current_stage || "");
                    setRetryOpen(true);
                  }}
                >
                  <RotateCcw size={13} /> 重试
                </Button>
              ) : null}
              {!running ? (
                <Button size="sm" onClick={() => setRegenOpen(true)}>
                  <RefreshCw size={13} /> 重新生产
                </Button>
              ) : null}
            </div>
          </div>

          {/* 失败/取消提示 */}
          {job.error_message ? (
            <div className="flex items-start gap-2 rounded-lg border border-danger/30 bg-danger-bg/40 p-3 text-xs text-danger">
              <AlertTriangle size={15} className="mt-0.5 shrink-0" />
              <div>
                <div className="font-semibold">
                  {job.error_code || "error"}
                  {job.current_stage ? `（阶段 ${job.current_stage}）` : ""}
                </div>
                <div className="mt-0.5">{job.error_message}</div>
              </div>
            </div>
          ) : null}

          {/* 阶段进度条 */}
          <Card>
            <CardHeader className="flex items-center justify-between">
              <CardTitle>13 阶段执行进度</CardTitle>
              <span className="text-[11px] text-muted">
                {job.stages.filter((s) => s.status === "SUCCESS").length}/13 成功
                {job.total_duration_ms > 0
                  ? ` · 累计 ${formatDuration(job.total_duration_ms)}`
                  : ""}
                {job.total_input_tokens + job.total_output_tokens > 0
                  ? ` · tokens ${job.total_input_tokens}/${job.total_output_tokens}`
                  : ""}
              </span>
            </CardHeader>
            <CardContent className="p-2">
              <div className="grid grid-cols-1 gap-1 sm:grid-cols-2 lg:grid-cols-3">
                {job.stages.map((stage, idx) => {
                  const active = stage.key === activeStage;
                  const stageStatus = stage.status ?? "PENDING";
                  return (
                    <button
                      key={stage.key}
                      type="button"
                      onClick={() => {
                        setActiveStage(stage.key);
                        setTab("stage");
                      }}
                      className={cn(
                        "flex cursor-pointer items-center gap-2 rounded-md border px-2.5 py-2 text-left text-[11.5px] transition-colors",
                        active
                          ? "border-primary bg-primary/[0.05]"
                          : "border-border hover:bg-muted-bg/50",
                      )}
                    >
                      <span
                        className={cn(
                          "inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[10px] font-semibold",
                          stageStatus === "SUCCESS"
                            ? "bg-success-bg text-success"
                            : stageStatus === "FAILED"
                              ? "bg-danger-bg text-danger"
                              : stageStatus === "RUNNING"
                                ? "bg-warning-bg text-warning"
                                : "bg-muted-bg text-muted",
                        )}
                      >
                        {idx + 1}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="flex items-center gap-1.5">
                          <span className="truncate font-medium text-foreground">
                            {stage.label}
                          </span>
                          <Badge tone={STAGE_STATUS_TONE[stageStatus] ?? "muted"}>
                            {STAGE_STATUS_LABEL[stageStatus] ?? stageStatus}
                          </Badge>
                        </span>
                        <span className="mt-0.5 block truncate font-mono text-[10px] text-muted">
                          {stage.key}
                          {stage.attempt ? ` · 第 ${stage.attempt} 次` : ""}
                          {stage.duration_ms != null
                            ? ` · ${formatDuration(stage.duration_ms)}`
                            : ""}
                        </span>
                      </span>
                      <ChevronRight size={13} className="shrink-0 text-muted" />
                    </button>
                  );
                })}
              </div>
            </CardContent>
          </Card>

          {/* 详情标签 */}
          <Card>
            <CardHeader className="p-0">
              <div className="flex flex-wrap items-center px-2">
                {tabButton("stage", "阶段详情")}
                {tabButton("trace", "执行时间线")}
                {tabButton("evidence", "证据追踪")}
                {tabButton("style", "风格与生效")}
                {tabButton("artifacts", `产物 (${artifactKeys.length})`)}
                {tabButton("validation", "校验报告")}
                {tabButton("final", "终稿")}
              </div>
            </CardHeader>
            <CardContent>
              {tab === "stage" ? (
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <span className="font-semibold text-foreground">
                      {activeStageInfo?.label ?? activeStage}
                    </span>
                    <span className="font-mono text-[11px] text-muted">{activeStage}</span>
                    {activeStageInfo ? (
                      <Badge
                        tone={
                          STAGE_STATUS_TONE[activeStageInfo.status ?? "PENDING"] ?? "muted"
                        }
                      >
                        {STAGE_STATUS_LABEL[activeStageInfo.status ?? "PENDING"] ??
                          activeStageInfo.status}
                      </Badge>
                    ) : null}
                    {activeStageInfo?.writes ? (
                      <span className="text-[11px] text-muted">
                        写入 <span className="font-mono">{activeStageInfo.writes}</span>
                      </span>
                    ) : null}
                    {activeStageInfo?.output_schema ? (
                      <span className="text-[11px] text-muted">
                        Schema <span className="font-mono">{activeStageInfo.output_schema}</span>
                      </span>
                    ) : null}
                  </div>

                  {attempts.length === 0 ? (
                    <div className="rounded-md border border-dashed border-border p-6 text-center text-xs text-muted">
                      该阶段尚未执行（无 stage_run 记录）
                    </div>
                  ) : (
                    <>
                      {attempts.length > 1 ? (
                        <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                          <span className="text-muted">执行记录：</span>
                          {attempts.map((a) => {
                            const selected = currentRun?.id === a.id;
                            return (
                              <button
                                key={a.id}
                                type="button"
                                onClick={() => setActiveAttemptId(a.id)}
                                className={cn(
                                  "cursor-pointer rounded border px-2 py-0.5",
                                  selected
                                    ? "border-primary bg-primary text-white"
                                    : "border-border bg-white text-muted hover:text-foreground",
                                )}
                              >
                                第 {a.attempt} 次 · {STAGE_STATUS_LABEL[a.status] ?? a.status}
                              </button>
                            );
                          })}
                        </div>
                      ) : null}

                      {currentRun ? <StageRunDetail run={currentRun} /> : null}
                    </>
                  )}
                </div>
              ) : null}

              {tab === "trace" ? (
                <TraceTab
                  job={job}
                  trace={job.trace ?? null}
                  diagnostics={job.diagnostics ?? []}
                  onOpenStage={(stageKey) => {
                    setActiveStage(stageKey);
                    setTab("stage");
                  }}
                />
              ) : null}

              {tab === "evidence" ? (
                <EvidenceTab trace={job.evidence_trace ?? null} />
              ) : null}

              {tab === "style" ? <StyleTab job={job} /> : null}

              {tab === "artifacts" ? (
                artifactKeys.length === 0 ? (
                  <div className="py-6 text-center text-xs text-muted">暂无已写入产物</div>
                ) : (
                  <div className="space-y-2">
                    {artifactKeys.map((key) => (
                      <details
                        key={key}
                        className="rounded-md border border-border bg-muted-bg/20 p-2"
                      >
                        <summary className="cursor-pointer text-xs font-medium text-foreground">
                          <span className="font-mono">{key}</span>
                        </summary>
                        <pre className="mt-2 max-h-72 overflow-auto rounded bg-white p-2 text-[11px] leading-relaxed text-muted">
                          {pretty(artifacts[key])}
                        </pre>
                      </details>
                    ))}
                  </div>
                )
              ) : null}

              {tab === "validation" ? (
                validation ? (
                  <div className="space-y-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge tone={VALIDATION_TONE[validation.status] ?? "muted"}>
                        {validation.status}
                      </Badge>
                      <span className="text-xs text-muted">
                        {validation.publishable ? "可发布" : "不可直接发布"}
                        {validation.requires_confirmation ? " · 需人工确认" : ""}
                      </span>
                      <span className="font-mono text-[10.5px] text-muted">
                        hash {validation.content_hash}
                      </span>
                    </div>
                    {validation.summary ? (
                      <p className="text-xs text-foreground">{validation.summary}</p>
                    ) : null}
                    {validation.layers ? (
                      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                        {Object.entries(validation.layers).map(([layer, state]) => (
                          <div
                            key={layer}
                            className="rounded-md border border-border bg-muted-bg/20 px-2.5 py-2"
                          >
                            <div className="text-[10.5px] text-muted">
                              {QUALITY_CATEGORY_LABELS[layer] ?? layer}
                            </div>
                            <div className="mt-1">
                              <Badge tone={VALIDATION_TONE[state] ?? "muted"}>{state}</Badge>
                            </div>
                          </div>
                        ))}
                      </div>
                    ) : null}
                    <IssueGroup title="阻断项 blockers" issues={validation.blockers} />
                    <IssueGroup title="警告 warnings" issues={validation.warnings} />
                    <IssueGroup title="建议 suggestions" issues={validation.suggestions} />
                    {validation.fix_tasks?.length ? (
                      <div>
                        <div className="mb-1 text-xs font-semibold text-foreground">
                          质量修订任务（{validation.fix_tasks.length}）
                        </div>
                        <ul className="space-y-1">
                          {validation.fix_tasks.map((task) => (
                            <li
                              key={task.task_id}
                              className="rounded-md border border-border bg-muted-bg/20 px-2.5 py-1.5 text-[11.5px]"
                            >
                              <div className="flex flex-wrap items-center gap-1.5">
                                <Badge tone="info">
                                  {QUALITY_CATEGORY_LABELS[task.category] ?? task.category}
                                </Badge>
                                <span className="font-mono text-[10.5px] text-muted">
                                  {task.action}
                                </span>
                                <Badge
                                  tone={
                                    task.status === "applied"
                                      ? "success"
                                      : task.status === "failed"
                                        ? "danger"
                                        : "warning"
                                  }
                                >
                                  {task.status}
                                </Badge>
                                <span className="text-[10.5px] text-muted">
                                  Issue {task.issue_ids.length} 条
                                </span>
                              </div>
                              <div className="mt-0.5 text-foreground">{task.instruction}</div>
                              {task.error ? (
                                <div className="mt-0.5 text-[10.5px] text-danger">
                                  {task.error}
                                </div>
                              ) : null}
                            </li>
                          ))}
                        </ul>
                      </div>
                    ) : null}
                  </div>
                ) : (
                  <div className="py-6 text-center text-xs text-muted">
                    终审阶段尚未产出校验报告
                  </div>
                )
              ) : null}

              {tab === "final" ? (
                finalArticle ? (
                  <div className="space-y-3">
                    <div className="flex flex-wrap items-center gap-2 text-xs">
                      <span className="text-sm font-semibold text-foreground">
                        {finalArticle.title}
                      </span>
                      <Badge tone={VALIDATION_TONE[finalArticle.gate_status] ?? "muted"}>
                        {finalArticle.gate_status}
                      </Badge>
                      <span className="text-muted">{finalArticle.word_count} 字</span>
                      {job.article_id ? (
                        <Link
                          to={`/articles/${job.article_id}`}
                          className="text-primary hover:underline"
                        >
                          在编辑器中打开 →
                        </Link>
                      ) : null}
                    </div>
                    {finalArticle.evidence_used?.length ? (
                      <div className="flex flex-wrap gap-1">
                        {finalArticle.evidence_used.map((id) => (
                          <Badge key={id} tone="info">
                            {id}
                          </Badge>
                        ))}
                      </div>
                    ) : null}
                    <div className="rounded-lg border border-border bg-white p-4">
                      <MarkdownPreview content={finalArticle.content} />
                    </div>
                  </div>
                ) : (
                  <div className="py-6 text-center text-xs text-muted">尚未生成终稿</div>
                )
              ) : null}
            </CardContent>
          </Card>
        </div>
      </div>

      {/* 重试弹窗 */}
      <Dialog
        open={retryOpen}
        onClose={() => setRetryOpen(false)}
        title="重试生成任务"
        width="30rem"
      >
        <div className="space-y-3 text-xs">
          <p className="text-muted">
            默认仅从失败/中断阶段继续，已完成阶段的产物保留；也可手动指定从哪个阶段重新执行（该阶段及之后产物将被清除）。
          </p>
          <div>
            <label className="mb-1 block text-xs font-medium text-muted">起始阶段</label>
            <Select
              value={retryFromStage}
              onChange={(e) => setRetryFromStage(e.target.value)}
              aria-label="起始阶段"
            >
              <option value="">自动（从失败阶段继续）</option>
              {(catalog.data?.stages ?? job.stages).map((s) => (
                <option key={s.key} value={s.key}>
                  {s.label}（{s.key}）
                </option>
              ))}
            </Select>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="outline" size="sm" onClick={() => setRetryOpen(false)}>
              取消
            </Button>
            <Button
              size="sm"
              disabled={retryMutation.isPending}
              onClick={() => retryMutation.mutate()}
            >
              {retryMutation.isPending ? "提交中…" : "确认重试"}
            </Button>
          </div>
        </div>
      </Dialog>

      {/* 重新生产弹窗 */}
      <Dialog
        open={regenOpen}
        onClose={() => setRegenOpen(false)}
        title="重新生产（写回同一篇文章新版本）"
        width="32rem"
      >
        <div className="space-y-3 text-xs">
          <div>
            <label className="mb-1 block font-medium text-muted">文章类型</label>
            <Select
              value={regenArticleType}
              onChange={(e) => setRegenArticleType(e.target.value)}
              aria-label="重新生产文章类型"
            >
              {(catalog.data?.article_types ?? []).map((item) => (
                <option key={item.key} value={item.key}>
                  {item.label}
                </option>
              ))}
            </Select>
          </div>
          <div>
            <label className="mb-1 block font-medium text-muted">目标字数</label>
            <Input
              type="number"
              min={300}
              max={20000}
              value={regenWords}
              onChange={(e) => setRegenWords(Number(e.target.value) || 0)}
              aria-label="重新生产目标字数"
            />
          </div>
          <div>
            <label className="mb-1 block font-medium text-muted">创作要求</label>
            <Textarea
              className="min-h-20"
              value={regenInstruction}
              onChange={(e) => setRegenInstruction(e.target.value)}
              aria-label="重新生产创作要求"
            />
          </div>
          <label className="flex cursor-pointer items-start gap-2 rounded-md border border-border p-2">
            <Checkbox
              className="mt-0.5"
              checked={regenInterrupt}
              onChange={(e) => setRegenInterrupt(e.target.checked)}
            />
            <span>
              <span className="block font-medium text-foreground">
                若当前任务仍在运行则先中断
              </span>
              <span className="text-[11px] text-muted">不勾选时，任务进行中会拒绝重新生产</span>
            </span>
          </label>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="outline" size="sm" onClick={() => setRegenOpen(false)}>
              取消
            </Button>
            <Button
              size="sm"
              disabled={regenMutation.isPending}
              onClick={() => regenMutation.mutate()}
            >
              {regenMutation.isPending ? "提交中…" : "开始重新生产"}
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
}


function TraceTab({
  job,
  trace,
  diagnostics,
  onOpenStage,
}: {
  job: GenerationJobDetail;
  trace: GenerationTrace | null;
  diagnostics: GenerationDiagnostic[];
  onOpenStage: (stageKey: string) => void;
}) {
  if (!trace || !trace.timeline?.length) {
    return (
      <div className="py-6 text-center text-xs text-muted">
        暂无执行时间线（阶段尚未执行）
      </div>
    );
  }
  const summary = trace.summary;
  return (
    <div className="space-y-3 text-xs">
      <div className="grid grid-cols-2 gap-2 rounded-md border border-border bg-muted-bg/20 p-3 md:grid-cols-4 lg:grid-cols-6">
        <Meta label="阶段" value={`${summary.stage_count}`} />
        <Meta label="成功 / 失败" value={`${summary.status_counts?.SUCCESS ?? 0} / ${summary.status_counts?.FAILED ?? 0}`} />
        <Meta label="重试阶段" value={`${summary.retry_count}`} />
        <Meta label="模型调用" value={`${summary.call_count}`} />
        <Meta label="Tokens 入/出" value={`${summary.input_tokens} / ${summary.output_tokens}`} />
        <Meta label="总耗时" value={formatDuration(job.total_duration_ms || 0)} />
      </div>

      {diagnostics.length > 0 ? (
        <div className="space-y-1.5">
          <div className="flex items-center gap-1.5 font-semibold text-foreground">
            <Activity size={13} /> 问题定位（{diagnostics.length}）
          </div>
          {diagnostics.map((diag, index) => (
            <div
              key={`${diag.code}-${index}`}
              className={cn(
                "rounded-md border px-2.5 py-2",
                diag.severity === "blocker" || diag.severity === "error"
                  ? "border-danger/30 bg-danger-bg/30"
                  : diag.severity === "warning"
                    ? "border-warning/40 bg-warning-bg/30"
                    : "border-border bg-muted-bg/20",
              )}
            >
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge
                  tone={
                    diag.severity === "blocker" || diag.severity === "error"
                      ? "danger"
                      : diag.severity === "warning"
                        ? "warning"
                        : "info"
                  }
                >
                  {diag.severity}
                </Badge>
                <span className="font-mono text-[10px] text-muted">{diag.code}</span>
                {diag.stage_key ? (
                  <button
                    type="button"
                    onClick={() => onOpenStage(diag.stage_key)}
                    className="cursor-pointer text-[10.5px] text-primary hover:underline"
                  >
                    阶段 {diag.stage_key} →
                  </button>
                ) : null}
                {diag.task ? (
                  <span className="text-[10.5px] text-muted">任务 {diag.task}</span>
                ) : null}
              </div>
              <div className="mt-1 font-medium text-foreground">{diag.title}</div>
              <div className="mt-0.5 text-[11px] text-muted">{diag.message}</div>
              {diag.fix_suggestion ? (
                <div className="mt-0.5 text-[10.5px] text-muted">
                  修复建议：{diag.fix_suggestion}
                </div>
              ) : null}
              {diag.related_calls?.length ? (
                <div className="mt-0.5 flex flex-wrap items-center gap-1 text-[10.5px] text-muted">
                  关联模型调用：
                  {diag.related_calls.slice(0, 4).map((call, callIndex) => (
                    <span key={callIndex} className="rounded bg-muted-bg px-1.5 py-0.5 font-mono">
                      {String(call.prompt_key || "")} @{String(call.stage_key || "")}
                    </span>
                  ))}
                </div>
              ) : null}
            </div>
          ))}
        </div>
      ) : null}

      <div className="space-y-1.5">
        <div className="font-semibold text-foreground">阶段执行时间线</div>
        {trace.timeline.map((stage, index) => (
          <StageTimelineRow
            key={stage.stage_key}
            index={index + 1}
            stage={stage}
            onOpenStage={onOpenStage}
          />
        ))}
      </div>

      <div className="space-y-1.5">
        <div className="font-semibold text-foreground">
          模型调用记录（{trace.calls?.length ?? 0}）
        </div>
        {(trace.calls ?? []).map((call, index) => (
          <TraceCallCard key={index} call={call} />
        ))}
      </div>
    </div>
  );
}

function StageTimelineRow({
  index,
  stage,
  onOpenStage,
}: {
  index: number;
  stage: GenerationStageTimelineEntry;
  onOpenStage: (stageKey: string) => void;
}) {
  return (
    <details className="rounded-md border border-border bg-muted-bg/10 p-2">
      <summary className="cursor-pointer">
        <span className="inline-flex w-full flex-wrap items-center gap-1.5">
          <span className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-muted-bg text-[10px] font-semibold text-muted">
            {index}
          </span>
          <span className="font-medium text-foreground">{stage.label}</span>
          <span className="font-mono text-[10px] text-muted">{stage.stage_key}</span>
          <Badge tone={STAGE_STATUS_TONE[stage.status] ?? "muted"}>
            {STAGE_STATUS_LABEL[stage.status] ?? stage.status}
          </Badge>
          {stage.retry_count > 0 ? (
            <Badge tone="warning">重试 {stage.retry_count} 次</Badge>
          ) : null}
          <span className="text-[10.5px] text-muted">
            {stage.duration_ms != null ? formatDuration(stage.duration_ms) : "—"}
            {stage.model ? ` · ${stage.model}` : ""}
            {stage.prompt_key ? ` · ${stage.prompt_key}` : ""}
            {stage.prompt_version ? `@${stage.prompt_version}` : ""}
            {stage.input_tokens || stage.output_tokens
              ? ` · tokens ${stage.input_tokens}/${stage.output_tokens}`
              : ""}
          </span>
          <button
            type="button"
            onClick={(event) => {
              event.preventDefault();
              onOpenStage(stage.stage_key);
            }}
            className="ml-auto cursor-pointer text-[10.5px] text-primary hover:underline"
          >
            查看阶段详情 →
          </button>
        </span>
      </summary>
      <div className="mt-2 space-y-2 text-[11px]">
        {stage.error_message ? (
          <div className="rounded border border-danger/30 bg-danger-bg/30 p-2 text-danger">
            {stage.error_code}: {stage.error_message}
          </div>
        ) : null}
        <div className="grid gap-2 md:grid-cols-2">
          <div>
            <div className="font-medium text-muted">输入数据 input_snapshot</div>
            <pre className="mt-1 max-h-52 overflow-auto whitespace-pre-wrap rounded bg-white p-2 text-[10.5px] text-muted">
              {pretty(stage.input_snapshot)}
            </pre>
          </div>
          <div>
            <div className="font-medium text-muted">输出数据 output</div>
            <pre className="mt-1 max-h-52 overflow-auto whitespace-pre-wrap rounded bg-white p-2 text-[10.5px] text-muted">
              {pretty(stage.output)}
            </pre>
          </div>
        </div>
        {stage.attempts.length > 1 ? (
          <div className="space-y-1">
            <div className="font-medium text-muted">重试记录</div>
            {stage.attempts.map((attempt) => (
              <div key={attempt.id} className="rounded border border-border bg-white p-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <Badge tone={STAGE_STATUS_TONE[attempt.status] ?? "muted"}>
                    第 {attempt.attempt} 次 · {STAGE_STATUS_LABEL[attempt.status] ?? attempt.status}
                  </Badge>
                  <span className="text-[10.5px] text-muted">
                    {attempt.started_at ?? "—"} → {attempt.finished_at ?? "—"}
                    {attempt.duration_ms != null ? ` · ${formatDuration(attempt.duration_ms)}` : ""}
                  </span>
                </div>
                {attempt.error_message ? (
                  <div className="mt-1 text-[10.5px] text-danger">
                    {attempt.error_code}: {attempt.error_message}
                  </div>
                ) : null}
              </div>
            ))}
          </div>
        ) : null}
        {stage.calls.length > 0 ? (
          <div className="space-y-1">
            <div className="font-medium text-muted">
              阶段内模型调用（{stage.calls.length}）
            </div>
            {stage.calls.map((call, callIndex) => (
              <TraceCallCard key={callIndex} call={call} compact />
            ))}
          </div>
        ) : (
          <div className="text-[10.5px] text-muted">该阶段无模型调用（确定性规则阶段）</div>
        )}
      </div>
    </details>
  );
}

function TraceCallCard({
  call,
  compact,
}: {
  call: GenerationTraceCall;
  compact?: boolean;
}) {
  return (
    <details className="rounded-md border border-border bg-muted-bg/20 p-2 text-[11px]">
      <summary className="cursor-pointer font-medium text-foreground">
        <span className="font-mono">{call.prompt_key}</span>
        {call.stage_key ? (
          <span className="ml-1.5 text-[10px] text-muted">
            {call.stage_key} · 第 {call.attempt ?? 1} 次
          </span>
        ) : null}
        {call.model ? <span className="ml-2 text-muted">{call.model}</span> : null}
        {call.error ? <span className="ml-2 text-danger">{call.error}</span> : null}
        {typeof call.duration_ms === "number" ? (
          <span className="ml-2 text-muted">{formatDuration(call.duration_ms)}</span>
        ) : null}
      </summary>
      <div className="mt-2 space-y-2">
        <div className="flex flex-wrap items-center gap-1.5 text-[10.5px] text-muted">
          {call.prompt_version ? <Badge tone="info">版本 {call.prompt_version}</Badge> : null}
          {call.prompt_hash ? (
            <span className="font-mono">{String(call.prompt_hash).slice(0, 8)}</span>
          ) : null}
          {call.template_source ? <span>模板来源 {call.template_source}</span> : null}
          <span>
            Tokens {call.input_tokens ?? "—"} / {call.output_tokens ?? "—"}
          </span>
        </div>
        {!compact && call.model_parameters ? (
          <div>
            <div className="mb-0.5 font-medium text-muted">模型参数</div>
            <pre className="max-h-40 overflow-auto whitespace-pre-wrap rounded bg-white p-2 text-[10.5px] text-muted">
              {pretty(call.model_parameters)}
            </pre>
          </div>
        ) : null}
        {call.variables_snapshot ? (
          <details>
            <summary className="cursor-pointer font-medium text-muted">变量快照</summary>
            <pre className="mt-1 max-h-52 overflow-auto whitespace-pre-wrap rounded bg-white p-2 text-[10.5px] text-muted">
              {pretty(call.variables_snapshot)}
            </pre>
          </details>
        ) : null}
        {call.rendered_prompt || call.prompt_content ? (
          <details>
            <summary className="cursor-pointer font-medium text-muted">实际渲染 Prompt</summary>
            <pre className="mt-1 max-h-60 overflow-auto whitespace-pre-wrap rounded bg-white p-2 text-[10.5px] text-muted">
              {String(call.rendered_prompt ?? call.prompt_content)}
            </pre>
          </details>
        ) : null}
        {call.raw_output || call.error ? (
          <div>
            <div className="mb-0.5 font-medium text-muted">原始模型输出</div>
            <pre className="max-h-60 overflow-auto whitespace-pre-wrap rounded bg-white p-2 text-[10.5px] text-muted">
              {String(call.error || call.raw_output)}
            </pre>
          </div>
        ) : null}
      </div>
    </details>
  );
}

function EvidenceTab({ trace }: { trace: EvidenceTrace | null }) {
  if (!trace) {
    return (
      <div className="py-6 text-center text-xs text-muted">
        暂无证据追踪（该 Run 尚未生成 EvidenceStore / Fact Ledger）
      </div>
    );
  }
  const summary = trace.summary;
  return (
    <div className="space-y-3 text-xs">
      <div className="grid grid-cols-2 gap-2 rounded-md border border-border bg-muted-bg/20 p-3 md:grid-cols-4 lg:grid-cols-6">
        <Meta label="关键事实" value={`${summary.fact_count}`} />
        <Meta label="Evidence" value={`${summary.evidence_count}`} />
        <Meta label="源码/测试证据" value={`${summary.source_evidence_count}`} />
        <Meta label="官方声明" value={`${summary.official_claim_count}`} />
        <Meta label="源码已验证" value={`${summary.source_verified_count}`} />
        <Meta label="人工确认" value={`${summary.human_confirmed_count}`} />
      </div>

      {trace.lost_source_evidence?.length ? (
        <div className="space-y-1.5">
          <div className="font-semibold text-foreground">
            未进入最终文章的源码证据（{trace.lost_source_evidence.length}）
          </div>
          {trace.lost_source_evidence.map((item) => (
            <div
              key={item.evidence_id}
              className="rounded-md border border-warning/40 bg-warning-bg/30 p-2.5 text-[11.5px]"
            >
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge tone="warning">{item.evidence_id}</Badge>
                <span className="font-medium">最后出现：{item.last_seen_stage}</span>
                <span className="text-muted">丢失阶段：{item.dropped_at_stage}</span>
              </div>
              <div className="mt-1 text-foreground">{item.claim}</div>
              <div className="mt-0.5 text-[10.5px] text-muted">
                来源：{item.source_file || "—"}
                {item.line_range ? `:${item.line_range[0]}-${item.line_range[1]}` : ""}
                {item.commit_sha ? ` · commit ${item.commit_sha}` : ""}
                {item.source_url ? ` · ${item.source_url}` : ""}
              </div>
            </div>
          ))}
        </div>
      ) : null}

      {trace.missing_evidence_ids?.length ? (
        <div className="rounded-md border border-danger/30 bg-danger-bg/30 p-2.5 text-[11.5px] text-danger">
          引用了不存在的 Evidence：{trace.missing_evidence_ids.join("、")}
        </div>
      ) : null}

      <div className="space-y-1.5">
        <div className="font-semibold text-foreground">关键事实反向追踪（{trace.facts.length}）</div>
        {trace.facts.length === 0 ? (
          <div className="text-[11.5px] text-muted">该 Run 没有记录 Fact Ledger。</div>
        ) : (
          trace.facts.map((fact) => <FactTraceCard key={fact.fact_id} fact={fact} />)
        )}
      </div>

      <div className="space-y-1.5">
        <div className="font-semibold text-foreground">Evidence 证据链（{trace.evidence.length}）</div>
        {trace.evidence.map((item) => (
          <EvidenceTraceCard key={item.evidence_id} item={item} />
        ))}
      </div>
    </div>
  );
}

function FactTraceCard({ fact }: { fact: EvidenceTraceFact }) {
  return (
    <details className="rounded-md border border-border bg-muted-bg/10 p-2.5">
      <summary className="cursor-pointer">
        <span className="flex flex-wrap items-center gap-1.5">
          <Badge tone="info">{fact.fact_id || "fact"}</Badge>
          <span className="font-medium text-foreground">{fact.claim}</span>
          {fact.official_claim ? <Badge tone="warning">官方声明</Badge> : null}
          {fact.source_verified ? <Badge tone="success">源码验证</Badge> : null}
          {fact.human_confirmed ? <Badge tone="success">人工确认</Badge> : null}
          {fact.used_in_article ? <Badge tone="muted">已入文</Badge> : <Badge tone="warning">未入文</Badge>}
        </span>
      </summary>
      <div className="mt-2 space-y-1 text-[11px]">
        <div className="text-muted">
          章节：{fact.section_id || "—"} · 段落 {fact.paragraph_index ?? 0} · 证据：
          {fact.evidence_ids.join("、") || "—"}
          {fact.numbers.length ? ` · 数字：${fact.numbers.join("、")}` : ""}
        </div>
        {fact.article_excerpt ? (
          <div className="rounded bg-white p-2 text-[10.5px] text-muted">
            文章段落：{fact.article_excerpt}
          </div>
        ) : null}
        {fact.missing_evidence_ids.length ? (
          <div className="text-danger">
            缺失证据：{fact.missing_evidence_ids.join("、")}
          </div>
        ) : null}
      </div>
    </details>
  );
}

function EvidenceTraceCard({ item }: { item: EvidenceTraceEvidence }) {
  return (
    <details className="rounded-md border border-border bg-muted-bg/10 p-2.5">
      <summary className="cursor-pointer">
        <span className="flex flex-wrap items-center gap-1.5">
          <Badge tone="info">{item.evidence_id}</Badge>
          <Badge tone={item.used_in_article ? "success" : "muted"}>
            {item.used_in_article ? "已用于文章" : "未用于文章"}
          </Badge>
          {item.official_claim ? <Badge tone="warning">官方声明</Badge> : null}
          {item.source_verified ? <Badge tone="success">源码验证</Badge> : null}
          {item.human_confirmed ? <Badge tone="success">人工确认</Badge> : null}
          <span className="text-[10.5px] text-muted">
            {item.evidence_type} · {item.verification_status}
          </span>
        </span>
      </summary>
      <div className="mt-2 space-y-1 text-[11px]">
        <div className="font-medium text-foreground">{item.claim}</div>
        <div className="text-muted">{item.content}</div>
        <div className="grid gap-1 text-[10.5px] text-muted md:grid-cols-2">
          <div>来源文件：{item.source_file || "—"}</div>
          <div>行号：{item.line_range ? `${item.line_range[0]}-${item.line_range[1]}` : "—"}</div>
          <div>Git commit：{item.commit_sha || "—"}</div>
          <div>来源 URL：{item.source_url || "—"}</div>
          <div>Source ID：{item.source_id || "—"}（{item.source_type || "—"}）</div>
          <div>
            引用阶段：{item.used_in_stages.join(" → ") || "—"}
          </div>
        </div>
        {item.used_fact_ids.length ? (
          <div className="text-[10.5px] text-muted">
            关联事实：{item.used_fact_ids.join("、")}
          </div>
        ) : null}
      </div>
    </details>
  );
}

function StyleTab({ job }: { job: GenerationJobDetail }) {
  const resolution =
    job.style?.resolution ??
    ((job.artifacts?.style_resolution as StyleResolution | undefined) ?? null);
  const author =
    job.style?.author_profile ??
    ((job.artifacts?.author_profile as AuthorProfileData | undefined) ?? null);
  const platform =
    job.style?.platform_profile ??
    ((job.artifacts?.platform_profile as PlatformProfileData | undefined) ?? null);
  const effective = resolution?.effective ?? {};
  const priorityLabels: Record<string, string> = {
    fact_constraints: "事实约束",
    custom_instruction: "用户显式创作指令",
    author_profile: "用户作者风格",
    platform_profile: "平台表达规范",
    article_type: "文章类型默认表达建议",
  };
  return (
    <div className="space-y-3 text-xs">
      <div className="rounded-md border border-border bg-muted-bg/20 p-3">
        <div className="font-semibold text-foreground">为什么这篇文章写成了这样</div>
        <div className="mt-1 text-[11.5px] text-muted">
          {resolution?.summary || "该 Run 没有记录 StyleResolution（可能是旧任务）。"}
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px]">
          <span className="text-muted">优先级：</span>
          {(resolution?.priority ?? []).map((layer, index) => (
            <span key={layer} className="flex items-center gap-1">
              <Badge tone="info">{priorityLabels[layer] ?? layer}</Badge>
              {index < (resolution?.priority.length ?? 0) - 1 ? (
                <span className="text-muted">&gt;</span>
              ) : null}
            </span>
          ))}
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px] text-muted">
          <span>文章类型：</span>
          <Badge tone="muted">
            {(resolution?.article_type_label || resolution?.article_type_key || job.article_type || "—")}
          </Badge>
          <span>平台：</span>
          <Badge tone="muted">{platform?.label || job.platform || "—"}</Badge>
          <span>目标字数：{job.target_words}</span>
        </div>
      </div>

      {(resolution?.conflicts?.length ?? 0) > 0 ? (
        <div className="space-y-2">
          <div className="font-semibold text-foreground">
            风格层级冲突与裁决（{resolution!.conflicts.length}）
          </div>
          {resolution!.conflicts.map((conflict, index) => (
            <div
              key={`${conflict.field}-${index}`}
              className="rounded-md border border-amber-200 bg-amber-50/60 p-2.5 text-[11.5px]"
            >
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge tone="warning">{conflict.field}</Badge>
                <span>
                  {priorityLabels[conflict.higher_layer] ?? conflict.higher_layer} &gt;{" "}
                  {priorityLabels[conflict.lower_layer] ?? conflict.lower_layer}
                </span>
                <Badge tone="success">生效：{priorityLabels[conflict.winner] ?? conflict.winner}</Badge>
              </div>
              <div className="mt-1 text-muted">
                高层取值：{conflict.higher_value || "—"}
                <br />
                低层取值：{conflict.lower_value || "—"}
              </div>
              <div className="mt-1">{conflict.message}</div>
              <div className="mt-0.5 text-muted">{conflict.resolution}</div>
            </div>
          ))}
        </div>
      ) : (
        <div className="text-[11.5px] text-muted">本次未检测到层级冲突。</div>
      )}

      <div className="grid gap-2 lg:grid-cols-3">
        <details className="rounded-md border border-border p-2" open>
          <summary className="cursor-pointer font-medium">生效作者档案</summary>
          <pre className="mt-1 max-h-72 overflow-auto whitespace-pre-wrap rounded bg-muted-bg/30 p-2 text-[11px] text-muted">
            {pretty(author)}
          </pre>
        </details>
        <details className="rounded-md border border-border p-2" open>
          <summary className="cursor-pointer font-medium">生效平台规范</summary>
          <pre className="mt-1 max-h-72 overflow-auto whitespace-pre-wrap rounded bg-muted-bg/30 p-2 text-[11px] text-muted">
            {pretty(platform)}
          </pre>
        </details>
        <details className="rounded-md border border-border p-2" open>
          <summary className="cursor-pointer font-medium">最终生效风格</summary>
          <pre className="mt-1 max-h-72 overflow-auto whitespace-pre-wrap rounded bg-muted-bg/30 p-2 text-[11px] text-muted">
            {pretty(effective)}
          </pre>
        </details>
      </div>

      {(resolution?.learned_rules?.length ?? 0) > 0 ? (
        <div className="rounded-md border border-border p-2">
          <div className="font-medium">已批准范文规则（作者侧补充）</div>
          <ul className="mt-1 list-disc pl-4 text-[11.5px] text-muted">
            {resolution!.learned_rules.map((rule, index) => (
              <li key={index}>{rule}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}


function DraftRevisionSummary({
  stageKey,
  output,
}: {
  stageKey: string;
  output: Record<string, unknown> | null;
}) {
  if (!output) return null;
  if (stageKey === "article_drafting") {
    const sections = Array.isArray(output.sections) ? output.sections : [];
    const ledger = Array.isArray(output.fact_ledger) ? output.fact_ledger : [];
    if (!sections.length) return null;
    return (
      <div className="space-y-2 rounded-md border border-border bg-muted-bg/10 p-2.5 text-[11.5px]">
        <div className="flex flex-wrap items-center gap-2 font-medium">
          <span>分章节写作结果</span>
          <Badge tone="info">{sections.length} 个章节</Badge>
          <Badge tone="muted">Fact Ledger {ledger.length} 条</Badge>
        </div>
        <div className="grid gap-2 md:grid-cols-2">
          {sections.map((raw, index) => {
            const section = (raw && typeof raw === "object" ? raw : {}) as Record<
              string,
              unknown
            >;
            return (
              <details key={index} className="rounded border border-border bg-white p-2">
                <summary className="cursor-pointer font-medium">
                  {String(section.title || section.id || `章节 ${index + 1}`)}
                  <span className="ml-1.5 text-[10.5px] text-muted">
                    {String(section.id || "")} · {String(section.word_count ?? "")} 字
                  </span>
                </summary>
                <div className="mt-1.5 space-y-0.5 text-[11px] text-muted">
                  <div>写作目标：{String(section.writing_goal || "—")}</div>
                  <div>目标读者：{String(section.target_reader || "—")}</div>
                  <div>核心观点：{String(section.key_message || "—")}</div>
                  <div>证据 ID：{Array.isArray(section.evidence_ids) ? section.evidence_ids.join("、") || "—" : "—"}</div>
                  <div>字数预算：{String(section.word_budget ?? "—")}</div>
                  <div>前一章：{String(section.previous_section || "—")}</div>
                  <div>后一章：{String(section.next_section || "—")}</div>
                </div>
              </details>
            );
          })}
        </div>
        {ledger.length > 0 && (
          <details className="rounded border border-border bg-white p-2">
            <summary className="cursor-pointer font-medium">查看 Fact Ledger</summary>
            <pre className="mt-1 max-h-56 overflow-auto whitespace-pre-wrap rounded bg-muted-bg/30 p-2 text-[10.5px] text-muted">
              {pretty(ledger)}
            </pre>
          </details>
        )}
      </div>
    );
  }
  if (stageKey === "editorial_revision") {
    const taskResults = Array.isArray(output.task_results) ? output.task_results : [];
    if (!taskResults.length) return null;
    return (
      <div className="space-y-2 rounded-md border border-border bg-muted-bg/10 p-2.5 text-[11.5px]">
        <div className="flex flex-wrap items-center gap-2 font-medium">
          <span>独立编辑任务</span>
          <Badge tone="info">{taskResults.length} 个任务</Badge>
          {output.title ? <span className="text-muted">标题：{String(output.title)}</span> : null}
        </div>
        <div className="space-y-1.5">
          {taskResults.map((raw, index) => {
            const task = (raw && typeof raw === "object" ? raw : {}) as Record<
              string,
              unknown
            >;
            const changes = Array.isArray(task.changes) ? task.changes : [];
            const failed = Array.isArray(task.failed_changes) ? task.failed_changes : [];
            const violations = Array.isArray(task.violations) ? task.violations : [];
            const introducedStructural = Array.isArray(task.introduced_structural_issues)
              ? (task.introduced_structural_issues as Array<Record<string, unknown>>)
              : [];
            return (
              <details key={index} className="rounded border border-border bg-white p-2">
                <summary className="cursor-pointer font-medium">
                  {String(task.label || task.task || `任务 ${index + 1}`)}
                  <span className="ml-1.5 text-[10.5px] text-muted">
                    {String(task.task || "")} · {String(task.status || "")} · 修改 {changes.length}
                    {failed.length ? ` · 回退/失败 ${failed.length}` : ""}
                  </span>
                </summary>
                <div className="mt-1.5 space-y-1 text-[11px]">
                  {changes.map((changeRaw, changeIndex) => {
                    const change = (changeRaw && typeof changeRaw === "object"
                      ? changeRaw
                      : {}) as Record<string, unknown>;
                    return (
                      <div key={changeIndex} className="rounded bg-muted-bg/30 p-1.5">
                        <div className="font-medium">
                          {String(change.range || change.location || "全文")}：
                          {String(change.description || "")}
                        </div>
                        <div className="text-muted">原因：{String(change.reason || "—")}</div>
                      </div>
                    );
                  })}
                  {violations.map((violationRaw, violationIndex) => {
                    const violation = (violationRaw && typeof violationRaw === "object"
                      ? violationRaw
                      : {}) as Record<string, unknown>;
                    return (
                      <div
                        key={`v-${violationIndex}`}
                        className="rounded border border-amber-200 bg-amber-50/60 p-1.5 text-amber-900"
                      >
                        已回退段落 {String(violation.paragraph_index ?? "")}：
                        {String(violation.reason || violation.kind || "事实校验失败")}
                        {violation.fact_id ? `（${String(violation.fact_id)}）` : ""}
                      </div>
                    );
                  })}
                  {introducedStructural.length > 0 ? (
                    <div className="rounded border border-danger/30 bg-danger-bg/30 p-1.5 text-danger">
                      <div className="font-semibold">该修订任务引入了 Markdown 结构问题</div>
                      {introducedStructural.map((issue, issueIndex) => (
                        <div key={issueIndex}>
                          {String(issue.code || "structural")} @ {String(issue.location || "—")}：
                          {String(issue.message || "")}
                        </div>
                      ))}
                    </div>
                  ) : null}
                  {task.before_hash && task.after_hash ? (
                    <div className="font-mono text-[10px] text-muted">
                      内容哈希：{String(task.before_hash).slice(0, 12)} →{" "}
                      {String(task.after_hash).slice(0, 12)}
                    </div>
                  ) : null}
                </div>
              </details>
            );
          })}
        </div>
      </div>
    );
  }
  return null;
}

function StageRunDetail({ run }: { run: GenerationStageRun }) {
  const calls = Array.isArray(run.trace?.calls)
    ? (run.trace!.calls as Array<Record<string, unknown>>)
    : [];
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-2 gap-2 rounded-md border border-border bg-muted-bg/20 p-3 text-[11.5px] md:grid-cols-4">
        <Meta label="状态" value={STAGE_STATUS_LABEL[run.status] ?? run.status} />
        <Meta label="尝试" value={`第 ${run.attempt} 次`} />
        <Meta
          label="耗时"
          value={run.duration_ms != null ? formatDuration(run.duration_ms) : "—"}
        />
        <Meta label="模型" value={run.model || "—"} />
        <Meta label="供应商" value={run.provider_name || "—"} />
        <Meta label="Prompt" value={run.prompt_key || "—"} mono />
        <Meta
          label="Prompt 版本"
          value={
            run.prompt_version
              ? `${run.prompt_version}${run.prompt_hash ? ` · ${run.prompt_hash.slice(0, 8)}` : ""}`
              : "—"
          }
          mono
        />
        <Meta label="Tokens" value={`${run.input_tokens ?? "—"} / ${run.output_tokens ?? "—"}`} />
      </div>

      {run.error_message ? (
        <div className="flex items-start gap-2 rounded-md border border-danger/30 bg-danger-bg/40 p-2.5 text-xs text-danger">
          <XCircle size={14} className="mt-0.5 shrink-0" />
          <div>
            <div className="font-semibold">{run.error_code || "error"}</div>
            <div className="mt-0.5 whitespace-pre-wrap">{run.error_message}</div>
          </div>
        </div>
      ) : run.status === "SUCCESS" ? (
        <div className="flex items-center gap-1.5 text-xs text-success">
          <CheckCircle2 size={13} /> 该阶段执行成功
        </div>
      ) : null}

      <DraftRevisionSummary stageKey={run.stage_key} output={run.output} />

      {calls.length > 0 ? (
        <div className="space-y-2">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
            <History size={13} /> 模型调用追踪（{calls.length}）
          </div>
          {calls.map((call, idx) => (
            <details
              key={idx}
              className="rounded-md border border-border bg-muted-bg/20 p-2 text-[11px]"
              open={idx === calls.length - 1}
            >
              <summary className="cursor-pointer font-medium text-foreground">
                <span className="font-mono">
                  {String(call.prompt_key ?? `call-${idx + 1}`)}
                </span>
                {call.model ? <span className="ml-2 text-muted">{String(call.model)}</span> : null}
                {call.error ? <span className="ml-2 text-danger">{String(call.error)}</span> : null}
                {typeof call.duration_ms === "number" ? (
                  <span className="ml-2 text-muted">
                    {formatDuration(call.duration_ms as number)}
                  </span>
                ) : null}
              </summary>
              <div className="mt-2 space-y-2">
                <div className="flex flex-wrap items-center gap-1.5 text-[10.5px] text-muted">
                  {call.prompt_id ? <Badge tone="info">{String(call.prompt_id)}</Badge> : null}
                  {call.prompt_version ? (
                    <span>版本 {String(call.prompt_version)}</span>
                  ) : null}
                  {call.prompt_hash ? (
                    <span className="font-mono">
                      {String(call.prompt_hash).slice(0, 8)}
                    </span>
                  ) : null}
                  {call.template_source ? (
                    <span>模板来源 {String(call.template_source)}</span>
                  ) : null}
                  {call.redacted ? <Badge tone="muted">已脱敏</Badge> : null}
                  {typeof call.latency_ms === "number" ? (
                    <span>延迟 {String(call.latency_ms)} ms</span>
                  ) : null}
                </div>
                {call.model_parameters ? (
                  <div>
                    <div className="mb-0.5 font-medium text-muted">模型参数</div>
                    <pre className="max-h-40 overflow-auto whitespace-pre-wrap rounded bg-white p-2 text-[11px] text-muted">
                      {pretty(call.model_parameters)}
                    </pre>
                  </div>
                ) : null}
                {call.template_content ? (
                  <details>
                    <summary className="cursor-pointer font-medium text-muted">
                      原始模板 template_content
                    </summary>
                    <pre className="mt-1 max-h-60 overflow-auto whitespace-pre-wrap rounded bg-white p-2 text-[11px] text-muted">
                      {String(call.template_content)}
                    </pre>
                  </details>
                ) : null}
                {call.variables_snapshot ? (
                  <details>
                    <summary className="cursor-pointer font-medium text-muted">
                      变量快照 variables_snapshot
                      {Array.isArray(call.missing_variables) &&
                      call.missing_variables.length > 0
                        ? `（缺失：${call.missing_variables.join("、")}）`
                        : ""}
                    </summary>
                    <pre className="mt-1 max-h-56 overflow-auto whitespace-pre-wrap rounded bg-white p-2 text-[11px] text-muted">
                      {pretty(call.variables_snapshot)}
                    </pre>
                  </details>
                ) : null}
                {call.rendered_prompt || call.prompt_content ? (
                  <details open>
                    <summary className="cursor-pointer font-medium text-muted">
                      最终渲染 Prompt
                    </summary>
                    <pre className="mt-1 max-h-60 overflow-auto whitespace-pre-wrap rounded bg-white p-2 text-[11px] text-muted">
                      {String(call.rendered_prompt ?? call.prompt_content)}
                    </pre>
                  </details>
                ) : null}
                {call.raw_output || call.error ? (
                  <div>
                    <div className="mb-0.5 font-medium text-muted">原始模型输出</div>
                    <pre className="max-h-60 overflow-auto whitespace-pre-wrap rounded bg-white p-2 text-[11px] text-muted">
                      {String(call.error || call.raw_output)}
                    </pre>
                  </div>
                ) : null}
                <details>
                  <summary className="cursor-pointer font-medium text-muted">
                    完整调用记录 JSON
                  </summary>
                  <pre className="mt-1 max-h-60 overflow-auto rounded bg-white p-2 text-[11px] text-muted">
                    {pretty(call)}
                  </pre>
                </details>
              </div>
            </details>
          ))}
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-2 lg:grid-cols-2">
        <details className="rounded-md border border-border p-2 text-xs">
          <summary className="cursor-pointer font-medium text-foreground">输出 output</summary>
          <pre className="mt-2 max-h-72 overflow-auto rounded bg-muted-bg/30 p-2 text-[11px] text-muted">
            {pretty(run.output)}
          </pre>
        </details>
        <details className="rounded-md border border-border p-2 text-xs">
          <summary className="cursor-pointer font-medium text-foreground">
            输入快照 input_snapshot
          </summary>
          <pre className="mt-2 max-h-72 overflow-auto rounded bg-muted-bg/30 p-2 text-[11px] text-muted">
            {pretty(run.input_snapshot)}
          </pre>
        </details>
      </div>
    </div>
  );
}

function Meta({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div>
      <div className="text-[10.5px] text-muted">{label}</div>
      <div className={cn("truncate text-foreground", mono && "font-mono text-[11px]")}>{value}</div>
    </div>
  );
}

function IssueGroup({ title, issues }: { title: string; issues: ValidationIssueItem[] }) {
  if (!issues?.length) return null;
  return (
    <div>
      <div className="mb-1 text-xs font-semibold text-foreground">
        {title}（{issues.length}）
      </div>
      <ul className="space-y-1">
        {issues.map((issue, idx) => (
          <li
            key={`${issue.code}-${idx}`}
            className="rounded-md border border-border bg-muted-bg/20 px-2.5 py-1.5 text-[11.5px]"
          >
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge
                tone={
                  issue.severity === "blocker"
                    ? "danger"
                    : issue.severity === "warning"
                      ? "warning"
                      : "info"
                }
              >
                {issue.severity}
              </Badge>
              {issue.category ? (
                <span className="text-[10.5px] text-muted">
                  {QUALITY_CATEGORY_LABELS[issue.category] ?? issue.category}
                </span>
              ) : null}
              <span className="font-mono text-[10.5px] text-muted">{issue.code}</span>
              {issue.location ? (
                <span className="text-[10.5px] text-muted">@{issue.location}</span>
              ) : null}
              {issue.revision_status ? (
                <span className="text-[10.5px] text-muted">
                  修订：{issue.revision_status}
                </span>
              ) : null}
            </div>
            <div className="mt-0.5 text-foreground">{issue.message}</div>
            {issue.fix_suggestion ? (
              <div className="mt-0.5 text-[10.5px] text-muted">
                修复建议：{issue.fix_suggestion}
              </div>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}
