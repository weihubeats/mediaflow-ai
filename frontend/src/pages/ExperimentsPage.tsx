import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, FlaskConical, GitCompare, Play, RefreshCw, Square } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { Button } from "@/components/ui/Button";
import { Badge, Card, CardContent, CardHeader, CardTitle, EmptyState } from "@/components/ui/Card";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import type { ExperimentVariableMeta, GenerationExperiment } from "@/lib/types";
import { formatTime, truncate } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

const PLATFORM_OPTIONS = [
  { value: "wechat", label: "微信公众号" },
  { value: "zhihu", label: "知乎专栏" },
  { value: "x", label: "X / Twitter" },
  { value: "markdown_blog", label: "Markdown 博客" },
  { value: "generic", label: "通用 Markdown" },
  { value: "local_markdown", label: "本地 Markdown" },
];

const VARIABLE_DEFAULT_A: Record<string, string> = {
  platform: "wechat",
  model: "mock-1",
  angle_prompt: "file",
  model_parameters: '{"temperature": 0.2}',
  author_profile: '{"name": "作者 A"}',
  custom_instruction: "开门见山，给出明确结论与实践建议",
};

const VARIABLE_DEFAULT_B: Record<string, string> = {
  platform: "zhihu",
  model: "mock-2",
  angle_prompt: "db:v1",
  model_parameters: '{"temperature": 0.9}',
  author_profile: '{"name": "作者 B"}',
  custom_instruction: "以深度分析为主，展开技术取舍与适用边界",
};

function pretty(value: unknown): string {
  if (value == null || value === "") return "—";
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

function parseValue(variable: string, raw: string): unknown {
  const text = raw.trim();
  if (variable === "model_parameters" || variable === "author_profile") {
    try {
      const parsed = JSON.parse(text || "{}");
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) return parsed;
    } catch {
      throw new Error(`${variable === "model_parameters" ? "模型参数" : "作者档案"}必须是合法 JSON 对象`);
    }
    throw new Error(`${variable === "model_parameters" ? "模型参数" : "作者档案"}必须是 JSON 对象`);
  }
  if (variable === "angle_prompt") {
    if (text.startsWith("{")) {
      try {
        return JSON.parse(text);
      } catch {
        return text;
      }
    }
    return text;
  }
  return text;
}

const EXPERIMENT_STATUS_TONE: Record<string, "success" | "warning" | "danger" | "muted" | "info"> = {
  SUCCEEDED: "success",
  RUNNING: "warning",
  PENDING: "info",
  PARTIAL: "warning",
  FAILED: "danger",
  CANCELLED: "muted",
};

