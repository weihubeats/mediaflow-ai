import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  ChevronRight,
  Circle,
  CircleX,
  ListOrdered,
  Loader2,
  Pencil,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Trash2,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Card";
import { SegmentedTabs } from "@/components/ui/Drawer";
import { Input, Textarea } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import type {
  GenerationRunItem,
  OutlineSection,
  StageRunInfo,
  StageSummary,
  WrittenSection,
} from "@/lib/types";
import { cn, formatCost, formatDuration } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

export const STAGE_LABELS: Record<string, string> = {
  source_analysis: "读取素材",
  understand: "AI 理解素材",
  article_type_selection: "确定文章类型",
  source_research: "源码研究",
  fact_extraction: "提取关键事实",
  angle_selection: "选择创作角度",
  editorial_brief: "生成文章策划",
  outline: "生成大纲",
  outline_review: "大纲审查",
  targeted_research: "按章节定向检索",
  writing: "分章节写作",
  article_assembly: "组装文章",
  style_polish: "作者风格润色",
  title_generation: "生成标题候选",
  quality_review: "质量检查",
  editorial_quality_review: "编辑质量审查",
  quality_revise: "按问题清单修订",
  deai: "去 AI 味",
  technical_review: "最终技术审查",
  final_validation: "最终校验",
};

export const STAGE_ORDER = Object.keys(STAGE_LABELS);

type CenterTab = "stages" | "outline" | "sections";

