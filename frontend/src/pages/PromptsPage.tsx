import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Beaker,
  CheckCircle2,
  Diff,
  FileCode2,
  History,
  PlayCircle,
  RotateCcw,
  Save,
  Search,
  Variable,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { PromptCodeEditor } from "@/components/prompts/PromptCodeEditor";
import { Button } from "@/components/ui/Button";
import {
  Badge,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  Spinner,
} from "@/components/ui/Card";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import type {
  PromptCallRecord,
  PromptCatalogItem,
  PromptRunStage,
  PromptTestResult,
} from "@/lib/types";
import { cn } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

type StudioTab = "prompt" | "variables" | "versions" | "test" | "runs";

const TABS: Array<{ key: StudioTab; label: string; icon: typeof FileCode2 }> = [
  { key: "prompt", label: "模板与预览", icon: FileCode2 },
  { key: "variables", label: "变量定义", icon: Variable },
  { key: "versions", label: "版本与 Diff", icon: History },
  { key: "test", label: "模板测试", icon: Beaker },
  { key: "runs", label: "Run 还原", icon: PlayCircle },
];

function parseVariables(text: string): { value: Record<string, unknown>; error: string } {
  try {
    const parsed = JSON.parse(text || "{}");
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return { value: {}, error: "变量必须是 JSON 对象" };
    }
    return { value: parsed as Record<string, unknown>, error: "" };
  } catch (err) {
    return { value: {}, error: err instanceof Error ? err.message : "JSON 解析失败" };
  }
}

function errorText(error: unknown, fallback = "请求失败"): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return fallback;
}

function pretty(value: unknown): string {
  try {
    return JSON.stringify(value ?? {}, null, 2);
  } catch {
    return String(value ?? "");
  }
}

function PromptMeta({ current }: { current: PromptCatalogItem }) {
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
      <Badge tone="info">{current.key}</Badge>
      <span>实际生效 {current.effective_version || current.version}</span>
      <span className="font-mono text-[10.5px]">
        {(current.content_hash || "").slice(0, 8)}
      </span>
      <Badge tone={current.source === "db" ? "warning" : "muted"}>
        {current.template_source || current.source || "file"}
      </Badge>
      {current.has_override ? <Badge tone="muted">DB 覆盖</Badge> : null}
      {current.is_user_modified ? <Badge tone="muted">用户修改</Badge> : null}
    </div>
  );
}

function CallCard({ call }: { call: PromptCallRecord }) {
  return (
    <div className="space-y-2 rounded-lg border border-border bg-white p-3">
      <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted">
        <Badge tone="info">{call.prompt_id || call.prompt_key}</Badge>
        <span>版本 {call.prompt_version}</span>
        <span className="font-mono">{call.prompt_hash?.slice(0, 8)}</span>
        <span>模板来源 {call.template_source || "—"}</span>
        <span>模型 {call.model || "—"}</span>
        <span>{call.provider || "—"}</span>
        {call.redacted ? <Badge tone="muted">已脱敏</Badge> : null}
        {call.error ? <Badge tone="danger">错误</Badge> : null}
      </div>
      <div className="grid gap-2 text-[11.5px] sm:grid-cols-2">
        <div className="rounded bg-slate-50 p-2">
          <div className="font-medium">模型参数</div>
          <pre className="mt-1 overflow-auto whitespace-pre-wrap break-all text-[11px]">
            {pretty(call.model_parameters)}
          </pre>
          <div className="mt-1 text-muted">
            tokens {call.input_tokens ?? "—"} / {call.output_tokens ?? "—"} · 延迟{" "}
            {call.latency_ms ?? "—"} ms
          </div>
        </div>
        <div className="rounded bg-slate-50 p-2">
          <div className="font-medium">变量快照</div>
          <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap break-all text-[11px]">
            {pretty(call.variables_snapshot)}
          </pre>
          {call.missing_variables?.length ? (
            <div className="mt-1 text-warning">
              缺失变量：{call.missing_variables.join("、")}
            </div>
          ) : null}
        </div>
      </div>
      <details className="text-[11.5px]">
        <summary className="cursor-pointer font-medium">原始模板</summary>
        <pre className="mt-1 max-h-64 overflow-auto whitespace-pre-wrap break-all rounded bg-slate-50 p-2 text-[11px]">
          {call.template_content || "（无模板记录）"}
        </pre>
      </details>
      <details className="text-[11.5px]" open>
        <summary className="cursor-pointer font-medium">最终渲染 Prompt</summary>
        <pre className="mt-1 max-h-64 overflow-auto whitespace-pre-wrap break-all rounded bg-slate-50 p-2 text-[11px]">
          {call.rendered_prompt || "（无渲染记录）"}
        </pre>
      </details>
      <details className="text-[11.5px]">
        <summary className="cursor-pointer font-medium">
          原始模型输出{call.error ? " / 错误" : ""}
        </summary>
        <pre className="mt-1 max-h-64 overflow-auto whitespace-pre-wrap break-all rounded bg-slate-50 p-2 text-[11px]">
          {call.error || call.raw_output || "（无输出）"}
        </pre>
      </details>
    </div>
  );
}

