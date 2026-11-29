import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban, CheckCheck, RotateCcw, ShieldAlert, Sparkles } from "lucide-react";
import { useState } from "react";

import { Badge, Spinner } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import {
  changedSegmentIndexes,
  passStatusLabel,
  segmentTone,
  severityLabel,
} from "@/lib/deaiUtils";
import type { DeAIPass, DeAIIntensity } from "@/lib/types";

const CATEGORY_LABELS: Record<string, string> = {
  WORDING: "词语",
  SENTENCE: "句式",
  STRUCTURE: "结构",
  TONE: "语气",
  CONTENT: "内容密度",
  FORMATTING: "排版",
  CLOSING: "结尾",
};

export function DeAIPanel({
  articleId,
  onApplied,
}: {
  articleId: string;
  onApplied: () => void;
}) {
  const queryClient = useQueryClient();
  const [intensity, setIntensity] = useState<DeAIIntensity>("standard");
  const [accepted, setAccepted] = useState<Set<number>>(new Set());

  const passes = useQuery({
    queryKey: ["deai-passes", articleId],
    queryFn: () => api.deaiListPasses(articleId),
  });
  const latest = passes.data?.[0] ?? null;

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["deai-passes", articleId] });
    queryClient.invalidateQueries({ queryKey: ["article", articleId] });
    queryClient.invalidateQueries({ queryKey: ["versions", articleId] });
  };

  const analyze = useMutation({
    mutationFn: () => api.deaiAnalyze(articleId, intensity),
    onSuccess: () => invalidate(),
    onError: (err) => console.error((err as ApiError).message),
  });
  const rewrite = useMutation({
    mutationFn: (passId: string) => api.deaiRewrite(passId),
    onSuccess: () => invalidate(),
    onError: (err) => console.error((err as ApiError).message),
  });
  const applyAll = useMutation({
    mutationFn: (passId: string) => api.deaiApply(passId),
    onSuccess: () => {
      invalidate();
      onApplied();
    },
  });
  const applyPartial = useMutation({
    mutationFn: (vars: { passId: string; indexes: number[] }) =>
      api.deaiApply(vars.passId, vars.indexes),
    onSuccess: () => {
      invalidate();
      onApplied();
    },
  });
  const undo = useMutation({
    mutationFn: (passId: string) => api.deaiUndo(passId),
    onSuccess: () => {
      invalidate();
      onApplied();
    },
  });
  const reject = useMutation({
    mutationFn: (passId: string) => api.deaiReject(passId),
    onSuccess: invalidate,
  });

  const busy = analyze.isPending || rewrite.isPending || applyAll.isPending || undo.isPending;

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2">
        <Select
          className="w-44"
          value={intensity}
          onChange={(e) => setIntensity(e.target.value as DeAIIntensity)}
          disabled={busy}
          aria-label="处理强度"
        >
          <option value="light">轻度（只改词语）</option>
          <option value="standard">标准（词语+句式+语气）</option>
          <option value="deep">深度自然化（含段落节奏）</option>
        </Select>
        <Button
          variant="outline"
          disabled={busy}
          onClick={() => analyze.mutate()}
        >
          仅检测
        </Button>
        <Button
          disabled={busy}
          onClick={() =>
            latest && ["ANALYZED", "REWRITTEN", "FAILED"].includes(latest.status)
              ? rewrite.mutate(latest.id)
              : analyze.mutate()
          }
        >
          <Sparkles size={14} />
          {latest && latest.status !== "ANALYZED" ? "重新执行" : "检测并修订"}
        </Button>
        {busy && <Spinner className="h-4 w-4" />}
      </div>

      {!passes.data && passes.isPending && <Spinner />}

      {latest && <PassView
        pass={latest}
        accepted={accepted}
        setAccepted={setAccepted}
        onApplyAll={() => applyAll.mutate(latest.id)}
        onApplyPartial={() => applyPartial.mutate({ passId: latest.id, indexes: [...accepted] })}
        onUndo={() => undo.mutate(latest.id)}
        onReject={() => reject.mutate(latest.id)}
        onRerun={() => rewrite.mutate(latest.id)}
        busy={busy}
      />}

      {!latest && (
        <div className="rounded-md border border-border p-3 text-xs text-muted">
          还没有检测记录。点击「仅检测」查看问题清单，或「检测并修订」一步完成。
          原文会自动保存为版本，所有修改可撤销。
        </div>
      )}
    </div>
  );
}