/** 任务详情页中间栏：生成阶段、阶段执行状态、大纲查看与编辑、章节列表与单章重生成。 */
export function RunPipelineSidebar({
  run,
  onJumpToSection,
}: {
  run: GenerationRunItem;
  onJumpToSection?: (title: string) => void;
}) {
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);
  const [tab, setTab] = useState<CenterTab>("stages");

  const outlineData = run.stage_outputs?.outline as
    | { sections: OutlineSection[]; estimated_total?: number; target_reader?: string }
    | undefined;
  const writtenSections =
    ((run.stage_outputs?.writing as { sections?: WrittenSection[] } | undefined)?.sections) ?? [];

  const [editingOutline, setEditingOutline] = useState(false);
  const [draftSections, setDraftSections] = useState<OutlineSection[]>([]);

  useEffect(() => {
    if (outlineData?.sections && !editingOutline) {
      setDraftSections(outlineData.sections);
    }
  }, [outlineData?.sections, editingOutline]);

  const stageRunsMap = useMemo(() => {
    const map = new Map<string, StageRunInfo>();
    for (const sr of run.stage_runs ?? []) map.set(sr.stage_key, sr);
    return map;
  }, [run.stage_runs]);

  const stageSummaryMap = useMemo(() => {
    const map = new Map<string, StageSummary>();
    for (const item of run.stage_summaries ?? []) map.set(item.stage_key, item);
    return map;
  }, [run.stage_summaries]);

  const observability = run.observability;
  const isRunning = run.status === "RUNNING" || run.status === "PENDING";
  const remainingStages =
    observability?.remaining_stages ??
    STAGE_ORDER.filter((key) => !run.completed_stages.includes(key));
  const totalDuration = observability?.total_duration_ms ?? run.total_duration_ms ?? 0;
  const retryCount = observability?.retry_count ?? run.retry_count ?? 0;
  const currentRetryCount = observability?.current_retry_count ?? 0;
  const runCost = run.cost?.run;
  const costText = formatCost(
    runCost?.estimated_cost ?? run.estimated_cost,
    runCost?.currency ?? run.currency,
  );
  const costHint = costText
    ? `估算费用 ${costText}`
    : runCost?.mixed_currency
      ? "多币种费用未合并（仅显示 Token）"
      : "未配置模型价格（仅显示 Token）";
  const articleCost = run.cost?.article;
  const articleCostText = articleCost
    ? formatCost(articleCost.estimated_cost, articleCost.currency)
    : null;
  const failure = observability?.failure;

  const saveAndContinueOutline = useMutation({
    mutationFn: async () => {
      await api.editOutline(run.id, { sections: draftSections });
      return api.resumeRun(run.id, "writing");
    },
    onSuccess: () => {
      setEditingOutline(false);
      queryClient.invalidateQueries({ queryKey: ["pipeline-run", run.id] });
      pushToast({
        tone: "success",
        title: "大纲已更新并从分章节写作继续生成",
      });
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "保存大纲失败", description: (err as ApiError).message }),
  });

  const resumeFromStage = useMutation({
    mutationFn: (stageKey?: string) => api.resumeRun(run.id, stageKey),
    onSuccess: (_res, stageKey) => {
      queryClient.invalidateQueries({ queryKey: ["pipeline-run", run.id] });
      pushToast({
        tone: "info",
        title: stageKey ? `已从「${STAGE_LABELS[stageKey] ?? stageKey}」重新运行` : "已恢复任务继续执行",
      });
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "恢复运行失败", description: (err as ApiError).message }),
  });

  const regenSection = useMutation({
    mutationFn: (sectionId: string) => api.regenerateSection(run.id, sectionId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["pipeline-run", run.id] });
      pushToast({
        tone: "info",
        title: "正在单独重生成该章节",
        description: "其余章节保持不变，完成后将自动重新组装",
      });
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "重生成章节失败", description: (err as ApiError).message }),
  });

  return (
    <div className="flex h-full min-h-0 flex-col bg-white">
      {/* 总体阶段进度（只展示真实阶段/耗时/Token/费用，不显示虚假百分比或 ETA） */}
      <div className="border-b border-border px-3 py-2.5">
        <div className="flex items-center justify-between text-xs">
          <span className="font-semibold text-foreground">执行状态</span>
          <span className="text-[11px] tabular-nums text-muted">
            已完成 {run.completed_stages.length}/{STAGE_ORDER.length} 阶段
          </span>
        </div>
        <div className="mt-1.5 flex items-center justify-between gap-2 text-[10.5px] text-muted">
          <span className="truncate">
            {run.status === "SUCCESS"
              ? "全部阶段已完成"
              : run.status === "RUNNING" && run.current_stage
                ? `正在执行：${STAGE_LABELS[run.current_stage] ?? run.current_stage}`
                : `状态：${run.status}`}
          </span>
          <span className="shrink-0 tabular-nums" title="累计输入 / 输出 Tokens">
            {run.total_input_tokens}/{run.total_output_tokens} tk
          </span>
        </div>
        <div className="mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[10.5px] text-muted">
          <span>耗时 {formatDuration(totalDuration)}</span>
          <span>{costHint}</span>
          {retryCount > 0 && (
            <span className="text-warning">
              累计重试 {retryCount} 次
              {isRunning && currentRetryCount > 0 ? `（当前阶段 ${currentRetryCount} 次）` : ""}
            </span>
          )}
        </div>
        {articleCost && (
          <div className="mt-1 text-[10.5px] text-muted">
            单篇累计：{articleCost.total_input_tokens}/{articleCost.total_output_tokens} tk ·{" "}
            {articleCostText
              ? `估算 ${articleCostText}`
              : articleCost.mixed_currency
                ? "多币种未合并"
                : "部分 run 未配置价格"}
            {articleCost.runs_count > 1 ? ` · 共 ${articleCost.runs_count} 次生成` : ""}
          </div>
        )}
        {isRunning && remainingStages.length > 0 && (
          <div className="mt-1 truncate text-[10.5px] text-muted">
            剩余 {remainingStages.length} 个阶段：
            {remainingStages
              .slice(0, 4)
              .map((key) => STAGE_LABELS[key] ?? key)
              .join("、")}
            {remainingStages.length > 4 ? "…" : ""}
          </div>
        )}
      </div>

      {/* 子标签：阶段状态 / 大纲 / 章节列表 */}
      <div className="border-b border-border px-2 py-1.5">
        <SegmentedTabs
          className="w-full justify-between"
          value={tab}
          onChange={setTab}
          options={[
            { value: "stages", label: "阶段" },
            {
              value: "outline",
              label: "大纲",
              badge: outlineData?.sections.length || undefined,
            },
            {
              value: "sections",
              label: "章节",
              badge: writtenSections.length || undefined,
            },
          ]}
        />
      </div>

      <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-2.5 text-xs">
        {/* 1. 阶段执行状态时间轴（默认紧凑，仅当前/失败阶段自动展开） */}
        {tab === "stages" && (
          <>
            <div className="overflow-hidden rounded-lg border border-border bg-white">
              {STAGE_ORDER.map((key, idx) => {
                const done = run.completed_stages.includes(key);
                const active = run.status === "RUNNING" && run.current_stage === key;
                const failed = run.status === "FAILED" && run.current_stage === key;
                const sr = stageRunsMap.get(key);
                const summary = stageSummaryMap.get(key);
                const stageOut = run.stage_outputs?.[key] as { skipped?: boolean } | undefined;
                const hasTokens =
                  summary !== undefined ||
                  (sr?.input_tokens !== null && sr?.input_tokens !== undefined);
                const hasDetail = Boolean(
                  active ||
                    failed ||
                    stageOut?.skipped ||
                    sr?.error_message ||
                    summary ||
                    hasTokens ||
                    run.stage_outputs?.[key] ||
                    (!isRunning && done && key !== "source_analysis"),
                );
                const stageCost = summary
                  ? formatCost(summary.estimated_cost, summary.currency)
                  : null;

                return (
                  <details
                    key={key}
                    open={active || failed}
                    className={cn(
                      "group border-b border-border/60 last:border-b-0",
                      active && "bg-primary/[0.03]",
                      failed && "bg-danger-bg/20",
                    )}
                  >
                    <summary
                      className={cn(
                        "flex cursor-pointer list-none items-center gap-2 px-2.5 py-2 transition-colors hover:bg-muted-bg/40",
                        !hasDetail && "cursor-default",
                      )}
                    >
                      {done && <CheckCircle2 size={14} className="shrink-0 text-success" />}
                      {active && (
                        <Loader2 size={14} className="shrink-0 animate-spin text-primary" />
                      )}
                      {failed && <CircleX size={14} className="shrink-0 text-danger" />}
                      {!done && !active && !failed && (
                        <Circle size={14} className="shrink-0 text-muted/35" />
                      )}
                      <span className="w-3 shrink-0 text-right text-[10px] tabular-nums text-muted/60">
                        {idx + 1}
                      </span>
                      <span
                        className={cn(
                          "truncate text-[11.5px] font-medium",
                          active
                            ? "text-primary"
                            : failed
                              ? "text-danger"
                              : done
                                ? "text-foreground"
                                : "text-muted",
                        )}
                      >
                        {STAGE_LABELS[key]}
                      </span>
                      {stageOut?.skipped && (
                        <span className="shrink-0 rounded bg-muted-bg px-1 text-[10px] text-muted">
                          已跳过
                        </span>
                      )}
                      {active && run.stage_progress && (
                        <span className="ml-auto truncate text-right text-[10px] text-primary/80">
                          {run.stage_progress}
                        </span>
                      )}
                      {hasDetail && (
                        <ChevronRight
                          size={12}
                          className={cn(
                            "shrink-0 text-muted/50 transition-transform group-open:rotate-90",
                            !(active && run.stage_progress) && "ml-auto",
                          )}
                        />
                      )}
                    </summary>

                    {hasDetail && (
                      <div className="space-y-1.5 border-t border-border/50 bg-muted-bg/20 px-2.5 py-2 text-[11px]">
                        {summary ? (
                          <div className="space-y-1">
                            <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[10.5px] text-muted">
                              <span>耗时 {formatDuration(summary.duration_ms)}</span>
                              {summary.has_ai === false ? (
                                <span>本地处理阶段（无模型调用）</span>
                              ) : (
                                <>
                                  <span>输入 {summary.input_tokens.toLocaleString()} tk</span>
                                  <span>输出 {summary.output_tokens.toLocaleString()} tk</span>
                                  <span>
                                    {stageCost
                                      ? `费用 ${stageCost}`
                                      : summary.mixed_currency
                                        ? "多币种未合并"
                                        : "未配置价格"}
                                  </span>
                                </>
                              )}
                              {summary.retry_count > 0 && (
                                <span className="text-warning">
                                  重试 {summary.retry_count} 次
                                </span>
                              )}
                              {summary.calls > 1 && <span>调用 {summary.calls} 次</span>}
                            </div>
                            {summary.has_ai !== false &&
                              (summary.provider_name || summary.model) && (
                                <div className="text-[10px] text-muted/80">
                                  {summary.provider_name || "-"} / {summary.model || "-"}
                                </div>
                              )}
                          </div>
                        ) : (
                          hasTokens && (
                            <div className="flex items-center gap-3 text-[10.5px] text-muted">
                              <span>输入 {sr?.input_tokens?.toLocaleString()} tokens</span>
                              <span>输出 {sr?.output_tokens?.toLocaleString()} tokens</span>
                              {sr?.duration_ms != null && (
                                <span>耗时 {formatDuration(sr.duration_ms)}</span>
                              )}
                            </div>
                          )
                        )}
                        {sr?.error_message && (
                          <div className="rounded bg-danger-bg p-1.5 text-danger">
                            {sr.error_code ? `[${sr.error_code}] ` : ""}
                            {sr.error_message}
                          </div>
                        )}
                        {run.stage_outputs?.[key] && (
                          <details className="rounded-md border border-border/70 bg-white">
                            <summary className="cursor-pointer list-none px-2 py-1 text-[10.5px] font-medium text-muted hover:text-foreground">
                              查看阶段输出
                            </summary>
                            <pre className="max-h-40 overflow-y-auto border-t border-border/60 p-2 font-mono text-[10px] leading-relaxed whitespace-pre-wrap text-muted">
                              {JSON.stringify(run.stage_outputs[key], null, 2).slice(0, 1200)}
                            </pre>
                          </details>
                        )}
                        {!isRunning && done && key !== "source_analysis" && (
                          <div className="flex justify-end">
                            <Button
                              size="sm"
                              variant="ghost"
                              className="h-6 px-1.5 text-[10.5px] text-muted hover:text-foreground"
                              disabled={resumeFromStage.isPending}
                              onClick={() => resumeFromStage.mutate(key)}
                            >
                              <RotateCcw size={10} /> 从此阶段重新运行
                            </Button>
                          </div>
                        )}
                      </div>
                    )}
                  </details>
                );
              })}
            </div>
            {run.error_message && (
              <div className="space-y-1 rounded-md bg-danger-bg p-2.5 text-xs text-danger">
                {failure?.stage_key && (
                  <div className="text-[10.5px] opacity-80">
                    失败阶段：{STAGE_LABELS[failure.stage_key] ?? failure.stage_key}
                    {failure.attempt ? ` · 第 ${failure.attempt} 次尝试` : ""}
                    {failure.error_code ? ` · ${failure.error_code}` : ""}
                  </div>
                )}
                <div>{run.error_message}</div>
              </div>
            )}
          </>
        )}

        {/* 2. 大纲查看与在线编辑 */}
        {tab === "outline" && (
          <div className="space-y-2.5">
            {!outlineData?.sections?.length ? (
              <div className="rounded-lg border border-dashed border-border p-6 text-center text-muted">
                等待「生成大纲」阶段完成…
              </div>
            ) : (
              <>
                <div className="flex items-center justify-between">
                  <span className="text-[11px] text-muted">
                    共 {draftSections.length} 章 · 预估{" "}
                    {draftSections.reduce((s, c) => s + (c.estimated_length || 0), 0)} 字
                  </span>
                  {!isRunning && (
                    <div className="flex gap-1">
                      {editingOutline ? (
                        <>
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => {
                              setEditingOutline(false);
                              setDraftSections(outlineData.sections);
                            }}
                          >
                            取消
                          </Button>
                          <Button
                            size="sm"
                            disabled={saveAndContinueOutline.isPending || draftSections.length === 0}
                            onClick={() => saveAndContinueOutline.mutate()}
                          >
                            <Save size={11} /> 保存并重写正文
                          </Button>
                        </>
                      ) : (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => setEditingOutline(true)}
                        >
                          <Pencil size={11} /> 编辑大纲
                        </Button>
                      )}
                    </div>
                  )}
                </div>

                {draftSections.map((sec, idx) =>
                  editingOutline ? (
                    <div
                      key={sec.section_id}
                      className="space-y-1.5 rounded-lg border border-border bg-muted-bg/25 p-2.5"
                    >
                      <div className="flex items-center gap-1.5">
                        <Input
                          value={sec.title}
                          onChange={(e) =>
                            setDraftSections((prev) =>
                              prev.map((item, i) =>
                                i === idx ? { ...item, title: e.target.value } : item,
                              ),
                            )
                          }
                          placeholder="章节标题"
                        />
                        {draftSections.length > 2 && (
                          <button
                            type="button"
                            onClick={() =>
                              setDraftSections((prev) => prev.filter((_, i) => i !== idx))
                            }
                            className="cursor-pointer rounded p-1 text-muted hover:text-danger"
                          >
                            <Trash2 size={13} />
                          </button>
                        )}
                      </div>
                      <Textarea
                        className="min-h-14 bg-white text-[11.5px]"
                        value={sec.key_points.join("\n")}
                        onChange={(e) =>
                          setDraftSections((prev) =>
                            prev.map((item, i) =>
                              i === idx
                                ? {
                                    ...item,
                                    key_points: e.target.value
                                      .split("\n")
                                      .map((s) => s.trim())
                                      .filter(Boolean),
                                  }
                                : item,
                            ),
                          )
                        }
                        placeholder="每行一个要点"
                      />
                    </div>
                  ) : (
                    <div
                      key={sec.section_id}
                      onClick={() => onJumpToSection?.(sec.title)}
                      className="cursor-pointer rounded-lg border border-border bg-white p-2.5 transition-colors hover:border-primary/40"
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-foreground">
                          {idx + 1}. {sec.title}
                        </span>
                        <Badge tone="muted">~{sec.estimated_length}字</Badge>
                      </div>
                      {(sec.section_purpose || sec.purpose) && (
                        <div className="mt-0.5 text-[11px] text-primary/80">
                          目标：{sec.section_purpose || sec.purpose}
                        </div>
                      )}
                      {sec.core_message && (
                        <div className="mt-0.5 text-[11px] text-foreground">
                          核心信息：{sec.core_message}
                        </div>
                      )}
                      {sec.necessary_facts && sec.necessary_facts.length > 0 && (
                        <div className="mt-0.5 text-[11px] text-muted">
                          必要事实：{sec.necessary_facts.join("；")}
                        </div>
                      )}
                      {sec.recommended_expression && (
                        <div className="mt-0.5 text-[11px] text-muted">
                          表达：{sec.recommended_expression}
                        </div>
                      )}
                      {sec.key_points.length > 0 && (
                        <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[11px] text-muted">
                          {sec.key_points.map((kp, i) => (
                            <li key={i}>{kp}</li>
                          ))}
                        </ul>
                      )}
                    </div>
                  ),
                )}

                {editingOutline && (
                  <Button
                    size="sm"
                    variant="outline"
                    className="w-full"
                    onClick={() =>
                      setDraftSections((prev) => [
                        ...prev,
                        {
                          section_id: `section-${prev.length + 1}`,
                          title: `新增章节 ${prev.length + 1}`,
                          purpose: "补充论述",
                          key_points: ["核心论点"],
                          source_references: [],
                          estimated_length: 600,
                        },
                      ])
                    }
                  >
                    <Plus size={12} /> 新增章节
                  </Button>
                )}
              </>
            )}
          </div>
        )}

        {/* 3. 已写章节列表 + 单章重生成 */}
        {tab === "sections" && (
          <div className="space-y-2">
            {writtenSections.length === 0 ? (
              <div className="rounded-lg border border-dashed border-border p-6 text-center text-muted">
                <ListOrdered size={18} className="mx-auto mb-1 text-muted/50" />
                等待「分章节写作」阶段产出章节内容…
              </div>
            ) : (
              writtenSections.map((sec, idx) => {
                const chars = (sec.content || "").replace(/\s+/g, "").length;
                return (
                  <div
                    key={sec.section_id}
                    className="rounded-lg border border-border bg-white p-2.5"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => onJumpToSection?.(sec.title)}
                        className="cursor-pointer text-left font-semibold text-foreground hover:text-primary"
                      >
                        {idx + 1}. {sec.title}
                      </button>
                      <Badge tone="success">{chars} 字</Badge>
                    </div>
                    <p className="mt-1 line-clamp-2 text-[11px] text-muted">
                      {(sec.content || "").replace(/^#+\s+.+\n+/, "").slice(0, 100)}
                    </p>
                    {!isRunning && (
                      <div className="mt-2 flex justify-end">
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={regenSection.isPending}
                          onClick={() => regenSection.mutate(sec.section_id)}
                        >
                          <RefreshCw size={11} /> 重生成本章
                        </Button>
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </div>
        )}
      </div>
    </div>
  );
}
