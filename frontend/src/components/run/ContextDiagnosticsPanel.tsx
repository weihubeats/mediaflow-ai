import {
  AlertTriangle,
  CheckCircle2,
  ChevronRight,
  FileCode2,
  Info,
  Layers,
  ListX,
  ShieldAlert,
  XCircle,
} from "lucide-react";
import { useState } from "react";

import { STAGE_LABELS } from "@/components/run/RunPipelineSidebar";
import { Badge } from "@/components/ui/Card";
import type {
  ContextDiagnostics,
  ContextOmittedItem,
  ContextSectionAudit,
  ContextStageAudit,
  ContextStageSummary,
  GenerationRunItem,
} from "@/lib/types";
import { cn } from "@/lib/utils";

const README_ONLY_FALLBACK = "当前章节基于 README 资料生成，未读取相关源码";

const INCOMPLETE_REASON_LABELS: Record<string, string> = {
  readme_only: "仅有 README，未读取源码",
  missing_evidence: "缺少可用事实/证据",
  facts_omitted_by_budget: "事实清单被预算省略",
  important_evidence_dropped: "重要证据被预算省略",
  material_truncated: "素材因预算被截断",
  section_call_failed: "章节写作调用失败",
  not_started: "章节尚未开始",
};

const STATUS_LABELS: Record<string, string> = {
  SUCCESS: "已完成",
  FAILED: "调用失败",
  CANCELLED: "已取消",
  NOT_STARTED: "未开始",
  PENDING: "排队中",
  RUNNING: "运行中",
};

function formatPercent(value: number | undefined): string {
  if (!value || !Number.isFinite(value)) return "0%";
  return `${(value * 100).toFixed(1)}%`;
}

function formatNumber(value: number | undefined): string {
  if (value === undefined || value === null || !Number.isFinite(value)) return "0";
  return value.toLocaleString("zh-CN");
}

function stageLabel(key: string | undefined): string {
  if (!key) return "未知阶段";
  return STAGE_LABELS[key] ?? key;
}

function CollapsibleFileList({
  title,
  paths,
  tone = "muted",
  testId,
  emptyText = "无",
}: {
  title: string;
  paths: string[];
  tone?: "muted" | "success" | "warning" | "danger" | "info";
  testId?: string;
  emptyText?: string;
}) {
  const [open, setOpen] = useState(false);
  const visible = open ? paths : paths.slice(0, 4);
  return (
    <div className="rounded-md border border-border bg-white p-2" data-testid={testId}>
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-1.5 text-[11px] font-medium text-foreground">
          <span>{title}</span>
          <Badge tone={tone}>{paths.length}</Badge>
        </div>
        {paths.length > 4 && (
          <button
            type="button"
            className="shrink-0 cursor-pointer text-[11px] text-primary hover:underline"
            onClick={() => setOpen((v) => !v)}
          >
            {open ? "收起" : `展开全部 ${paths.length} 个`}
          </button>
        )}
      </div>
      {paths.length === 0 ? (
        <div className="mt-1 text-[11px] text-muted">{emptyText}</div>
      ) : (
        <ul className="mt-1.5 space-y-0.5">
          {visible.map((path) => (
            <li
              key={path}
              className="truncate font-mono text-[10.5px] text-muted"
              title={path}
            >
              {path}
            </li>
          ))}
          {!open && paths.length > visible.length && (
            <li className="text-[10.5px] text-muted">… 另有 {paths.length - visible.length} 个</li>
          )}
        </ul>
      )}
    </div>
  );
}

function WarningIcon({ kind, severity }: { kind: string; severity: string }) {
  if (severity === "info" || kind === "readme_only") {
    return <Info size={14} className="mt-0.5 shrink-0 text-info" />;
  }
  return <AlertTriangle size={14} className="mt-0.5 shrink-0 text-warning" />;
}