function PassView({
  pass,
  accepted,
  setAccepted,
  onApplyAll,
  onApplyPartial,
  onUndo,
  onReject,
  onRerun,
  busy,
}: {
  pass: DeAIPass;
  accepted: Set<number>;
  setAccepted: (set: Set<number>) => void;
  onApplyAll: () => void;
  onApplyPartial: () => void;
  onUndo: () => void;
  onReject: () => void;
  onRerun: () => void;
  busy: boolean;
}) {
  const changed = changedSegmentIndexes(pass.diff);
  return (
    <div className="space-y-2.5">
      <div className="flex items-center justify-between">
        <Badge
          tone={
            pass.status === "APPLIED"
              ? "success"
              : pass.status === "FAILED"
                ? "danger"
                : pass.status === "REWRITTEN"
                  ? "warning"
                  : "muted"
          }
        >
          {passStatusLabel(pass.status)}
        </Badge>
        <span className="text-[11px] text-muted">
          命中 {pass.rule_hits_before} → {pass.rule_hits_after}
          {pass.model ? ` · ${pass.model}` : ""}
        </span>
      </div>

      {/* 事实保护结果 */}
      {pass.fact_check && (
        <div
          className={`rounded-md px-2.5 py-1.5 text-[11px] ${
            pass.fact_check.passed ? "bg-success-bg text-success" : "bg-danger-bg text-danger"
          }`}
        >
          {pass.fact_check.passed ? (
            <span>✓ 事实保护通过（数字/代码/链接/版本号逐项比对一致）</span>
          ) : (
            <span>
              <ShieldAlert size={12} className="mr-1 inline" />
              事实保护拦截，未修改原文：
              {pass.fact_check.failures.slice(0, 3).join("；")}
            </span>
          )}
          {pass.fact_check.warnings.length > 0 && (
            <div className="mt-1 text-warning">{pass.fact_check.warnings.join("；")}</div>
          )}
        </div>
      )}
      {pass.error_message && pass.status === "FAILED" && (
        <div className="rounded bg-danger-bg px-2.5 py-1.5 text-[11px] text-danger">
          {pass.error_message}
        </div>
      )}

      {/* 问题清单 */}
      {pass.issues && pass.issues.length > 0 && (
        <details className="rounded-md border border-border px-3 py-2" open={pass.status === "ANALYZED"}>
          <summary className="cursor-pointer text-[13px] font-medium">
            检出问题（{pass.issues.length}）
          </summary>
          <ul className="mt-2 max-h-44 space-y-1 overflow-y-auto">
            {pass.issues.map((issue, index) => (
              <li key={index} className="text-[11px] leading-relaxed">
                <Badge tone={issue.severity >= 3 ? "danger" : issue.severity === 2 ? "warning" : "muted"}>
                  {CATEGORY_LABELS[issue.category] ?? issue.category}/{severityLabel(issue.severity)}
                </Badge>
                <span className="ml-1.5 text-foreground">「{truncateText(issue.excerpt, 36)}」</span>
                <span className="text-muted">→ {issue.suggestion}</span>
                <span className="ml-1 text-muted/70">({issue.source === "ai" ? `AI ${issue.confidence.toFixed(1)}` : "规则"})</span>
              </li>
            ))}
          </ul>
        </details>
      )}

      {/* Diff 对照 + 分段接受 */}
      {pass.diff && pass.status !== "FAILED" && (
        <details className="rounded-md border border-border px-3 py-2" open={pass.status === "REWRITTEN"}>
          <summary className="cursor-pointer text-[13px] font-medium">
            修改对照（{changed.length} 处修改）
          </summary>
          <div className="mt-2 max-h-64 space-y-1.5 overflow-y-auto">
            {pass.diff.map((segment, index) =>
              segment.op === "equal" ? (
                <pre
                  key={index}
                  className="rounded bg-muted-bg p-1.5 text-[11px] text-muted"
                >
                  {segment.before.join("\n").slice(0, 200)}
                </pre>
              ) : (
                <div
                  key={index}
                  className={`rounded-md border border-border p-2 ${segmentTone(segment.op)}`}
                >
                  <label className="flex items-center gap-1.5 text-[11px] text-muted">
                    <input
                      type="checkbox"
                      className="accent-[var(--color-primary)]"
                      checked={accepted.has(index)}
                      onChange={(e) => {
                        const next = new Set(accepted);
                        if (e.target.checked) next.add(index);
                        else next.delete(index);
                        setAccepted(next);
                      }}
                    />
                    接受此段
                  </label>
                  {segment.before.length > 0 && segment.before[0] !== "" && (
                    <pre className="mt-1 whitespace-pre-wrap text-[11px] text-danger line-through decoration-danger/50">
                      {segment.before.join("\n").slice(0, 300)}
                    </pre>
                  )}
                  {segment.after.length > 0 && segment.after[0] !== "" && (
                    <pre className="whitespace-pre-wrap text-[11px] text-success">
                      {segment.after.join("\n").slice(0, 300)}
                    </pre>
                  )}
                </div>
              ),
            )}
          </div>
        </details>
      )}

      {/* 多维评分 */}
      {(() => {
        const scores = pass.scores as (Record<string, number | string> & { ai_assisted?: Record<string, number | string> }) | null;
        if (!scores) return null;
        const aiAssisted = (scores.ai_assisted ?? {}) as Record<string, number | string>;
        return (
          <div className="rounded-md border border-border px-3 py-2 text-[11px]">
            <div className="mb-1 flex flex-wrap gap-x-3 gap-y-0.5">
              {Object.entries(aiAssisted)
                .filter(([key]) => !["comment", "disclaimer", "template_version"].includes(key))
                .map(([key, value]) => (
                  <span key={key} className="text-muted">
                    {scoreLabel(key)}: <span className="font-medium text-foreground">{String(value)}</span>
                  </span>
                ))}
              <span className="text-muted">
                综合分: <span className="font-semibold text-primary">{String(scores.overall)}</span>
              </span>
            </div>
            <div className="text-muted/80">
              AI 味密度 {String(scores.ai_flavor_density_before)} → {String(scores.ai_flavor_density_after)}/千字
            </div>
            <div className="text-muted/60">{String(scores.disclaimer)}</div>
          </div>
        );
      })()}

      {/* 操作区 */}
      <div className="flex flex-wrap gap-1.5">
        {pass.status === "REWRITTEN" && (
          <>
            <Button size="sm" onClick={onApplyAll} disabled={busy}>
              <CheckCheck size={12} /> 接受全部修改
            </Button>
            {changed.length > 1 && (
              <Button
                size="sm"
                variant="outline"
                onClick={onApplyPartial}
                disabled={busy || accepted.size === 0}
              >
                应用已勾选（{accepted.size}）
              </Button>
            )}
            <Button size="sm" variant="outline" onClick={onRerun} disabled={busy}>
              <RotateCcw size={12} /> 重新执行
            </Button>
            <Button size="sm" variant="ghost" onClick={onReject} disabled={busy}>
              <Ban size={12} /> 拒绝
            </Button>
          </>
        )}
        {pass.status === "APPLIED" && (
          <Button size="sm" variant="outline" onClick={onUndo} disabled={busy}>
            <RotateCcw size={12} /> 撤销（回到原文）
          </Button>
        )}
        {pass.status === "FAILED" && (
          <Button size="sm" variant="outline" onClick={onRerun} disabled={busy}>
            <RotateCcw size={12} /> 重新执行
          </Button>
        )}
      </div>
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

function truncateText(text: string, max: number): string {
  return text.length <= max ? text : `${text.slice(0, max - 1)}…`;
}