export function ExperimentsPage() {
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);

  const catalog = useQuery({
    queryKey: ["generation", "catalog"],
    queryFn: api.generationCatalog,
    staleTime: 60_000,
  });
  const meta = useQuery({
    queryKey: ["experiment-meta"],
    queryFn: api.getExperimentMeta,
    staleTime: 60_000,
  });
  const sources = useQuery({
    queryKey: ["sources", { experiments: true, limit: 100 }],
    queryFn: () => api.listSources({ limit: 100 }),
    staleTime: 30_000,
  });
  const experiments = useQuery({
    queryKey: ["generation-experiments"],
    queryFn: () => api.listGenerationExperiments({ limit: 50 }),
    refetchInterval: (query) => {
      const items = (query.state.data as { items: GenerationExperiment[] } | undefined)?.items ?? [];
      const active = items.some((item) => item.status === "PENDING" || item.status === "RUNNING");
      return active ? 3000 : 8000;
    },
  });

  const variables: ExperimentVariableMeta[] = meta.data?.variables ?? [];
  const [name, setName] = useState("");
  const [variable, setVariable] = useState("article_type");
  const [valueA, setValueA] = useState("project_recommendation");
  const [valueB, setValueB] = useState("deep_analysis");
  const [sourceId, setSourceId] = useState("");
  const [manualTitle, setManualTitle] = useState("");
  const [manualText, setManualText] = useState("");
  const [articleType, setArticleType] = useState("project_recommendation");
  const [platform, setPlatform] = useState("wechat");
  const [targetWords, setTargetWords] = useState(1500);
  const [model, setModel] = useState("mock-1");
  const [temperature, setTemperature] = useState(0.4);
  const [maxTokens, setMaxTokens] = useState(8192);
  const [baseAuthor, setBaseAuthor] = useState("Base Author");
  const [customInstruction, setCustomInstruction] = useState("");

  useEffect(() => {
    const defaults = catalog.data?.article_types ?? [];
    if (articleType && defaults.some((item) => item.key === articleType)) return;
    if (defaults.length > 0) setArticleType(catalog.data?.default_article_type || defaults[0].key);
  }, [catalog.data, articleType]);

  const variableMeta = variables.find((item) => item.key === variable);
  const sourceOptions = useMemo(
    () =>
      (sources.data?.items ?? []).filter(
        (item) => item.fetch_status === "FETCHED" || item.fetch_status === "MANUAL_REQUIRED",
      ),
    [sources.data],
  );

  const onVariableChange = (next: string) => {
    setVariable(next);
    const articleTypes = catalog.data?.article_types ?? [];
    if (next === "article_type") {
      setValueA(articleTypes[0]?.key ?? "project_recommendation");
      setValueB(articleTypes[1]?.key ?? "deep_analysis");
    } else {
      setValueA(VARIABLE_DEFAULT_A[next] ?? "");
      setValueB(VARIABLE_DEFAULT_B[next] ?? "");
    }
  };

  const createMutation = useMutation({
    mutationFn: async () => {
      if (!sourceId && manualText.trim().length < 15) {
        throw new Error("请选择一个已抓取 Source，或填写至少 15 字的手动素材");
      }
      if (!valueA.trim() || !valueB.trim()) throw new Error("A/B 两组取值都不能为空");
      let parsedA: unknown;
      let parsedB: unknown;
      try {
        parsedA = parseValue(variable, valueA);
        parsedB = parseValue(variable, valueB);
      } catch (err) {
        throw new Error((err as Error).message);
      }
      const base: Record<string, unknown> = {
        article_type: articleType,
        platform,
        target_words: targetWords,
        model,
        model_parameters: { temperature, max_tokens: maxTokens },
        custom_instruction: customInstruction.trim() || undefined,
        author_profile: baseAuthor.trim() ? { name: baseAuthor.trim() } : { enabled: true },
      };
      if (sourceId) base.source_ids = [sourceId];
      else {
        base.manual_title = manualTitle.trim() || "A/B 手动素材";
        base.manual_text = manualText.trim();
      }
      return api.createGenerationExperiment({
        name: name.trim() || `${variableMeta?.label ?? variable} A/B`,
        variable,
        values: [parsedA, parsedB],
        base,
      });
    },
    onSuccess: (experiment) => {
      queryClient.invalidateQueries({ queryKey: ["generation-experiments"] });
      queryClient.invalidateQueries({ queryKey: ["generation-jobs"] });
      setName("");
      pushToast({
        tone: "success",
        title: "A/B 实验已创建",
        description: `已生成 A/B 两个独立 Run，可在下方进入并对比`,
      });
      void experiment;
    },
    onError: (err) =>
      pushToast({
        tone: "danger",
        title: "创建 A/B 实验失败",
        description: (err as ApiError | Error).message,
      }),
  });

  const cancelMutation = useMutation({
    mutationFn: (id: string) => api.cancelGenerationExperiment(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["generation-experiments"] });
      queryClient.invalidateQueries({ queryKey: ["generation-jobs"] });
      pushToast({ tone: "info", title: "已请求取消 A/B 实验中的活跃 Run" });
    },
    onError: (err) =>
      pushToast({
        tone: "danger",
        title: "取消失败",
        description: (err as ApiError).message,
      }),
  });

  const active = (experiments.data?.items ?? []).some(
    (item) => item.status === "PENDING" || item.status === "RUNNING",
  );

  return (
    <div className="mx-auto max-w-6xl space-y-5 p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-bold text-foreground">
            <FlaskConical size={19} /> A/B 实验
          </h1>
          <p className="mt-0.5 text-xs text-muted">
            固定 Source、Model、Model Parameters、Article Type、Platform、Author Profile，只改变一项配置
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => experiments.refetch()}
            disabled={experiments.isFetching}
          >
            <RefreshCw size={13} /> 刷新
            {active ? <span className="text-[10px] text-muted">（轮询中）</span> : null}
          </Button>
          <Link to="/studio/compare">
            <Button variant="outline" size="sm">
              <GitCompare size={13} /> Run 对比
            </Button>
          </Link>
          <Link to="/studio">
            <Button variant="outline" size="sm">
              <ArrowLeft size={13} /> 返回创作中心
            </Button>
          </Link>
        </div>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>新建 A/B 实验</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-3 md:grid-cols-3">
            <div>
              <label className="mb-1 block text-xs font-medium text-muted">实验名称</label>
              <Input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="例如：文章类型 A/B"
                aria-label="实验名称"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-muted">唯一变量</label>
              <Select
                value={variable}
                onChange={(e) => onVariableChange(e.target.value)}
                aria-label="唯一变量"
              >
                {variables.map((item) => (
                  <option key={item.key} value={item.key}>
                    {item.label}（{item.key}）
                  </option>
                ))}
              </Select>
              <p className="mt-1 text-[10.5px] leading-relaxed text-muted">
                {variableMeta?.description || "只改变该变量，其余配置固定"}
              </p>
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-muted">目标字数（固定）</label>
              <Input
                type="number"
                min={300}
                max={20000}
                value={targetWords}
                onChange={(e) => setTargetWords(Number(e.target.value) || 300)}
                aria-label="目标字数"
              />
            </div>
          </div>

          <div className="grid gap-3 rounded-md border border-border bg-muted-bg/10 p-3 md:grid-cols-2">
            <div className="md:col-span-2">
              <div className="text-xs font-semibold text-foreground">固定配置（Base）</div>
              <p className="mt-0.5 text-[10.5px] text-muted">
                以下字段对 A/B 两个 Run 完全一致；唯一变量对应的字段会在下方单独设置。
              </p>
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-muted">Source（固定）</label>
              <Select
                value={sourceId}
                onChange={(e) => setSourceId(e.target.value)}
                aria-label="固定 Source"
              >
                <option value="">使用手动素材</option>
                {sourceOptions.map((item) => (
                  <option key={item.id} value={item.id}>
                    {truncate(item.title || item.url || item.id, 48)}
                  </option>
                ))}
              </Select>
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-muted">平台（固定）</label>
              <Select
                value={platform}
                onChange={(e) => setPlatform(e.target.value)}
                disabled={variable === "platform"}
                aria-label="固定平台"
              >
                {PLATFORM_OPTIONS.map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </Select>
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-muted">文章类型（固定）</label>
              <Select
                value={articleType}
                onChange={(e) => setArticleType(e.target.value)}
                disabled={variable === "article_type"}
                aria-label="固定文章类型"
              >
                {(catalog.data?.article_types ?? []).map((item) => (
                  <option key={item.key} value={item.key}>
                    {item.label}
                  </option>
                ))}
              </Select>
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-muted">模型（固定）</label>
              <Input
                value={model}
                onChange={(e) => setModel(e.target.value)}
                disabled={variable === "model"}
                aria-label="固定模型"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-muted">Temperature（固定）</label>
              <Input
                type="number"
                step="0.1"
                min={0}
                max={2}
                value={temperature}
                onChange={(e) => setTemperature(Number(e.target.value))}
                disabled={variable === "model_parameters"}
                aria-label="固定 Temperature"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-muted">Max Tokens（固定）</label>
              <Input
                type="number"
                min={1}
                max={32768}
                value={maxTokens}
                onChange={(e) => setMaxTokens(Number(e.target.value) || 8192)}
                disabled={variable === "model_parameters"}
                aria-label="固定 Max Tokens"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-muted">Author Profile 名称（固定）</label>
              <Input
                value={baseAuthor}
                onChange={(e) => setBaseAuthor(e.target.value)}
                disabled={variable === "author_profile"}
                aria-label="固定作者档案"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-muted">固定创作要求</label>
              <Input
                value={customInstruction}
                onChange={(e) => setCustomInstruction(e.target.value)}
                disabled={variable === "custom_instruction"}
                aria-label="固定创作要求"
              />
            </div>
            {!sourceId ? (
              <div className="md:col-span-2">
                <label className="mb-1 block text-xs font-medium text-muted">
                  手动素材（固定，Source 留空时使用）
                </label>
                <div className="mb-1.5">
                  <Input
                    value={manualTitle}
                    onChange={(e) => setManualTitle(e.target.value)}
                    placeholder="素材标题（可选）"
                    aria-label="手动素材标题"
                  />
                </div>
                <Textarea
                  value={manualText}
                  onChange={(e) => setManualText(e.target.value)}
                  placeholder="贴入同一份素材；A/B 两个 Run 共享这份 Source"
                  className="min-h-24"
                  aria-label="固定手动素材"
                />
              </div>
            ) : null}
          </div>

          <div className="grid gap-3 md:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-medium text-muted">
                A 取值（{variableMeta?.label ?? variable}）
              </label>
              {variable === "article_type" ? (
                <Select value={valueA} onChange={(e) => setValueA(e.target.value)} aria-label="A 取值">
                  {(catalog.data?.article_types ?? []).map((item) => (
                    <option key={item.key} value={item.key}>
                      {item.label}
                    </option>
                  ))}
                </Select>
              ) : variable === "platform" ? (
                <Select value={valueA} onChange={(e) => setValueA(e.target.value)} aria-label="A 取值">
                  {PLATFORM_OPTIONS.map((item) => (
                    <option key={item.value} value={item.value}>
                      {item.label}
                    </option>
                  ))}
                </Select>
              ) : (
                <Textarea
                  value={valueA}
                  onChange={(e) => setValueA(e.target.value)}
                  className="min-h-20 font-mono text-[11px]"
                  aria-label="A 取值"
                />
              )}
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-muted">
                B 取值（{variableMeta?.label ?? variable}）
              </label>
              {variable === "article_type" ? (
                <Select value={valueB} onChange={(e) => setValueB(e.target.value)} aria-label="B 取值">
                  {(catalog.data?.article_types ?? []).map((item) => (
                    <option key={item.key} value={item.key}>
                      {item.label}
                    </option>
                  ))}
                </Select>
              ) : variable === "platform" ? (
                <Select value={valueB} onChange={(e) => setValueB(e.target.value)} aria-label="B 取值">
                  {PLATFORM_OPTIONS.map((item) => (
                    <option key={item.value} value={item.value}>
                      {item.label}
                    </option>
                  ))}
                </Select>
              ) : (
                <Textarea
                  value={valueB}
                  onChange={(e) => setValueB(e.target.value)}
                  className="min-h-20 font-mono text-[11px]"
                  aria-label="B 取值"
                />
              )}
            </div>
            {variable === "angle_prompt" ? (
              <p className="text-[10.5px] text-muted md:col-span-2">
                支持 Prompt 版本号（如 file、db:v1、db:v2）或直接填入完整模板内容；两个版本的渲染 Prompt 会记录在各自 Run Trace 中。
              </p>
            ) : null}
            {variable === "model_parameters" || variable === "author_profile" ? (
              <p className="text-[10.5px] text-muted md:col-span-2">
                请填写 JSON 对象。{variable === "model_parameters" ? "支持 temperature / max_tokens / disable_thinking" : "会覆盖固定 Base Author Profile 中同名字段"}。
              </p>
            ) : null}
          </div>

          <div className="flex items-center justify-between gap-3">
            <p className="text-[10.5px] text-muted">
              创建后会同时启动 A/B 两个独立 Run，可用「Run 对比」查看质量指标与逐段 Diff。
            </p>
            <Button
              size="sm"
              onClick={() => createMutation.mutate()}
              disabled={createMutation.isPending}
            >
              <Play size={13} /> {createMutation.isPending ? "创建中…" : "创建并运行 A/B"}
            </Button>
          </div>
        </CardContent>
      </Card>

      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-foreground">
            A/B 实验记录（{experiments.data?.total ?? 0}）
          </h2>
          {experiments.isFetching ? <span className="text-[10.5px] text-muted">同步中…</span> : null}
        </div>
        {experiments.isLoading ? (
          <div className="text-xs text-muted">加载中…</div>
        ) : (experiments.data?.items ?? []).length === 0 ? (
          <Card>
            <CardContent className="py-8">
              <EmptyState
                title="还没有 A/B 实验"
                hint="在上方固定 Source 与模型配置，选择唯一变量后创建两个可对比的 Run。"
              />
            </CardContent>
          </Card>
        ) : (
          (experiments.data?.items ?? []).map((experiment) => (
            <ExperimentCard
              key={experiment.id}
              experiment={experiment}
              onCancel={() => cancelMutation.mutate(experiment.id)}
              canceling={cancelMutation.isPending}
            />
          ))
        )}
      </div>
    </div>
  );
}

