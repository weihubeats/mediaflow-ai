import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  ClipboardCheck,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Wand2,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Badge, Spinner } from "@/components/ui/Card";
import { DiffViewer } from "@/components/ui/DiffViewer";
import { Checkbox, Textarea } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import type {
  QualityIssue,
  QualityReport,
  QualityReportStatus,
  QualitySeverity,
} from "@/lib/types";
import { cn } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

const STATUS_META: Record<
  QualityReportStatus,
  { label: string; tone: "muted" | "primary" | "success" | "danger" | "warning" | "info" }
> = {
  EVALUATED: { label: "已评估", tone: "info" },
  REVISED: { label: "待接受修订", tone: "warning" },
  REVISE_FAILED: { label: "修订失败", tone: "danger" },
  ACCEPTED: { label: "已接受修订", tone: "success" },
  REJECTED: { label: "已拒绝/忽略", tone: "muted" },
};

const SEVERITY_META: Record<
  QualitySeverity,
  { label: string; tone: "muted" | "primary" | "success" | "danger" | "warning" | "info" }
> = {
  critical: { label: "严重", tone: "danger" },
  major: { label: "重要", tone: "warning" },
  minor: { label: "次要", tone: "muted" },
  info: { label: "提示", tone: "info" },
};

const GRADE_TONE: Record<string, "success" | "warning" | "danger" | "muted"> = {
  A: "success",
  B: "success",
  C: "warning",
  D: "warning",
  F: "danger",
};

function scoreTextClass(score: number): string {
  if (score >= 85) return "text-success";
  if (score >= 70) return "text-warning";
  return "text-danger";
}

function scoreBarClass(score: number): string {
  if (score >= 85) return "bg-success";
  if (score >= 70) return "bg-warning";
  return "bg-danger";
}

function formatDelta(delta: number | null | undefined): string {
  if (delta === null || delta === undefined) return "";
  return `${delta >= 0 ? "+" : ""}${delta}`;
}

