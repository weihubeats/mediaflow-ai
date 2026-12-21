import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  GitCompare,
  Layers,
  ListTree,
} from "lucide-react";
import { useMemo, useState } from "react";

import { STAGE_LABELS } from "@/components/run/RunPipelineSidebar";
import { Badge } from "@/components/ui/Card";
import { DiffViewer } from "@/components/ui/DiffViewer";
import { SegmentedTabs } from "@/components/ui/Drawer";
import { Select } from "@/components/ui/Input";
import { computeLineDiff } from "@/lib/diffUtils";
import type { GenerationRunItem, StageTraceCall, StageTraceStage } from "@/lib/types";
import { cn, formatDuration } from "@/lib/utils";

const MISSING = "数据未记录";

const FIELD_LABELS: Record<string, string> = {
  prompt_content: "实际 Prompt 全文",
  template_key: "Prompt 模板 key",
  template_version: "Prompt 版本",
  prompt_hash: "Prompt Hash",
  prompt_source: "生效来源",
  model: "模型名称",
  provider_name: "模型供应商",
  input_tokens: "输入 Token",
  output_tokens: "输出 Token",
  duration_ms: "调用耗时",
  token_usage: "Token 用量",
  input_hash: "输入 Hash",
  input_chars: "输入字符数",
  raw_output: "模型原始输出",
  output_hash: "输出 Hash",
  output_chars: "输出字符数",
  parsed_output: "程序解析后的输出",
};

const STYLE_METRICS: Record<string, string> = {
  chars: "正文字符数",
  paragraphs: "段落数",
  headings: "标题数",
  ai_flavor_issues: "AI 味规则命中",
  ai_flavor_density: "AI 味密度",
  style_scan_chars: "AI 味扫描字符数",
  guarded_chunks: "守卫拦截分段",
  repaired_chunks: "段落回退数",
  failed_chunks: "失败分段数",
  chunks: "分段数",
  emoji_level: "Emoji 级别",
  style_fields: "注入风格字段",
  style_guard_issues: "风格守卫问题",
  style_revision_improved: "风格修订改善",
  style_revision_closed: "关闭风格问题",
  style_revision_remaining: "剩余风格问题",
};

const FACT_METRICS: Record<string, string> = {
  facts_total: "事实总数",
  facts_verified: "已验证事实",
  selected_fact_count: "写作选中事实",
  "claim_counts.total": "Claim 总数",
  "claim_counts.unverified": "未验证 Claim",
  "claim_counts.conflicts": "冲突 Claim",
  "claim_counts.important": "重要 Claim",
  "claim_changes.added": "新增 Claim",
  "claim_changes.removed": "移除 Claim",
  introduced_issues: "新增问题",
  fixed_issues: "修复问题",
  semantic_regressions: "语义回归",
  fact_guard_warnings: "事实守卫告警",
  claim_recheck_blocked: "Claim 复核拦截",
  facts_preserved: "事实结论保留",
  "fact_coverage.coverage_ratio": "事实覆盖率",
  "fact_coverage.unsupported_claims_count": "无来源数字断言",
};

type WorkbenchTab = "stages" | "prompt" | "input" | "output" | "compare";

function isMissing(value: unknown): boolean {
  return value === null || value === undefined || (typeof value === "string" && !value.trim());
}

function shortHash(value: string | null | undefined): string {
  if (!value) return MISSING;
  return value.length > 14 ? `${value.slice(0, 12)}…` : value;
}

function pretty(value: unknown): string | null {
  if (isMissing(value)) return null;
  try {
    return JSON.stringify(value, null, 2) ?? null;
  } catch {
    return String(value);
  }
}

function formatValue(value: unknown): string {
  if (isMissing(value)) return MISSING;
  if (typeof value === "boolean") return value ? "是" : "否";
  if (Array.isArray(value)) return `${value.length} 项`;
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function flattenSignals(
  signals: Record<string, unknown> | undefined,
): Record<string, unknown> {
  const result: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(signals ?? {})) {
    if (key === "recorded") continue;
    if (value !== null && typeof value === "object" && !Array.isArray(value)) {
      for (const [subKey, subValue] of Object.entries(value as Record<string, unknown>)) {
        if (subValue === null || typeof subValue !== "object") {
          result[`${key}.${subKey}`] = subValue;
        }
      }
    } else {
      result[key] = value;
    }
  }
  return result;
}