function ExperimentCard({
  experiment,
  onCancel,
  canceling,
}: {
  experiment: GenerationExperiment;
  onCancel: () => void;
  canceling: boolean;
}) {
  const arms = experiment.arms ?? [];
  const canCompare = arms.length === 2 && arms.every((arm) => arm.job_id);
  const active = experiment.status === "PENDING" || experiment.status === "RUNNING";
  const compareLink = canCompare
    ? `/studio/compare?left=${encodeURIComponent(arms[0].job_id)}&right=${encodeURIComponent(arms[1].job_id)}`
    : "";
  return (
    <Card>
      <CardHeader className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <CardTitle className="flex flex-wrap items-center gap-1.5">
            <span>{experiment.name}</span>
            <Badge tone={EXPERIMENT_STATUS_TONE[experiment.status] ?? "muted"}>
              {experiment.status}
            </Badge>
            <Badge tone="info">{experiment.variable}</Badge>
          </CardTitle>
          <div className="mt-1 text-[10.5px] text-muted">
            {experiment.id.slice(0, 12)} · {formatTime(experiment.created_at)} · 固定模型{" "}
            {experiment.fixed_fields?.model || "—"} · 固定平台{" "}
            {experiment.fixed_fields?.platform || "—"}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {compareLink ? (
            <Link to={compareLink}>
              <Button variant="outline" size="sm">
                <GitCompare size={13} /> 对比 A / B
              </Button>
            </Link>
          ) : null}
          {active ? (
            <Button variant="outline" size="sm" disabled={canceling} onClick={onCancel}>
              <Square size={12} /> 取消
            </Button>
          ) : null}
        </div>
      </CardHeader>
      <CardContent className="space-y-2 text-xs">
        {experiment.error_message ? (
          <div className="rounded border border-danger/30 bg-danger-bg/30 p-2 text-danger">
            {experiment.error_message}
          </div>
        ) : null}
        <div className="grid gap-2 md:grid-cols-2">
          {arms.map((arm) => (
            <div key={arm.label} className="rounded-md border border-border bg-muted-bg/10 p-2.5">
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge tone="info">组 {arm.label}</Badge>
                <Badge
                  tone={
                    arm.job_status === "SUCCEEDED" || arm.status === "SUCCEEDED"
                      ? "success"
                      : arm.status === "FAILED" || arm.job_status === "FAILED"
                        ? "danger"
                        : "warning"
                  }
                >
                  {arm.job_status || arm.status || "—"}
                </Badge>
                {arm.quality_status ? (
                  <Badge tone={arm.quality_status === "PASSED" ? "success" : arm.quality_status === "BLOCKED" ? "danger" : "warning"}>
                    质量 {arm.quality_status}
                  </Badge>
                ) : null}
                {arm.job_id ? (
                  <Link
                    to={`/studio/runs/${arm.job_id}`}
                    className="ml-auto text-[10.5px] text-primary hover:underline"
                  >
                    打开 Run Trace →
                  </Link>
                ) : null}
              </div>
              <div className="mt-1 text-[11px] text-foreground">
                取值：<span className="font-mono">{truncate(pretty(arm.value), 160)}</span>
              </div>
              {arm.title ? (
                <div className="mt-0.5 text-[11px] text-muted">
                  标题：{arm.title}
                  {arm.word_count != null ? ` · ${arm.word_count} 字` : ""}
                </div>
              ) : null}
              {arm.error_message ? (
                <div className="mt-1 text-[10.5px] text-danger">
                  {arm.error_code}: {arm.error_message}
                </div>
              ) : null}
            </div>
          ))}
        </div>
        <details className="text-[10.5px] text-muted">
          <summary className="cursor-pointer">固定 Base 配置</summary>
          <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap rounded bg-muted-bg/30 p-2">
            {pretty(experiment.fixed_fields)}
          </pre>
        </details>
      </CardContent>
    </Card>
  );
}
