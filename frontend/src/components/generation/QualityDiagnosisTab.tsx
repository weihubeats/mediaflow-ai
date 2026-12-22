import { useState } from "react";
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, MapPin, Pencil } from "lucide-react";

import { Badge } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import type {
  QualityLayerReportData,
  ValidationIssueItem,
  ValidationReportData,
} from "@/lib/types";
import { cn } from "@/lib/utils";

const CATEGORY_GROUPS: Array<{
  key: "factual" | "structural" | "editorial" | "platform";
  label: string;
  hint: string;
}> = [
  { key: "factual", label: "事实问题", hint: "数字、来源、断言与证据一致性" },
  { key: "structural", label: "结构问题", hint: "标题层级、段落组织与 Markdown 规范" },
  { key: "editorial", label: "表达问题", hint: "重复观点、AI 腔与信息增量" },
  { key: "platform", label: "平台适配问题", hint: "目标平台格式、长度与移动端可读性" },
];

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function isValidIssue(value: unknown): value is ValidationIssueItem {
  return Boolean(value && typeof value === "object" && ("message" in value || "code" in value));
}

function collectIssues(validation: ValidationReportData | null): ValidationIssueItem[] {
  if (!validation) return [];
  const result: ValidationIssueItem[] = [];
  const seen = new Set<string>();
  const push = (issue: unknown) => {
    if (!isValidIssue(issue)) return;
    const key =
      issue.issue_id ||
      `${issue.category || ""}:${issue.code || ""}:${issue.location || ""}:${issue.message || ""}`;
    if (seen.has(key)) return;
    seen.add(key);
    result.push(issue);
  };
  for (const issue of validation.issues ?? []) push(issue);
  for (const issue of validation.blockers ?? []) push(issue);
  for (const issue of validation.warnings ?? []) push(issue);
  for (const issue of validation.suggestions ?? []) push(issue);
  for (const layer of ["factual", "editorial", "structural", "platform"] as const) {
    const report = validation[layer] as QualityLayerReportData | undefined;
    for (const issue of report?.issues ?? []) {
      push(issue.category ? issue : { ...issue, category: layer });
    }
  }
  return result;
}

function issueCategory(issue: ValidationIssueItem): string {
  return issue.category || "editorial";
}

function severityTone(severity?: string): "danger" | "warning" | "info" | "muted" {
  if (severity === "blocker") return "danger";
  if (severity === "warning") return "warning";
  if (severity === "suggestion") return "info";
  return "muted";
}

function validationTone(status?: string): "success" | "warning" | "danger" | "muted" {
  if (status === "PASSED" || status === "PASS") return "success";
  if (status === "WARNING" || status === "WARN") return "warning";
  if (status === "BLOCKED" || status === "FAIL") return "danger";
  return "muted";
}

function layerStatus(validation: ValidationReportData, key: string): string {
  const fromLayers = validation.layers?.[key];
  if (fromLayers) return fromLayers;
  const report = validation[key as keyof ValidationReportData] as QualityLayerReportData | undefined;
  if (report && typeof report === "object" && "passed" in report) {
    return report.passed ? "PASSED" : "WARNING";
  }
  return "—";
}

