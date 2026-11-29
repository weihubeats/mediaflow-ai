import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  Circle,
  CircleX,
  FileText,
  Loader2,
  Play,
  RotateCcw,
  Save,
  Square,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { MarkdownPreview } from "@/components/markdown/MarkdownPreview";
import {
  Badge,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  Spinner,
} from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import { formatTime, truncate } from "@/lib/utils";
import type {
  GenerationMode,
  GenerationRunItem,
  OutlineSection,
  StageRunInfo,
  TitleCandidate,
} from "@/lib/types";

const MODE_LABELS: Record<GenerationMode, string> = {
  creative: "深度创作（二次创作，尊重素材不编造）",
  faithful: "忠实翻译（保留术语/数字/命令/结构）",
  technical: "技术解析（GitHub 项目深挖）",
  summary: "摘要解读（压缩 + 有限解读）",
};

const STAGE_LABELS: Record<string, string> = {
  source_analysis: "读取素材",
  understand: "AI 理解素材",
  fact_extraction: "提取关键事实",
  angle_selection: "选择创作角度",
  outline: "生成大纲",
  outline_review: "大纲审查",
  writing: "分章节写作",
  article_assembly: "组装文章",
  title_generation: "标题候选",
  quality_review: "质量检查",
  deai: "去 AI 味",
  final_validation: "最终校验",
};

const STAGE_ORDER = Object.keys(STAGE_LABELS);

function stageState(
  run: GenerationRunItem | null,
  stage: string,
): "done" | "active" | "failed" | "pending" {
  if (!run) return "pending";
  if (run.completed_stages.includes(stage)) return "done";
  if (run.status === "FAILED" && run.current_stage === stage) return "failed";
  if (run.current_stage === stage && run.status === "RUNNING") return "active";
  return "pending";
}

// ---- 左栏：素材与配置 ----