function MissingText() {
  return (
    <span className="inline-flex items-center gap-1 text-warning">
      <AlertTriangle size={11} />
      {MISSING}
    </span>
  );
}

function MissingPanel({ text }: { text: string }) {
  return (
    <div
      data-testid="trace-missing"
      className="flex items-start gap-2 rounded-md border border-warning/40 bg-warning-bg/30 px-3 py-2 text-[11.5px] text-foreground"
    >
      <AlertTriangle size={13} className="mt-0.5 shrink-0 text-warning" />
      <span>{text}</span>
    </div>
  );
}

function MetaGrid({
  items,
  testId,
}: {
  items: Array<{ label: string; value: unknown; mono?: boolean }>;
  testId?: string;
}) {
  return (
    <div
      data-testid={testId}
      className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-4"
    >
      {items.map((item) => (
        <div key={item.label} className="rounded-md border border-border bg-muted-bg/30 px-2 py-1.5">
          <div className="text-[10px] text-muted">{item.label}</div>
          <div
            className={cn(
              "mt-0.5 break-words text-[11.5px] font-medium text-foreground",
              item.mono && "font-mono",
            )}
            title={formatValue(item.value)}
          >
            {isMissing(item.value) ? <MissingText /> : formatValue(item.value)}
          </div>
        </div>
      ))}
    </div>
  );
}

function CodeBlock({
  text,
  testId,
  emptyText,
  maxHeight = "24rem",
}: {
  text: string | null;
  testId: string;
  emptyText: string;
  maxHeight?: string;
}) {
  const [copied, setCopied] = useState(false);
  if (text === null) return <MissingPanel text={emptyText} />;
  return (
    <div className="rounded-md border border-border bg-white">
      <div className="flex items-center justify-between gap-2 border-b border-border bg-muted-bg/40 px-2.5 py-1.5">
        <span className="text-[10.5px] text-muted">{text.length.toLocaleString("zh-CN")} 字符</span>
        <button
          type="button"
          className="cursor-pointer text-[11px] text-primary hover:underline"
          onClick={async () => {
            await navigator.clipboard?.writeText(text);
            setCopied(true);
          }}
        >
          {copied ? "已复制" : "复制"}
        </button>
      </div>
      <pre
        data-testid={testId}
        className="overflow-auto whitespace-pre-wrap break-words p-2.5 font-mono text-[11px] leading-relaxed text-foreground"
        style={{ maxHeight }}
      >
        {text || "（空内容）"}
      </pre>
    </div>
  );
}

function CallTraceMeta({
  call,
  stage,
}: {
  call: StageTraceCall | undefined;
  stage: StageTraceStage;
}) {
  if (!call) return <MissingPanel text={`阶段「${stage.label}」没有调用记录，${MISSING}。`} />;
  if (call.local) {
    return (
      <div className="rounded-md border border-info/30 bg-info-bg/30 px-2.5 py-2 text-[11.5px] text-foreground">
        本地确定性阶段（无模型调用），不记录 Prompt / 模型 / Token / 原始输出。
      </div>
    );
  }
  return (
    <div className="space-y-2" data-testid={`trace-meta-${stage.stage_key}`}>
      <MetaGrid
        testId={`trace-meta-grid-${stage.stage_key}`}
        items={[
          { label: "Prompt 模板 key", value: call.template_key, mono: true },
          { label: "Prompt 版本", value: call.template_version, mono: true },
          { label: "Prompt Hash", value: shortHash(call.prompt_hash), mono: true },
          { label: "生效来源", value: call.prompt_source },
          { label: "模型供应商", value: call.provider_name },
          { label: "模型名称", value: call.model },
          { label: "输入 Token", value: call.input_tokens },
          { label: "输出 Token", value: call.output_tokens },
          { label: "Token 用量", value: call.token_usage ? JSON.stringify(call.token_usage) : null },
          { label: "调用耗时", value: call.duration_ms === null ? null : formatDuration(call.duration_ms) },
          { label: "输入字符数", value: call.input_chars },
          { label: "输入 Hash", value: shortHash(call.input_hash), mono: true },
          { label: "输出字符数", value: call.output_chars },
          { label: "输出 Hash", value: shortHash(call.output_hash), mono: true },
        ]}
      />
      {call.missing_fields.length > 0 && (
        <div className="flex flex-wrap items-center gap-1">
          <span className="text-[10.5px] text-muted">未记录字段：</span>
          {call.missing_fields.map((field) => (
            <Badge key={field} tone="warning">
              {FIELD_LABELS[field] ?? field}
            </Badge>
          ))}
        </div>
      )}
      {call.prompt_truncated && (
        <div className="text-[10.5px] text-warning">
          当前 Prompt 仅为历史截断快照，不是完整渲染内容。
        </div>
      )}
    </div>
  );
}