function renderSupplements(artifacts: Record<string, unknown>) {
  const finalGate = asRecord(artifacts.final_quality_gate);
  const duplicateReport =
    asRecord(finalGate.duplicate_report || artifacts.duplicate_report);
  const duplicateViewpoints = Array.isArray(
    finalGate.duplicate_viewpoints ?? artifacts.duplicate_viewpoints,
  )
    ? ((finalGate.duplicate_viewpoints ?? artifacts.duplicate_viewpoints) as unknown[])
    : [];
  const expressionEvaluation = asRecord(
    finalGate.expression_evaluation || artifacts.expression_evaluation,
  );
  const editorialQuality = asRecord(
    finalGate.editorial_quality_report || artifacts.editorial_quality_report,
  );
  const hasDuplicate =
    Object.keys(duplicateReport).length > 0 || duplicateViewpoints.length > 0;
  const hasExpression =
    Object.keys(expressionEvaluation).length > 0 || Object.keys(editorialQuality).length > 0;
  if (!hasDuplicate && !hasExpression) return null;
  return (
    <div className="grid gap-3 lg:grid-cols-2">
      {hasDuplicate ? (
        <section className="rounded-lg border border-border bg-white p-3 text-[11.5px]">
          <div className="mb-1.5 font-semibold text-foreground">重复观点检测</div>
          {duplicateViewpoints.length > 0 ? (
            <ul className="space-y-1 text-muted">
              {duplicateViewpoints.slice(0, 5).map((item, index) => {
                const record = asRecord(item);
                return (
                  <li key={index}>
                    {String(
                      record.summary ||
                        record.reason ||
                        record.message ||
                        record.topic ||
                        record.viewpoint ||
                        JSON.stringify(record),
                    )}
                  </li>
                );
              })}
            </ul>
          ) : (
            <pre className="max-h-40 overflow-auto whitespace-pre-wrap rounded bg-muted-bg/30 p-2 text-[10.5px] text-muted">
              {JSON.stringify(duplicateReport, null, 2)}
            </pre>
          )}
        </section>
      ) : null}
      {hasExpression ? (
        <section className="rounded-lg border border-border bg-white p-3 text-[11.5px]">
          <div className="mb-1.5 font-semibold text-foreground">表达评价（微信项目推荐）</div>
          {Object.keys(expressionEvaluation).length > 0 ? (
            <div className="space-y-1 text-muted">
              {Object.entries(expressionEvaluation)
                .filter(([, value]) => ["number", "string", "boolean"].includes(typeof value))
                .slice(0, 10)
                .map(([key, value]) => (
                  <div key={key} className="flex items-center justify-between gap-2">
                    <span>{key}</span>
                    <span className="font-mono text-foreground/80">{String(value)}</span>
                  </div>
                ))}
              {Object.keys(expressionEvaluation).every(
                ([, value]) => !["number", "string", "boolean"].includes(typeof value),
              ) ? (
                <pre className="max-h-40 overflow-auto whitespace-pre-wrap rounded bg-muted-bg/30 p-2 text-[10.5px] text-muted">
                  {JSON.stringify(expressionEvaluation, null, 2)}
                </pre>
              ) : null}
            </div>
          ) : (
            <pre className="max-h-40 overflow-auto whitespace-pre-wrap rounded bg-muted-bg/30 p-2 text-[10.5px] text-muted">
              {JSON.stringify(editorialQuality, null, 2)}
            </pre>
          )}
        </section>
      ) : null}
    </div>
  );
}

