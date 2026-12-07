import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Ban,
  Check,
  CheckCheck,
  MessageSquareWarning,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";

import { Badge, Spinner } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { SegmentedTabs } from "@/components/ui/Drawer";
import { Select } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import { changedSegmentIndexes, passStatusLabel, severityLabel } from "@/lib/deaiUtils";
import { matchIssuesForSegment } from "@/lib/diffUtils";
import type { DeAIIntensity, DeAIPass } from "@/lib/types";
import { cn } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

const CATEGORY_LABELS: Record<string, string> = {
  WORDING: "词语套话",
  SENTENCE: "句式排比",
  STRUCTURE: "段落结构",
  TONE: "说教语气",
  CONTENT: "内容密度",
  FORMATTING: "排版符号",
  CLOSING: "模板结尾",
};

export function DeAIPanel({
  articleId,
  hasUnsavedEdits = false,
  onEnsureSaved,
  onApplied,
}: {
  articleId: string;
  hasUnsavedEdits?: boolean;
  onEnsureSaved?: () => Promise<void>;
  onApplied: () => void;
}) {
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);
  const [intensity, setIntensity] = useState<DeAIIntensity>("standard");
  const [accepted, setAccepted] = useState<Set<number>>(new Set());
  const [rejected, setRejected] = useState<Set<number>>(new Set());
  const [diffMode, setDiffMode] = useState<"split" | "inline">("split");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const passes = useQuery({
    queryKey: ["deai-passes", articleId],
    queryFn: () => api.deaiListPasses(articleId),
    enabled: Boolean(articleId),
  });
  const latest = passes.data?.[0] ?? null;

  useEffect(() => {
    if (latest?.id && latest.diff) {
      const allChanged = changedSegmentIndexes(latest.diff);
      setAccepted(new Set(allChanged));
      setRejected(new Set());
    }
  }, [latest?.id, latest?.status]); // eslint-disable-line react-hooks/exhaustive-deps

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["deai-passes", articleId] });
    queryClient.invalidateQueries({ queryKey: ["article", articleId] });
    queryClient.invalidateQueries({ queryKey: ["versions", articleId] });
    queryClient.invalidateQueries({ queryKey: ["final-preview", articleId] });
  };

  const analyze = useMutation({
    mutationFn: async () => {
      if (hasUnsavedEdits && onEnsureSaved) await onEnsureSaved();
      return api.deaiAnalyze(articleId, intensity);
    },
    onSuccess: (pass) => {
      setErrorMsg(null);
      invalidate();
      pushToast({
        tone: "info",
        title: "去 AI 味检测完成",
        description: `共检出 ${pass.issues?.length ?? 0} 处疑似 AI 腔特征`,
      });
    },
    onError: (err) => setErrorMsg((err as ApiError).message),
  });

  const analyzeAndRewrite = useMutation({
    mutationFn: async () => {
      if (hasUnsavedEdits && onEnsureSaved) await onEnsureSaved();
      const analyzed = await api.deaiAnalyze(articleId, intensity);
      return api.deaiRewrite(analyzed.id);
    },
    onSuccess: (pass) => {
      setErrorMsg(null);
      invalidate();
      if (pass.status === "FAILED") {
        pushToast({
          tone: "danger",
          title: "事实保护拦截",
          description: pass.error_message ?? "修订触发事实校验保护，原文未被覆盖",
        });
      } else {
        pushToast({
          tone: "success",
          title: "修订建议已生成",
          description: "请逐段核对原因并选择接受或拒绝修改",
        });
      }
    },
    onError: (err) => setErrorMsg((err as ApiError).message),
  });

  const rewrite = useMutation({
    mutationFn: (passId: string) => api.deaiRewrite(passId),
    onSuccess: () => {
      setErrorMsg(null);
      invalidate();
    },
    onError: (err) => setErrorMsg((err as ApiError).message),
  });

  const applyAll = useMutation({
    mutationFn: async (passId: string) => {
      if (hasUnsavedEdits && onEnsureSaved) await onEnsureSaved();
      return api.deaiApply(passId);
    },
    onSuccess: () => {
      setErrorMsg(null);
      invalidate();
      onApplied();
      pushToast({
        tone: "success",
        title: "已应用全部去 AI 味修改",
        description: "原文与修订结果均已保存为独立历史版本，可随时撤销",
      });
    },
    onError: (err) => setErrorMsg((err as ApiError).message),
  });

  const applySelected = useMutation({
    mutationFn: async (vars: { passId: string; indexes: number[] }) => {
      if (hasUnsavedEdits && onEnsureSaved) await onEnsureSaved();
      return api.deaiApply(vars.passId, vars.indexes);
    },
    onSuccess: (_data, vars) => {
      setErrorMsg(null);
      invalidate();
      onApplied();
      pushToast({
        tone: "success",
        title: `已应用选中的 ${vars.indexes.length} 处修改`,
        description: "其余拒绝段落保持原始文本不变",
      });
    },
    onError: (err) => setErrorMsg((err as ApiError).message),
  });

  const undo = useMutation({
    mutationFn: (passId: string) => api.deaiUndo(passId),
    onSuccess: () => {
      setErrorMsg(null);
      invalidate();
      onApplied();
      pushToast({ tone: "info", title: "已撤销去 AI 味修改，恢复为处理前原文" });
    },
    onError: (err) => setErrorMsg((err as ApiError).message),
  });

  const rejectPass = useMutation({
    mutationFn: (passId: string) => api.deaiReject(passId),
    onSuccess: () => {
      setErrorMsg(null);
      invalidate();
      pushToast({ tone: "info", title: "已拒绝本次修订建议，保留原文" });
    },
    onError: (err) => setErrorMsg((err as ApiError).message),
  });

  const busy =
    analyze.isPending ||
    analyzeAndRewrite.isPending ||
    rewrite.isPending ||
    applyAll.isPending ||
    applySelected.isPending ||
    undo.isPending ||
    rejectPass.isPending;

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-muted-bg/40 p-2.5">
        <Select
          className="w-48 bg-white"
          value={intensity}
          onChange={(e) => setIntensity(e.target.value as DeAIIntensity)}
          disabled={busy}
          aria-label="去 AI 味强度"
        >
          <option value="light">轻度（仅清理机械词）</option>
          <option value="standard">标准（词语 + 句式 + 语气）</option>
          <option value="deep">深度自然化（含段落节奏）</option>
        </Select>
        <Button variant="outline" size="sm" disabled={busy} onClick={() => analyze.mutate()}>
          仅检测问题
        </Button>
        <Button size="sm" disabled={busy} onClick={() => analyzeAndRewrite.mutate()}>
          {busy ? <Spinner className="h-3.5 w-3.5 border-white border-t-transparent" /> : <Sparkles size={13} />}
          检测并生成 Diff
        </Button>
      </div>

      {errorMsg && (
        <div className="rounded-md bg-danger-bg px-3 py-2 text-xs text-danger">{errorMsg}</div>
      )}

      {passes.isPending && !passes.data && (
        <div className="flex justify-center py-8">
          <Spinner />
        </div>
      )}

      {latest ? (
        <PassDiffWorkspace
          pass={latest}
          diffMode={diffMode}
          setDiffMode={setDiffMode}
          accepted={accepted}
          rejected={rejected}
          onToggleSegment={(index, decision) => {
            const nextAcc = new Set(accepted);
            const nextRej = new Set(rejected);
            if (decision === "accept") {
              nextAcc.add(index);
              nextRej.delete(index);
            } else {
              nextAcc.delete(index);
              nextRej.add(index);
            }
            setAccepted(nextAcc);
            setRejected(nextRej);
          }}
          onRewrite={() => rewrite.mutate(latest.id)}
          onApplyAll={() => applyAll.mutate(latest.id)}
          onApplySelected={() =>
            applySelected.mutate({ passId: latest.id, indexes: Array.from(accepted).sort((a, b) => a - b) })
          }
          onApplySingle={(idx) => applySelected.mutate({ passId: latest.id, indexes: [idx] })}
          onUndo={() => undo.mutate(latest.id)}
          onRejectAll={() => rejectPass.mutate(latest.id)}
          busy={busy}
        />
      ) : (
        <div className="rounded-lg border border-dashed border-border bg-muted-bg/20 p-5 text-center text-xs text-muted">
          点击「检测并生成 Diff」识别机械套话并生成逐段双栏/行内对照。
          <br />
          强制启用 FactSnapshot 事实保护（数字、命令、代码、链接不一致自动拦截）。
        </div>
      )}
    </div>
  );
}

