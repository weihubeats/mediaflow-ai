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
  Sparkles,
  Square,
  XCircle,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { MarkdownPreview } from "@/components/markdown/MarkdownPreview";
import { TitleCandidatesPanel } from "@/components/editor/TitleCandidatesPanel";
import { ArticleBodyEditorTab } from "@/components/generation/ArticleBodyEditorTab";
import { MaterialEvidenceTab } from "@/components/generation/MaterialEvidenceTab";
import { QualityDiagnosisTab } from "@/components/generation/QualityDiagnosisTab";
import { RegenerateRunDialog } from "@/components/generation/RegenerateRunDialog";
import { AiOptimizeDialog } from "@/components/editor/AiOptimizeDialog";
import { RunOverviewTab } from "@/components/generation/RunOverviewTab";
import { describeWordBudget } from "@/components/generation/WordModeField";
import { StageTraceAudit } from "@/components/generation/StageTraceAudit";
import type {
  EditorIssueFocus,
  RunWorkbenchTab,
  WorkbenchEditOperation,
} from "@/components/generation/workbenchTypes";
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
import { Select } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import type {
  ArticleDetail,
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
  ValidationReportData,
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

const WORKBENCH_TABS: Array<{ key: RunWorkbenchTab; label: string }> = [
  { key: "overview", label: "创作概览" },
  { key: "titles", label: "标题管理" },
  { key: "editor", label: "正文编辑与预览" },
  { key: "quality", label: "质量诊断" },
  { key: "trace", label: "阶段 Trace" },
  { key: "materials", label: "素材与证据" },
];

function resolveValidation(job: GenerationJobDetail): ValidationReportData | null {
  if (job.validation) return job.validation;
  const artifacts = job.artifacts ?? {};
  for (const key of ["final_quality_gate", "validation_report"]) {
    const value = artifacts[key];
    if (value && typeof value === "object" && !Array.isArray(value)) {
      return value as ValidationReportData;
    }
  }
  return null;
}

function resolveQualityIssues(validation: ValidationReportData | null): ValidationIssueItem[] {
  if (!validation) return [];
  if (validation.issues?.length) return validation.issues;
  const result: ValidationIssueItem[] = [];
  const seen = new Set<string>();
  for (const issue of [
    ...(validation.blockers ?? []),
    ...(validation.warnings ?? []),
    ...(validation.suggestions ?? []),
  ]) {
    const key = issue.issue_id || `${issue.code || ""}:${issue.message || ""}`;
    if (seen.has(key)) continue;
    seen.add(key);
    result.push(issue);
  }
  return result;
}

/** 单条生成任务详情：创作工作台（概览 / 标题 / 正文 / 质量 / Trace / 证据）。 */
export function RunDetailPage() {
  const { runId = "" } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const setLastActiveRunId = useUiStore((s) => s.setLastActiveRunId);
  const pushToast = useUiStore((s) => s.pushToast);
  const autoSaveEnabled = useUiStore((s) => s.autoSaveEnabled);
  const setAutoSaveEnabled = useUiStore((s) => s.setAutoSaveEnabled);

  const [activeStage, setActiveStage] = useState("");
  const [activeAttemptId, setActiveAttemptId] = useState("");
  const [workbenchTab, setWorkbenchTab] = useState<RunWorkbenchTab | null>("overview");
  const [tab, setTab] = useState<DetailTab>("stage");
  const [retryOpen, setRetryOpen] = useState(false);
  const [retryFromStage, setRetryFromStage] = useState("");
  const [regenOpen, setRegenOpen] = useState(false);
  const [optimizeOpen, setOptimizeOpen] = useState(false);

  const [editorContent, setEditorContent] = useState("");
  const [editorBaseline, setEditorBaseline] = useState("");
  const [editorTitle, setEditorTitle] = useState("");
  const [editorVersionNo, setEditorVersionNo] = useState<number | null>(null);
  const [editorDirty, setEditorDirty] = useState(false);
  const [editorSaveState, setEditorSaveState] = useState("已同步");
  const [editorInitializedKey, setEditorInitializedKey] = useState<string | null>(null);
  const [editorFocusIssue, setEditorFocusIssue] = useState<EditorIssueFocus | null>(null);
  const [editOperations, setEditOperations] = useState<WorkbenchEditOperation[]>([]);
  const editorDirtyRef = useRef(false);
  const editorContentRef = useRef("");
  const editorUpdatedAtRef = useRef<string | null>(null);

  useEffect(() => {
    if (runId) setLastActiveRunId(runId);
  }, [runId, setLastActiveRunId]);

  useEffect(() => {
    setWorkbenchTab("overview");
    setTab("stage");
    setActiveStage("");
    setActiveAttemptId("");
    setEditorContent("");
    setEditorBaseline("");
    setEditorTitle("");
    setEditorVersionNo(null);
    setEditorDirty(false);
    setEditorSaveState("已同步");
    setEditorInitializedKey(null);
    setEditorFocusIssue(null);
    setEditOperations([]);
    editorDirtyRef.current = false;
    editorContentRef.current = "";
    editorUpdatedAtRef.current = null;
  }, [runId]);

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

  const articleQuery = useQuery({
    queryKey: ["article", jobQuery.data?.article_id],
    queryFn: () => api.getArticle(jobQuery.data!.article_id as string),
    enabled:
      Boolean(jobQuery.data?.article_id) &&
      (workbenchTab === "overview" || workbenchTab === "editor"),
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

  // 正文编辑器初始化：优先文章当前版本，文章不可用时回退终稿内容（只读预览语义由保存按钮状态兜底）
  useEffect(() => {
    const data = articleQuery.data;
    if (!data) return;
    if (editorInitializedKey === data.id && editorDirtyRef.current) return;
    if (
      editorInitializedKey === data.id &&
      editorUpdatedAtRef.current === data.updated_at &&
      editorContentRef.current === data.content
    ) {
      return;
    }
    setEditorContent(data.content);
    setEditorBaseline(data.content);
    editorContentRef.current = data.content;
    setEditorTitle(data.title);
    editorUpdatedAtRef.current = data.updated_at ?? null;
    setEditorVersionNo(data.current_version_no);
    setEditorInitializedKey(data.id);
    setEditorDirty(false);
    editorDirtyRef.current = false;
    setEditorSaveState(`已同步 v${data.current_version_no}`);
  }, [articleQuery.data, editorInitializedKey]);

  useEffect(() => {
    if (articleQuery.data) return;
    if (!job || workbenchTab !== "editor") return;
    if (job.article_id && !articleQuery.isError) return;
    const final = job.final_article;
    if (!final) return;
    const key = `fallback:${job.id}`;
    if (editorInitializedKey === key) return;
    setEditorContent(final.content);
    setEditorBaseline(final.content);
    editorContentRef.current = final.content;
    setEditorTitle(final.title);
    editorUpdatedAtRef.current = null;
    setEditorVersionNo(null);
    setEditorInitializedKey(key);
    setEditorDirty(false);
    editorDirtyRef.current = false;
    setEditorSaveState(
      job.article_id ? "文章接口暂不可用，已加载终稿内容" : "未关联文章，仅本地编辑",
    );
  }, [articleQuery.data, articleQuery.isError, workbenchTab, job, editorInitializedKey]);

  const saveEditorMutation = useMutation({
    mutationFn: async ({
      content,
    }: {
      content: string;
      silent?: boolean;
    }): Promise<ArticleDetail> => {
      const articleId = jobQuery.data?.article_id;
      if (!articleId) throw new Error("当前 Run 尚未关联可保存文章");
      return api.updateArticle(articleId, {
        content,
        ...(editorUpdatedAtRef.current
          ? { expected_updated_at: editorUpdatedAtRef.current }
          : {}),
      });
    },
    onSuccess: (updated, variables) => {
      const now = formatTime(new Date().toISOString()).split(" ").slice(-1)[0] ?? "";
      const before = editorBaseline;
      setEditorBaseline(updated.content);
      setEditorTitle(updated.title);
      editorUpdatedAtRef.current = updated.updated_at ?? null;
      setEditorVersionNo(updated.current_version_no);
      if (editorContentRef.current === variables.content) {
        setEditorContent(updated.content);
        editorContentRef.current = updated.content;
        setEditorDirty(false);
        editorDirtyRef.current = false;
      } else {
        const stillDirty = editorContentRef.current !== updated.content;
        setEditorDirty(stillDirty);
        editorDirtyRef.current = stillDirty;
      }
      setEditorSaveState(
        variables.silent ? `已自动保存 ${now}` : `已保存 ${now}`,
      );
      const articleId = jobQuery.data?.article_id;
      if (articleId) {
        queryClient.setQueryData(["article", articleId], updated);
        queryClient.invalidateQueries({ queryKey: ["articles"] });
      }
      if (before !== updated.content) {
        setEditOperations((prev) =>
          [
            {
              id: `body-${Date.now()}-${prev.length}`,
              time: now,
              kind: "body",
              summary: "保存正文修改",
              before,
              after: updated.content,
            },
            ...prev,
          ].slice(0, 60),
        );
      }
      if (!variables.silent) {
        pushToast({ tone: "success", title: "正文已保存", description: "标题未在本操作中变更" });
      }
    },
    onError: (err, variables) => {
      const message = (err as ApiError).message || "保存正文失败";
      setEditorSaveState(`保存失败：${message}`);
      if (!variables?.silent) {
        pushToast({ tone: "danger", title: "保存正文失败", description: message });
      }
    },
  });

  const saveVersionMutation = useMutation({
    mutationFn: async () => {
      const articleId = jobQuery.data?.article_id;
      if (!articleId) throw new Error("当前 Run 尚未关联文章");
      if (editorDirtyRef.current) {
        const updated = await api.updateArticle(articleId, {
          content: editorContentRef.current,
          ...(editorUpdatedAtRef.current
            ? { expected_updated_at: editorUpdatedAtRef.current }
            : {}),
        });
        queryClient.setQueryData(["article", articleId], updated);
        setEditorContent(updated.content);
        setEditorBaseline(updated.content);
        editorContentRef.current = updated.content;
        setEditorTitle(updated.title);
        editorUpdatedAtRef.current = updated.updated_at ?? null;
        setEditorVersionNo(updated.current_version_no);
        setEditorDirty(false);
        editorDirtyRef.current = false;
      }
      return api.saveVersion(articleId, "RunDetailPage 手动保存版本", "manual");
    },
    onSuccess: (version) => {
      const articleId = jobQuery.data?.article_id;
      if (articleId) {
        queryClient.invalidateQueries({ queryKey: ["article", articleId] });
        queryClient.invalidateQueries({ queryKey: ["versions", articleId] });
      }
      setEditorVersionNo(version.version_no);
      setEditorSaveState(`已同步 v${version.version_no}`);
      setEditOperations((prev) =>
        [
          {
            id: `version-${version.version_no}-${Date.now()}`,
            time: formatTime(new Date().toISOString()).split(" ").slice(-1)[0] ?? "",
            kind: "version",
            summary: `保存文章版本 v${version.version_no}`,
            after: version.title,
          },
          ...prev,
        ].slice(0, 60),
      );
      pushToast({
        tone: "success",
        title: `已保存版本 v${version.version_no}`,
        description: "正文修改已落库，可在 Trace 中追溯本次操作",
      });
    },
    onError: (err) =>
      pushToast({
        tone: "danger",
        title: "保存版本失败",
        description: (err as ApiError).message,
      }),
  });

  // 自动保存：仅保存正文，不触碰标题；保存中不重复触发
  useEffect(() => {
    if (!autoSaveEnabled || !jobQuery.data?.article_id || !editorDirty) return;
    if (saveEditorMutation.isPending) return;
    const timer = window.setTimeout(() => {
      saveEditorMutation.mutate({ content: editorContentRef.current, silent: true });
    }, 1200);
    return () => window.clearTimeout(timer);
  }, [autoSaveEnabled, editorContent, editorDirty, jobQuery.data?.article_id, saveEditorMutation.isPending]);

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
  const validation = resolveValidation(job);
  const finalArticle = job.final_article;
  const artifacts = job.artifacts ?? {};
  const artifactKeys = Object.keys(artifacts);
  const editorQualityIssues = resolveQualityIssues(validation);
  const currentTitle = finalArticle?.title || editorTitle || "";
  const selectedTitleCandidate = job.title_set?.candidates?.find(
    (candidate) => candidate.id === job.title_set?.selected_candidate_id,
  );
  const recommendedTitleCandidate = job.title_set?.candidates?.find(
    (candidate) => candidate.id === job.title_set?.recommended_candidate_id,
  );

  const handleSelectTitle = (title: string, candidateId?: string) => {
    setEditorTitle(title);
    invalidate();
    setEditOperations((prev) =>
      [
        {
          id: `title-${Date.now()}-${prev.length}`,
          time: formatTime(new Date().toISOString()).split(" ").slice(-1)[0] ?? "",
          kind: "title",
          summary: `选择标题：${title}`,
          after: title,
          candidateId,
        },
        ...prev,
      ].slice(0, 60),
    );
    // 标题选择会同步文章标题并刷新 updated_at；刷新正文编辑器的并发基线，避免随后保存正文误报冲突。
    const articleId = job.article_id;
    if (articleId) {
      void api
        .getArticle(articleId)
        .then((fresh) => {
          queryClient.setQueryData(["article", articleId], fresh);
          editorUpdatedAtRef.current = fresh.updated_at ?? null;
          setEditorVersionNo(fresh.current_version_no);
          setEditorTitle(fresh.title);
          if (!editorDirtyRef.current) {
            setEditorContent(fresh.content);
            setEditorBaseline(fresh.content);
            editorContentRef.current = fresh.content;
            setEditorDirty(false);
            setEditorSaveState(`已同步 v${fresh.current_version_no}`);
          }
        })
        .catch(() => {
          // 标题选择本身已完成；文章元数据刷新失败时保留原编辑态，后续保存由后端并发校验兜底。
        });
    }
  };

  const handleEditorContentChange = (nextContent: string) => {
    setEditorContent(nextContent);
    editorContentRef.current = nextContent;
    const isDirty = nextContent !== editorBaseline;
    setEditorDirty(isDirty);
    editorDirtyRef.current = isDirty;
    setEditorSaveState(isDirty ? "有未保存修改" : "已同步");
  };

  const handleSaveEditor = () => {
    if (!job.article_id) {
      setEditorSaveState("未关联文章，无法保存");
      return;
    }
    setEditorSaveState("保存中…");
    saveEditorMutation.mutate({ content: editorContentRef.current, silent: false });
  };

  const handleSaveVersion = () => {
    if (!job.article_id) return;
    saveVersionMutation.mutate();
  };

  const handleLocateIssue = (issue: ValidationIssueItem) => {
    setEditorFocusIssue((prev) => ({ nonce: (prev?.nonce ?? 0) + 1, issue }));
    setWorkbenchTab("editor");
  };

  const tabButton = (key: DetailTab, label: string) => (
    <button
      key={key}
      type="button"
      onClick={() => {
        setTab(key);
        setWorkbenchTab(null);
      }}
      className={cn(
        "cursor-pointer border-b-2 px-2.5 py-1.5 text-[11px] font-medium transition-colors",
        workbenchTab === null && tab === key
          ? "border-primary text-primary"
          : "border-transparent text-muted hover:text-foreground",
      )}
    >
      {label}
    </button>
  );

  const workbenchTabButton = (key: RunWorkbenchTab, label: string) => (
    <div
      key={key}
      role="tab"
      aria-selected={workbenchTab === key}
      onClick={() => setWorkbenchTab(key)}
      className={cn(
        "cursor-pointer border-b-2 transition-colors",
        workbenchTab === key
          ? "border-primary"
          : "border-transparent hover:border-border",
      )}
    >
      <button
        type="button"
        className={cn(
          "cursor-pointer px-3 py-2 text-xs font-semibold transition-colors",
          workbenchTab === key ? "text-primary" : "text-muted hover:text-foreground",
        )}
      >
        {label}
      </button>
    </div>
  );

  const overviewStageDetail = (
    <Card>
      <CardHeader className="py-2.5">
        <CardTitle className="flex flex-wrap items-center gap-2 text-xs">
          <span>当前阶段执行详情</span>
          <span className="font-mono text-[10.5px] font-normal text-muted">
            {activeStage || "—"}
          </span>
          {activeStageInfo ? (
            <Badge tone={STAGE_STATUS_TONE[activeStageInfo.status ?? "PENDING"] ?? "muted"}>
              {STAGE_STATUS_LABEL[activeStageInfo.status ?? "PENDING"] ??
                activeStageInfo.status}
            </Badge>
          ) : null}
        </CardTitle>
      </CardHeader>
      <CardContent className="p-3">
        {attempts.length > 0 && currentRun ? (
          <StageRunDetail run={currentRun} />
        ) : (
          <div className="rounded-md border border-dashed border-border p-4 text-center text-xs text-muted">
            该阶段尚未执行（无 stage_run 记录）
          </div>
        )}
      </CardContent>
    </Card>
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
                {item.custom_instruction ||
                  describeWordBudget(item.config, item.target_words, item.platform)}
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
                <span>字数：{describeWordBudget(job.config, job.target_words, job.platform)}</span>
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
              {job.article_id ? (
                <Link to={`/articles/${job.article_id}?panel=full_ai`}>
                  <Button variant="outline" size="sm">
                    <Sparkles size={13} /> AI 修改
                  </Button>
                </Link>
              ) : null}
              {job.article_id && !running ? (
                <Button size="sm" onClick={() => setOptimizeOpen(true)}>
                  <Sparkles size={13} /> AI 优化全文
                </Button>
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

          {/* 创作配置快照（与 Run 绑定）：配置模式 / 模板来源 / 配置差异 / 冲突诊断 */}
          {job.config_snapshot?.mode ? (
            <div className="rounded-lg border border-border bg-muted-bg/20 p-3 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold text-foreground">创作配置快照</span>
                <Badge tone="info">
                  {job.config_snapshot.mode === "inherit"
                    ? "按原配置"
                    : job.config_snapshot.mode === "reconfigure"
                      ? "重新配置"
                      : "首次创建"}
                </Badge>
                {job.config_snapshot.template?.name ? (
                  <Badge tone="muted">
                    模板：{job.config_snapshot.template.name}
                    {job.config_snapshot.template.builtin ? "（内置）" : ""}
                  </Badge>
                ) : null}
                {job.config_snapshot.source_job_id ? (
                  <Link
                    className="text-primary hover:underline"
                    to={`/studio/runs/${job.config_snapshot.source_job_id}`}
                  >
                    来源 Run：{job.config_snapshot.source_job_id}
                  </Link>
                ) : null}
                <span className="text-[11px] text-muted">
                  模型：{job.config_snapshot.model?.model || job.model || "默认"} / 参数：
                  {JSON.stringify(
                    job.config_snapshot.model?.parameters ??
                      job.config_snapshot.model_parameters ??
                      {},
                  )}
                </span>
              </div>
              {job.config_snapshot.diff?.message ? (
                <p className="mt-1.5 text-[11px] text-foreground">
                  {job.config_snapshot.diff.message}
                </p>
              ) : null}
              {job.config_snapshot.diff?.changed_fields?.length ? (
                <div className="mt-2 space-y-1">
                  {job.config_snapshot.diff.changed_fields.map((field) => (
                    <div
                      key={field.key}
                      className="grid grid-cols-1 gap-1 rounded border border-border bg-white px-2 py-1 text-[11px] md:grid-cols-[6rem_1fr_1fr]"
                    >
                      <span className="font-medium">{field.label}</span>
                      <span className="text-danger">
                        {field.old_summary}
                      </span>
                      <span className="text-success">
                        {field.new_summary}
                      </span>
                    </div>
                  ))}
                </div>
              ) : null}
              {job.config_snapshot.conflict_diagnostics?.length ? (
                <div className="mt-1.5 text-[11px] text-warning">
                  冲突诊断：{job.config_snapshot.conflict_diagnostics.length} 项（已按优先级显式裁决）
                </div>
              ) : null}
            </div>
          ) : null}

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
          {(workbenchTab === "overview" ||
            workbenchTab === "trace" ||
            workbenchTab === null) && (
          <Card>
            <CardHeader className="flex items-center justify-between">
              <CardTitle>16 阶段执行进度</CardTitle>
              <span className="text-[11px] text-muted">
                {job.stages.filter((s) => s.status === "SUCCESS").length}/15 成功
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
                        setWorkbenchTab("trace");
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
          )}

          {/* 工作台主导航 */}
          <Card>
            <CardHeader className="p-0">
              <div
                role="tablist"
                aria-label="文章创作工作台"
                className="flex flex-wrap items-center px-2"
              >
                {WORKBENCH_TABS.map((item) => workbenchTabButton(item.key, item.label))}
              </div>
              <div className="flex flex-wrap items-center gap-0.5 border-t border-border bg-muted-bg/20 px-2">
                <span className="px-1.5 py-1.5 text-[10.5px] text-muted">快捷视图：</span>
                {tabButton("stage", "阶段详情")}
                {tabButton("trace", "执行时间线")}
                {tabButton("evidence", "证据追踪")}
                {tabButton("style", "风格与生效")}
                {tabButton("artifacts", `产物 (${artifactKeys.length})`)}
                {tabButton("validation", "校验报告")}
                {tabButton("final", "终稿")}
              </div>
            </CardHeader>
          </Card>

          {workbenchTab !== null ? (
            <Card>
              <CardContent>
                {workbenchTab === "overview" ? (
                  <RunOverviewTab
                    job={job}
                    validation={validation}
                    articleDetail={articleQuery.data ?? null}
                    onOpenTab={setWorkbenchTab}
                    stageProgress={null}
                    stageDetail={overviewStageDetail}
                  />
                ) : null}

                {workbenchTab === "titles" ? (
                  <div className="space-y-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <div className="text-sm font-semibold text-foreground">标题候选工作区</div>
                      <Badge tone="info">
                        候选 {job.title_set?.candidates?.length ?? 0} 个
                      </Badge>
                      <span className="text-xs text-muted">
                        推荐标题：{recommendedTitleCandidate?.title || "—"}
                      </span>
                      <span className="text-xs text-muted">
                        当前标题：{currentTitle || "—"}
                      </span>
                    </div>
                    <div className="grid gap-2 md:grid-cols-3">
                      <div className="rounded-md border border-border bg-muted-bg/20 p-2.5 text-[11.5px]">
                        <div className="text-[10.5px] text-muted">推荐标题</div>
                        <div className="mt-1 font-medium text-foreground">
                          {recommendedTitleCandidate?.title || "暂无推荐候选"}
                        </div>
                      </div>
                      <div className="rounded-md border border-border bg-muted-bg/20 p-2.5 text-[11.5px]">
                        <div className="text-[10.5px] text-muted">已选候选</div>
                        <div className="mt-1 font-medium text-foreground">
                          {selectedTitleCandidate?.title || currentTitle || "尚未选择"}
                        </div>
                      </div>
                      <div className="rounded-md border border-border bg-muted-bg/20 p-2.5 text-[11.5px]">
                        <div className="text-[10.5px] text-muted">类型标签 / 评分细节 / 事实风险</div>
                        <div className="mt-1.5 flex flex-wrap items-center gap-1">
                          <Badge tone="info">类型标签</Badge>
                          <Badge tone="muted">评分细节</Badge>
                          <Badge tone="warning">事实风险</Badge>
                        </div>
                        <div className="mt-1 text-muted">
                          候选卡片直接展示类型、评分维度与风险标记，可编辑、选择或重新生成。
                        </div>
                      </div>
                    </div>
                    <div className="rounded-lg border border-border bg-white p-3">
                      <div className="mb-2 text-xs font-semibold text-foreground">
                        候选标题（{job.title_set?.candidates?.length ?? 0} 个）
                      </div>
                      <TitleCandidatesPanel
                        jobId={job.id}
                        titleSet={job.title_set}
                        currentTitle={currentTitle}
                        onSelectTitle={handleSelectTitle}
                        onTitleSetChange={(nextSet) => {
                          queryClient.setQueryData<GenerationJobDetail>(
                            ["generation-job", runId],
                            (old) => (old ? { ...old, title_set: nextSet } : old),
                          );
                        }}
                      />
                    </div>
                  </div>
                ) : null}

                {workbenchTab === "editor" ? (
                  <ArticleBodyEditorTab
                    articleId={job.article_id}
                    title={currentTitle}
                    content={editorContent}
                    baseline={editorBaseline}
                    dirty={editorDirty}
                    saveState={editorSaveState}
                    saving={saveEditorMutation.isPending}
                    savingVersion={saveVersionMutation.isPending}
                    autoSaveEnabled={autoSaveEnabled}
                    onToggleAutoSave={setAutoSaveEnabled}
                    onChangeContent={handleEditorContentChange}
                    onSave={handleSaveEditor}
                    onSaveVersion={job.article_id ? handleSaveVersion : undefined}
                    onOpenTitles={() => setWorkbenchTab("titles")}
                    onOpenQuality={() => setWorkbenchTab("quality")}
                    qualityIssues={editorQualityIssues}
                    focusIssue={editorFocusIssue}
                    onLocateIssue={handleLocateIssue}
                    versionNo={editorVersionNo}
                    loading={articleQuery.isPending && !editorContent}
                  />
                ) : null}

                {workbenchTab === "quality" ? (
                  <QualityDiagnosisTab
                    validation={validation}
                    artifacts={artifacts}
                    onLocateIssue={handleLocateIssue}
                  />
                ) : null}

                {workbenchTab === "trace" ? (
                  <div className="space-y-4">
                    <div className="flex flex-wrap items-center gap-2">
                      <div className="text-sm font-semibold text-foreground">阶段执行与审计记录</div>
                      <span className="text-[11px] text-muted">
                        保留阶段执行详情、调用时间线、模型调用追踪与问题定位，并补充标题、规范化、编辑操作与发布指纹审计。
                      </span>
                    </div>
                    {overviewStageDetail}
                    <TraceTab
                      job={job}
                      trace={job.trace ?? null}
                      diagnostics={job.diagnostics ?? []}
                      onOpenStage={(stageKey) => setActiveStage(stageKey)}
                    />
                    <StageTraceAudit job={job} editOperations={editOperations} />
                    {artifactKeys.length > 0 ? (
                      <details className="rounded-lg border border-border bg-white p-3">
                        <summary className="cursor-pointer text-xs font-semibold text-foreground">
                          原始产物（{artifactKeys.length}）
                        </summary>
                        <div className="mt-2 space-y-2">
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
                      </details>
                    ) : null}
                  </div>
                ) : null}

                {workbenchTab === "materials" ? (
                  <MaterialEvidenceTab
                    job={job}
                    evidenceContent={<EvidenceTab trace={job.evidence_trace ?? null} />}
                  />
                ) : null}
              </CardContent>
            </Card>
          ) : (
            <Card>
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
                    {job.title_set ? (
                      <div className="rounded-lg border border-border bg-white p-3">
                        <div className="mb-2 text-xs font-semibold text-foreground">
                          标题候选（{job.title_set.candidates.length} 个，选择后同步终稿与文章版本）
                        </div>
                        <TitleCandidatesPanel
                          jobId={job.id}
                          titleSet={job.title_set}
                          currentTitle={finalArticle.title}
                          onSelectTitle={handleSelectTitle}
                          onTitleSetChange={(nextSet) => {
                            queryClient.setQueryData<GenerationJobDetail>(
                              ["generation-job", runId],
                              (old) => (old ? { ...old, title_set: nextSet } : old),
                            );
                          }}
                        />
                      </div>
                    ) : null}
                    <div className="rounded-lg border border-border bg-white p-4">
                      <MarkdownPreview content={finalArticle.content} branded />
                    </div>
                  </div>
                ) : (
                  <div className="py-6 text-center text-xs text-muted">尚未生成终稿</div>
                )
              ) : null}
            </CardContent>
            </Card>
          )}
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

      {/* 整篇 AI 优化弹窗 */}
      {job?.article_id ? (
        <AiOptimizeDialog
          open={optimizeOpen}
          onClose={() => setOptimizeOpen(false)}
          articleId={job.article_id}
          title={articleQuery.data?.title || editorTitle || finalArticle?.title}
          contentLength={(editorContent || articleQuery.data?.content || "").length}
          onEnsureSaved={async () => {
            if (editorDirtyRef.current) {
              await saveEditorMutation.mutateAsync({
                content: editorContentRef.current,
                silent: true,
              });
            }
          }}
          onCompleted={async () => {
            await queryClient.invalidateQueries({ queryKey: ["article", job.article_id] });
            await queryClient.invalidateQueries({ queryKey: ["generation-job", runId] });
          }}
        />
      ) : null}

      {/* 重新生产弹窗 */}
      {job ? (
        <RegenerateRunDialog
          open={regenOpen}
          onClose={() => setRegenOpen(false)}
          job={job}
          articleTypes={catalog.data?.article_types ?? []}
          onCreated={(newJobId) => {
            setRegenOpen(false);
            queryClient.invalidateQueries({ queryKey: ["generation-job", runId] });
            queryClient.invalidateQueries({ queryKey: ["generation-jobs"] });
            navigate(`/studio/runs/${newJobId}`);
          }}
        />
      ) : null}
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
          <span>字数：{describeWordBudget(job.config, job.target_words, job.platform)}</span>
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