export function QualityDiagnosisTab({
  validation,
  artifacts = {},
  onLocateIssue,
}: {
  validation: ValidationReportData | null;
  artifacts?: Record<string, unknown>;
  onLocateIssue: (issue: ValidationIssueItem) => void;
}) {
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [activeCategory, setActiveCategory] = useState<string>("all");
  const issues = collectIssues(validation);

  if (!validation) {
    return (
      <div className="py-6 text-center text-xs text-muted">
        终审阶段尚未产出校验报告
      </div>
    );
  }

  const shownIssues =
    activeCategory === "all"
      ? issues
      : issues.filter((issue) => issueCategory(issue) === activeCategory);

  const issueKey = (issue: ValidationIssueItem, index: number) =>
    issue.issue_id || `${issue.code || "issue"}-${index}`;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <div className="text-sm font-semibold text-foreground">质量检查与问题定位</div>
        <Badge tone={validationTone(validation.status)}>{validation.status}</Badge>
        <span className="text-xs text-muted">
          {validation.publishable ? "可发布" : "不可直接发布"}
          {validation.requires_confirmation ? " · 需人工确认" : ""}
        </span>
        <span className="ml-auto font-mono text-[10.5px] text-muted">
          hash {validation.content_hash}
        </span>
      </div>

      {validation.summary ? (
        <p className="rounded-md border border-border bg-muted-bg/20 px-3 py-2 text-xs text-foreground">
          {validation.summary}
        </p>
      ) : null}

      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        {CATEGORY_GROUPS.map((group) => {
          const groupIssues = issues.filter(
            (issue) => issueCategory(issue) === group.key,
          );
          const state = layerStatus(validation, group.key);
          return (
            <button
              key={group.key}
              type="button"
              onClick={() =>
                setActiveCategory((current) => (current === group.key ? "all" : group.key))
              }
              className={cn(
                "cursor-pointer rounded-lg border p-2.5 text-left transition-colors",
                activeCategory === group.key
                  ? "border-primary bg-primary/[0.04]"
                  : "border-border bg-white hover:border-primary/40",
              )}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-semibold text-foreground">{group.label}</span>
                <Badge tone={validationTone(state)}>{state}</Badge>
              </div>
              <div className="mt-1 text-[11px] text-muted">{group.hint}</div>
              <div className="mt-1 text-[11px] font-medium text-foreground">
                {groupIssues.length} 个问题
              </div>
            </button>
          );
        })}
      </div>

      <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
        <span className="text-muted">问题分类：</span>
        <Button
          size="sm"
          variant={activeCategory === "all" ? "default" : "outline"}
          onClick={() => setActiveCategory("all")}
        >
          全部（{issues.length}）
        </Button>
        {CATEGORY_GROUPS.map((group) => (
          <Button
            key={group.key}
            size="sm"
            variant={activeCategory === group.key ? "default" : "outline"}
            onClick={() => setActiveCategory(group.key)}
          >
            {group.label}（
            {issues.filter((issue) => issueCategory(issue) === group.key).length}）
          </Button>
        ))}
      </div>

      {issues.length === 0 ? (
        <div className="flex items-center gap-1.5 rounded-md border border-success/30 bg-success-bg/30 px-3 py-2 text-xs text-success">
          <CheckCircle2 size={14} /> 未发现质量问题，可继续核对终稿并发布
        </div>
      ) : null}

      <div className="space-y-3">
        {CATEGORY_GROUPS.map((group) => {
          const groupIssues = shownIssues.filter(
            (issue) => issueCategory(issue) === group.key,
          );
          if (activeCategory !== "all" && activeCategory !== group.key) return null;
          if (activeCategory === "all" && groupIssues.length === 0) return null;
          return (
            <section key={group.key} className="space-y-1.5">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
                <span>{group.label}（{groupIssues.length}）</span>
                <span className="text-[10.5px] font-normal text-muted">
                  {group.hint}
                </span>
              </div>
              {groupIssues.length === 0 ? (
                <div className="rounded-md border border-dashed border-border px-2.5 py-1.5 text-[11px] text-muted">
                  该分类未发现问题
                </div>
              ) : (
                <ul className="space-y-1.5">
                  {groupIssues.map((issue, index) => {
                    const key = issueKey(issue, index);
                    const isOpen = Boolean(expanded[key]);
                    return (
                      <li
                        key={key}
                        className="rounded-md border border-border bg-white px-2.5 py-2 text-[11.5px]"
                      >
                        <div className="flex flex-wrap items-start justify-between gap-2">
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <Badge tone={severityTone(issue.severity)}>{issue.severity}</Badge>
                              <span className="font-mono text-[10.5px] text-muted">
                                {issue.code}
                              </span>
                              {issue.location ? (
                                <span className="text-[10.5px] text-muted">
                                  @{issue.location}
                                </span>
                              ) : null}
                              {issue.revision_status ? (
                                <span className="text-[10.5px] text-muted">
                                  修订：{issue.revision_status}
                                </span>
                              ) : null}
                            </div>
                            <div className="mt-1 text-foreground">{issue.message}</div>
                            {issue.excerpt ? (
                              <div className="mt-1 rounded bg-muted-bg/30 px-2 py-1 font-mono text-[10.5px] text-muted">
                                摘录：{issue.excerpt}
                              </div>
                            ) : null}
                            {isOpen ? (
                              <div className="mt-1.5 space-y-0.5 rounded border border-border bg-muted-bg/20 px-2 py-1.5 text-[10.5px] text-muted">
                                <div>
                                  原因定位：
                                  {issue.location
                                    ? `正文位置 ${issue.location}`
                                    : "未提供精确位置，请结合摘录与问题描述核对"}
                                </div>
                                <div>
                                  判断依据：{issue.code}
                                  {issue.category ? ` / ${issue.category}` : ""}
                                </div>
                                {issue.fix_suggestion ? (
                                  <div>修复建议：{issue.fix_suggestion}</div>
                                ) : (
                                  <div>修复建议：请回到正文对应位置人工核对并修改</div>
                                )}
                              </div>
                            ) : null}
                            {issue.fix_suggestion && !isOpen ? (
                              <div className="mt-1 text-[10.5px] text-muted">
                                修复建议：{issue.fix_suggestion}
                              </div>
                            ) : null}
                          </div>
                          <div className="flex shrink-0 flex-col items-end gap-1">
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() =>
                                setExpanded((prev) => ({ ...prev, [key]: !prev[key] }))
                              }
                            >
                              {isOpen ? (
                                <ChevronDown size={12} />
                              ) : (
                                <ChevronRight size={12} />
                              )}
                              {isOpen ? "收起原因" : "查看原因"}
                            </Button>
                            <div className="flex items-center gap-1">
                              <Button
                                size="sm"
                                variant="outline"
                                onClick={() => onLocateIssue(issue)}
                              >
                                <MapPin size={11} /> 定位正文
                              </Button>
                              <Button size="sm" onClick={() => onLocateIssue(issue)}>
                                <Pencil size={11} /> 跳转修改
                              </Button>
                            </div>
                          </div>
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )}
            </section>
          );
        })}
      </div>

      {validation.fix_tasks?.length ? (
        <section>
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
                  <Badge tone="info">{task.category}</Badge>
                  <span className="font-mono text-[10.5px] text-muted">{task.action}</span>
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
                  <div className="mt-0.5 text-[10.5px] text-danger">{task.error}</div>
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {renderSupplements(artifacts)}

      {!validation.publishable ? (
        <div className="flex items-start gap-2 rounded-md border border-danger/30 bg-danger-bg/30 px-3 py-2 text-[11.5px] text-danger">
          <AlertTriangle size={14} className="mt-0.5 shrink-0" />
          当前质量门禁判定为不可直接发布，请先处理阻断项；修改正文后可返回本页重新核验。
        </div>
      ) : null}
    </div>
  );
}