/** Prompt Studio：管理 gen_* 模板、变量、版本、测试与 Run 执行还原。 */
export function PromptsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);

  const [keyword, setKeyword] = useState("");
  const [stageFilter, setStageFilter] = useState("");
  const [tab, setTab] = useState<StudioTab>("prompt");
  const [note, setNote] = useState("");
  const [draft, setDraft] = useState("");
  const [revision, setRevision] = useState(0);
  const [variablesText, setVariablesText] = useState("{}");
  const [useDraft, setUseDraft] = useState(false);
  const [preview, setPreview] = useState<{
    rendered: string | null;
    missing_variables: string[];
    extra_variables: string[];
    error: string;
    template_content: string;
  } | null>(null);
  const [renderError, setRenderError] = useState("");
  const [temperature, setTemperature] = useState("0.4");
  const [maxTokens, setMaxTokens] = useState("4096");
  const [testResult, setTestResult] = useState<PromptTestResult | null>(null);
  const [testError, setTestError] = useState("");
  const [fromVersion, setFromVersion] = useState("file");
  const [toVersion, setToVersion] = useState("");
  const [diffError, setDiffError] = useState("");
  const [runJobId, setRunJobId] = useState(searchParams.get("job") || "");
  const [runJobInput, setRunJobInput] = useState(searchParams.get("job") || "");
  const [runStageKey, setRunStageKey] = useState("");
  const [runError, setRunError] = useState("");

  const listQuery = useQuery({
    queryKey: ["prompts", stageFilter],
    queryFn: () => api.listPrompts(stageFilter || undefined),
  });

  const items = listQuery.data?.items ?? [];
  const selectedKey = searchParams.get("key") || items[0]?.key || "";

  const filtered = useMemo(() => {
    const q = keyword.trim().toLowerCase();
    if (!q) return items;
    return items.filter(
      (item) =>
        item.key.toLowerCase().includes(q) ||
        (item.name || "").toLowerCase().includes(q),
    );
  }, [items, keyword]);

  const stages = useMemo(() => {
    if (listQuery.data?.stages?.length) return listQuery.data.stages;
    const map = new Map<string, { key: string; label: string; order: number; count: number }>();
    for (const item of listQuery.data?.items ?? []) {
      const key = item.stage_key || "other";
      const existing = map.get(key);
      if (existing) existing.count += 1;
      else
        map.set(key, {
          key,
          label: item.stage_label || key,
          order: item.stage_order ?? 99,
          count: 1,
        });
    }
    return Array.from(map.values()).sort((a, b) => a.order - b.order);
  }, [listQuery.data]);

  const promptQuery = useQuery({
    queryKey: ["prompt", selectedKey],
    queryFn: () => api.getPrompt(selectedKey),
    enabled: Boolean(selectedKey),
  });

  useEffect(() => {
    if (!promptQuery.data) return;
    if (promptQuery.data.key !== selectedKey) return;
    setDraft(promptQuery.data.content);
    setNote("");
    setRevision((v) => v + 1);
    setVariablesText(pretty(promptQuery.data.sample_variables ?? {}));
    setPreview(null);
    setTestResult(null);
    setRenderError("");
    setTestError("");
  }, [promptQuery.data, selectedKey]);

  const versionsQuery = useQuery({
    queryKey: ["prompt-versions", selectedKey],
    queryFn: () => api.listPromptVersions(selectedKey),
    enabled: Boolean(selectedKey),
  });

  useEffect(() => {
    if (!versionsQuery.data) return;
    setToVersion(versionsQuery.data.effective_version || versionsQuery.data.active_version);
    const versions = versionsQuery.data.versions ?? [];
    if (!versions.some((item) => item.version === fromVersion)) {
      setFromVersion(versions[0]?.version ?? "file");
    }
  }, [versionsQuery.data, fromVersion]);

  const parsedVariables = useMemo(() => parseVariables(variablesText), [variablesText]);

  const saveMutation = useMutation({
    mutationFn: () => api.updatePrompt(selectedKey, draft, note.trim() || undefined),
    onSuccess: (saved) => {
      queryClient.invalidateQueries({ queryKey: ["prompts"] });
      queryClient.invalidateQueries({ queryKey: ["prompt-versions", selectedKey] });
      queryClient.setQueryData(["prompt", selectedKey], saved);
      setDraft(saved.content);
      setNote("");
      setRevision((v) => v + 1);
      pushToast({
        tone: "success",
        title: "Prompt 已保存",
        description: `${saved.key} 版本 ${saved.effective_version || saved.version}（${(saved.content_hash || "").slice(0, 8)}）`,
      });
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "保存失败", description: errorText(err) }),
  });

  const renderMutation = useMutation({
    mutationFn: () => {
      if (parsedVariables.error) throw new Error(`变量 JSON 错误：${parsedVariables.error}`);
      return api.renderPrompt(selectedKey, {
        variables: parsedVariables.value,
        content: useDraft && dirty ? draft : undefined,
      });
    },
    onSuccess: (result) => {
      setRenderError("");
      setPreview(result);
    },
    onError: (err) => setRenderError(errorText(err, "渲染失败")),
  });

  const testMutation = useMutation({
    mutationFn: () => {
      if (parsedVariables.error) throw new Error(`变量 JSON 错误：${parsedVariables.error}`);
      const temp = Number(temperature);
      const tokens = Number(maxTokens);
      if (Number.isNaN(temp)) throw new Error("temperature 必须是数字");
      if (!Number.isInteger(tokens) || tokens <= 0) throw new Error("max_tokens 必须是正整数");
      return api.testPrompt(selectedKey, {
        variables: parsedVariables.value,
        content: useDraft && dirty ? draft : undefined,
        temperature: temp,
        max_tokens: tokens,
      });
    },
    onSuccess: (result) => {
      setTestError("");
      setTestResult(result);
      queryClient.invalidateQueries({ queryKey: ["prompt-test-runs"] });
    },
    onError: (err) => setTestError(errorText(err, "模板测试失败")),
  });

  const testRunsQuery = useQuery({
    queryKey: ["prompt-test-runs", selectedKey],
    queryFn: () => api.listPromptTestRuns(selectedKey),
    enabled: tab === "test" && Boolean(selectedKey),
  });

  const diffQuery = useQuery({
    queryKey: ["prompt-diff", selectedKey, fromVersion, toVersion],
    queryFn: () => api.diffPrompt(selectedKey, fromVersion || undefined, toVersion || undefined),
    enabled: Boolean(selectedKey && toVersion && tab === "versions"),
  });

  useEffect(() => {
    if (diffQuery.error) setDiffError(errorText(diffQuery.error));
    else setDiffError("");
  }, [diffQuery.error]);

  const publishMutation = useMutation({
    mutationFn: (version: string) => api.publishPrompt(selectedKey, version),
    onSuccess: (saved) => {
      queryClient.invalidateQueries({ queryKey: ["prompts"] });
      queryClient.invalidateQueries({ queryKey: ["prompt", selectedKey] });
      queryClient.invalidateQueries({ queryKey: ["prompt-versions", selectedKey] });
      setDraft(saved.content);
      setRevision((v) => v + 1);
      pushToast({ tone: "success", title: "版本已发布", description: `生效 ${saved.effective_version}` });
    },
    onError: (err) => pushToast({ tone: "danger", title: "发布失败", description: errorText(err) }),
  });

  const rollbackMutation = useMutation({
    mutationFn: (version: string) => api.rollbackPrompt(selectedKey, version),
    onSuccess: (saved) => {
      queryClient.invalidateQueries({ queryKey: ["prompts"] });
      queryClient.invalidateQueries({ queryKey: ["prompt", selectedKey] });
      queryClient.invalidateQueries({ queryKey: ["prompt-versions", selectedKey] });
      setDraft(saved.content);
      setRevision((v) => v + 1);
      pushToast({ tone: "success", title: "已回滚", description: `生效 ${saved.effective_version}` });
    },
    onError: (err) => pushToast({ tone: "danger", title: "回滚失败", description: errorText(err) }),
  });

  const runReplayQuery = useQuery({
    queryKey: ["prompt-run-replay", runJobId],
    queryFn: () => api.getPromptRunReplay(runJobId),
    enabled: Boolean(runJobId),
    retry: false,
  });

  useEffect(() => {
    if (runReplayQuery.error) setRunError(errorText(runReplayQuery.error, "加载 Run 失败"));
    else setRunError("");
  }, [runReplayQuery.error]);

  const replayStages = runReplayQuery.data?.stages ?? [];
  const selectedStage: PromptRunStage | undefined =
    replayStages.find((stage) => stage.stage_key === runStageKey) ?? replayStages[0];

  const current = promptQuery.data;
  const dirty = Boolean(current && draft !== current.content);
  const loading = listQuery.isLoading || (Boolean(selectedKey) && promptQuery.isLoading);

  const selectPrompt = (key: string) => {
    const next: Record<string, string> = { key };
    if (runJobId) next.job = runJobId;
    setSearchParams(next, { replace: true });
  };

  return (
    <div className="flex h-full min-h-0 flex-col gap-3 p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-xl font-bold text-foreground">Prompt 管理 · Prompt Studio</h1>
          <p className="mt-0.5 text-xs text-muted">
            按 Pipeline 阶段筛选、编辑模板、查看变量定义与预览、管理版本/发布/回滚/Diff、独立测试模型，并还原任意 Run 的模板、变量、模型参数与输出。
          </p>
        </div>
        {current ? <PromptMeta current={current} /> : null}
      </div>

      <div className="flex min-h-0 flex-1 gap-4">
        {/* 模板列表 */}
        <Card className="flex w-72 shrink-0 flex-col overflow-hidden">
          <CardHeader className="space-y-2">
            <CardTitle>模板列表（{items.length}）</CardTitle>
            <div className="relative">
              <Search
                size={13}
                className="pointer-events-none absolute top-1/2 left-2 -translate-y-1/2 text-muted"
              />
              <Input
                className="h-8 pl-7 text-xs"
                placeholder="搜索 gen_* 模板"
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
                aria-label="搜索 Prompt 模板"
              />
            </div>
            <Select
              value={stageFilter}
              onChange={(e) => setStageFilter(e.target.value)}
              aria-label="按 Pipeline 阶段筛选"
            >
              <option value="">全部 Pipeline 阶段</option>
              {stages.map((stage) => (
                <option key={stage.key} value={stage.key}>
                  {stage.label}（{stage.count}）
                </option>
              ))}
            </Select>
          </CardHeader>
          <CardContent className="min-h-0 flex-1 overflow-y-auto p-1.5">
            {listQuery.isLoading ? (
              <div className="flex items-center gap-2 p-3 text-xs text-muted">
                <Spinner /> 加载中…
              </div>
            ) : filtered.length === 0 ? (
              <div className="p-4 text-center text-xs text-muted">没有匹配的模板</div>
            ) : (
              <div className="space-y-0.5">
                {filtered.map((item) => {
                  const active = item.key === selectedKey;
                  return (
                    <button
                      key={item.key}
                      type="button"
                      onClick={() => selectPrompt(item.key)}
                      className={cn(
                        "block w-full cursor-pointer rounded-md px-2.5 py-2 text-left text-xs transition-colors",
                        active
                          ? "bg-primary/[0.07] text-primary"
                          : "text-foreground hover:bg-muted-bg/70",
                      )}
                    >
                      <div className="truncate font-mono text-[11.5px] font-medium">{item.key}</div>
                      <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[10.5px] text-muted">
                        <span>{item.name || ""}</span>
                        <span>{item.effective_version || item.version}</span>
                        <span className="font-mono">
                          {(item.content_hash || "").slice(0, 8)}
                        </span>
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </CardContent>
        </Card>

        {/* 详情 */}
        <Card className="flex min-w-0 flex-1 flex-col overflow-hidden">
          <CardHeader className="flex flex-wrap items-center justify-between gap-2">
            <CardTitle className="font-mono text-[13px]">{selectedKey || "Prompt 模板"}</CardTitle>
            <div className="flex flex-wrap items-center gap-2">
              <Input
                className="h-8 w-44 text-xs"
                placeholder="保存说明（可选）"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                aria-label="Prompt 保存说明"
              />
              <Button
                variant="outline"
                size="sm"
                disabled={!current || !dirty}
                onClick={() => {
                  if (!current) return;
                  setDraft(current.content);
                  setRevision((v) => v + 1);
                }}
              >
                <RotateCcw size={12} /> 还原
              </Button>
              <Button
                size="sm"
                disabled={!current || !dirty || !draft.trim() || saveMutation.isPending}
                onClick={() => saveMutation.mutate()}
              >
                {saveMutation.isPending ? (
                  <Spinner className="h-3.5 w-3.5 border-white border-t-transparent" />
                ) : (
                  <Save size={12} />
                )}
                保存
              </Button>
            </div>
          </CardHeader>

          <div className="flex flex-wrap gap-1 border-b border-border px-4 pb-2">
            {TABS.map(({ key, label, icon: Icon }) => (
              <button
                key={key}
                type="button"
                onClick={() => setTab(key)}
                className={cn(
                  "flex cursor-pointer items-center gap-1 rounded-md px-2.5 py-1.5 text-[12px] transition-colors",
                  tab === key
                    ? "bg-primary text-primary-fg"
                    : "text-muted hover:bg-muted-bg hover:text-foreground",
                )}
              >
                <Icon className="h-3.5 w-3.5" />
                {label}
              </button>
            ))}
          </div>

          <CardContent className="min-h-0 flex-1 overflow-y-auto">
            {loading ? (
              <div className="flex h-40 items-center justify-center">
                <Spinner />
              </div>
            ) : !selectedKey ? (
              <EmptyState title="暂无 gen_* Prompt 模板" />
            ) : promptQuery.isError ? (
              <div className="p-6 text-center text-xs text-danger">
                {errorText(promptQuery.error, "加载失败")}
              </div>
            ) : current ? (
              <>
                {tab === "prompt" && (
                  <div className="flex min-h-[420px] flex-col gap-2">
                    {dirty ? (
                      <div className="text-[11px] text-warning">有未保存的修改</div>
                    ) : (
                      <div className="flex items-center gap-1 text-[11px] text-success">
                        <CheckCircle2 size={12} /> 已与数据库版本一致
                      </div>
                    )}
                    <div className="min-h-[280px] flex-1">
                      <PromptCodeEditor
                        value={draft}
                        onChange={setDraft}
                        documentKey={selectedKey}
                        revision={revision}
                        ariaLabel={`${selectedKey} Prompt 编辑器`}
                      />
                    </div>
                    <div className="flex flex-wrap items-center gap-2 rounded-md bg-slate-50 p-2 text-[11.5px]">
                      <label className="flex items-center gap-1.5">
                        <input
                          type="checkbox"
                          checked={useDraft}
                          onChange={(e) => setUseDraft(e.target.checked)}
                        />
                        使用当前草稿渲染
                      </label>
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={renderMutation.isPending}
                        onClick={() => renderMutation.mutate()}
                      >
                        {renderMutation.isPending ? "渲染中…" : "只渲染（不调用模型）"}
                      </Button>
                      <span className="text-muted">
                        变量在「变量定义」标签中编辑；渲染不会产生模型费用。
                      </span>
                    </div>
                    {renderError && <div className="text-[12px] text-danger">{renderError}</div>}
                    {preview && (
                      <div className="space-y-1 rounded-md border border-border p-2 text-[11.5px]">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-medium">渲染结果</span>
                          <Badge tone={preview.error ? "danger" : "success"}>
                            {preview.error ? "存在错误" : "渲染成功"}
                          </Badge>
                          {preview.missing_variables.length > 0 && (
                            <span className="text-warning">
                              缺失变量：{preview.missing_variables.join("、")}
                            </span>
                          )}
                          {preview.extra_variables.length > 0 && (
                            <span className="text-muted">
                              多余变量：{preview.extra_variables.join("、")}
                            </span>
                          )}
                        </div>
                        {preview.error && (
                          <div className="text-danger">{preview.error}</div>
                        )}
                        <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-all rounded bg-slate-50 p-2 text-[11px]">
                          {preview.rendered || "（无渲染结果）"}
                        </pre>
                      </div>
                    )}
                  </div>
                )}

                {tab === "variables" && (
                  <div className="grid gap-3 lg:grid-cols-[1fr_1fr]">
                    <div className="space-y-2">
                      <div className="text-[12px] font-medium">
                        模板变量定义（{current.variables?.length ?? 0} 个）
                      </div>
                      <div className="space-y-1.5">
                        {(current.variable_definitions ?? []).map((def) => (
                          <div
                            key={def.name}
                            className="rounded-md border border-border p-2 text-[11.5px]"
                          >
                            <div className="flex flex-wrap items-center gap-1.5">
                              <code className="font-mono text-[11px] text-primary">
                                {`{{ ${def.name} }}`}
                              </code>
                              <span className="font-medium">{def.label}</span>
                              <Badge tone={def.required ? "warning" : "muted"}>
                                {def.required ? "必填" : "可选"}
                              </Badge>
                            </div>
                            <div className="mt-1 text-muted">{def.description}</div>
                          </div>
                        ))}
                      </div>
                    </div>
                    <div className="space-y-2">
                      <div className="flex items-center justify-between">
                        <span className="text-[12px] font-medium">变量 JSON（可手动调整）</span>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() =>
                            setVariablesText(pretty(current.sample_variables ?? {}))
                          }
                        >
                          填入示例变量
                        </Button>
                      </div>
                      <Textarea
                        className="min-h-72 font-mono text-[12px]"
                        value={variablesText}
                        onChange={(e) => setVariablesText(e.target.value)}
                        aria-label="Prompt 变量 JSON"
                      />
                      {parsedVariables.error && (
                        <div className="text-[12px] text-danger">
                          JSON 错误：{parsedVariables.error}
                        </div>
                      )}
                      <div className="text-[11px] text-muted">
                        变量只用于预览/测试；真实生成时由各阶段写入，并记录在 Run 调用快照中。
                      </div>
                    </div>
                  </div>
                )}

                {tab === "versions" && (
                  <div className="grid gap-3 lg:grid-cols-[1fr_1fr]">
                    <div className="space-y-2">
                      <div className="text-[12px] font-medium">
                        版本历史（生效：{versionsQuery.data?.effective_version ?? current.effective_version}）
                      </div>
                      {versionsQuery.isLoading ? (
                        <Spinner />
                      ) : (
                        <div className="space-y-1.5">
                          {(versionsQuery.data?.versions ?? []).map((version) => (
                            <div
                              key={version.version}
                              className="rounded-md border border-border p-2 text-[11.5px]"
                            >
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="font-mono font-medium">{version.version}</span>
                                {version.active ? (
                                  <Badge tone="success">当前生效</Badge>
                                ) : null}
                                <Badge tone="muted">{version.source}</Badge>
                                <span className="font-mono text-[10.5px] text-muted">
                                  {version.content_hash?.slice(0, 8)}
                                </span>
                                <span className="text-muted">{version.created_at || ""}</span>
                              </div>
                              {version.note && (
                                <div className="mt-1 text-muted">{version.note}</div>
                              )}
                              {!version.active && (
                                <div className="mt-1.5 flex flex-wrap gap-1.5">
                                  <Button
                                    size="sm"
                                    variant="outline"
                                    disabled={publishMutation.isPending}
                                    onClick={() => publishMutation.mutate(version.version)}
                                  >
                                    发布为此版本
                                  </Button>
                                  <Button
                                    size="sm"
                                    variant="outline"
                                    disabled={rollbackMutation.isPending}
                                    onClick={() => rollbackMutation.mutate(version.version)}
                                  >
                                    回滚到此版本
                                  </Button>
                                </div>
                              )}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>

                    <div className="space-y-2">
                      <div className="flex items-center gap-1.5 text-[12px] font-medium">
                        <Diff className="h-3.5 w-3.5" /> Prompt Diff
                      </div>
                      <div className="grid grid-cols-2 gap-2">
                        <label className="text-[11px]">
                          <div className="mb-1 text-muted">旧版本</div>
                          <Select
                            value={fromVersion}
                            onChange={(e) => setFromVersion(e.target.value)}
                          >
                            {(versionsQuery.data?.versions ?? []).map((version) => (
                              <option key={version.version} value={version.version}>
                                {version.version}
                              </option>
                            ))}
                          </Select>
                        </label>
                        <label className="text-[11px]">
                          <div className="mb-1 text-muted">新版本</div>
                          <Select
                            value={toVersion}
                            onChange={(e) => setToVersion(e.target.value)}
                          >
                            {(versionsQuery.data?.versions ?? []).map((version) => (
                              <option key={version.version} value={version.version}>
                                {version.version}
                              </option>
                            ))}
                          </Select>
                        </label>
                      </div>
                      {diffError && <div className="text-[12px] text-danger">{diffError}</div>}
                      {diffQuery.isLoading ? (
                        <Spinner />
                      ) : diffQuery.data ? (
                        <div className="rounded-md border border-border p-2 text-[11.5px]">
                          <div className="mb-1 text-muted">
                            {diffQuery.data.identical
                              ? "两个版本内容一致"
                              : `${diffQuery.data.from_version} → ${diffQuery.data.to_version}`}
                          </div>
                          <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-all rounded bg-slate-50 p-2 text-[11px]">
                            {diffQuery.data.diff || "（无差异）"}
                          </pre>
                        </div>
                      ) : null}
                    </div>
                  </div>
                )}

                {tab === "test" && (
                  <div className="space-y-3">
                    <div className="grid gap-2 rounded-md bg-slate-50 p-2 sm:grid-cols-[1fr_1fr_auto]">
                      <label className="text-[11.5px]">
                        <div className="mb-1 text-muted">temperature</div>
                        <Input
                          className="h-8 text-xs"
                          value={temperature}
                          onChange={(e) => setTemperature(e.target.value)}
                        />
                      </label>
                      <label className="text-[11.5px]">
                        <div className="mb-1 text-muted">max_tokens</div>
                        <Input
                          className="h-8 text-xs"
                          value={maxTokens}
                          onChange={(e) => setMaxTokens(e.target.value)}
                        />
                      </label>
                      <div className="flex items-end">
                        <Button
                          size="sm"
                          disabled={
                            testMutation.isPending ||
                            Boolean(parsedVariables.error)
                          }
                          onClick={() => testMutation.mutate()}
                        >
                          <Beaker className="h-3.5 w-3.5" />
                          {testMutation.isPending ? "调用模型测试中…" : "调用模型测试"}
                        </Button>
                      </div>
                    </div>
                    <div className="text-[11px] text-muted">
                      测试会独立调用当前生效模型并记录 prompt_id、版本、哈希、模板、变量、模型参数、tokens、延迟与脱敏输出；不写入文章。
                    </div>
                    {testError && <div className="text-[12px] text-danger">{testError}</div>}
                    <details className="rounded-md border border-border p-2 text-[11.5px]">
                      <summary className="cursor-pointer font-medium">
                        最近测试任务（{testRunsQuery.data?.total ?? 0}）
                      </summary>
                      <div className="mt-2 space-y-1.5">
                        {(testRunsQuery.data?.items ?? []).map((run) => (
                          <button
                            key={run.id}
                            type="button"
                            onClick={() => setTestResult(run)}
                            className="block w-full cursor-pointer rounded border border-border p-1.5 text-left hover:border-primary/40"
                          >
                            <div className="flex flex-wrap items-center gap-1.5 text-[10.5px] text-muted">
                              <span className="font-mono">{run.prompt_version}</span>
                              <span>{run.model || "—"}</span>
                              <span>
                                tokens {run.input_tokens ?? "—"} / {run.output_tokens ?? "—"}
                              </span>
                              <span>{run.latency_ms ?? "—"} ms</span>
                              <span>{run.created_at || ""}</span>
                            </div>
                            <div className="mt-0.5 truncate text-[11px]">
                              {run.raw_output || run.error}
                            </div>
                          </button>
                        ))}
                      </div>
                    </details>
                    {testResult && (
                      <div className="space-y-2 rounded-md border border-border p-3 text-[11.5px]">
                        <div className="flex flex-wrap items-center gap-2">
                          <Badge tone="info">{testResult.prompt_id || testResult.prompt_key}</Badge>
                          <span>版本 {testResult.prompt_version}</span>
                          <span className="font-mono">
                            {testResult.prompt_hash?.slice(0, 8)}
                          </span>
                          <span>模型 {testResult.model}</span>
                          <span>参数 {pretty(testResult.model_parameters)}</span>
                          <span>
                            tokens {testResult.input_tokens ?? "—"} /{" "}
                            {testResult.output_tokens ?? "—"}
                          </span>
                          <span>延迟 {testResult.latency_ms ?? "—"} ms</span>
                          {testResult.redacted ? <Badge tone="muted">已脱敏</Badge> : null}
                        </div>
                        <details open className="text-[11.5px]">
                          <summary className="cursor-pointer font-medium">真实渲染 Prompt</summary>
                          <pre className="mt-1 max-h-64 overflow-auto whitespace-pre-wrap break-all rounded bg-slate-50 p-2 text-[11px]">
                            {testResult.rendered_prompt}
                          </pre>
                        </details>
                        <details open className="text-[11.5px]">
                          <summary className="cursor-pointer font-medium">原始模型输出</summary>
                          <pre className="mt-1 max-h-72 overflow-auto whitespace-pre-wrap break-all rounded bg-slate-50 p-2 text-[11px]">
                            {testResult.error || testResult.raw_output || "（无输出）"}
                          </pre>
                        </details>
                      </div>
                    )}
                  </div>
                )}

                {tab === "runs" && (
                  <div className="space-y-3">
                    <div className="flex flex-wrap items-end gap-2 rounded-md bg-slate-50 p-2">
                      <label className="min-w-64 flex-1 text-[11.5px]">
                        <div className="mb-1 text-muted">生成 Run（Job ID）</div>
                        <Input
                          className="h-8 text-xs"
                          placeholder="粘贴生成任务 ID 或从 Run 详情页跳转"
                          value={runJobInput}
                          onChange={(e) => setRunJobInput(e.target.value)}
                        />
                      </label>
                      <Button
                        size="sm"
                        disabled={!runJobInput.trim()}
                        onClick={() => {
                          const id = runJobInput.trim();
                          setRunJobId(id);
                          setRunStageKey("");
                          setSearchParams({ key: selectedKey, job: id }, { replace: true });
                        }}
                      >
                        加载 Run
                      </Button>
                    </div>
                    {runError && <div className="text-[12px] text-danger">{runError}</div>}
                    {runReplayQuery.isLoading && <Spinner />}
                    {runReplayQuery.data && (
                      <div className="grid gap-3 lg:grid-cols-[240px_1fr]">
                        <div className="space-y-1.5">
                          <div className="text-[12px] font-medium">
                            Pipeline 阶段（{replayStages.length}）
                          </div>
                          {replayStages.map((stage) => (
                            <button
                              key={`${stage.stage_key}-${stage.run_id}`}
                              type="button"
                              onClick={() => setRunStageKey(stage.stage_key)}
                              className={cn(
                                "block w-full cursor-pointer rounded-md border p-2 text-left text-[11.5px]",
                                selectedStage?.stage_key === stage.stage_key
                                  ? "border-primary bg-primary/5"
                                  : "border-border hover:border-primary/40",
                              )}
                            >
                              <div className="font-medium">{stage.stage_label}</div>
                              <div className="mt-0.5 text-[10.5px] text-muted">
                                {stage.stage_key} · {stage.status} ·{" "}
                                {stage.prompt_key || "—"} · {stage.calls.length} 次调用
                              </div>
                            </button>
                          ))}
                        </div>
                        <div className="space-y-2">
                          {runReplayQuery.data.style?.resolution && (
                            <details className="rounded-md border border-border p-2 text-[11.5px]">
                              <summary className="cursor-pointer font-medium">
                                本次 Run 生效风格与冲突诊断
                              </summary>
                              <pre className="mt-1 max-h-56 overflow-auto whitespace-pre-wrap break-all rounded bg-slate-50 p-2 text-[11px]">
                                {pretty(runReplayQuery.data.style.resolution)}
                              </pre>
                            </details>
                          )}
                          {selectedStage ? (
                            selectedStage.calls.length > 0 ? (
                              selectedStage.calls.map((call, index) => (
                                <CallCard key={`${selectedStage.stage_key}-${index}`} call={call} />
                              ))
                            ) : (
                              <EmptyState
                                title="该阶段无模型调用"
                                hint="本地确定性阶段只记录输出，不调用模型。"
                              />
                            )
                          ) : (
                            <EmptyState title="没有阶段记录" />
                          )}
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </>
            ) : null}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