function StageRow({
  stage,
  expanded,
  onToggle,
  onInspect,
  onSelectCall,
}: {
  stage: StageTraceStage;
  expanded: boolean;
  onToggle: () => void;
  onInspect: (tab: WorkbenchTab, stageKey: string) => void;
  onSelectCall: (stageKey: string, index: number) => void;
}) {
  const [callIndex, setCallIndex] = useState(0);
  const call = stage.calls[callIndex];
  const tone = stage.local ? "muted" : stage.has_ai ? "info" : "warning";
  return (
    <div
      data-testid={`trace-stage-${stage.stage_key}`}
      className="rounded-lg border border-border bg-white"
    >
      <button
        type="button"
        aria-expanded={expanded}
        onClick={onToggle}
        className="flex w-full cursor-pointer items-center gap-2 px-3 py-2 text-left hover:bg-muted-bg/30"
      >
        {expanded ? (
          <ChevronDown size={13} className="shrink-0 text-muted" />
        ) : (
          <ChevronRight size={13} className="shrink-0 text-muted" />
        )}
        <span className="text-[12px] font-semibold text-foreground">{stage.label}</span>
        <Badge tone={tone as "muted" | "info" | "warning"}>
          {stage.local ? "本地阶段" : stage.has_ai ? "AI 调用" : "无调用记录"}
        </Badge>
        {stage.status && <Badge tone={stage.status === "SUCCESS" ? "success" : "danger"}>{stage.status}</Badge>}
        {stage.call_count > 1 && <Badge tone="muted">{stage.call_count} 次调用</Badge>}
        <span className="ml-auto truncate text-[10.5px] text-muted">
          {stage.model || (stage.local ? "确定性阶段" : MISSING)}
          {stage.template_key ? ` · ${stage.template_key}` : ""}
        </span>
        <span className="shrink-0 text-[10.5px] tabular-nums text-muted">
          {stage.duration_ms === null ? MISSING : formatDuration(stage.duration_ms)}
        </span>
      </button>

      {expanded && (
        <div className="space-y-2 border-t border-border px-3 py-2.5">
          {stage.calls.length > 1 && (
            <div className="flex flex-wrap items-center gap-1">
              <span className="text-[10.5px] text-muted">调用：</span>
              <SegmentedTabs
                value={String(callIndex)}
                onChange={(next) => {
                  const index = Number(next);
                  setCallIndex(index);
                  onSelectCall(stage.stage_key, index);
                }}
                options={stage.calls.map((item, index) => ({
                  value: String(index),
                  label: `#${item.call_index}${item.item_key ? ` ${item.item_key}` : ""}`,
                }))}
              />
            </div>
          )}
          <CallTraceMeta call={call} stage={stage} />
          <div className="flex flex-wrap items-center gap-1.5">
            {(["prompt", "input", "output"] as WorkbenchTab[]).map((tab) => (
              <button
                key={tab}
                type="button"
                className="cursor-pointer rounded-md border border-border bg-muted-bg/40 px-2 py-1 text-[11px] text-foreground hover:border-primary/40"
                onClick={() => onInspect(tab, stage.stage_key)}
              >
                查看 {tab === "prompt" ? "Prompt（视图 A）" : tab === "input" ? "Input（视图 B）" : "Output（视图 C）"}
              </button>
            ))}
          </div>
          {stage.next_stage && (
            <div
              data-testid={`trace-next-${stage.stage_key}`}
              className="rounded-md border border-border bg-muted-bg/20 px-2.5 py-2 text-[11px] text-muted"
            >
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-medium text-foreground">下一阶段实际接收的数据</span>
                <Badge tone="info">{stage.next_stage.label}</Badge>
                {stage.next_stage.local ? (
                  <span>本地确定性阶段，无模型 Prompt</span>
                ) : stage.next_stage.recorded ? (
                  <>
                    <span>输入 {stage.next_stage.input_chars ?? MISSING} 字符</span>
                    <span className="font-mono">{shortHash(stage.next_stage.input_hash)}</span>
                    <button
                      type="button"
                      className="cursor-pointer text-primary hover:underline"
                      onClick={() => onInspect("prompt", stage.next_stage!.stage_key)}
                    >
                      查看其实际 Prompt
                    </button>
                  </>
                ) : (
                  <MissingText />
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function MetricTable({
  beforeSignals,
  afterSignals,
  labels,
  leftLabel,
  rightLabel,
  testId,
}: {
  beforeSignals: Record<string, unknown> | undefined;
  afterSignals: Record<string, unknown> | undefined;
  labels: Record<string, string>;
  leftLabel: string;
  rightLabel: string;
  testId: string;
}) {
  const left = flattenSignals(beforeSignals);
  const right = flattenSignals(afterSignals);
  const keys = Object.keys(labels).filter((key) => !isMissing(left[key]) || !isMissing(right[key]));
  return (
    <div data-testid={testId} className="overflow-x-auto rounded-md border border-border bg-white">
      <table className="w-full min-w-[520px] border-collapse text-left">
        <thead>
          <tr className="border-b border-border text-[10px] text-muted">
            <th className="px-2.5 py-1.5 font-medium">指标</th>
            <th className="px-2.5 py-1.5 font-medium">{leftLabel}</th>
            <th className="px-2.5 py-1.5 font-medium">{rightLabel}</th>
            <th className="px-2.5 py-1.5 font-medium">变化</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border/60">
          {keys.length === 0 ? (
            <tr>
              <td colSpan={4} className="px-2.5 py-3 text-[11px] text-muted">
                <MissingPanel text={`两个阶段的指标均${MISSING}。`} />
              </td>
            </tr>
          ) : (
            keys.map((key) => {
              const a = left[key];
              const b = right[key];
              const numeric = typeof a === "number" && typeof b === "number";
              const delta = numeric ? (b as number) - (a as number) : null;
              return (
                <tr key={key} className="text-[11px]">
                  <td className="px-2.5 py-1.5 font-medium text-foreground">{labels[key]}</td>
                  <td className="px-2.5 py-1.5 tabular-nums text-muted">
                    {isMissing(a) ? <MissingText /> : formatValue(a)}
                  </td>
                  <td className="px-2.5 py-1.5 tabular-nums text-muted">
                    {isMissing(b) ? <MissingText /> : formatValue(b)}
                  </td>
                  <td
                    className={cn(
                      "px-2.5 py-1.5 tabular-nums",
                      delta === null || delta === 0 ? "text-muted" : "text-foreground",
                    )}
                  >
                    {delta === null ? MISSING : delta > 0 ? `+${delta}` : String(delta)}
                  </td>
                </tr>
              );
            })
          )}
        </tbody>
      </table>
    </div>
  );
}

function DiffSection({
  title,
  testId,
  before,
  after,
  leftLabel,
  rightLabel,
}: {
  title: string;
  testId: string;
  before: string | null;
  after: string | null;
  leftLabel: string;
  rightLabel: string;
}) {
  return (
    <section data-testid={testId} className="space-y-1.5 rounded-lg border border-border bg-white p-3">
      <div className="flex items-center gap-1.5 text-[11.5px] font-semibold text-foreground">
        <GitCompare size={13} className="text-primary" />
        {title}
      </div>
      {before === null || after === null ? (
        <MissingPanel
          text={`${before === null ? leftLabel : rightLabel}的该项内容${MISSING}，无法进行差异对比。`}
        />
      ) : (
        <DiffViewer
          segments={computeLineDiff(before, after)}
          leftLabel={leftLabel}
          rightLabel={rightLabel}
          maxHeight="20rem"
        />
      )}
    </section>
  );
}

/** Run 全链路 AI 调试工作台：阶段详情 + Prompt/Input/Output 三视图 + 阶段前后对比。 */
export function RunTraceWorkbench({ run }: { run: GenerationRunItem }) {
  const trace = run.stage_trace;
  const stages = trace?.stages ?? [];
  const byKey = useMemo(() => new Map(stages.map((stage) => [stage.stage_key, stage])), [stages]);
  const [tab, setTab] = useState<WorkbenchTab>("stages");
  const [selectedKey, setSelectedKey] = useState(
    () => stages.find((stage) => stage.has_ai)?.stage_key ?? stages[0]?.stage_key ?? "",
  );
  const [expandedKey, setExpandedKey] = useState<string | null>(null);
  const [callIndex, setCallIndex] = useState(0);
  const [fromKey, setFromKey] = useState(() => trace?.chain[0] ?? stages[0]?.stage_key ?? "");
  const [toKey, setToKey] = useState(() => trace?.chain[1] ?? stages[1]?.stage_key ?? "");

  if (!trace?.available || stages.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center gap-2 py-16 text-center text-xs text-muted">
        <Layers size={22} className="text-muted/50" />
        <div className="text-sm font-medium text-foreground">暂无阶段调试记录</div>
        <div>该任务由旧版本生成或未产生阶段数据；新任务生成后可查看完整 Prompt 与调用记录。</div>
      </div>
    );
  }

  const selected = byKey.get(selectedKey) ?? stages[0];
  const call = selected.calls[Math.min(callIndex, Math.max(0, selected.calls.length - 1))];
  const fromStage = byKey.get(fromKey);
  const toStage = byKey.get(toKey);
  const promptOf = (stage: StageTraceStage | undefined) => stage?.calls[0]?.prompt_content ?? null;
  const rawOf = (stage: StageTraceStage | undefined) => stage?.calls[0]?.raw_output ?? null;
  const parsedOf = (stage: StageTraceStage | undefined) =>
    stage ? pretty(stage.stage_output ?? stage.calls[0]?.parsed_output ?? null) : null;

  const inspect = (nextTab: WorkbenchTab, stageKey: string) => {
    setSelectedKey(stageKey);
    setCallIndex(0);
    setTab(nextTab);
  };

  const contextAudit = call?.context_audit ?? null;
  const chainPairs = trace.chain.slice(1).map((key, index) => [trace.chain[index], key] as const);

  return (
    <div className="space-y-3" data-testid="run-trace-workbench">
      <div className="rounded-lg border border-border bg-muted-bg/30 p-3 text-[11.5px]">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="font-semibold text-foreground">阶段调试记录</span>
          <Badge tone="info">{trace.summary.ai_stage_count} 个 AI 阶段</Badge>
          <Badge tone="muted">{trace.summary.call_count} 次调用</Badge>
          <Badge tone={trace.summary.incomplete_stage_keys.length > 0 ? "warning" : "success"}>
            完整 {trace.summary.complete_ai_stage_count}/{trace.summary.ai_stage_count}
          </Badge>
        </div>
        <div className="mt-1 text-[10.5px] leading-relaxed text-muted">
          数据来自本次运行的真实 StageRun 记录；未落库的字段统一标记「{MISSING}」，不会用模板内容或模型自述补齐。测试渲染请在 Prompt 管理页操作，此处只回放历史调用。
        </div>
      </div>

      <SegmentedTabs
        value={tab}
        onChange={(next) => {
          setTab(next);
          if (next === "compare" && !fromKey) setFromKey(stages[0].stage_key);
        }}
        options={[
          { value: "stages", label: "阶段详情" },
          { value: "prompt", label: "Prompt（视图 A）" },
          { value: "input", label: "Input（视图 B）" },
          { value: "output", label: "Output（视图 C）" },
          { value: "compare", label: "阶段对比" },
        ]}
      />

      {tab === "stages" && (
        <div className="space-y-1.5" data-testid="trace-stage-list">
          {stages.map((stage) => (
            <StageRow
              key={stage.stage_key}
              stage={stage}
              expanded={expandedKey === stage.stage_key}
              onToggle={() => setExpandedKey(expandedKey === stage.stage_key ? null : stage.stage_key)}
              onInspect={inspect}
              onSelectCall={(stageKey, index) => {
                setSelectedKey(stageKey);
                setCallIndex(index);
              }}
            />
          ))}
        </div>
      )}

      {tab !== "stages" && tab !== "compare" && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-white p-2.5">
            <span className="text-[11px] text-muted">阶段</span>
            <div className="w-56">
              <Select
                aria-label="调试阶段"
                value={selected.stage_key}
                onChange={(event) => {
                  setSelectedKey(event.target.value);
                  setCallIndex(0);
                }}
              >
                {stages.map((stage) => (
                  <option key={stage.stage_key} value={stage.stage_key}>
                    {stage.label}
                  </option>
                ))}
              </Select>
            </div>
            {selected.calls.length > 1 && (
              <>
                <span className="text-[11px] text-muted">调用</span>
                <div className="w-44">
                  <Select
                    aria-label="调试调用"
                    value={String(Math.min(callIndex, selected.calls.length - 1))}
                    onChange={(event) => setCallIndex(Number(event.target.value))}
                  >
                    {selected.calls.map((item, index) => (
                      <option key={index} value={index}>
                        #{item.call_index}
                        {item.item_key ? ` ${item.item_key}` : ""}
                      </option>
                    ))}
                  </Select>
                </div>
              </>
            )}
            <span className="ml-auto text-[10.5px] text-muted">{selected.status}</span>
          </div>

          {tab === "prompt" && (
            <section className="space-y-2" data-testid="trace-view-prompt">
              <MetaGrid
                items={[
                  { label: "Prompt 模板 key", value: call?.template_key },
                  { label: "Prompt 版本", value: call?.template_version },
                  { label: "Prompt Hash", value: shortHash(call?.prompt_hash) },
                  { label: "生效来源", value: call?.prompt_source },
                  { label: "输入 Hash", value: shortHash(call?.input_hash) },
                  { label: "输入字符数", value: call?.input_chars },
                ]}
              />
              {call?.prompt_truncated && (
                <MissingPanel text="当前 Prompt 仅为历史截断快照，不是完整渲染内容。" />
              )}
              <CodeBlock
                testId="trace-prompt-text"
                text={call?.prompt_content ?? null}
                emptyText={`该阶段的实际 Prompt ${MISSING}（旧数据或本地确定性阶段）。`}
              />
            </section>
          )}

          {tab === "input" && (
            <section className="space-y-2" data-testid="trace-view-input">
              {contextAudit ? (
                <>
                  <MetaGrid
                    items={[
                      { label: "输入预算（字符）", value: contextAudit.input_budget },
                      { label: "实际注入字符", value: contextAudit.actual_input_chars },
                      { label: "估算输入 Token", value: contextAudit.actual_input_tokens },
                      { label: "上下文使用率", value: contextAudit.context_usage },
                      { label: "来源数", value: contextAudit.source_count },
                      { label: "文件数", value: contextAudit.file_count },
                      { label: "证据数", value: contextAudit.evidence_count },
                      { label: "事实数", value: contextAudit.fact_count },
                      { label: "是否截断", value: contextAudit.truncated ? "是" : "否" },
                      { label: "省略项", value: (contextAudit.omitted_items as unknown[])?.length ?? 0 },
                    ]}
                  />
                  <div className="grid gap-2 sm:grid-cols-2">
                    <div className="rounded-md border border-border bg-white p-2.5">
                      <div className="mb-1 text-[11px] font-semibold text-foreground">实际注入的素材文件</div>
                      <ul className="space-y-0.5 text-[10.5px] text-muted">
                        {((contextAudit.included_file_paths as string[]) ?? []).length === 0 ? (
                          <li>{MISSING}（无文件注入记录）</li>
                        ) : (
                          (contextAudit.included_file_paths as string[]).map((path) => (
                            <li key={path} className="truncate font-mono" title={path}>
                              {path}
                            </li>
                          ))
                        )}
                      </ul>
                    </div>
                    <div className="rounded-md border border-border bg-white p-2.5">
                      <div className="mb-1 text-[11px] font-semibold text-foreground">实际注入的事实 / 证据</div>
                      <div className="text-[10.5px] text-muted">
                        事实 {formatValue(contextAudit.fact_count)} · 证据 {formatValue(contextAudit.evidence_count)}
                      </div>
                      <div className="mt-1 text-[10.5px] text-muted">
                        证据 ID：{((contextAudit.included_evidence_ids as string[]) ?? []).join("、") || MISSING}
                      </div>
                    </div>
                  </div>
                  {((contextAudit.warnings as string[]) ?? []).length > 0 && (
                    <div className="rounded-md border border-warning/30 bg-warning-bg/30 p-2 text-[10.5px] text-foreground">
                      {(contextAudit.warnings as string[]).join("；")}
                    </div>
                  )}
                </>
              ) : (
                <MissingPanel text={`该阶段未记录上下文注入审计，素材 / 事实 / 变量${MISSING}。`} />
              )}
              <div className="rounded-md border border-border bg-muted-bg/20 p-2.5 text-[10.5px] text-muted">
                模板变量的实际值未逐项落库；完整变量渲染文本请查看「Prompt（视图 A）」。
              </div>
              <CodeBlock
                testId="trace-model-params"
                text={pretty(call?.model_params ?? null)}
                emptyText={`模型调用参数${MISSING}。`}
                maxHeight="12rem"
              />
            </section>
          )}

          {tab === "output" && (
            <section className="space-y-2" data-testid="trace-view-output">
              <div className="text-[11px] font-semibold text-foreground">模型原始输出</div>
              <CodeBlock
                testId="trace-raw-output"
                text={call?.raw_output ?? null}
                emptyText={`该调用的模型原始输出${MISSING}（旧数据或调用失败未返回内容）。`}
              />
              <div className="text-[11px] font-semibold text-foreground">程序解析后的输出</div>
              <CodeBlock
                testId="trace-parsed-output"
                text={parsedOf(selected)}
                emptyText={`该阶段解析后的输出${MISSING}。`}
              />
            </section>
          )}
        </div>
      )}

      {tab === "compare" && (
        <div className="space-y-2" data-testid="trace-compare">
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-white p-2.5">
            <span className="text-[11px] text-muted">前阶段</span>
            <div className="w-48">
              <Select aria-label="对比前阶段" value={fromKey} onChange={(e) => setFromKey(e.target.value)}>
                {stages.map((stage) => (
                  <option key={stage.stage_key} value={stage.stage_key}>
                    {stage.label}
                  </option>
                ))}
              </Select>
            </div>
            <span className="text-[11px] text-muted">后阶段</span>
            <div className="w-48">
              <Select aria-label="对比后阶段" value={toKey} onChange={(e) => setToKey(e.target.value)}>
                {stages.map((stage) => (
                  <option key={stage.stage_key} value={stage.stage_key}>
                    {stage.label}
                  </option>
                ))}
              </Select>
            </div>
          </div>

          {chainPairs.length > 0 && (
            <div className="space-y-1.5" data-testid="trace-chain">
              <div className="text-[11px] font-semibold text-foreground">
                连续对比链：写作 → 风格润色 → 去 AI 味 → 质量修订 → 最终校验
              </div>
              <div className="flex flex-wrap gap-1.5">
                {chainPairs.map(([beforeKey, afterKey]) => (
                  <button
                    key={`${beforeKey}-${afterKey}`}
                    type="button"
                    className={cn(
                      "cursor-pointer rounded-md border px-2 py-1 text-[10.5px]",
                      fromKey === beforeKey && toKey === afterKey
                        ? "border-primary bg-primary/10 text-primary"
                        : "border-border bg-white text-muted hover:text-foreground",
                    )}
                    onClick={() => {
                      setFromKey(beforeKey);
                      setToKey(afterKey);
                    }}
                  >
                    {STAGE_LABELS[beforeKey] ?? beforeKey} → {STAGE_LABELS[afterKey] ?? afterKey}
                  </button>
                ))}
              </div>
              <div className="overflow-x-auto rounded-md border border-border bg-white">
                <table className="w-full min-w-[520px] border-collapse text-left">
                  <thead>
                    <tr className="border-b border-border text-[10px] text-muted">
                      <th className="px-2.5 py-1.5 font-medium">阶段</th>
                      <th className="px-2.5 py-1.5 font-medium">正文字符</th>
                      <th className="px-2.5 py-1.5 font-medium">AI 味命中</th>
                      <th className="px-2.5 py-1.5 font-medium">事实/Claim</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/60">
                    {trace.chain.map((key) => {
                      const stage = byKey.get(key);
                      const facts = flattenSignals(stage?.fact_signals);
                      return (
                        <tr
                          key={key}
                          className="cursor-pointer text-[11px] hover:bg-muted-bg/30"
                          onClick={() => {
                            const index = trace.chain.indexOf(key);
                            if (index > 0) {
                              setFromKey(trace.chain[index - 1]);
                              setToKey(key);
                            }
                          }}
                        >
                          <td className="px-2.5 py-1.5 font-medium text-foreground">
                            {STAGE_LABELS[key] ?? key}
                          </td>
                          <td className="px-2.5 py-1.5 tabular-nums text-muted">
                            {stage?.article_chars ?? MISSING}
                          </td>
                          <td className="px-2.5 py-1.5 tabular-nums text-muted">
                            {formatValue(stage?.style_signals?.ai_flavor_issues)}
                          </td>
                          <td className="px-2.5 py-1.5 tabular-nums text-muted">
                            {isMissing(facts["claim_counts.total"])
                              ? formatValue(facts.facts_total)
                              : `${formatValue(facts["claim_counts.total"])} Claim`}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          <DiffSection
            testId="trace-diff-input"
            title="输入差异（实际 Prompt）"
            before={promptOf(fromStage)}
            after={promptOf(toStage)}
            leftLabel={`${fromStage?.label ?? MISSING} 输入`}
            rightLabel={`${toStage?.label ?? MISSING} 输入`}
          />
          <DiffSection
            testId="trace-diff-output"
            title="输出差异（模型原始返回）"
            before={rawOf(fromStage)}
            after={rawOf(toStage)}
            leftLabel={`${fromStage?.label ?? MISSING} 原始输出`}
            rightLabel={`${toStage?.label ?? MISSING} 原始输出`}
          />
          <DiffSection
            testId="trace-diff-article"
            title="文章内容变化"
            before={fromStage?.article_content ?? null}
            after={toStage?.article_content ?? null}
            leftLabel={fromStage?.label ?? MISSING}
            rightLabel={toStage?.label ?? MISSING}
          />

          <section className="space-y-1.5 rounded-lg border border-border bg-white p-3">
            <div className="flex items-center gap-1.5 text-[11.5px] font-semibold text-foreground">
              <ListTree size={13} className="text-primary" />
              风格信息变化（确定性指标）
            </div>
            <MetricTable
              testId="trace-style-metrics"
              beforeSignals={fromStage?.style_signals}
              afterSignals={toStage?.style_signals}
              labels={STYLE_METRICS}
              leftLabel={fromStage?.label ?? MISSING}
              rightLabel={toStage?.label ?? MISSING}
            />
          </section>

          <section className="space-y-1.5 rounded-lg border border-border bg-white p-3">
            <div className="flex items-center gap-1.5 text-[11.5px] font-semibold text-foreground">
              <ListTree size={13} className="text-primary" />
              事实信息变化（确定性 Claim / 守卫记录）
            </div>
            <MetricTable
              testId="trace-fact-metrics"
              beforeSignals={fromStage?.fact_signals}
              afterSignals={toStage?.fact_signals}
              labels={FACT_METRICS}
              leftLabel={fromStage?.label ?? MISSING}
              rightLabel={toStage?.label ?? MISSING}
            />
          </section>
        </div>
      )}
    </div>
  );
}
