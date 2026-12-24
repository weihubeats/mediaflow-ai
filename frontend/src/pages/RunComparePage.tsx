import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, GitCompare, RefreshCw } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { Badge, Card, CardContent, CardHeader, CardTitle, EmptyState, Spinner } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Input";
import { describeWordBudget } from "@/components/generation/WordModeField";
import { api } from "@/lib/api";
import type { ParagraphDiffOp, RunComparison, RunComparisonMetric } from "@/lib/types";
import { cn, formatTime } from "@/lib/utils";

const JOB_STATUS_LABEL: Record<string, string> = {
  PENDING: "排队中",
  RUNNING: "生成中",
  FAILED: "失败",
  SUCCEEDED: "已完成",
  CANCELLED: "已取消",
};

const QUALITY_TONE: Record<string, "success" | "warning" | "danger" | "muted"> = {
  PASSED: "success",
  WARNING: "warning",
  BLOCKED: "danger",
};

function pretty(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

function metricValue(metric: RunComparisonMetric, side: "left" | "right"): string {
  const raw = metric[side];
  const value = metric[`${side}_value`];
  if (metric.key === "title") return String(value || "（无标题）");
  if (metric.key === "length") {
    const data = (raw ?? {}) as Record<string, unknown>;
    const budget = describeWordBudget(
      { word_mode: data.word_mode, word_min: data.word_min, word_max: data.word_max },
      Number(data.target_words) || 0,
    );
    return `${data.word_count ?? value} 字（${budget}）`;
  }
  if (metric.key === "section_structure") {
    const data = (raw ?? {}) as Record<string, unknown>;
    const headings = Array.isArray(data.headings) ? data.headings : [];
    return `${data.heading_count ?? headings.length} 个标题：${headings
      .slice(0, 5)
      .map((item) => String((item as Record<string, unknown>).text ?? ""))
      .join(" / ")}${headings.length > 5 ? " …" : ""}`;
  }
  if (metric.key === "paragraph_length") {
    const data = (raw ?? {}) as Record<string, unknown>;
    return `${data.count ?? 0} 段 · 平均 ${data.avg_chars ?? 0} 字 · 最长 ${data.max_chars ?? 0} 字`;
  }
  if (metric.key === "reader_value" || metric.key === "factual_accuracy" || metric.key === "style_conformity") {
    const data = (raw ?? {}) as Record<string, unknown>;
    const score = data.score;
    return score == null
      ? "无质量报告"
      : `${score} 分${data.quality_status ? ` · ${data.quality_status}` : ""}`;
  }
  if (metric.key === "repetition_rate") {
    const data = (raw ?? {}) as Record<string, unknown>;
    const rate = Number(data.rate ?? 0);
    return `${(rate * 100).toFixed(1)}%（重复段落 ${data.duplicate_paragraphs ?? 0} / 句子 ${data.duplicate_sentences ?? 0}）`;
  }
  if (metric.key === "citation_completeness") {
    const data = (raw ?? {}) as Record<string, unknown>;
    return `${data.score ?? "—"} 分 · 参考条目 ${data.reference_count ?? 0} · 正文引用 ${data.inline_citation_count ?? 0}`;
  }
  if (metric.key === "image_usage") {
    const data = (raw ?? {}) as Record<string, unknown>;
    return `${data.count ?? 0} 张（本地 ${data.local_count ?? 0} / 远程 ${data.remote_count ?? 0} / 缺 alt ${data.missing_alt_count ?? 0}）`;
  }
  return pretty(value);
}

function winnerLabel(winner: string): string {
  if (winner === "left") return "A 更好";
  if (winner === "right") return "B 更好";
  if (winner === "tie") return "持平";
  if (winner === "different") return "不同";
  return "不可比";
}

function DiffOpCard({ op }: { op: ParagraphDiffOp }) {
  if (op.type === "equal") {
    return (
      <details className="rounded-md border border-border bg-muted-bg/10 p-2 text-xs">
        <summary className="cursor-pointer text-muted">
          未变化段落（{op.left.length}）· left {op.left_start}–{op.left_end} / right{" "}
          {op.right_start}–{op.right_end}
        </summary>
        <div className="mt-2 space-y-1.5">
          {op.left.map((text, index) => (
            <div key={index} className="whitespace-pre-wrap rounded bg-white p-2 text-[11.5px] text-muted">
              {text}
            </div>
          ))}
        </div>
      </details>
    );
  }
  if (op.type === "replace") {
    return (
      <div className="rounded-md border border-warning/40 bg-warning-bg/10 p-2 text-xs">
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge tone="warning">段落替换</Badge>
          <span className="text-[10.5px] text-muted">
            相似度 {op.similarity != null ? `${(op.similarity * 100).toFixed(0)}%` : "—"} ·
            left {op.left_start}–{op.left_end} / right {op.right_start}–{op.right_end}
          </span>
        </div>
        <div className="mt-2 grid gap-2 md:grid-cols-2">
          <div>
            <div className="mb-1 text-[10.5px] font-medium text-danger">A（旧）</div>
            {op.left.map((text, index) => (
              <div
                key={index}
                className="mb-1 whitespace-pre-wrap rounded border border-danger/20 bg-danger-bg/20 p-2 text-[11.5px]"
              >
                {text}
              </div>
            ))}
          </div>
          <div>
            <div className="mb-1 text-[10.5px] font-medium text-success">B（新）</div>
            {op.right.map((text, index) => (
              <div
                key={index}
                className="mb-1 whitespace-pre-wrap rounded border border-success/20 bg-success-bg/20 p-2 text-[11.5px]"
              >
                {text}
              </div>
            ))}
          </div>
        </div>
      </div>
    );
  }
  const isInsert = op.type === "insert";
  return (
    <div
      className={cn(
        "rounded-md border p-2 text-xs",
        isInsert ? "border-success/30 bg-success-bg/20" : "border-danger/30 bg-danger-bg/20",
      )}
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge tone={isInsert ? "success" : "danger"}>{isInsert ? "B 新增段落" : "A 删除段落"}</Badge>
        <span className="text-[10.5px] text-muted">
          {isInsert
            ? `right ${op.right_start}–${op.right_end}`
            : `left ${op.left_start}–${op.left_end}`}
        </span>
      </div>
      <div className="mt-2 space-y-1.5">
        {(isInsert ? op.right : op.left).map((text, index) => (
          <div key={index} className="whitespace-pre-wrap rounded bg-white/80 p-2 text-[11.5px]">
            {text}
          </div>
        ))}
      </div>
    </div>
  );
}

export function RunComparePage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const initialLeft = searchParams.get("left") ?? "";
  const initialRight = searchParams.get("right") ?? "";
  const [leftId, setLeftId] = useState(initialLeft);
  const [rightId, setRightId] = useState(initialRight);

  useEffect(() => {
    setLeftId(initialLeft);
    setRightId(initialRight);
  }, [initialLeft, initialRight]);

  const jobsQuery = useQuery({
    queryKey: ["generation-jobs", { compare: true }],
    queryFn: () => api.listGenerationJobs({ limit: 100 }),
    refetchInterval: 5000,
  });
  const jobs = useMemo(() => jobsQuery.data?.items ?? [], [jobsQuery.data]);

  useEffect(() => {
    if (!leftId && jobs.length > 0) setLeftId(jobs[0].id);
    if (!rightId && jobs.length > 1) {
      setRightId(jobs.find((item) => item.id !== (leftId || jobs[0].id))?.id ?? "");
    }
  }, [jobs, leftId, rightId]);

  const ready = Boolean(leftId && rightId && leftId !== rightId);
  const comparisonQuery = useQuery({
    queryKey: ["generation-compare", leftId, rightId],
    queryFn: () => api.compareGenerationJobs(leftId, rightId),
    enabled: ready,
    refetchInterval: (query) => {
      const data = query.state.data as RunComparison | undefined;
      if (!data) return 3000;
      const active = [data.left.status, data.right.status].some(
        (status) => status === "PENDING" || status === "RUNNING",
      );
      return active ? 3000 : false;
    },
  });

  const applySelection = () => {
    const next = new URLSearchParams();
    if (leftId) next.set("left", leftId);
    if (rightId) next.set("right", rightId);
    setSearchParams(next);
  };

  const comparison = comparisonQuery.data;
  const selectedLeft = jobs.find((item) => item.id === leftId);
  const selectedRight = jobs.find((item) => item.id === rightId);

  return (
    <div className="mx-auto max-w-6xl space-y-5 p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-bold text-foreground">
            <GitCompare size={19} /> Run 质量对比
          </h1>
          <p className="mt-0.5 text-xs text-muted">
            对比两个独立 Run 的配置、质量指标、章节结构、段落长度与正文逐段 Diff
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => comparisonQuery.refetch()}
            disabled={comparisonQuery.isFetching}
          >
            <RefreshCw size={13} /> 刷新
          </Button>
          <Link to="/studio">
            <Button variant="outline" size="sm">
              <ArrowLeft size={13} /> 返回创作中心
            </Button>
          </Link>
          <Link to="/studio/experiments">
            <Button variant="outline" size="sm">
              A/B 实验
            </Button>
          </Link>
        </div>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>选择两个 Run</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-3 md:grid-cols-[1fr_1fr_auto]">
          <div>
            <label className="mb-1 block text-xs font-medium text-muted">Run A</label>
            <Select
              aria-label="选择 Run A"
              value={leftId}
              onChange={(e) => setLeftId(e.target.value)}
            >
              <option value="">请选择 Run</option>
              {jobs.map((job) => (
                <option key={job.id} value={job.id}>
                  {job.id.slice(0, 8)} · {job.article_type} · {job.status} · {formatTime(job.created_at)}
                </option>
              ))}
            </Select>
            {selectedLeft ? (
              <Link
                to={`/studio/runs/${selectedLeft.id}`}
                className="mt-1 block text-[10.5px] text-primary hover:underline"
              >
                打开 Run A 详情 →
              </Link>
            ) : null}
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-muted">Run B</label>
            <Select
              aria-label="选择 Run B"
              value={rightId}
              onChange={(e) => setRightId(e.target.value)}
            >
              <option value="">请选择 Run</option>
              {jobs.map((job) => (
                <option key={job.id} value={job.id}>
                  {job.id.slice(0, 8)} · {job.article_type} · {job.status} · {formatTime(job.created_at)}
                </option>
              ))}
            </Select>
            {selectedRight ? (
              <Link
                to={`/studio/runs/${selectedRight.id}`}
                className="mt-1 block text-[10.5px] text-primary hover:underline"
              >
                打开 Run B 详情 →
              </Link>
            ) : null}
          </div>
          <div className="flex items-end">
            <Button size="sm" disabled={!ready} onClick={applySelection}>
              开始对比
            </Button>
          </div>
        </CardContent>
      </Card>

      {!ready ? (
        <Card>
          <CardContent className="py-10">
            <EmptyState
              title="先创建并选择两个 Run"
              hint="可以在创作中心新建任务，或从 Run 详情页点击「对比此 Run」带入。"
            />
          </CardContent>
        </Card>
      ) : comparisonQuery.isLoading ? (
        <div className="flex justify-center py-12">
          <Spinner />
        </div>
      ) : comparisonQuery.isError ? (
        <Card>
          <CardContent className="py-8 text-center text-xs text-danger">
            对比失败：{(comparisonQuery.error as Error)?.message ?? "未知错误"}
          </CardContent>
        </Card>
      ) : comparison ? (
        <ComparisonResult comparison={comparison} />
      ) : null}
    </div>
  );
}