function ConfigPanel({ onStarted }: { onStarted: (runId: string) => void }) {
  const queryClient = useQueryClient();
  const [searchParams] = useSearchParams();
  const [mode, setMode] = useState<GenerationMode>("creative");
  const [sourceId, setSourceId] = useState(searchParams.get("source_id") ?? "");
  const [manualMode, setManualMode] = useState(false);
  const [manualTitle, setManualTitle] = useState("");
  const [manualText, setManualText] = useState("");
  const [instruction, setInstruction] = useState("");
  const [targetWords, setTargetWords] = useState(3000);
  const [styleRules, setStyleRules] = useState("");
  const [error, setError] = useState<string | null>(null);

  const sources = useQuery({
    queryKey: ["sources", "fetched"],
    queryFn: () => api.listSources({ status: "FETCHED", limit: 50 }),
  });

  const prompts = useQuery({ queryKey: ["prompts"], queryFn: api.listPrompts });

  useEffect(() => {
    if (prompts.data && !styleRules) setStyleRules(prompts.data.style_rules);
  }, [prompts.data]); // eslint-disable-line react-hooks/exhaustive-deps

  const create = useMutation({
    mutationFn: () =>
      api.createRun({
        mode,
        source_id: manualMode ? undefined : sourceId || undefined,
        instruction,
        target_words: targetWords,
        manual_text: manualMode ? manualText : undefined,
        manual_title: manualMode ? manualTitle : undefined,
        style_rules: styleRules,
      }),
    onSuccess: (result) => {
      setError(null);
      queryClient.invalidateQueries({ queryKey: ["pipeline-runs"] });
      onStarted(result.run.id);
    },
    onError: (err) => setError((err as ApiError).message),
  });

  const canStart = manualMode ? manualText.trim().length > 20 : Boolean(sourceId);

  return (
    <Card>
      <CardHeader>
        <CardTitle>创作配置</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <div>
          <div className="mb-1 text-xs text-muted">生成模式</div>
          <Select value={mode} onChange={(e) => setMode(e.target.value as GenerationMode)}>
            {Object.entries(MODE_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <div className="mb-1 flex items-center justify-between text-xs text-muted">
            <span>素材</span>
            <button
              className="text-primary cursor-pointer"
              onClick={() => setManualMode((v) => !v)}
            >
              {manualMode ? "改用已采集来源" : "手动粘贴素材"}
            </button>
          </div>
          {manualMode ? (
            <div className="space-y-1.5">
              <Input
                placeholder="素材标题（可选）"
                value={manualTitle}
                onChange={(e) => setManualTitle(e.target.value)}
              />
              <Textarea
                className="min-h-24"
                placeholder="粘贴原始素材文本…"
                value={manualText}
                onChange={(e) => setManualText(e.target.value)}
              />
            </div>
          ) : (
            <Select
              value={sourceId}
              onChange={(e) => setSourceId(e.target.value)}
              aria-label="选择素材来源"
            >
              <option value="">选择已抓取的来源…</option>
              {sources.data?.items.map((item) => (
                <option key={item.id} value={item.id}>
                  [{item.source_type}] {truncate(item.title || item.url, 40)}
                </option>
              ))}
            </Select>
          )}
        </div>

        <div>
          <div className="mb-1 text-xs text-muted">创作要求</div>
          <Textarea
            className="min-h-16"
            placeholder="例如：面向后端开发者，突出性能数据，口语化一些"
            value={instruction}
            onChange={(e) => setInstruction(e.target.value)}
          />
        </div>

        <div className="flex gap-2">
          <div className="flex-1">
            <div className="mb-1 text-xs text-muted">目标字数</div>
            <Input
              type="number"
              value={targetWords}
              onChange={(e) => setTargetWords(Number(e.target.value) || 3000)}
            />
          </div>
        </div>

        <div>
          <div className="mb-1 text-xs text-muted">个人风格规则（存为默认）</div>
          <Textarea
            className="min-h-14"
            placeholder="例如：多用短句；开头直接给结论；避免排比"
            value={styleRules}
            onChange={(e) => setStyleRules(e.target.value)}
          />
        </div>

        <Button
          className="w-full"
          disabled={!canStart || create.isPending}
          onClick={() => create.mutate()}
        >
          {create.isPending ? <Spinner className="h-3.5 w-3.5" /> : <Play size={14} />}
          开始生成
        </Button>
        {error && <div className="text-xs text-danger">{error}</div>}
      </CardContent>
    </Card>
  );
}

// ---- 中栏：阶段进度 ----

function StagePanel({ run }: { run: GenerationRunItem | null }) {
  const stages = useMemo(
    () => STAGE_ORDER.map((key) => ({ key, label: STAGE_LABELS[key] })),
    [],
  );
  const stageRuns = useMemo(() => {
    const map = new Map<string, StageRunInfo>();
    for (const item of run?.stage_runs ?? []) map.set(item.stage_key, item);
    return map;
  }, [run?.stage_runs]);

  if (!run) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>生成阶段</CardTitle>
        </CardHeader>
        <CardContent>
          <EmptyState title="还没有生成任务" hint="左侧配置后点击「开始生成」" />
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader className="flex items-center justify-between">
        <CardTitle>
          生成阶段
          <Badge
            className="ml-2"
            tone={
              run.status === "SUCCESS"
                ? "success"
                : run.status === "FAILED"
                  ? "danger"
                  : run.status === "CANCELLED"
                    ? "info"
                    : "warning"
            }
          >
            {run.status}
          </Badge>
        </CardTitle>
        <div className="text-[11px] text-muted">
          {run.model} · tokens {run.total_input_tokens}/{run.total_output_tokens}
        </div>
      </CardHeader>
      <CardContent className="space-y-1.5">
        {stages.map(({ key, label }) => {
          const state = stageState(run, key);
          const info = stageRuns.get(key);
          const isActive = run.current_stage === key && run.status === "RUNNING";
          return (
            <details
              key={key}
              className="rounded-md border border-border px-3 py-2"
              open={state === "active" || state === "failed"}
            >
              <summary className="flex cursor-pointer list-none items-center gap-2 text-[13px]">
                {state === "done" && <CheckCircle2 size={15} className="text-success" />}
                {isActive && <Loader2 size={15} className="animate-spin text-primary" />}
                {state === "failed" && <CircleX size={15} className="text-danger" />}
                {state === "pending" && <Circle size={15} className="text-muted/50" />}
                <span className="font-medium">{label}</span>
                {isActive && run.stage_progress && (
                  <span className="truncate text-xs text-muted">{run.stage_progress}</span>
                )}
                {info && (
                  <span className="ml-auto text-[10px] text-muted">
                    {info.template_version}
                    {info.input_tokens !== null ? ` · ${info.input_tokens}/${info.output_tokens} tk` : ""}
                  </span>
                )}
              </summary>
              {info?.error_message && (
                <div className="mt-1.5 rounded bg-danger-bg px-2 py-1 text-[11px] text-danger">
                  {info.error_message}
                </div>
              )}
              {info?.input_preview && (
                <pre className="mt-1.5 max-h-24 overflow-y-auto whitespace-pre-wrap rounded bg-muted-bg p-2 text-[10px] leading-relaxed">
                  {info.input_preview}…
                </pre>
              )}
              {info?.output && (
                <pre className="mt-1 max-h-40 overflow-y-auto whitespace-pre-wrap rounded bg-muted-bg p-2 text-[10px] leading-relaxed">
                  {JSON.stringify(info.output, null, 1).slice(0, 1500)}
                </pre>
              )}
            </details>
          );
        })}
        {run.error_message && (
          <div className="rounded bg-danger-bg px-2 py-1.5 text-xs text-danger">
            {run.error_message}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

// ---- 右栏：大纲 / 标题 / 成稿 ----

function OutlinePanel({ run }: { run: GenerationRunItem }) {
  const queryClient = useQueryClient();
  const outline = run.stage_outputs?.outline as
    | { sections: OutlineSection[]; estimated_total?: number }
    | undefined;
  const [sections, setSections] = useState<OutlineSection[] | null>(null);
  const [editing, setEditing] = useState(false);

  useEffect(() => {
    setEditing(false);
    setSections(null);
  }, [run.id, run.completed_stages.length]);

  const current = sections ?? outline?.sections;
  if (!current?.length) return null;

  const save = useMutation({
    mutationFn: () => api.editOutline(run.id, { sections: current }),
    onSuccess: () => {
      setEditing(false);
      queryClient.invalidateQueries({ queryKey: ["pipeline-run", run.id] });
    },
  });

  const update = (index: number, patch: Partial<OutlineSection>) => {
    const next = (current ?? []).map((s, i) => (i === index ? { ...s, ...patch } : s));
    setSections(next);
  };

  return (
    <Card>
      <CardHeader className="flex items-center justify-between">
        <CardTitle>
          文章大纲
          {outline?.estimated_total ? (
            <span className="ml-2 text-[11px] font-normal text-muted">
              估算 {outline.estimated_total} 字
            </span>
          ) : null}
        </CardTitle>
        <div className="flex gap-1.5">
          {editing ? (
            <>
              <Button size="sm" variant="ghost" onClick={() => setEditing(false)}>
                取消
              </Button>
              <Button size="sm" onClick={() => save.mutate()} disabled={save.isPending}>
                <Save size={12} /> 保存并从写作继续
              </Button>
            </>
          ) : (
            <Button size="sm" variant="outline" onClick={() => setEditing(true)}>
              编辑大纲
            </Button>
          )}
        </div>
      </CardHeader>
      <CardContent className="space-y-2">
        {current.map((section, index) =>
          editing ? (
            <div key={section.section_id} className="rounded-md border border-border p-2">
              <Input
                className="mb-1"
                value={section.title}
                onChange={(e) => update(index, { title: e.target.value })}
                aria-label="章节标题"
              />
              <Textarea
                className="min-h-10 text-[12px]"
                value={section.key_points.join("\n")}
                onChange={(e) =>
                  update(index, { key_points: e.target.value.split("\n").filter(Boolean) })
                }
                aria-label="章节要点"
                placeholder="每行一个要点"
              />
            </div>
          ) : (
            <div key={section.section_id} className="text-[12px]">
              <span className="font-medium">
                {index + 1}. {section.title}
              </span>
              <span className="ml-2 text-muted">（约 {section.estimated_length} 字）</span>
              {section.key_points.length > 0 && (
                <div className="text-muted">{section.key_points.join(" · ")}</div>
              )}
            </div>
          ),
        )}
        {save.isError && (
          <div className="text-xs text-danger">{(save.error as ApiError).message}</div>
        )}
      </CardContent>
    </Card>
  );
}

function TitlesPanel({ run }: { run: GenerationRunItem }) {
  const queryClient = useQueryClient();
  const titles = (run.stage_outputs?.title_generation?.titles as TitleCandidate[] | undefined) ?? [];
  const [selected, setSelected] = useState<string | null>(null);
  const pick = useMutation({
    mutationFn: (title: string) => api.selectTitle(run.id, title),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["pipeline-run", run.id] }),
  });

  if (!titles.length) return null;
  const chosen = selected ?? run.selected_title ?? "";

  return (
    <Card>
      <CardHeader>
        <CardTitle>标题候选（AI 建议分，非点击率预测）</CardTitle>
      </CardHeader>
      <CardContent className="space-y-1.5">
        {titles.map((item) => (
          <label
            key={item.title}
            className="flex cursor-pointer items-start gap-2 rounded-md border border-border px-2.5 py-1.5 hover:bg-muted-bg"
          >
            <input
              type="radio"
              name="title"
              className="mt-1 accent-[var(--color-primary)]"
              checked={chosen === item.title}
              onChange={() => {
                setSelected(item.title);
                pick.mutate(item.title);
              }}
            />
            <span className="flex-1">
              <span className="text-[13px]">{item.title}</span>
              <span className="ml-2 text-[10px] text-muted">
                [{item.type}] {item.formula} · {item.score.toFixed(1)} 分
              </span>
              <div className="text-[11px] text-muted">{item.explanation}</div>
            </span>
          </label>
        ))}
      </CardContent>
    </Card>
  );
}

function ResultPanel({ run }: { run: GenerationRunItem }) {
  const navigate = useNavigate();
  const final = run.stage_outputs?.final_validation as
    | { content?: string; word_count?: number; quality_issues?: string[]; warnings?: string[] }
    | undefined;
  if (!final?.content) return null;
  return (
    <Card>
      <CardHeader className="flex items-center justify-between">
        <CardTitle>
          成稿预览
          {final.word_count ? (
            <span className="ml-2 text-[11px] font-normal text-muted">
              {final.word_count} 字
            </span>
          ) : null}
        </CardTitle>
        {run.article_id && (
          <Button size="sm" variant="outline" onClick={() => navigate(`/articles/${run.article_id}`)}>
            <FileText size={12} /> 打开编辑器
          </Button>
        )}
      </CardHeader>
      <CardContent className="max-h-96 overflow-y-auto">
        <MarkdownPreview content={final.content} />
        {(final.quality_issues?.length || final.warnings?.length) && (
          <div className="mt-3 rounded bg-warning-bg px-2 py-1.5 text-[11px] text-warning">
            {[...(final.quality_issues ?? []), ...(final.warnings ?? [])].map((w, i) => (
              <div key={i}>{w}</div>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function RunActions({ run, onChanged }: { run: GenerationRunItem; onChanged: () => void }) {
  const resume = useMutation({
    mutationFn: (fromStage?: string) => api.resumeRun(run.id, fromStage),
    onSuccess: onChanged,
  });
  const cancel = useMutation({
    mutationFn: () => api.cancelRun(run.id),
    onSuccess: onChanged,
  });

  if (run.status === "RUNNING") {
    return (
      <Button variant="outline" size="sm" onClick={() => cancel.mutate()}>
        <Square size={12} /> 取消任务
      </Button>
    );
  }
  if (run.status === "FAILED" || run.status === "CANCELLED") {
    return (
      <Button
        variant="outline"
        size="sm"
        onClick={() => resume.mutate(undefined)}
        disabled={resume.isPending}
      >
        <RotateCcw size={12} /> 从失败阶段继续
      </Button>
    );
  }
  if (run.status === "SUCCESS") {
    return (
      <Button
        variant="outline"
        size="sm"
        onClick={() => resume.mutate("outline")}
        disabled={resume.isPending}
      >
        <RotateCcw size={12} /> 从大纲重新生成
      </Button>
    );
  }
  return null;
}

function RunDetail({ runId }: { runId: string }) {
  const runQuery = useQuery({
    queryKey: ["pipeline-run", runId],
    queryFn: () => api.getRun(runId),
    refetchInterval: (query) =>
      query.state.data && ["SUCCESS", "FAILED", "CANCELLED"].includes(query.state.data.status)
        ? false
        : 2000,
  });
  if (!runQuery.data) return <Spinner />;
  const run = runQuery.data;
  return (
    <div className="space-y-3">
      <Card>
        <CardContent className="flex items-center justify-between py-3">
          <div className="flex items-center gap-2 text-[13px]">
            <Badge tone="primary">{MODE_LABELS[run.mode]?.split("（")[0] ?? run.mode}</Badge>
            <span className="text-muted">目标 {run.target_words} 字</span>
            <span className="text-muted">{formatTime(run.created_at)}</span>
          </div>
          <RunActions run={run} onChanged={() => runQuery.refetch()} />
        </CardContent>
      </Card>
      {run.stage_outputs?.outline && <OutlinePanel run={run} />}
      <StagePanel run={run} />
      <TitlesPanel run={run} />
      <ResultPanel run={run} />
    </div>
  );
}

// ---- 页面 ----

export function StudioPage() {
  const [searchParams] = useSearchParams();
  const [activeRunId, setActiveRunId] = useState<string | null>(
    searchParams.get("run_id"),
  );
  const runs = useQuery({
    queryKey: ["pipeline-runs"],
    queryFn: () => api.listRuns({ limit: 20 }),
    refetchInterval: 5000,
  });

  return (
    <div className="mx-auto max-w-7xl p-6">
      <div className="mb-4 flex items-center justify-between">
        <div>
          <h1 className="text-lg font-bold">AI 创作工作台</h1>
          <p className="mt-0.5 text-xs text-muted">
            多阶段生成：理解 → 事实 → 角度 → 大纲 → 分章写作 → 标题 → 质检 → 去 AI 味
          </p>
        </div>
        <Link to="/articles" className="text-xs text-primary">
          文章列表 →
        </Link>
      </div>

      <div className="grid grid-cols-[280px_minmax(0,1fr)_minmax(0,1fr)] gap-3">
        <div className="space-y-3">
          <ConfigPanel onStarted={setActiveRunId} />
          <Card>
            <CardHeader>
              <CardTitle>最近运行</CardTitle>
            </CardHeader>
            <CardContent className="p-0">
              {runs.data?.items.length ? (
                <ul>
                  {runs.data.items.map((item) => (
                    <li
                      key={item.id}
                      className={`cursor-pointer border-b border-border px-3 py-2 text-[12px] last:border-0 hover:bg-muted-bg ${
                        activeRunId === item.id ? "bg-muted-bg" : ""
                      }`}
                      onClick={() => setActiveRunId(item.id)}
                    >
                      <div className="flex items-center gap-1.5">
                        <Badge tone={item.status === "SUCCESS" ? "success" : item.status === "FAILED" ? "danger" : "muted"}>
                          {item.status}
                        </Badge>
                        <span className="text-muted">[{item.mode}]</span>
                        <span className="truncate">{formatTime(item.created_at)}</span>
                      </div>
                    </li>
                  ))}
                </ul>
              ) : (
                <EmptyState title="暂无运行记录" />
              )}
            </CardContent>
          </Card>
        </div>

        <div className="space-y-3">
          {activeRunId ? (
            <RunDetail runId={activeRunId} />
          ) : (
            <Card>
              <CardContent>
                <EmptyState title="选择或创建一次生成" />
              </CardContent>
            </Card>
          )}
        </div>

        <div className="space-y-3">
          {activeRunId ? (
            <RunSidePanels runId={activeRunId} />
          ) : (
            <Card>
              <CardContent>
                <EmptyState title="生成结果将在这里展示" hint="大纲 / 标题候选 / 成稿" />
              </CardContent>
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}

function RunSidePanels({ runId }: { runId: string }) {
  const run = useQuery({
    queryKey: ["pipeline-run", runId],
    queryFn: () => api.getRun(runId),
    refetchInterval: (query) =>
      query.state.data && ["SUCCESS", "FAILED", "CANCELLED"].includes(query.state.data.status)
        ? false
        : 2000,
  });
  if (!run.data) return <Spinner />;
  const runItem = run.data;
  return (
    <>
      <TitlesPanel run={runItem} />
      <ResultPanel run={runItem} />
    </>
  );
}
