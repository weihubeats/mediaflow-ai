import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronRight,
  ExternalLink,
  RefreshCw,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { useMemo, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Card";
import { api, ApiError } from "@/lib/api";
import type {
  FactCoverage,
  FactEvidenceItem,
  FactVerificationSummary,
  GenerationRunItem,
  UnsupportedClaim,
} from "@/lib/types";
import { cn } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

const STATUS_META: Record<
  string,
  { label: string; tone: "success" | "warning" | "danger" | "muted" | "info" }
> = {
  VERIFIED: { label: "已验证", tone: "success" },
  PARTIALLY_VERIFIED: { label: "部分验证", tone: "warning" },
  UNVERIFIED: { label: "未验证", tone: "danger" },
  CONFLICTED: { label: "来源冲突", tone: "danger" },
};

const EVIDENCE_LABELS: Record<string, string> = {
  README: "README",
  SOURCE_CODE: "源码",
  DOCUMENTATION: "文档",
  BLOG: "博客/文章",
  RELEASE: "Release",
  ISSUE: "Issue/PR",
  MANUAL_INPUT: "手动素材",
};

type FactFilter = "all" | "VERIFIED" | "PARTIALLY_VERIFIED" | "UNVERIFIED" | "CONFLICTED";

/** 事实核查面板：事实列表、证据定位（文件/行号/摘录）、冲突与未验证提示、重新核查、人工确认/标记推测。 */
export function RunFactCheckPanel({
  run,
  onLocate,
}: {
  run: GenerationRunItem;
  onLocate?: (fact: FactEvidenceItem) => void;
}) {
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);
  const [filter, setFilter] = useState<FactFilter>("all");
  const [showUnsupported, setShowUnsupported] = useState(false);

  const extraction = run.stage_outputs?.fact_extraction as
    | {
        facts?: FactEvidenceItem[];
        verification_summary?: FactVerificationSummary;
      }
    | undefined;
  const facts = useMemo(
    () => (Array.isArray(extraction?.facts) ? extraction.facts : []),
    [extraction?.facts],
  );
  const finalOut = run.stage_outputs?.final_validation as
    | { fact_coverage?: FactCoverage; source_references?: Array<Record<string, unknown>> }
    | undefined;
  const coverage = finalOut?.fact_coverage;

  const summary: FactVerificationSummary = useMemo(() => {
    if (extraction?.verification_summary) return extraction.verification_summary;
    const counts: FactVerificationSummary = {
      total: facts.length,
      verified: 0,
      partially_verified: 0,
      unverified: 0,
      conflicted: 0,
    };
    for (const fact of facts) {
      if (fact.verification_status === "VERIFIED") counts.verified += 1;
      else if (fact.verification_status === "PARTIALLY_VERIFIED") counts.partially_verified += 1;
      else if (fact.verification_status === "CONFLICTED") counts.conflicted += 1;
      else counts.unverified += 1;
    }
    return counts;
  }, [extraction?.verification_summary, facts]);

  const unsupported: UnsupportedClaim[] = coverage?.unsupported_claims ?? [];

  const recheck = useMutation({
    mutationFn: () => api.recheckRunFacts(run.id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["pipeline-run", run.id] });
      pushToast({ tone: "success", title: "已完成重新核查（人工确认/推测标记已保留）" });
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "重新核查失败", description: (err as ApiError).message }),
  });

  const updateFact = useMutation({
    mutationFn: (vars: { factId: string; override: "" | "confirmed" | "speculation" }) =>
      api.updateRunFact(run.id, vars.factId, vars.override),
    onSuccess: (_res, vars) => {
      queryClient.invalidateQueries({ queryKey: ["pipeline-run", run.id] });
      pushToast({
        tone: "success",
        title:
          vars.override === "confirmed"
            ? "已人工确认属实"
            : vars.override === "speculation"
              ? "已标记为推测内容"
              : "已撤销人工标记",
      });
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "更新事实标记失败", description: (err as ApiError).message }),
  });

  const filtered = facts.filter((fact) => filter === "all" || fact.verification_status === filter);
  const filterOptions: Array<{ value: FactFilter; label: string; count: number }> = [
    { value: "all", label: "全部", count: summary.total },
    { value: "VERIFIED", label: "已验证", count: summary.verified },
    { value: "PARTIALLY_VERIFIED", label: "部分验证", count: summary.partially_verified },
    { value: "UNVERIFIED", label: "未验证", count: summary.unverified },
    { value: "CONFLICTED", label: "冲突", count: summary.conflicted },
  ];

  if (facts.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center gap-2 py-16 text-center text-xs text-muted">
        <ShieldCheck size={22} className="text-muted/50" />
        <div className="text-sm font-medium text-foreground">尚未提取事实证据</div>
        <div>「提取关键事实」阶段完成后，这里会列出每条事实的来源、证据定位与核验状态。</div>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {/* 汇总条 */}
      <div className="rounded-lg border border-border bg-muted-bg/30 p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
            <Badge tone="success">已验证 {summary.verified}</Badge>
            <Badge tone="warning">部分验证 {summary.partially_verified}</Badge>
            <Badge tone="danger">未验证 {summary.unverified}</Badge>
            <Badge tone="danger">冲突 {summary.conflicted}</Badge>
            {coverage && (
              <span className="ml-1 text-muted">
                正文引用覆盖率{" "}
                <span className="font-semibold tabular-nums text-foreground">
                  {Math.round((coverage.coverage_ratio ?? 0) * 100)}%
                </span>
                （{coverage.facts_referenced}/{coverage.facts_total}）
              </span>
            )}
          </div>
          <Button
            size="sm"
            variant="outline"
            className="h-7"
            disabled={recheck.isPending}
            onClick={() => recheck.mutate()}
          >
            <RefreshCw size={12} className={cn(recheck.isPending && "animate-spin")} />
            重新核查
          </Button>
        </div>
        {unsupported.length > 0 && (
          <div className="mt-2 rounded-md border border-warning/40 bg-warning-bg/40 p-2 text-[11px]">
            <button
              type="button"
              className="flex w-full cursor-pointer items-center gap-1.5 text-left font-medium text-warning"
              onClick={() => setShowUnsupported((prev) => !prev)}
            >
              <AlertTriangle size={12} />
              正文中有 {unsupported.length} 处缺少来源的数字断言
              <ChevronRight
                size={12}
                className={cn("ml-auto transition-transform", showUnsupported && "rotate-90")}
              />
            </button>
            {showUnsupported && (
              <ul className="mt-1.5 space-y-1.5">
                {unsupported.map((claim, idx) => (
                  <li
                    key={`${claim.line}-${idx}`}
                    className="rounded bg-white/70 p-1.5 text-[11px] text-foreground"
                  >
                    <div className="mb-0.5 text-[10px] text-muted">
                      第 {claim.line} 行 · 数字：{claim.numbers.join("、") || "—"}
                    </div>
                    <div className="break-words">{claim.sentence}</div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>

      {/* 状态筛选 */}
      <div className="flex flex-wrap items-center gap-1">
        {filterOptions.map((opt) => (
          <button
            key={opt.value}
            type="button"
            onClick={() => setFilter(opt.value)}
            className={cn(
              "cursor-pointer rounded-md border px-2 py-1 text-[11px] transition-colors",
              filter === opt.value
                ? "border-primary/40 bg-primary/10 font-medium text-primary"
                : "border-border bg-white text-muted hover:text-foreground",
            )}
          >
            {opt.label} {opt.count}
          </button>
        ))}
      </div>

      {/* 事实列表 */}
      <div className="space-y-2">
        {filtered.length === 0 ? (
          <div className="rounded-lg border border-dashed border-border p-6 text-center text-xs text-muted">
            当前筛选条件下没有事实
          </div>
        ) : (
          filtered.map((fact) => (
            <FactCard
              key={fact.fact_id}
              fact={fact}
              busy={updateFact.isPending}
              onOverride={(override) =>
                updateFact.mutate({ factId: fact.fact_id, override })
              }
              onLocate={onLocate}
            />
          ))
        )}
      </div>
    </div>
  );
}

function FactCard({
  fact,
  busy,
  onOverride,
  onLocate,
}: {
  fact: FactEvidenceItem;
  busy: boolean;
  onOverride: (override: "" | "confirmed" | "speculation") => void;
  onLocate?: (fact: FactEvidenceItem) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [showSupporting, setShowSupporting] = useState(false);
  const meta = STATUS_META[fact.verification_status] ?? {
    label: fact.verification_status || "未验证",
    tone: "muted" as const,
  };
  const conflicts = fact.conflicts ?? [];
  const supporting = fact.supporting_sources ?? [];
  const evidenceUrl = fact.source_url || "";
  const lineLabel = fact.source_line_start
    ? fact.source_line_end && fact.source_line_end !== fact.source_line_start
      ? `${fact.source_line_start}-${fact.source_line_end}`
      : `${fact.source_line_start}`
    : "";
  const override = fact.manual_override || "";

  return (
    <div
      className={cn(
        "rounded-lg border bg-white p-3 text-xs transition-colors",
        fact.verification_status === "CONFLICTED" || fact.verification_status === "UNVERIFIED"
          ? "border-danger/30"
          : fact.verification_status === "PARTIALLY_VERIFIED"
            ? "border-warning/40"
            : "border-border",
      )}
    >
      <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
        <Badge tone={meta.tone}>{meta.label}</Badge>
        <Badge tone="muted">{fact.fact_type || "claim"}</Badge>
        {fact.manual_override === "confirmed" && <Badge tone="info">人工确认</Badge>}
        {fact.manual_override === "speculation" && <Badge tone="warning">人工标记推测</Badge>}
        <span className="font-mono text-[10px] text-muted">{fact.fact_id}</span>
        <span className="ml-auto text-[10px] tabular-nums text-muted" title="置信度">
          置信度 {Math.round((fact.confidence ?? 0) * 100)}%
        </span>
      </div>

      <div className="mb-2 text-[12.5px] leading-relaxed font-medium break-words text-foreground">
        {fact.fact_text || fact.fact}
      </div>

      {/* 证据来源 */}
      <div className="rounded-md border border-border/70 bg-muted-bg/25 p-2 text-[11px]">
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge tone="muted">{EVIDENCE_LABELS[fact.evidence_type] ?? fact.evidence_type}</Badge>
          <span className="font-medium break-words text-foreground">
            {fact.source_title || "未标注来源"}
          </span>
          {fact.source_file_path && (
            <span className="rounded bg-white px-1 py-0.5 font-mono text-[10px] text-foreground">
              {fact.source_file_path}
              {lineLabel ? `:${lineLabel}` : ""}
            </span>
          )}
          {!fact.source_file_path && fact.source_location && (
            <span className="text-muted">· {fact.source_location}</span>
          )}
          {fact.commit_sha && (
            <span className="font-mono text-[10px] text-muted" title="证据所在 commit">
              @{fact.commit_sha.slice(0, 7)}
            </span>
          )}
        </div>
        {fact.source_excerpt && (
          <div className="mt-1.5">
            <button
              type="button"
              className="inline-flex cursor-pointer items-center gap-1 text-[10.5px] text-primary hover:underline"
              onClick={() => setExpanded((prev) => !prev)}
            >
              <ChevronRight
                size={11}
                className={cn("transition-transform", expanded && "rotate-90")}
              />
              {expanded ? "收起证据原文" : "查看证据原文摘录"}
            </button>
            {expanded && (
              <blockquote className="mt-1.5 border-l-2 border-primary/40 bg-white p-2 text-[11px] leading-relaxed break-words whitespace-pre-wrap text-foreground">
                {fact.source_excerpt}
              </blockquote>
            )}
          </div>
        )}
        <div className="mt-1.5 flex flex-wrap items-center gap-2">
          {evidenceUrl && (
            <a
              href={evidenceUrl}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 text-[10.5px] text-primary hover:underline"
              onClick={(e) => {
                if (onLocate) {
                  e.preventDefault();
                  onLocate(fact);
                }
              }}
            >
              <ExternalLink size={11} /> 打开来源
            </a>
          )}
          {!evidenceUrl && onLocate && (
            <button
              type="button"
              className="inline-flex cursor-pointer items-center gap-1 text-[10.5px] text-primary hover:underline"
              onClick={() => onLocate(fact)}
            >
              <ExternalLink size={11} /> 定位到来源
            </button>
          )}
          {supporting.length > 0 && (
            <button
              type="button"
              className="inline-flex cursor-pointer items-center gap-1 text-[10.5px] text-muted hover:text-foreground"
              onClick={() => setShowSupporting((prev) => !prev)}
            >
              <ChevronRight
                size={11}
                className={cn("transition-transform", showSupporting && "rotate-90")}
              />
              另有 {supporting.length} 个来源支持
            </button>
          )}
        </div>
        {showSupporting && supporting.length > 0 && (
          <ul className="mt-1.5 space-y-1 border-t border-border/60 pt-1.5">
            {supporting.map((src, idx) => (
              <li key={idx} className="text-[10.5px] text-muted">
                <span className="font-medium text-foreground">
                  {src.source_title || src.source_url || "其他来源"}
                </span>
                {src.source_file_path ? (
                  <span className="ml-1 font-mono">
                    {src.source_file_path}
                    {src.source_line_start ? `:${src.source_line_start}` : ""}
                  </span>
                ) : src.source_location ? (
                  <span className="ml-1">· {src.source_location}</span>
                ) : null}
                {src.source_excerpt && (
                  <div className="mt-0.5 break-words text-foreground/80">“{src.source_excerpt}”</div>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* 冲突 */}
      {conflicts.length > 0 && (
        <div className="mt-2 rounded-md border border-danger/30 bg-danger-bg/30 p-2 text-[11px]">
          <div className="mb-1 flex items-center gap-1 font-medium text-danger">
            <AlertTriangle size={12} /> 不同来源存在冲突数据
          </div>
          <ul className="space-y-1.5">
            {conflicts.map((conflict, idx) => (
              <li key={idx} className="rounded bg-white/70 p-1.5">
                <div className="text-[10.5px] text-muted">
                  {conflict.source_title || conflict.source_url || "其他来源"}
                  {conflict.value ? ` · 值：${conflict.value}` : ""}
                  {conflict.source_location ? ` · ${conflict.source_location}` : ""}
                </div>
                {conflict.source_excerpt && (
                  <div className="mt-0.5 break-words text-foreground">{conflict.source_excerpt}</div>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {fact.verification_note && (
        <div className="mt-2 flex items-start gap-1.5 text-[10.5px] text-muted">
          {fact.verification_status === "VERIFIED" ? (
            <CheckCircle2 size={12} className="mt-0.5 shrink-0 text-success" />
          ) : (
            <XCircle size={12} className="mt-0.5 shrink-0 text-danger/70" />
          )}
          <span className="break-words">{fact.verification_note}</span>
        </div>
      )}

      {/* 人工操作 */}
      <div className="mt-2 flex flex-wrap items-center gap-1.5 border-t border-border/60 pt-2">
        <Button
          size="sm"
          variant={override === "confirmed" ? "default" : "outline"}
          className="h-6 px-2 text-[10.5px]"
          disabled={busy || override === "confirmed"}
          onClick={() => onOverride("confirmed")}
        >
          <Check size={11} /> 确认属实
        </Button>
        <Button
          size="sm"
          variant={override === "speculation" ? "danger" : "outline"}
          className="h-6 px-2 text-[10.5px]"
          disabled={busy || override === "speculation"}
          onClick={() => onOverride("speculation")}
        >
          标记为推测
        </Button>
        {override && (
          <Button
            size="sm"
            variant="ghost"
            className="h-6 px-2 text-[10.5px] text-muted"
            disabled={busy}
            onClick={() => onOverride("")}
          >
            撤销标记
          </Button>
        )}
      </div>
    </div>
  );
}
