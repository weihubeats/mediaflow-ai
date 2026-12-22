import { Fingerprint, GitCompareArrows, ListChecks, ShieldCheck } from "lucide-react";

import { Badge } from "@/components/ui/Card";
import { DiffViewer } from "@/components/ui/DiffViewer";
import { computeLineDiff } from "@/lib/diffUtils";
import type { GenerationJobDetail, ValidationReportData } from "@/lib/types";
import { cn, formatDuration } from "@/lib/utils";
import type { WorkbenchEditOperation } from "./workbenchTypes";

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function stageTone(status?: string): "success" | "danger" | "warning" | "muted" {
  if (status === "SUCCESS") return "success";
  if (status === "FAILED") return "danger";
  if (status === "RUNNING") return "warning";
  return "muted";
}

function collectRevisionOperations(
  artifacts: Record<string, unknown>,
): WorkbenchEditOperation[] {
  const editorial = asRecord(artifacts.editorial_revision);
  const result: WorkbenchEditOperation[] = [];
  const taskResults = Array.isArray(editorial.task_results) ? editorial.task_results : [];
  taskResults.forEach((rawTask, taskIndex) => {
    const task = asRecord(rawTask);
    const taskName = String(task.label || task.task || `编辑任务 ${taskIndex + 1}`);
    const changes = Array.isArray(task.changes) ? task.changes : [];
    changes.forEach((rawChange, changeIndex) => {
      const change = asRecord(rawChange);
      result.push({
        id: `revision-${taskIndex}-${changeIndex}`,
        time: "",
        kind: "revision",
        summary: `${taskName}：${String(change.description || change.location || "编辑修订")}`,
        before: typeof change.before === "string" ? change.before : undefined,
        after: typeof change.after === "string" ? change.after : undefined,
        range: String(change.range || change.location || ""),
        reason: String(change.reason || ""),
      });
    });
  });
  const revisionDiffs = Array.isArray(editorial.revision_diffs)
    ? editorial.revision_diffs
    : Array.isArray(editorial.diffs)
      ? editorial.diffs
      : [];
  revisionDiffs.forEach((rawDiff, index) => {
    const diff = asRecord(rawDiff);
    result.push({
      id: `revision-diff-${index}`,
      time: "",
      kind: "revision",
      summary: String(diff.summary || diff.description || diff.task || "编辑修订 Diff"),
      before: typeof diff.before === "string" ? diff.before : undefined,
      after: typeof diff.after === "string" ? diff.after : undefined,
      range: String(diff.range || diff.location || ""),
      reason: String(diff.reason || ""),
    });
  });
  return result;
}

function scalarSummary(value: unknown): Array<[string, string]> {
  const record = asRecord(value);
  return Object.entries(record)
    .filter(([, item]) => ["string", "number", "boolean"].includes(typeof item))
    .slice(0, 12)
    .map(([key, item]) => [key, String(item)]);
}