function ComparisonResult({ comparison }: { comparison: RunComparison }) {
  return (
    <div className="space-y-4">
      <div className="grid gap-3 md:grid-cols-2">
        {(["left", "right"] as const).map((side) => {
          const item = comparison[side];
          return (
            <Card key={side}>
              <CardHeader className="flex items-center justify-between">
                <CardTitle>{side === "left" ? "Run A" : "Run B"}</CardTitle>
                <Badge tone={JOB_STATUS_LABEL[item.status] === "已完成" ? "success" : "muted"}>
                  {JOB_STATUS_LABEL[item.status] ?? item.status}
                </Badge>
              </CardHeader>
              <CardContent className="space-y-1.5 text-xs">
                <div className="font-semibold text-foreground">{item.title || "（无标题）"}</div>
                <div className="flex flex-wrap items-center gap-1.5 text-[10.5px] text-muted">
                  <span className="font-mono">{item.id.slice(0, 12)}</span>
                  <span>文章类型：{item.article_type}</span>
                  <span>平台：{item.platform}</span>
                  {item.model ? <span>模型：{item.model}</span> : null}
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <Badge tone={QUALITY_TONE[item.quality_status] ?? "muted"}>
                    质量 {item.quality_status}
                  </Badge>
                  <Link
                    to={`/studio/runs/${item.id}`}
                    className="text-[10.5px] text-primary hover:underline"
                  >
                    查看 Trace / 证据追踪 →
                  </Link>
                </div>
              </CardContent>
            </Card>
          );
        })}
      </div>

      {comparison.differences.length > 0 ? (
        <Card>
          <CardHeader>
            <CardTitle>配置差异（只改变一项时可直接确认变量）</CardTitle>
          </CardHeader>
          <CardContent className="space-y-1.5 text-xs">
            {comparison.differences.map((item) => (
              <div key={item.field} className="rounded-md border border-border bg-muted-bg/20 p-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <Badge tone="info">{item.label}</Badge>
                  <span className="font-mono text-[10px] text-muted">{item.field}</span>
                </div>
                <div className="mt-1 grid gap-2 md:grid-cols-2">
                  <pre className="overflow-auto whitespace-pre-wrap rounded bg-white p-2 text-[10.5px] text-muted">
                    A: {pretty(item.left)}
                  </pre>
                  <pre className="overflow-auto whitespace-pre-wrap rounded bg-white p-2 text-[10.5px] text-muted">
                    B: {pretty(item.right)}
                  </pre>
                </div>
              </div>
            ))}
          </CardContent>
        </Card>
      ) : (
        <div className="rounded-md border border-border bg-muted-bg/20 p-2 text-xs text-muted">
          两个 Run 的配置字段完全一致（差异可能来自模型随机性或历史版本）。
        </div>
      )}

      <Card>
        <CardHeader>
          <CardTitle>质量与内容指标</CardTitle>
        </CardHeader>
        <CardContent className="overflow-x-auto p-0">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-border text-[10.5px] text-muted">
                <th className="px-3 py-2 font-medium">指标</th>
                <th className="px-3 py-2 font-medium">Run A</th>
                <th className="px-3 py-2 font-medium">Run B</th>
                <th className="px-3 py-2 font-medium">对比结论</th>
              </tr>
            </thead>
            <tbody>
              {comparison.metrics.map((metric) => (
                <tr key={metric.key} className="border-b border-border/60 align-top">
                  <td className="px-3 py-2">
                    <div className="font-medium text-foreground">{metric.label}</div>
                    <div className="font-mono text-[10px] text-muted">{metric.key}</div>
                    <div className="mt-0.5 text-[10px] text-muted">{metric.note}</div>
                  </td>
                  <td className="px-3 py-2 text-[11.5px]">
                    {metricValue(metric, "left")}
                    {metric.winner === "left" ? <Badge tone="success">更优</Badge> : null}
                  </td>
                  <td className="px-3 py-2 text-[11.5px]">
                    {metricValue(metric, "right")}
                    {metric.winner === "right" ? <Badge tone="success">更优</Badge> : null}
                  </td>
                  <td className="px-3 py-2">
                    <Badge tone={metric.winner === "tie" ? "muted" : "info"}>
                      {winnerLabel(metric.winner)}
                    </Badge>
                    {metric.delta != null && typeof metric.delta === "number" ? (
                      <div className="mt-1 text-[10.5px] text-muted">
                        B − A：{metric.delta > 0 ? "+" : ""}
                        {metric.delta}
                      </div>
                    ) : null}
                    <details className="mt-1">
                      <summary className="cursor-pointer text-[10px] text-muted">原始数据</summary>
                      <pre className="mt-1 max-h-40 overflow-auto whitespace-pre-wrap rounded bg-muted-bg/30 p-2 text-[10px] text-muted">
                        A: {pretty(metric.left)}
                        {"\n\n"}
                        B: {pretty(metric.right)}
                      </pre>
                    </details>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle>正文逐段 Diff</CardTitle>
          <span className="text-[11px] text-muted">
            A {comparison.paragraph_diff.left_paragraph_count} 段 / B{" "}
            {comparison.paragraph_diff.right_paragraph_count} 段 · 全文相似度{" "}
            {(comparison.paragraph_diff.similarity * 100).toFixed(1)}%
          </span>
        </CardHeader>
        <CardContent className="space-y-2">
          {comparison.paragraph_diff.ops.map((op, index) => (
            <DiffOpCard key={index} op={op} />
          ))}
        </CardContent>
      </Card>
    </div>
  );
}