/** 深度文章质量评估面板：十维度评分、问题定位、选择性修订、一键修复、前后 Diff 与接受/拒绝。 */
export function QualityPanel({
  articleId,
  hasUnsavedEdits = false,
  onEnsureSaved,
  onApplied,
  onLocate,
}: {
  articleId: string;
  hasUnsavedEdits?: boolean;
  onEnsureSaved?: () => Promise<void>;
  onApplied?: () => void;
  onLocate?: (issue: QualityIssue) => void;
}) {
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selectedIssues, setSelectedIssues] = useState<Set<string>>(new Set());
  const [dimFilter, setDimFilter] = useState<string | null>(null);
  const [instructions, setInstructions] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const reports = useQuery({
    queryKey: ["quality-reports", articleId],
    queryFn: () => api.listQualityReports(articleId),
    enabled: Boolean(articleId),
  });
  const list = reports.data ?? [];
  const current: QualityReport | null = list.find((r) => r.id === selectedId) ?? list[0] ?? null;

  useEffect(() => {
    if (!current) {
      setSelectedIssues(new Set());
      setDimFilter(null);
      return;
    }
    const defaultIds = current.report.issues
      .filter((issue) => issue.fixable && issue.severity !== "info")
      .map((issue) => issue.issue_id);
    setSelectedIssues(new Set(defaultIds));
    setDimFilter(null);
  }, [current?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["quality-reports", articleId] });
    queryClient.invalidateQueries({ queryKey: ["article", articleId] });
    queryClient.invalidateQueries({ queryKey: ["versions", articleId] });
    queryClient.invalidateQueries({ queryKey: ["final-preview", articleId] });
  };

  const handleChild = (child: QualityReport) => {
    setErrorMsg(null);
    setSelectedId(child.id);
    setInstructions("");
    invalidate();
    if (child.status === "REVISE_FAILED") {
      pushToast({
        tone: "danger",
        title: "修订被拦截或失败",
        description: child.error_message ?? "原文未被覆盖，请查看详情后重试",
      });
      return;
    }
    pushToast({
      tone: "success",
      title: "修订稿已生成并重新评分",
      description:
        child.score_delta !== null
          ? `总分 ${child.overall_score}（${formatDelta(child.score_delta)}），请核对 Diff 后接受或拒绝`
          : `总分 ${child.overall_score}，请核对 Diff 后接受或拒绝`,
    });
  };

  const evaluate = useMutation({
    mutationFn: async () => {
      if (hasUnsavedEdits && onEnsureSaved) await onEnsureSaved();
      return api.evaluateArticleQuality(articleId, {});
    },
    onSuccess: (created) => {
      setErrorMsg(null);
      setSelectedId(created.id);
      invalidate();
      pushToast({
        tone: "info",
        title: "质量评估完成",
        description: `总分 ${created.overall_score}（${created.grade} 级），共 ${created.report.issues.length} 个问题`,
      });
    },
    onError: (err) => setErrorMsg((err as ApiError).message),
  });

  const revise = useMutation({
    mutationFn: async (issueIds: string[]) => {
      if (!current) throw new Error("没有可修订的报告");
      if (hasUnsavedEdits && onEnsureSaved) await onEnsureSaved();
      return api.reviseQualityReport(current.id, { issue_ids: issueIds, instructions });
    },
    onSuccess: handleChild,
    onError: (err) => setErrorMsg((err as ApiError).message),
  });

  const fixIssue = useMutation({
    mutationFn: async (issueId: string) => {
      if (!current) throw new Error("没有可修订的报告");
      if (hasUnsavedEdits && onEnsureSaved) await onEnsureSaved();
      return api.fixQualityIssue(current.id, issueId, { instructions });
    },
    onSuccess: handleChild,
    onError: (err) => setErrorMsg((err as ApiError).message),
  });

  const accept = useMutation({
    mutationFn: async () => {
      if (!current) throw new Error("没有可接受的修订");
      if (hasUnsavedEdits && onEnsureSaved) await onEnsureSaved();
      return api.acceptQualityReport(current.id);
    },
    onSuccess: (accepted) => {
      setErrorMsg(null);
      invalidate();
      onApplied?.();
      pushToast({
        tone: "success",
        title: "已接受质量修订并写入文章",
        description: `修订前 v${accepted.original_version_no ?? "-"} / 修订结果 v${accepted.result_version_no ?? "-"} 已保存为独立版本`,
      });
    },
    onError: (err) => setErrorMsg((err as ApiError).message),
  });

  const reject = useMutation({
    mutationFn: async () => {
      if (!current) throw new Error("没有可拒绝的报告");
      return api.rejectQualityReport(current.id);
    },
    onSuccess: () => {
      setErrorMsg(null);
      invalidate();
      pushToast({ tone: "info", title: "已拒绝/忽略本次质量报告，文章保持原样" });
    },
    onError: (err) => setErrorMsg((err as ApiError).message),
  });

  const busy =
    evaluate.isPending ||
    revise.isPending ||
    fixIssue.isPending ||
    accept.isPending ||
    reject.isPending;

  const report = current?.report ?? null;
  const allIssues = report?.issues ?? [];
  const fixableIssues = allIssues.filter(
    (issue) => issue.fixable && issue.severity !== "info",
  );
  const allFixableSelected =
    fixableIssues.length > 0 && fixableIssues.every((i) => selectedIssues.has(i.issue_id));
  const visibleIssues = allIssues.filter(
    (issue) => !dimFilter || issue.dimension === dimFilter,
  );
  const factCheck = current?.fact_check ?? null;

  const toggleIssue = (issueId: string) => {
    setSelectedIssues((prev) => {
      const next = new Set(prev);
      if (next.has(issueId)) next.delete(issueId);
      else next.add(issueId);
      return next;
    });
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-muted-bg/40 p-2.5">
        <Button size="sm" disabled={busy} onClick={() => evaluate.mutate()}>
          {evaluate.isPending ? (
            <Spinner className="h-3.5 w-3.5 border-white border-t-transparent" />
          ) : current ? (
            <RefreshCw size={13} />
          ) : (
            <ClipboardCheck size={13} />
          )}
          {current ? "重新评估" : "开始质量评估"}
        </Button>
        <span className="text-[11px] text-muted">
          十个维度评分 · 确定性检查 + AI 审阅（AI 不可用时自动降级）
        </span>
      </div>

      {errorMsg && (
        <div className="rounded-md bg-danger-bg px-3 py-2 text-xs text-danger">{errorMsg}</div>
      )}

      {reports.isPending && !reports.data && (
        <div className="flex justify-center py-8">
          <Spinner />
        </div>
      )}

      {!reports.isPending && !current && (
        <div className="rounded-lg border border-dashed border-border bg-muted-bg/20 p-5 text-center text-xs text-muted">
          点击「开始质量评估」运行确定性检查（空章节/重复段落/占位符/坏 Markdown/无来源数字/字数漂移等）
          与 AI 审阅，产出十维度评分与可定位的问题清单。
          <br />
          之后可勾选问题选择性修订、一键修复单个问题，并在修订前后 Diff 中决定接受或拒绝。
        </div>
      )}

      {list.length > 1 && (
        <div className="flex flex-wrap items-center gap-1.5">
          {list.map((item) => {
            const active = item.id === current?.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setSelectedId(item.id)}
                className={cn(
                  "cursor-pointer rounded-md border px-2 py-1 text-[11px] transition-colors",
                  active
                    ? "border-primary bg-primary/5 font-medium text-primary"
                    : "border-border bg-white text-muted hover:border-primary/40",
                )}
              >
                第 {item.round} 轮 · {item.overall_score} 分 {item.grade} ·{" "}
                {STATUS_META[item.status].label}
                {item.revision_depth > 0 && item.score_delta !== null
                  ? `（${formatDelta(item.score_delta)}）`
                  : ""}
              </button>
            );
          })}
        </div>
      )}

      {current && report && (
        <>
          {/* 总分与状态 */}
          <div className="space-y-2 rounded-lg border border-border bg-white p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2.5">
                <div className="flex items-baseline gap-1">
                  <span
                    className={cn(
                      "text-3xl font-bold leading-none",
                      scoreTextClass(current.overall_score),
                    )}
                  >
                    {current.overall_score}
                  </span>
                  <span className="text-xs text-muted">/100</span>
                </div>
                <Badge tone={GRADE_TONE[current.grade] ?? "muted"}>{current.grade} 级</Badge>
                <Badge tone={STATUS_META[current.status].tone}>
                  {STATUS_META[current.status].label}
                </Badge>
                {current.score_delta !== null && (
                  <span
                    className={cn(
                      "text-xs font-semibold",
                      current.score_delta >= 0 ? "text-success" : "text-danger",
                    )}
                  >
                    {formatDelta(current.score_delta)} 分
                  </span>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-1">
                {(["critical", "major", "minor", "info"] as QualitySeverity[]).map((sev) =>
                  report.severity_counts[sev] > 0 ? (
                    <Badge key={sev} tone={SEVERITY_META[sev].tone}>
                      {SEVERITY_META[sev].label} {report.severity_counts[sev]}
                    </Badge>
                  ) : null,
                )}
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted">
              <span>第 {current.round} 轮评估</span>
              {current.model ? <span>· 模型 {current.model}</span> : null}
              {report.ai_review.available ? (
                <Badge tone="info">
                  AI 审阅已启用{report.ai_review.model ? `（${report.ai_review.model}）` : ""}
                </Badge>
              ) : report.ai_review.skipped ? (
                <Badge tone="muted">仅确定性检查</Badge>
              ) : (
                <Badge tone="warning">AI 审阅不可用（已降级）</Badge>
              )}
              {report.ai_review.available &&
                (report.ai_review.dropped_invalid_excerpts ?? 0) > 0 && (
                  <span>
                    已丢弃 {report.ai_review.dropped_invalid_excerpts} 条无法逐字定位的 AI 摘录
                  </span>
                )}
              {current.revision_depth > 0 && (
                <span>
                  · 修订链第 {current.revision_depth}/{current.max_revision_rounds} 次
                </span>
              )}
            </div>

            {report.ai_review.summary && (
              <div className="rounded-md bg-muted-bg/40 px-2.5 py-1.5 text-[11.5px] leading-relaxed text-foreground">
                {report.ai_review.summary}
              </div>
            )}
            {!report.ai_review.available && report.ai_review.error && (
              <div className="text-[11px] text-warning">
                AI 审阅降级原因：{report.ai_review.error}
              </div>
            )}
          </div>

          {/* 状态操作区 */}
          {current.status === "REVISED" && (
            <div className="space-y-2 rounded-lg border border-primary/30 bg-primary/[0.03] p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0 flex-1 text-xs">
                  <div className="font-semibold text-foreground">
                    修订稿已生成并完成重新评分
                  </div>
                  <div className="mt-0.5 text-[11px] text-muted">
                    针对 {current.selected_issue_ids.length} 个选中问题修订；接受后写入文章，并自动保存「修订前原文」与「修订结果」两个独立版本。
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-1.5">
                  <Button size="sm" disabled={busy} onClick={() => accept.mutate()}>
                    <CheckCircle2 size={13} /> 接受修订并写入文章
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy}
                    onClick={() => reject.mutate()}
                  >
                    <X size={13} /> 拒绝修订
                  </Button>
                </div>
              </div>
            </div>
          )}

          {current.status === "REVISE_FAILED" && (
            <div className="space-y-1.5 rounded-md bg-danger-bg px-3 py-2 text-xs text-danger">
              <div className="flex items-start gap-2">
                <AlertTriangle size={15} className="mt-0.5 shrink-0" />
                <div>
                  <div className="font-semibold">修订未通过校验，原文未被覆盖</div>
                  <div className="mt-0.5 text-[11.5px]">
                    {current.error_message ?? "修订失败"}
                  </div>
                  <div className="mt-0.5 text-[11px] text-danger/80">
                    可在上方轮次历史中选择父报告重新选择问题修订，或直接人工修改文章。
                  </div>
                </div>
              </div>
              <div>
                <Button size="sm" variant="outline" disabled={busy} onClick={() => reject.mutate()}>
                  忽略本次失败记录
                </Button>
              </div>
            </div>
          )}

          {current.status === "ACCEPTED" && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-success/30 bg-success-bg/40 px-3 py-2 text-xs text-success">
              <span>
                已写入文章：修订前 v{current.original_version_no ?? "-"} → 修订结果 v
                {current.result_version_no ?? "-"}（版本历史可随时恢复）
              </span>
            </div>
          )}

          {current.status === "REJECTED" && (
            <div className="rounded-md border border-border bg-muted-bg/40 px-3 py-2 text-xs text-muted">
              已拒绝/忽略本次报告，文章内容未修改。
              {current.can_revise
                ? " 仍可继续勾选问题发起修订，或重新评估生成新报告。"
                : ""}
            </div>
          )}

          {/* 事实保护与事实核查 */}
          {factCheck && (
            <div
              className={cn(
                "flex items-start gap-2 rounded-md px-3 py-2 text-xs",
                factCheck.passed ? "bg-success-bg text-success" : "bg-danger-bg text-danger",
              )}
            >
              {factCheck.passed ? (
                <ShieldCheck size={15} className="mt-0.5 shrink-0" />
              ) : (
                <ShieldAlert size={15} className="mt-0.5 shrink-0" />
              )}
              <div className="min-w-0 space-y-0.5">
                <div>
                  {factCheck.passed
                    ? "事实保护校验通过：数字/版本号/日期/链接/代码块/表格/引用保持一致"
                    : `事实保护拦截（原文未被覆盖）：${factCheck.failures.slice(0, 3).join("；")}`}
                </div>
                {factCheck.has_context === false ? (
                  <div className="text-[11px] opacity-80">
                    未关联事实清单或来源素材，本次仅执行修订前后快照一致性比对
                  </div>
                ) : (
                  <div className="text-[11px] opacity-80">
                    事实覆盖率 {Math.round(factCheck.before.coverage_ratio * 100)}% →{" "}
                    {Math.round(factCheck.after.coverage_ratio * 100)}%；无来源数字断言{" "}
                    {factCheck.before.unsupported_claims} → {factCheck.after.unsupported_claims}
                  </div>
                )}
                {!factCheck.passed && factCheck.failures.length > 0 && (
                  <ul className="list-disc space-y-0.5 pl-4 text-[11px]">
                    {factCheck.failures.slice(0, 5).map((failure, index) => (
                      <li key={index}>{failure}</li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          )}

          {/* 十维度评分 */}
          <div>
            <div className="mb-1.5 flex items-center justify-between">
              <span className="text-xs font-semibold text-foreground">
                十维度评分（点击维度可筛选下方问题）
              </span>
              {dimFilter && (
                <button
                  type="button"
                  onClick={() => setDimFilter(null)}
                  className="cursor-pointer text-[11px] text-primary hover:underline"
                >
                  清除筛选
                </button>
              )}
            </div>
            <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
              {Object.values(report.dimensions).map((dim) => {
                const active = dimFilter === dim.dimension;
                return (
                  <button
                    key={dim.dimension}
                    type="button"
                    onClick={() => setDimFilter(active ? null : dim.dimension)}
                    className={cn(
                      "cursor-pointer rounded-md border p-2 text-left transition-colors",
                      active
                        ? "border-primary bg-primary/[0.03]"
                        : "border-border bg-white hover:border-primary/40",
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[11.5px] font-medium text-foreground">
                        {dim.label}
                      </span>
                      <span
                        className={cn("text-xs font-semibold", scoreTextClass(dim.score))}
                      >
                        {dim.score}
                      </span>
                    </div>
                    <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-muted-bg">
                      <div
                        className={cn("h-full rounded-full", scoreBarClass(dim.score))}
                        style={{ width: `${Math.max(2, Math.min(100, dim.score))}%` }}
                      />
                    </div>
                    {dim.evidence.length > 0 && (
                      <div className="mt-1 max-h-8 overflow-hidden text-[10.5px] leading-snug text-muted">
                        {dim.evidence[0]}
                      </div>
                    )}
                    {dim.suggestions.length > 0 && (
                      <div className="mt-0.5 truncate text-[10.5px] text-primary/80">
                        建议：{dim.suggestions[0]}
                      </div>
                    )}
                  </button>
                );
              })}
            </div>
          </div>

          {/* 问题清单 */}
          <div className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs font-semibold text-foreground">
                问题清单（{visibleIssues.length}
                {dimFilter ? ` / 共 ${allIssues.length}` : ""}）
              </div>
              {current.can_revise && (
                <div className="flex flex-wrap items-center gap-1.5">
                  {fixableIssues.length > 0 && (
                    <button
                      type="button"
                      onClick={() =>
                        setSelectedIssues(
                          allFixableSelected
                            ? new Set()
                            : new Set(fixableIssues.map((i) => i.issue_id)),
                        )
                      }
                      className="cursor-pointer text-[11px] text-primary hover:underline"
                    >
                      {allFixableSelected ? "取消全选可修复问题" : "全选可修复问题"}
                    </button>
                  )}
                  <Button
                    size="sm"
                    disabled={busy || selectedIssues.size === 0}
                    onClick={() => revise.mutate(Array.from(selectedIssues))}
                  >
                    <Sparkles size={12} /> 修订所选问题（{selectedIssues.size}）
                  </Button>
                </div>
              )}
            </div>

            {current.can_revise && (
              <Textarea
                className="min-h-14 bg-white text-xs"
                placeholder="可选：补充修订要求（例如：只改写表达，不要改动结构与数据）"
                value={instructions}
                onChange={(e) => setInstructions(e.target.value)}
                disabled={busy}
              />
            )}

            {visibleIssues.length === 0 ? (
              <div className="rounded-md border border-dashed border-border p-4 text-center text-xs text-muted">
                当前范围内暂无问题
              </div>
            ) : (
              <div className="space-y-2">
                {visibleIssues.map((issue) => {
                  const sev = SEVERITY_META[issue.severity];
                  const checked = selectedIssues.has(issue.issue_id);
                  return (
                    <div
                      key={issue.issue_id}
                      className={cn(
                        "rounded-lg border p-2.5",
                        issue.severity === "critical"
                          ? "border-danger/30 bg-danger-bg/20"
                          : "border-border bg-white",
                      )}
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Badge tone={sev.tone}>{sev.label}</Badge>
                          <Badge tone="muted">{issue.dimension_label}</Badge>
                          <Badge tone={issue.source === "ai" ? "info" : "primary"}>
                            {issue.source === "ai" ? "AI 审阅" : "确定性规则"}
                          </Badge>
                          {issue.need_regenerate && (
                            <Badge tone="warning">建议重生成</Badge>
                          )}
                          {!issue.fixable && <Badge tone="muted">需人工处理</Badge>}
                          {issue.line ? (
                            <span className="text-[10.5px] text-muted">第 {issue.line} 行</span>
                          ) : null}
                        </div>
                        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                          {issue.fixable && current.can_revise && (
                            <label className="inline-flex cursor-pointer items-center gap-1 text-[11px] text-muted">
                              <Checkbox
                                checked={checked}
                                onChange={() => toggleIssue(issue.issue_id)}
                              />
                              选中
                            </label>
                          )}
                          {issue.excerpt && onLocate && (
                            <Button
                              size="sm"
                              variant="ghost"
                              className="h-6 px-1.5 text-[11px]"
                              onClick={() => onLocate(issue)}
                            >
                              定位原文
                            </Button>
                          )}
                          {issue.fixable && current.can_revise && (
                            <Button
                              size="sm"
                              variant="outline"
                              className="h-6 px-1.5 text-[11px]"
                              disabled={busy}
                              onClick={() => fixIssue.mutate(issue.issue_id)}
                            >
                              <Wand2 size={11} /> 一键修复
                            </Button>
                          )}
                        </div>
                      </div>

                      {issue.excerpt && (
                        <button
                          type="button"
                          onClick={() => onLocate?.(issue)}
                          className="mt-1.5 block w-full cursor-pointer rounded border-l-2 border-warning/70 bg-muted-bg/40 px-2 py-1 text-left text-[11.5px] italic text-foreground hover:bg-muted-bg/70"
                        >
                          「{issue.excerpt}」
                        </button>
                      )}

                      <div className="mt-1.5 space-y-0.5 text-[11.5px]">
                        <div className="font-medium text-foreground">{issue.message}</div>
                        {issue.why && issue.why !== issue.message && (
                          <div className="text-muted">原因：{issue.why}</div>
                        )}
                        {issue.suggestion && (
                          <div className="text-primary/90">建议：{issue.suggestion}</div>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* 修订前后 Diff */}
          {current.revised_content && current.diff && current.diff.length > 0 && (
            <div className="space-y-2 rounded-lg border border-border bg-white p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-xs font-semibold text-foreground">
                  修订前后 Diff（第 {current.round} 轮
                  {current.selected_issue_ids.length > 0
                    ? ` · 针对 ${current.selected_issue_ids.length} 个问题`
                    : ""}
                  ）
                </div>
                {current.score_delta !== null && (
                  <span
                    className={cn(
                      "text-xs font-semibold",
                      current.score_delta >= 0 ? "text-success" : "text-danger",
                    )}
                  >
                    评分变化 {formatDelta(current.score_delta)}
                  </span>
                )}
              </div>
              <DiffViewer
                segments={current.diff}
                leftLabel="修订前"
                rightLabel="修订后"
                defaultMode="split"
                maxHeight="24rem"
              />
              {current.status === "REVISED" && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <Button size="sm" disabled={busy} onClick={() => accept.mutate()}>
                    <CheckCircle2 size={13} /> 接受修订并写入文章
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy}
                    onClick={() => reject.mutate()}
                  >
                    <X size={13} /> 拒绝修订
                  </Button>
                </div>
              )}
            </div>
          )}

          {report.disclaimer && (
            <div className="rounded-md bg-muted-bg/30 px-3 py-2 text-[10.5px] leading-relaxed text-muted/80">
              {report.disclaimer}
            </div>
          )}
        </>
      )}
    </div>
  );
}