function PassDiffWorkspace({
  pass,
  diffMode,
  setDiffMode,
  accepted,
  rejected,
  onToggleSegment,
  onRewrite,
  onApplyAll,
  onApplySelected,
  onApplySingle,
  onUndo,
  onRejectAll,
  busy,
}: {
  pass: DeAIPass;
  diffMode: "split" | "inline";
  setDiffMode: (mode: "split" | "inline") => void;
  accepted: Set<number>;
  rejected: Set<number>;
  onToggleSegment: (index: number, decision: "accept" | "reject") => void;
  onRewrite: () => void;
  onApplyAll: () => void;
  onApplySelected: () => void;
  onApplySingle: (index: number) => void;
  onUndo: () => void;
  onRejectAll: () => void;
  busy: boolean;
}) {
  const changed = changedSegmentIndexes(pass.diff);
  const [showEqual, setShowEqual] = useState(false);

  return (
    <div className="space-y-3">
      {/* 状态与事实保护栏 */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-white px-3 py-2">
        <div className="flex items-center gap-2">
          <Badge
            tone={
              pass.status === "APPLIED"
                ? "success"
                : pass.status === "FAILED"
                  ? "danger"
                  : pass.status === "REWRITTEN"
                    ? "warning"
                    : "info"
            }
          >
            {passStatusLabel(pass.status)}
          </Badge>
          <span className="text-[11px] text-muted">
            规则命中 {pass.rule_hits_before} → {pass.rule_hits_after}
            {pass.model ? ` · ${pass.model}` : ""}
          </span>
        </div>
        {pass.status === "ANALYZED" && (
          <Button size="sm" onClick={onRewrite} disabled={busy}>
            <Sparkles size={12} /> 按检出问题生成修订
          </Button>
        )}
      </div>

      {pass.fact_check && (
        <div
          className={cn(
            "flex items-start gap-2 rounded-md px-3 py-2 text-xs",
            pass.fact_check.passed ? "bg-success-bg text-success" : "bg-danger-bg text-danger",
          )}
        >
          {pass.fact_check.passed ? (
            <ShieldCheck size={15} className="mt-0.5 shrink-0" />
          ) : (
            <ShieldAlert size={15} className="mt-0.5 shrink-0" />
          )}
          <div>
            {pass.fact_check.passed
              ? "事实保护校验通过：数字、版本号、代码块、命令、链接与标题层级 100% 保持一致"
              : `事实保护拦截（未覆盖原文）：${pass.fact_check.failures.slice(0, 3).join("；")}`}
            {pass.fact_check.warnings.length > 0 && (
              <div className="mt-0.5 text-[11px] text-warning">
                提示：{pass.fact_check.warnings.join("；")}
              </div>
            )}
          </div>
        </div>
      )}

      {pass.error_message && pass.status === "FAILED" && (
        <div className="rounded-md bg-danger-bg px-3 py-2 text-xs text-danger">
          {pass.error_message}
        </div>
      )}

      {/* 检出问题摘要 */}
      {pass.issues && pass.issues.length > 0 && (
        <details
          className="rounded-md border border-border bg-white px-3 py-2"
          open={pass.status === "ANALYZED"}
        >
          <summary className="cursor-pointer text-xs font-semibold text-foreground">
            检出 AI 腔线索清单（{pass.issues.length} 项）
          </summary>
          <ul className="mt-2 max-h-44 space-y-1.5 overflow-y-auto border-t border-border pt-2">
            {pass.issues.map((issue, idx) => (
              <li key={idx} className="rounded bg-muted-bg/50 px-2 py-1 text-[11px] leading-relaxed">
                <Badge
                  tone={issue.severity >= 3 ? "danger" : issue.severity === 2 ? "warning" : "muted"}
                >
                  {CATEGORY_LABELS[issue.category] ?? issue.category} · {severityLabel(issue.severity)}
                </Badge>
                <span className="ml-1.5 font-medium text-foreground">「{issue.excerpt}」</span>
                <div className="mt-0.5 text-muted">
                  原因：{issue.message} → 建议：{issue.suggestion}
                </div>
              </li>
            ))}
          </ul>
        </details>
      )}

      {/* 双栏 / 行内逐段 Diff 审核工作区 */}
      {pass.diff && pass.status !== "FAILED" && (
        <div className="space-y-2 rounded-lg border border-border bg-white p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="text-xs font-semibold">
                逐段修订对照（共 {changed.length} 处修改，已选接受 {accepted.size} 处 / 拒绝 {rejected.size} 处）
              </span>
              <button
                type="button"
                onClick={() => setShowEqual((v) => !v)}
                className="cursor-pointer text-[11px] text-primary hover:underline"
              >
                {showEqual ? "隐藏未改动段落" : "显示未改动上下文"}
              </button>
            </div>
            <SegmentedTabs
              value={diffMode}
              onChange={setDiffMode}
              options={[
                { value: "split", label: "双栏 Diff" },
                { value: "inline", label: "行内 Diff" },
              ]}
            />
          </div>

          {/* 顶部批量接受/拒绝操作栏 */}
          {pass.status === "REWRITTEN" && changed.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 rounded-md bg-muted-bg/60 p-2">
              <Button size="sm" onClick={onApplyAll} disabled={busy}>
                <CheckCheck size={13} /> 接受全部修改（{changed.length}）
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={onApplySelected}
                disabled={busy || accepted.size === 0}
              >
                <Check size={13} /> 应用已接受段落（{accepted.size}）
              </Button>
              <Button size="sm" variant="outline" onClick={onRewrite} disabled={busy}>
                <RotateCcw size={12} /> 重新生成修订
              </Button>
              <Button size="sm" variant="ghost" onClick={onRejectAll} disabled={busy}>
                <Ban size={12} /> 全部拒绝
              </Button>
            </div>
          )}

          <div className="max-h-[30rem] space-y-2.5 overflow-y-auto pr-1">
            {pass.diff.map((segment, index) => {
              if (segment.op === "equal") {
                if (!showEqual) return null;
                const text = segment.before.join("\n");
                if (!text.trim()) return null;
                return (
                  <pre
                    key={index}
                    className="whitespace-pre-wrap rounded border border-border/60 bg-muted-bg/30 px-3 py-2 font-mono text-[11px] text-muted"
                  >
                    {text}
                  </pre>
                );
              }

              const isAccepted = accepted.has(index);
              const matchedIssues = matchIssuesForSegment(segment, pass.issues);
              const beforeText = segment.before.join("\n");
              const afterText = segment.after.join("\n");

              return (
                <div
                  key={index}
                  className={cn(
                    "rounded-lg border p-2.5 transition-colors",
                    isAccepted
                      ? "border-primary/40 bg-primary/[0.02]"
                      : "border-border bg-muted-bg/30 opacity-80",
                  )}
                >
                  {/* 段落头：修改原因 + 接受/拒绝按钮 */}
                  <div className="mb-2 flex flex-wrap items-start justify-between gap-2 border-b border-border/70 pb-2">
                    <div className="min-w-0 flex-1 space-y-0.5">
                      <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                        <Badge tone={isAccepted ? "primary" : "muted"}>
                          {isAccepted ? "已选：接受修改" : "已选：拒绝（保留原文）"}
                        </Badge>
                        {matchedIssues.length > 0 ? (
                          matchedIssues.slice(0, 2).map((iss, i) => (
                            <span
                              key={i}
                              className="inline-flex items-center gap-1 text-[11px] text-muted"
                            >
                              <MessageSquareWarning size={11} className="text-warning" />
                              <strong className="text-foreground">
                                {CATEGORY_LABELS[iss.category] ?? iss.category}：
                              </strong>
                              {iss.message}（{iss.suggestion}）
                            </span>
                          ))
                        ) : (
                          <span className="text-[11px] text-muted">
                            修改原因：自然化句式节奏，消除模板化衔接痕迹
                          </span>
                        )}
                      </div>
                    </div>

                    {pass.status === "REWRITTEN" && (
                      <div className="flex shrink-0 items-center gap-1">
                        <Button
                          size="sm"
                          variant={isAccepted ? "default" : "outline"}
                          onClick={() => onToggleSegment(index, "accept")}
                          disabled={busy}
                        >
                          <Check size={12} /> 接受修改
                        </Button>
                        <Button
                          size="sm"
                          variant={!isAccepted ? "danger" : "outline"}
                          onClick={() => onToggleSegment(index, "reject")}
                          disabled={busy}
                        >
                          <X size={12} /> 拒绝修改
                        </Button>
                        {changed.length > 1 && (
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => onApplySingle(index)}
                            disabled={busy}
                            title="立即仅将此段写入文章"
                          >
                            仅应用此段
                          </Button>
                        )}
                      </div>
                    )}
                  </div>

                  {/* 双栏 or 行内文本对比 */}
                  {diffMode === "split" ? (
                    <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
                      <div>
                        <div className="mb-1 text-[10px] font-medium text-muted">原始文本</div>
                        <pre className="whitespace-pre-wrap rounded border border-danger/25 bg-danger-bg/50 p-2 font-mono text-[11.5px] leading-relaxed text-danger">
                          {beforeText || "（原位置无内容）"}
                        </pre>
                      </div>
                      <div>
                        <div className="mb-1 text-[10px] font-medium text-muted">修订文本</div>
                        <pre className="whitespace-pre-wrap rounded border border-success/25 bg-success-bg/50 p-2 font-mono text-[11.5px] leading-relaxed text-success">
                          {afterText || "（删除该段冗余套话）"}
                        </pre>
                      </div>
                    </div>
                  ) : (
                    <div className="space-y-1">
                      {beforeText && (
                        <pre className="whitespace-pre-wrap rounded border border-danger/25 bg-danger-bg/50 p-2 font-mono text-[11.5px] leading-relaxed text-danger line-through decoration-danger/40">
                          - 原始：{beforeText}
                        </pre>
                      )}
                      {afterText && (
                        <pre className="whitespace-pre-wrap rounded border border-success/25 bg-success-bg/50 p-2 font-mono text-[11.5px] leading-relaxed text-success">
                          + 修订：{afterText}
                        </pre>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* 多维自然度评分 */}
      {(() => {
        const scores = pass.scores as
          | (Record<string, number | string> & { ai_assisted?: Record<string, number | string> })
          | null;
        if (!scores) return null;
        const aiAssisted = (scores.ai_assisted ?? {}) as Record<string, number | string>;
        return (
          <div className="rounded-md border border-border bg-muted-bg/30 px-3 py-2 text-[11px]">
            <div className="mb-1 flex flex-wrap gap-x-3 gap-y-0.5">
              {Object.entries(aiAssisted)
                .filter(([key]) => !["comment", "disclaimer", "template_version"].includes(key))
                .map(([key, value]) => (
                  <span key={key} className="text-muted">
                    {scoreLabel(key)}:{" "}
                    <span className="font-medium text-foreground">{String(value)}</span>
                  </span>
                ))}
              <span className="text-muted">
                综合自然度: <span className="font-semibold text-primary">{String(scores.overall)}</span>
              </span>
            </div>
            <div className="text-muted/80">
              AI 味密度：{String(scores.ai_flavor_density_before)} →{" "}
              {String(scores.ai_flavor_density_after)} / 千字
            </div>
            <div className="mt-0.5 text-[10px] text-muted/65">{String(scores.disclaimer)}</div>
          </div>
        );
      })()}

      {/* 已应用可撤销 / 失败可重试 */}
      {pass.status === "APPLIED" && (
        <div className="flex items-center justify-between rounded-md border border-success/30 bg-success-bg/40 px-3 py-2 text-xs">
          <span className="text-success">
            已写入版本 v{pass.result_version_no ?? "-"}（处理前锚点 v{pass.original_version_no ?? "-"}）
          </span>
          <Button size="sm" variant="outline" onClick={onUndo} disabled={busy}>
            <RotateCcw size={12} /> 撤销去 AI 味（恢复原文）
          </Button>
        </div>
      )}

      {pass.status === "FAILED" && (
        <Button size="sm" variant="outline" onClick={onRewrite} disabled={busy}>
          <RotateCcw size={12} /> 重新尝试修订
        </Button>
      )}
    </div>
  );
}

function scoreLabel(key: string): string {
  const map: Record<string, string> = {
    naturalness: "自然程度",
    info_density: "信息密度",
    repetition_control: "重复控制",
    structure: "结构合理",
    style_match: "风格匹配",
  };
  return map[key] ?? key;
}