export function StageTraceAudit({
  job,
  editOperations,
}: {
  job: GenerationJobDetail;
  editOperations: WorkbenchEditOperation[];
}) {
  const artifacts = job.artifacts ?? {};
  const validation = job.validation as ValidationReportData | null;
  const finalArticle = job.final_article;
  const titleSet = job.title_set;
  const titlePlanSet = job.title_plan_set;

  const titleStageRuns = job.stage_runs.filter((run) =>
    String(run.stage_key || "").toLowerCase().includes("title"),
  );
  const titleStages = job.stages.filter((stage) =>
    String(stage.key || "").toLowerCase().includes("title"),
  );

  const selectedId =
    titleSet?.selected_candidate_id || finalArticle?.title_candidate_id || "";
  const selectedCandidate = titleSet?.candidates?.find(
    (candidate) => candidate.id === selectedId,
  );
  const recommendedCandidate = titleSet?.candidates?.find(
    (candidate) => candidate.id === titleSet.recommended_candidate_id,
  );

  const editorial = asRecord(artifacts.editorial_revision);
  const normalizationRecord = asRecord(
    artifacts.markdown_normalization || artifacts.normalization_report,
  );
  const normalizationChanges = Array.isArray(normalizationRecord.changes)
    ? normalizationRecord.changes
    : [];
  const draftRecord = asRecord(artifacts.article_drafting);
  const revisionContent =
    typeof editorial.content === "string"
      ? editorial.content
      : typeof validation?.revised_content === "string"
        ? validation.revised_content
        : typeof draftRecord.content === "string"
          ? draftRecord.content
          : "";
  const finalContent =
    typeof finalArticle?.content === "string"
      ? finalArticle.content
      : typeof editorial.content === "string"
        ? editorial.content
        : "";
  const markdownChanged =
    Boolean(revisionContent) && Boolean(finalContent) && revisionContent !== finalContent;

  const fingerprint =
    validation?.content_hash ||
    finalArticle?.content_hash ||
    String(asRecord(artifacts.final_quality_gate).content_hash || "") ||
    "";
  const wordCount =
    finalArticle?.word_count ??
    (finalContent ? finalContent.replace(/\s+/g, "").length : 0);

  const revisionOperations = collectRevisionOperations(artifacts);
  const allOperations: WorkbenchEditOperation[] = [
    ...editOperations,
    ...revisionOperations,
  ];

  return (
    <div className="space-y-3">
      <section className="rounded-lg border border-border bg-white p-3 text-[11.5px]">
        <div className="mb-2 flex flex-wrap items-center gap-1.5 text-xs font-semibold text-foreground">
          <ListChecks size={13} className="text-primary" />
          标题候选生成阶段
        </div>
        {titleStages.length === 0 && titleStageRuns.length === 0 ? (
          <div className="text-muted">当前 Run 未记录标题候选生成阶段。</div>
        ) : (
          <div className="space-y-1.5">
            {titleStages.map((stage) => {
              const runs = titleStageRuns.filter((run) => run.stage_key === stage.key);
              return (
                <div
                  key={stage.key}
                  className="flex flex-wrap items-center gap-2 rounded-md border border-border bg-muted-bg/20 px-2.5 py-1.5"
                >
                  <span className="font-medium text-foreground">{stage.label}</span>
                  <span className="font-mono text-[10.5px] text-muted">{stage.key}</span>
                  <Badge tone={stageTone(stage.status)}>{stage.status}</Badge>
                  {runs.length > 0 ? (
                    <span className="text-[10.5px] text-muted">
                      {runs.length} 次执行
                      {runs[runs.length - 1]?.duration_ms != null
                        ? ` · ${formatDuration(runs[runs.length - 1].duration_ms ?? 0)}`
                        : ""}
                    </span>
                  ) : null}
                </div>
              );
            })}
            {titleStages.length === 0
              ? titleStageRuns.map((run) => (
                  <div
                    key={run.id}
                    className="flex flex-wrap items-center gap-2 rounded-md border border-border bg-muted-bg/20 px-2.5 py-1.5"
                  >
                    <span className="font-mono text-[10.5px] text-muted">{run.stage_key}</span>
                    <Badge tone={stageTone(run.status)}>{run.status}</Badge>
                    <span className="text-[10.5px] text-muted">
                      第 {run.attempt} 次
                      {run.duration_ms != null ? ` · ${formatDuration(run.duration_ms)}` : ""}
                    </span>
                  </div>
                ))
              : null}
            <div className="flex flex-wrap items-center gap-2 text-[10.5px] text-muted">
              <span>规划候选 {titlePlanSet?.candidates?.length ?? 0} 个</span>
              <span>终稿候选 {titleSet?.candidates?.length ?? 0} 个</span>
              {titleSet?.generation_model ? <span>模型 {titleSet.generation_model}</span> : null}
              {titleSet?.prompt_version ? (
                <span className="font-mono">{titleSet.prompt_version}</span>
              ) : null}
            </div>
          </div>
        )}
      </section>

      <section className="rounded-lg border border-border bg-white p-3 text-[11.5px]">
        <div className="mb-2 flex flex-wrap items-center gap-1.5 text-xs font-semibold text-foreground">
          <ShieldCheck size={13} className="text-primary" />
          标题选择记录
        </div>
        {selectedCandidate || finalArticle?.title_candidate_id || titleSet?.selected_candidate_id ? (
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-muted">最终标题：</span>
              <span className="font-medium text-foreground">
                {finalArticle?.title || selectedCandidate?.title || "—"}
              </span>
              {selectedId ? (
                <Badge tone="info">候选 {selectedId}</Badge>
              ) : null}
            </div>
            {selectedCandidate ? (
              <div className="text-muted">
                选中候选：{selectedCandidate.title} · 评分 {selectedCandidate.score.toFixed(1)} · 类型{" "}
                {selectedCandidate.category}
              </div>
            ) : null}
            {recommendedCandidate ? (
              <div className="text-muted">
                推荐候选：{recommendedCandidate.title}
                {recommendedCandidate.id === titleSet?.selected_candidate_id
                  ? "（已采用推荐）"
                  : "（未采用推荐）"}
              </div>
            ) : null}
            {titleSet?.instruction ? (
              <div className="text-muted">选择/重生成指令：{titleSet.instruction}</div>
            ) : null}
          </div>
        ) : (
          <div className="text-muted">
            尚未记录标题候选选择；当前使用终稿标题 {finalArticle?.title || "—"}。
          </div>
        )}
        {editOperations.some((operation) => operation.kind === "title") ? (
          <div className="mt-2 space-y-1 border-t border-border pt-2">
            {editOperations
              .filter((operation) => operation.kind === "title")
              .map((operation) => (
                <div key={operation.id} className="flex flex-wrap items-center gap-2">
                  <Badge tone="success">标题选择</Badge>
                  <span className="text-foreground">{operation.after || operation.summary}</span>
                  {operation.candidateId ? (
                    <span className="font-mono text-[10.5px] text-muted">
                      {operation.candidateId}
                    </span>
                  ) : null}
                  <span className="text-[10.5px] text-muted">{operation.time}</span>
                </div>
              ))}
          </div>
        ) : null}
      </section>

      <section className="rounded-lg border border-border bg-white p-3 text-[11.5px]">
        <div className="mb-2 flex flex-wrap items-center gap-1.5 text-xs font-semibold text-foreground">
          <GitCompareArrows size={13} className="text-primary" />
          Markdown 规范化记录
        </div>
        {scalarSummary(normalizationRecord).length > 0 ? (
          <div className="mb-2 grid gap-1 sm:grid-cols-2">
            {scalarSummary(normalizationRecord).map(([key, value]) => (
              <div key={key} className="flex items-center justify-between gap-2 rounded bg-muted-bg/20 px-2 py-1">
                <span className="text-muted">{key}</span>
                <span className="font-mono text-[10.5px] text-foreground">{value}</span>
              </div>
            ))}
          </div>
        ) : null}
        {normalizationChanges.length > 0 ? (
          <ul className="mb-2 space-y-1">
            {normalizationChanges.slice(0, 8).map((rawChange, index) => {
              const change = asRecord(rawChange);
              return (
                <li
                  key={index}
                  className="rounded bg-muted-bg/20 px-2 py-1 text-[10.5px] text-muted"
                >
                  {String(
                    change.description ||
                      change.message ||
                      change.reason ||
                      change.kind ||
                      JSON.stringify(change),
                  )}
                  {change.location ? ` @${String(change.location)}` : ""}
                </li>
              );
            })}
          </ul>
        ) : null}
        <div className="flex flex-wrap items-center gap-2 text-[10.5px] text-muted">
          <span>修订稿 {revisionContent ? `${revisionContent.replace(/\s+/g, "").length} 字符` : "—"}</span>
          <span>终稿 {finalContent ? `${finalContent.replace(/\s+/g, "").length} 字符` : "—"}</span>
          <span>{markdownChanged ? "规范化后内容已变化" : "内容无额外变化"}</span>
        </div>
        {markdownChanged ? (
          <details className="mt-2">
            <summary className="cursor-pointer text-[11px] font-medium text-primary">
              查看 Markdown 规范化前后 Diff
            </summary>
            <div className="mt-2">
              <DiffViewer
                segments={computeLineDiff(revisionContent, finalContent)}
                leftLabel="修订稿"
                rightLabel="规范化终稿"
                maxHeight="16rem"
              />
            </div>
          </details>
        ) : null}
      </section>

      <section className="rounded-lg border border-border bg-white p-3 text-[11.5px]">
        <div className="mb-2 flex flex-wrap items-center gap-1.5 text-xs font-semibold text-foreground">
          <GitCompareArrows size={13} className="text-primary" />
          编辑操作记录（{allOperations.length}）
        </div>
        <div className="mb-1.5 text-[10.5px] text-muted">
          记录每次正文编辑保存、标题选择与编辑修订任务的变化。
        </div>
        {allOperations.length === 0 ? (
          <div className="text-muted">暂无编辑操作记录。</div>
        ) : (
          <ul className="space-y-1.5">
            {allOperations.map((operation) => {
              const diffSegments =
                operation.before !== undefined || operation.after !== undefined
                  ? computeLineDiff(operation.before || "", operation.after || "")
                  : [];
              return (
                <li key={operation.id} className="rounded-md border border-border bg-muted-bg/20 px-2.5 py-1.5">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Badge
                      tone={
                        operation.kind === "title"
                          ? "success"
                          : operation.kind === "revision"
                            ? "info"
                            : "muted"
                      }
                    >
                      {operation.kind === "title"
                        ? "标题选择"
                        : operation.kind === "revision"
                          ? "编辑修订"
                          : operation.kind === "version"
                            ? "版本快照"
                            : "正文编辑"}
                    </Badge>
                    <span className="font-medium text-foreground">{operation.summary}</span>
                    {operation.range ? (
                      <span className="text-[10.5px] text-muted">@{operation.range}</span>
                    ) : null}
                    {operation.time ? (
                      <span className="ml-auto text-[10.5px] text-muted">{operation.time}</span>
                    ) : null}
                  </div>
                  {operation.reason ? (
                    <div className="mt-0.5 text-[10.5px] text-muted">原因：{operation.reason}</div>
                  ) : null}
                  {diffSegments.length > 0 && (operation.before || operation.after) ? (
                    <details className="mt-1">
                      <summary className="cursor-pointer text-[10.5px] text-primary">
                        查看本次修改前后 Diff
                      </summary>
                      <div className="mt-1.5">
                        <DiffViewer
                          segments={diffSegments}
                          leftLabel="修改前"
                          rightLabel="修改后"
                          maxHeight="12rem"
                        />
                      </div>
                    </details>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section
        className={cn(
          "rounded-lg border border-border bg-white p-3 text-[11.5px]",
          !fingerprint && "border-warning/40",
        )}
      >
        <div className="mb-1.5 flex flex-wrap items-center gap-1.5 text-xs font-semibold text-foreground">
          <Fingerprint size={13} className="text-primary" />
          最终发布内容指纹
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="break-all font-mono text-[11.5px] text-foreground">
            {fingerprint || "尚未生成最终发布内容指纹"}
          </span>
          {finalArticle?.gate_status ? (
            <Badge tone={finalArticle.gate_status === "PASSED" ? "success" : "warning"}>
              {finalArticle.gate_status}
            </Badge>
          ) : null}
        </div>
        <div className="mt-1 text-[10.5px] text-muted">
          终稿字数 {wordCount}
          {finalArticle?.title ? ` · 标题 ${finalArticle.title}` : ""}
        </div>
      </section>
    </div>
  );
}