function DiagnosticsWarningCard({
  warning,
}: {
  warning: ContextDiagnostics["warnings"][number];
}) {
  const isInfo = warning.severity === "info" || warning.kind === "readme_only";
  return (
    <div
      data-testid={`diagnostics-warning-${warning.kind}`}
      className={cn(
        "rounded-lg border p-2.5 text-[11.5px]",
        isInfo
          ? "border-info/30 bg-info-bg/30"
          : "border-warning/40 bg-warning-bg/40",
      )}
    >
      <div className="flex items-start gap-2">
        <WarningIcon kind={warning.kind} severity={warning.severity} />
        <div className="min-w-0 flex-1">
          <div className="break-words font-medium leading-relaxed text-foreground">
            {warning.message}
          </div>
          {(warning.affected_section_titles?.length > 0 || warning.affected_sections.length > 0) && (
            <div className="mt-1 flex flex-wrap items-center gap-1">
              <span className="text-[10.5px] text-muted">影响章节：</span>
              {(warning.affected_section_titles?.length > 0
                ? warning.affected_section_titles
                : warning.affected_sections
              ).map((title, idx) => (
                <Badge key={`${title}-${idx}`} tone={isInfo ? "info" : "warning"}>
                  {title}
                </Badge>
              ))}
            </div>
          )}
          {warning.stages && warning.stages.length > 0 && (
            <div className="mt-1 flex flex-wrap items-center gap-1">
              <span className="text-[10.5px] text-muted">涉及阶段：</span>
              {warning.stages.map((stage) => (
                <Badge key={stage} tone="warning">
                  {stageLabel(stage)}
                </Badge>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function SectionAuditCard({ section }: { section: ContextSectionAudit }) {
  const [open, setOpen] = useState(false);
  const status = section.call_status || "SUCCESS";
  const isFailedLike = status !== "SUCCESS";
  const notice = section.readme_notice || README_ONLY_FALLBACK;
  return (
    <div
      data-testid={`section-audit-${section.section_id}`}
      className={cn(
        "rounded-lg border p-3",
        section.evidence_complete
          ? "border-success/30 bg-success-bg/15"
          : isFailedLike
            ? "border-danger/30 bg-danger-bg/15"
            : "border-warning/35 bg-warning-bg/20",
      )}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-xs font-semibold text-foreground">
              {section.section_index ? `${section.section_index}. ` : ""}
              {section.section_title}
            </span>
            <Badge tone={status === "SUCCESS" ? "info" : isFailedLike ? "danger" : "muted"}>
              {STATUS_LABELS[status] ?? status}
            </Badge>
            <Badge tone={section.evidence_complete ? "success" : "warning"}>
              {section.evidence_complete ? "证据完整" : "证据不完整"}
            </Badge>
            {section.readme_only && <Badge tone="info">仅基于 README</Badge>}
          </div>
          <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted">
            <span>
              注入文件{" "}
              <span className="font-semibold tabular-nums text-foreground">
                {section.selected_file_count}
              </span>
            </span>
            <span>
              选中证据{" "}
              <span className="font-semibold tabular-nums text-foreground">
                {section.selected_evidence_count}
              </span>
            </span>
            <span>
              选中事实{" "}
              <span className="font-semibold tabular-nums text-foreground">
                {section.selected_fact_count}
              </span>
            </span>
            <span>
              省略文件/证据/事实{" "}
              <span className="tabular-nums text-foreground">
                {section.omitted_file_count}/{section.omitted_evidence_count}/
                {section.omitted_fact_count ?? (section.omitted_fact_ids || []).length}
              </span>
            </span>
          </div>
        </div>
        <button
          type="button"
          className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-md border border-border bg-white px-2 py-1 text-[11px] text-muted hover:text-foreground"
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
        >
          <ChevronRight size={12} className={cn("transition-transform", open && "rotate-90")} />
          {open ? "收起章节明细" : "展开章节明细"}
        </button>
      </div>

      {section.readme_only && (
        <div
          data-testid={`section-readme-notice-${section.section_id}`}
          className="mt-2 rounded-md border border-info/30 bg-info-bg/30 px-2.5 py-1.5 text-[11.5px] text-foreground"
        >
          {notice}
        </div>
      )}

      {section.incomplete_reasons.length > 0 && (
        <div className="mt-2 flex flex-wrap items-center gap-1">
          <span className="text-[10.5px] text-muted">未标记证据完整的原因：</span>
          {section.incomplete_reasons.map((reason) => (
            <Badge key={reason} tone="warning">
              {INCOMPLETE_REASON_LABELS[reason] ?? reason}
            </Badge>
          ))}
        </div>
      )}

      {section.warnings.length > 0 && (
        <ul className="mt-2 space-y-1">
          {section.warnings.map((warning, idx) => (
            <li key={`${warning}-${idx}`} className="flex items-start gap-1.5 text-[11px] text-foreground">
              <AlertTriangle size={11} className="mt-0.5 shrink-0 text-warning" />
              <span className="break-words">{warning}</span>
            </li>
          ))}
        </ul>
      )}

      {open && (
        <div
          data-testid={`section-detail-${section.section_id}`}
          className="mt-3 grid gap-2 border-t border-border pt-2 sm:grid-cols-2"
        >
          <CollapsibleFileList
            title="已注入文件"
            paths={section.selected_file_paths}
            tone={section.selected_file_paths.length > 0 ? "success" : "muted"}
            testId={`section-selected-files-${section.section_id}`}
          />
          <CollapsibleFileList
            title="选中的证据 ID"
            paths={section.selected_evidence_ids}
            tone={section.selected_evidence_ids.length > 0 ? "success" : "muted"}
            testId={`section-selected-evidence-${section.section_id}`}
          />
          <CollapsibleFileList
            title="选中的事实 ID"
            paths={section.selected_fact_ids}
            tone={section.selected_fact_ids.length > 0 ? "success" : "muted"}
            testId={`section-selected-facts-${section.section_id}`}
          />
          <CollapsibleFileList
            title="因预算省略的文件"
            paths={section.omitted_file_paths}
            tone={section.omitted_file_paths.length > 0 ? "warning" : "muted"}
            testId={`section-omitted-files-${section.section_id}`}
          />
          <CollapsibleFileList
            title="因预算省略的证据 ID"
            paths={section.omitted_evidence_ids}
            tone={section.omitted_evidence_ids.length > 0 ? "warning" : "muted"}
            testId={`section-omitted-evidence-${section.section_id}`}
          />
          <CollapsibleFileList
            title="因预算省略的事实 ID"
            paths={section.omitted_fact_ids || []}
            tone={(section.omitted_fact_ids || []).length > 0 ? "warning" : "muted"}
            testId={`section-omitted-facts-${section.section_id}`}
          />
        </div>
      )}
    </div>
  );
}

function truncationItemLabel(item: ContextOmittedItem): string {
  if (item.kind === "file") return `文件：${item.path || "未知文件"}`;
  if (item.kind === "evidence") return `证据：${item.id || "未知证据"}`;
  if (item.kind === "fact") {
    const ids = item.ids || [];
    return `事实：省略 ${item.count ?? ids.length} 条${ids.length ? `（${ids.join("、")}）` : ""}`;
  }
  if (item.kind === "material_blocks")
    return `素材段落${item.label ? `（${item.label}）` : ""}：省略 ${item.count ?? 0} 段`;
  if (item.kind === "chars") {
    return `字符截断${item.label ? `（${item.label}）` : ""}：保留 ${item.kept_chars ?? "?"}/${
      item.original_chars ?? "?"
    } 字符，省略 ${item.omitted_chars ?? 0} 字符`;
  }
  if (item.kind === "section") return `章节：${item.id || item.label || "未知章节"}`;
  if (item.kind === "budget_exceeded") return "上下文预算超限";
  return `${item.kind}${item.path || item.id || item.label ? `：${item.path || item.id || item.label}` : ""}`;
}

function StageBudgetRow({ summary }: { summary: ContextStageSummary }) {
  return (
    <tr data-testid={`budget-stage-${summary.stage_key}`}>
      <td className="py-1.5 pr-2 align-top text-[11.5px] font-medium text-foreground">
        {stageLabel(summary.stage_key)}
        {summary.calls > 1 && (
          <span className="ml-1 text-[10px] font-normal text-muted">×{summary.calls}</span>
        )}
      </td>
      <td className="py-1.5 pr-2 align-top text-[11px] text-muted">
        <div className="max-w-[9rem] truncate" title={summary.models.join("、") || summary.model}>
          {summary.model || "—"}
        </div>
      </td>
      <td className="py-1.5 pr-2 text-right align-top text-[11px] tabular-nums text-muted">
        {formatNumber(summary.input_budget)}
      </td>
      <td className="py-1.5 pr-2 text-right align-top text-[11px] tabular-nums text-muted">
        {formatNumber(summary.actual_input_chars)}
      </td>
      <td className="py-1.5 pr-2 text-right align-top text-[11px] tabular-nums text-muted">
        {formatNumber(summary.actual_input_tokens)}
      </td>
      <td className="py-1.5 pr-2 text-right align-top text-[11px] tabular-nums text-foreground">
        {formatPercent(summary.context_usage)}
      </td>
      <td className="py-1.5 pr-2 text-right align-top text-[11px] tabular-nums text-muted">
        {summary.truncation_count}
      </td>
      <td className="py-1.5 align-top text-right">
        {summary.over_budget ? (
          <Badge tone="danger">超预算</Badge>
        ) : summary.truncated ? (
          <Badge tone="warning">已截断</Badge>
        ) : (
          <Badge tone="success">正常</Badge>
        )}
      </td>
    </tr>
  );
}

function StageAuditRow({ audit }: { audit: ContextStageAudit }) {
  return (
    <div
      data-testid={`stage-audit-${audit.stage_key}${audit.item_key ? `-${audit.item_key}` : ""}`}
      className="rounded-md border border-border bg-white p-2 text-[11px]"
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="font-medium text-foreground">{stageLabel(audit.stage_key)}</span>
        {audit.item_key && <Badge tone="muted">{audit.item_key}</Badge>}
        <span className="text-muted">{audit.model || "—"}</span>
        {audit.call_status && audit.call_status !== "SUCCESS" && (
          <Badge tone="danger">{STATUS_LABELS[audit.call_status] ?? audit.call_status}</Badge>
        )}
        {audit.over_budget ? (
          <Badge tone="danger">超预算</Badge>
        ) : audit.truncated ? (
          <Badge tone="warning">已截断</Badge>
        ) : (
          <Badge tone="success">正常</Badge>
        )}
      </div>
      <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[10.5px] text-muted">
        <span>预算 {formatNumber(audit.input_budget)} 字符</span>
        <span>实际 {formatNumber(audit.actual_input_chars)} 字符</span>
        <span>Token {formatNumber(audit.actual_input_tokens)}</span>
        <span>使用率 {formatPercent(audit.context_usage)}</span>
        <span>来源 {audit.source_count}</span>
        <span>文件 {audit.file_count}</span>
        <span>证据 {audit.evidence_count}</span>
        <span>事实 {audit.fact_count}</span>
        <span>省略项 {audit.omitted_items.length}</span>
      </div>
      {audit.warnings.length > 0 && (
        <div className="mt-1 text-[10.5px] text-warning">{audit.warnings.join("；")}</div>
      )}
    </div>
  );
}

/** 上下文诊断面板：确定性展示采集→入选→Prompt 注入→模型引用漏斗、预算/截断与章节证据完整性。 */
function BudgetBar({
  label,
  used,
  pool,
  tone = "primary",
}: {
  label: string;
  used: number;
  pool: number;
  tone?: "primary" | "info" | "success";
}) {
  const pct = pool > 0 ? Math.min(100, Math.round((used / pool) * 100)) : 0;
  return (
    <div className="space-y-1" data-testid={`budget-bar-${label}`}>
      <div className="flex items-center justify-between text-[10.5px] text-muted">
        <span>{label}</span>
        <span className="tabular-nums">
          {formatNumber(used)} / {formatNumber(pool)} 字符（{pct}%）
        </span>
      </div>
      <div className="h-2 w-full overflow-hidden rounded-full bg-muted-bg">
        <div
          className={cn(
            "h-full rounded-full",
            tone === "info" ? "bg-info" : tone === "success" ? "bg-success" : "bg-primary",
          )}
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

function CollectionQualitySection({ overview, sections }: {
  overview: NonNullable<ContextDiagnostics["github_overview"]>;
  sections: NonNullable<ContextDiagnostics["source_evidence_overview"]>["sections"];
}) {
  const attempted = overview.attempted_files ?? 0;
  const successRate = overview.collection_success_rate ?? 0;
  const budget = overview.budget_allocation || {};
  const truncated = overview.truncated_files || [];
  const empty = overview.empty_files || [];
  const skipped = overview.skipped_files || [];
  const writingUsedSource = overview.writing_used_source_files || [];
  const unusedImportant = overview.unused_important_evidence || [];
  const hasAny =
    attempted > 0 ||
    truncated.length > 0 ||
    empty.length > 0 ||
    skipped.length > 0 ||
    Object.keys(budget).length > 0;
  if (!hasAny) return null;
  return (
    <section
      data-testid="collection-quality"
      className="rounded-lg border border-border bg-white p-3"
    >
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-[11.5px] font-semibold text-foreground">
          <FileCode2 size={13} className="text-primary" />
          采集质量诊断
        </div>
        <Badge tone={successRate >= 0.8 ? "success" : successRate > 0 ? "warning" : "danger"}>
          采集成功率 {formatPercent(successRate)}
        </Badge>
      </div>

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <div className="rounded-md border border-border bg-muted-bg/30 p-2" data-testid="quality-attempted">
          <div className="text-[10.5px] text-muted">尝试采集</div>
          <div className="text-lg font-semibold tabular-nums text-foreground">{attempted}</div>
        </div>
        <div className="rounded-md border border-border bg-muted-bg/30 p-2" data-testid="quality-collected">
          <div className="text-[10.5px] text-muted">成功采集</div>
          <div className="text-lg font-semibold tabular-nums text-success">
            {overview.collected_files_count ?? overview.collected_files.length}
          </div>
        </div>
        <div className="rounded-md border border-border bg-muted-bg/30 p-2" data-testid="quality-truncated-count">
          <div className="text-[10.5px] text-muted">截断文件</div>
          <div className="text-lg font-semibold tabular-nums text-warning">{truncated.length}</div>
        </div>
        <div className="rounded-md border border-border bg-muted-bg/30 p-2" data-testid="quality-empty-count">
          <div className="text-[10.5px] text-muted">空内容 / 跳过</div>
          <div className="text-lg font-semibold tabular-nums text-danger">
            {empty.length + skipped.length}
          </div>
        </div>
      </div>

      {Object.keys(budget).length > 0 && (
        <div className="mt-3 space-y-2" data-testid="budget-allocation">
          <div className="text-[11px] font-medium text-foreground">预算分配（README 与源码分池）</div>
          <BudgetBar label="README" used={budget.readme_used ?? 0} pool={budget.readme_pool ?? 0} tone="info" />
          <BudgetBar label="源码" used={budget.source_used ?? 0} pool={budget.source_pool ?? 0} tone="success" />
        </div>
      )}

      <div className="mt-3 grid gap-2 sm:grid-cols-2">
        <CollapsibleFileList
          title="截断文件"
          paths={truncated.map(
            (f) =>
              `${f.path}（原 ${formatNumber(f.original_chars)} → 保留 ${formatNumber(f.kept_chars)}，省略 ${formatNumber(f.omitted_chars)} 字符）`,
          )}
          tone={truncated.length > 0 ? "warning" : "muted"}
          testId="quality-truncated-files"
          emptyText="没有文件被截断"
        />
        <CollapsibleFileList
          title="空内容文件"
          paths={empty.map((f) => `${f.path}（${f.reason}）`)}
          tone={empty.length > 0 ? "danger" : "muted"}
          testId="quality-empty-files"
          emptyText="没有空内容文件"
        />
        <CollapsibleFileList
          title="写作阶段实际使用的源码文件"
          paths={writingUsedSource}
          tone={writingUsedSource.length > 0 ? "success" : "muted"}
          testId="quality-writing-source-files"
          emptyText="写作阶段未使用源码摘录"
        />
        <CollapsibleFileList
          title="未被使用的重要证据"
          paths={unusedImportant.map((e) => e.path)}
          tone={unusedImportant.length > 0 ? "warning" : "muted"}
          testId="quality-unused-evidence"
          emptyText="所有重要证据均已使用"
        />
      </div>

      {sections.length > 0 && (
        <div className="mt-3" data-testid="section-evidence-coverage">
          <div className="mb-1.5 text-[11px] font-medium text-foreground">每章证据覆盖率</div>
          <div className="space-y-1">
            {sections.map((sec) => {
              const pct = Math.round((sec.evidence_coverage ?? 0) * 100);
              return (
                <div
                  key={sec.section_id}
                  className="flex items-center gap-2 text-[10.5px]"
                  data-testid={`section-coverage-${sec.section_id}`}
                >
                  <span className="w-28 shrink-0 truncate text-muted" title={sec.section_title}>
                    {sec.section_title}
                  </span>
                  <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted-bg">
                    <div
                      className={cn(
                        "h-full rounded-full",
                        sec.evidence_complete ? "bg-success" : pct > 0 ? "bg-warning" : "bg-danger",
                      )}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                  <span className="w-10 shrink-0 text-right tabular-nums text-foreground">{pct}%</span>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
}

export function ContextDiagnosticsPanel({ run }: { run: GenerationRunItem }) {
  const [truncationsOpen, setTruncationsOpen] = useState(false);
  const [stagesOpen, setStagesOpen] = useState(false);
  const diagnostics = run.context_diagnostics;

  if (!diagnostics || !diagnostics.available) {
    return (
      <div className="flex flex-col items-center justify-center gap-2 py-16 text-center text-xs text-muted">
        <Layers size={22} className="text-muted/50" />
        <div className="text-sm font-medium text-foreground">暂无上下文诊断数据</div>
        <div>该任务可能由旧版本生成，未记录 AI 阶段的上下文审计；新任务生成后会显示完整诊断。</div>
      </div>
    );
  }

  const overview = diagnostics.github_overview;
  const totals = diagnostics.budget_usage.totals;
  const readmeNotice = diagnostics.readme_only_notice || README_ONLY_FALLBACK;
  const sections = diagnostics.section_audits || [];
  const completeSections = sections.filter((s) => s.evidence_complete).length;
  const funnel = overview.funnel || [];
  const collectedCount =
    overview.collected_files_count ??
    overview.collected_files.length ??
    funnel.find((f) => f.key === "collected")?.count ??
    0;

  return (
    <div className="space-y-3" data-testid="context-diagnostics-panel">
      {/* 顶部汇总 */}
      <div className="rounded-lg border border-border bg-muted-bg/30 p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-xs font-semibold text-foreground">上下文诊断</span>
            <Badge tone={diagnostics.sections_complete ? "success" : "warning"}>
              {diagnostics.sections_complete ? "章节证据完整" : "存在证据不完整章节"}
            </Badge>
            <Badge tone={diagnostics.over_budget ? "danger" : "success"}>
              {diagnostics.over_budget ? "存在超预算调用" : "未超预算"}
            </Badge>
            <Badge tone={diagnostics.truncated ? "warning" : "success"}>
              截断/省略 {diagnostics.truncation_count} 项
            </Badge>
            {diagnostics.readme_only && <Badge tone="info">仅基于 README</Badge>}
          </div>
          <div className="text-[11px] tabular-nums text-muted">
            AI 调用 <span className="font-semibold text-foreground">{totals.calls}</span> 次 · 章节证据完整{" "}
            <span className="font-semibold text-foreground">
              {completeSections}/{sections.length}
            </span>
          </div>
        </div>
        <div className="mt-2 text-[10.5px] leading-relaxed text-muted">
          采集 → 写作入选 → Prompt 注入 → 模型引用为逐级独立的确定性统计；数据来自各阶段真实 Prompt 注入记录与上下文预算，不采用模型自报。
        </div>
      </div>

      {diagnostics.readme_only && (
        <div
          data-testid="readme-only-notice"
          className="flex items-start gap-2 rounded-lg border border-info/40 bg-info-bg/30 p-2.5 text-[12px] text-foreground"
        >
          <Info size={14} className="mt-0.5 shrink-0 text-info" />
          <span>{readmeNotice}</span>
        </div>
      )}

      {/* 告警与异常 */}
      {diagnostics.warnings.length > 0 && (
        <section data-testid="diagnostics-warnings" className="space-y-2">
          <div className="flex items-center gap-1.5 text-[11.5px] font-semibold text-foreground">
            <ShieldAlert size={13} className="text-warning" />
            告警与异常（{diagnostics.warnings.length}）
          </div>
          <div className="space-y-1.5">
            {diagnostics.warnings.map((warning, idx) => (
              <DiagnosticsWarningCard key={`${warning.kind}-${idx}`} warning={warning} />
            ))}
          </div>
        </section>
      )}

      {/* GitHub 采集与注入漏斗 */}
      <section
        data-testid="github-overview"
        className="rounded-lg border border-border bg-white p-3"
      >
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 text-[11.5px] font-semibold text-foreground">
            <FileCode2 size={13} className="text-primary" />
            GitHub 资料采集与 Prompt 注入概览
          </div>
          <div className="flex flex-wrap items-center gap-1">
            {overview.readme_only && <Badge tone="info">仅 README</Badge>}
            {!overview.has_source_code && (
              <Badge tone={overview.readme_only ? "info" : "muted"}>未读取源码</Badge>
            )}
            {overview.has_source_code && <Badge tone="success">包含源码</Badge>}
          </div>
        </div>

        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          {funnel.map((item, idx) => {
            const testId = `funnel-${item.key}`;
            return (
              <div
                key={item.key}
                data-testid={testId}
                className={cn(
                  "rounded-md border p-2.5",
                  idx === 0
                    ? "border-border bg-muted-bg/30"
                    : idx === 1
                      ? "border-primary/25 bg-primary/5"
                      : idx === 2
                        ? "border-info/30 bg-info-bg/20"
                        : "border-success/30 bg-success-bg/20",
                )}
              >
                <div className="text-[10.5px] text-muted">{item.label}</div>
                <div className="mt-0.5 text-lg font-semibold tabular-nums text-foreground">
                  {item.count}
                </div>
                <div className="text-[10px] text-muted">
                  {item.key === "collected"
                    ? "从仓库采集到的文件"
                    : item.key === "selected"
                      ? "写作阶段实际注入的文件"
                      : item.key === "prompt"
                        ? "来源摘录真正进入 Prompt"
                        : "正文中明确引用的文件"}
                </div>
              </div>
            );
          })}
        </div>

        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[10.5px] text-muted">
          <span>
            采集证据{" "}
            <span className="font-semibold tabular-nums text-foreground">
              {overview.collected_evidence_count}
            </span>{" "}
            条
          </span>
          <span>
            因预算排除文件{" "}
            <span className="font-semibold tabular-nums text-foreground">
              {overview.excluded_by_budget_count}
            </span>{" "}
            个
          </span>
          <span>
            因预算省略证据{" "}
            <span className="font-semibold tabular-nums text-foreground">
              {overview.excluded_evidence_count}
            </span>{" "}
            条
          </span>
          <span>
            写作未入选文件{" "}
            <span className="font-semibold tabular-nums text-foreground">
              {overview.excluded_files_count}
            </span>{" "}
            个
          </span>
        </div>

        <div className="mt-2 grid gap-2 sm:grid-cols-2">
          <CollapsibleFileList
            title="写作入选文件"
            paths={overview.selected_files}
            tone="success"
            testId="overview-selected-files"
            emptyText="写作阶段尚未注入文件"
          />
          <CollapsibleFileList
            title="来源摘录进入 Prompt 的文件"
            paths={overview.prompt_files}
            tone="info"
            testId="overview-prompt-files"
            emptyText="Prompt 未包含源码摘录"
          />
          <CollapsibleFileList
            title="因上下文预算排除的文件"
            paths={overview.excluded_by_budget_files}
            tone={overview.excluded_by_budget_count > 0 ? "warning" : "muted"}
            testId="overview-excluded-by-budget"
            emptyText="没有因预算被排除的文件"
          />
          <CollapsibleFileList
            title="写作未入选（未注入）的文件"
            paths={overview.excluded_files}
            tone={overview.excluded_files_count > 0 ? "warning" : "muted"}
            testId="overview-excluded-files"
            emptyText="无未入选文件"
          />
          <CollapsibleFileList
            title="模型正文明确引用的文件"
            paths={overview.cited_files}
            tone="success"
            testId="overview-cited-files"
            emptyText="正文未引用文件路径/文件名"
          />
          <CollapsibleFileList
            title="全部采集文件"
            paths={overview.collected_files}
            tone="muted"
            testId="overview-collected-files"
            emptyText="未采集到 GitHub 文件（采集文件数 0）"
          />
        </div>
        {collectedCount === 0 && (
          <div className="mt-2 text-[10.5px] text-muted">
            当前任务没有 GitHub 采集文件（可能是手动素材或其它来源），因此采集/注入漏斗为 0。
          </div>
        )}
      </section>

      {/* Task 4 采集质量诊断 */}
      <CollectionQualitySection
        overview={overview}
        sections={diagnostics.source_evidence_overview?.sections || []}
      />

      {/* 预算使用 */}
      <section data-testid="budget-usage" className="rounded-lg border border-border bg-white p-3">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 text-[11.5px] font-semibold text-foreground">
            <Layers size={13} className="text-primary" />
            上下文预算使用
          </div>
          <Badge tone={totals.over_budget ? "danger" : "success"}>
            {totals.over_budget ? "存在超预算" : "全部在预算内"}
          </Badge>
        </div>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          <div className="rounded-md border border-border bg-muted-bg/20 p-2">
            <div className="text-[10px] text-muted">输入预算合计（字符）</div>
            <div
              data-testid="budget-total-limit"
              className="mt-0.5 text-sm font-semibold tabular-nums text-foreground"
            >
              {formatNumber(totals.input_budget)}
            </div>
          </div>
          <div className="rounded-md border border-border bg-muted-bg/20 p-2">
            <div className="text-[10px] text-muted">实际输入（字符）</div>
            <div
              data-testid="budget-total-chars"
              className="mt-0.5 text-sm font-semibold tabular-nums text-foreground"
            >
              {formatNumber(totals.actual_input_chars)}
            </div>
          </div>
          <div className="rounded-md border border-border bg-muted-bg/20 p-2">
            <div className="text-[10px] text-muted">估算输入 Token</div>
            <div
              data-testid="budget-total-tokens"
              className="mt-0.5 text-sm font-semibold tabular-nums text-foreground"
            >
              {formatNumber(totals.actual_input_tokens)}
            </div>
          </div>
          <div className="rounded-md border border-border bg-muted-bg/20 p-2">
            <div className="text-[10px] text-muted">整体使用率 / 截断项</div>
            <div
              data-testid="budget-total-usage"
              className="mt-0.5 text-sm font-semibold tabular-nums text-foreground"
            >
              {formatPercent(totals.context_usage)} · {totals.truncation_count} 项
            </div>
          </div>
        </div>

        <div className="mt-2 overflow-x-auto">
          <table className="w-full min-w-[640px] border-collapse text-left" data-testid="budget-stage-table">
            <thead>
              <tr className="border-b border-border text-[10px] text-muted">
                <th className="py-1 pr-2 font-medium">阶段</th>
                <th className="py-1 pr-2 font-medium">模型</th>
                <th className="py-1 pr-2 text-right font-medium">预算(字符)</th>
                <th className="py-1 pr-2 text-right font-medium">实际(字符)</th>
                <th className="py-1 pr-2 text-right font-medium">Token</th>
                <th className="py-1 pr-2 text-right font-medium">使用率</th>
                <th className="py-1 pr-2 text-right font-medium">截断项</th>
                <th className="py-1 text-right font-medium">状态</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/60">
              {diagnostics.budget_usage.stages.map((summary) => (
                <StageBudgetRow key={summary.stage_key} summary={summary} />
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* 截断明细（可展开） */}
      <section data-testid="truncations" className="rounded-lg border border-border bg-white p-3">
        <button
          type="button"
          className="flex w-full cursor-pointer items-center gap-1.5 text-left text-[11.5px] font-semibold text-foreground"
          onClick={() => setTruncationsOpen((v) => !v)}
          aria-expanded={truncationsOpen}
        >
          <ListX size={13} className="text-warning" />
          截断与省略明细（{diagnostics.truncation_count} 项）
          <ChevronRight
            size={13}
            className={cn("ml-auto text-muted transition-transform", truncationsOpen && "rotate-90")}
          />
        </button>
        {truncationsOpen && (
          <div data-testid="truncations-detail" className="mt-2 space-y-1.5">
            {diagnostics.truncations.length === 0 ? (
              <div className="text-[11px] text-muted">本次生成没有因上下文预算被截断/省略的条目。</div>
            ) : (
              diagnostics.truncations.map((item, idx) => (
                <div
                  key={`${item.stage_key || ""}-${item.kind}-${item.path || item.id || item.label || idx}-${idx}`}
                  data-testid={`truncation-item-${idx}`}
                  className="rounded-md border border-warning/30 bg-warning-bg/20 p-2 text-[11px]"
                >
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Badge tone="warning">{stageLabel(item.stage_key)}</Badge>
                    <span className="break-words font-medium text-foreground">
                      {truncationItemLabel(item)}
                    </span>
                  </div>
                  <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[10.5px] text-muted">
                    {item.label && <span>位置：{item.label}</span>}
                    {item.item_key && <span>调用：{item.item_key}</span>}
                    {item.reason && <span>原因：{item.reason === "budget" ? "上下文预算" : item.reason}</span>}
                    {item.model && <span>模型：{item.model}</span>}
                  </div>
                </div>
              ))
            )}
          </div>
        )}
      </section>

      {/* 章节级证据与文件审计 */}
      <section data-testid="section-audits" className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="text-[11.5px] font-semibold text-foreground">
            章节文件 / 证据 / 事实审计
          </div>
          <div className="flex items-center gap-1.5 text-[10.5px] text-muted">
            {diagnostics.sections_complete ? (
              <CheckCircle2 size={12} className="text-success" />
            ) : (
              <XCircle size={12} className="text-warning" />
            )}
            {completeSections}/{sections.length} 章标记为证据完整
          </div>
        </div>
        {sections.length === 0 ? (
          <div className="rounded-lg border border-dashed border-border p-5 text-center text-[11px] text-muted">
            大纲尚未生成或写作尚未开始，暂无章节审计记录。
          </div>
        ) : (
          sections.map((section) => (
            <SectionAuditCard key={section.section_id} section={section} />
          ))
        )}
      </section>

      {/* 各 AI 阶段审计原始明细（折叠） */}
      <section data-testid="stage-audits" className="rounded-lg border border-border bg-white p-3">
        <button
          type="button"
          className="flex w-full cursor-pointer items-center gap-1.5 text-left text-[11.5px] font-semibold text-foreground"
          onClick={() => setStagesOpen((v) => !v)}
          aria-expanded={stagesOpen}
        >
          <FileCode2 size={13} className="text-primary" />
          各 AI 阶段上下文审计（{diagnostics.stage_audits.length} 次调用）
          <ChevronRight
            size={13}
            className={cn("ml-auto text-muted transition-transform", stagesOpen && "rotate-90")}
          />
        </button>
        {stagesOpen && (
          <div className="mt-2 space-y-1.5">
            {diagnostics.stage_audits.map((audit, idx) => (
              <StageAuditRow key={`${audit.stage_key}-${audit.item_key || idx}`} audit={audit} />
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
