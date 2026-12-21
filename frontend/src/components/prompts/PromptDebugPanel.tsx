import { useMutation } from "@tanstack/react-query";
import {
  AlertTriangle,
  Braces,
  CheckCircle2,
  Copy,
  FlaskConical,
  Play,
  RotateCcw,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Badge, Card, CardContent, Spinner } from "@/components/ui/Card";
import { api, ApiError } from "@/lib/api";
import type {
  PromptDebugCallSite,
  PromptDebugResult,
  PromptDebugVariableRow,
} from "@/lib/types";
import { cn } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

type CheckTone = "success" | "warning" | "danger" | "info" | "muted" | "primary";

const RENDER_ERROR_LABELS: Record<string, string> = {
  syntax_error: "模板语法错误",
  runtime_error: "渲染运行期错误",
};

const INPUT_SOURCE_LABELS: Record<string, string> = {
  test_input: "测试输入",
  prompt_manager: "PromptManager 自动注入",
  missing: "未传入",
};

function jsonText(value: unknown): string {
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

function CheckItem({
  label,
  names,
  tone,
  hint,
}: {
  label: string;
  names: string[];
  tone: CheckTone;
  hint?: string;
}) {
  return (
    <div className="rounded-md border border-border bg-muted-bg/20 px-2.5 py-2">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[11px] font-medium text-foreground">{label}</span>
        <Badge tone={names.length > 0 ? tone : "muted"} className="px-1.5 py-0 text-[10px]">
          {names.length}
        </Badge>
      </div>
      {hint && <div className="mt-0.5 text-[10px] text-muted">{hint}</div>}
      <div className="mt-1 flex flex-wrap gap-1">
        {names.length === 0 ? (
          <span className="text-[11px] text-muted">—</span>
        ) : (
          names.map((name) => (
            <code
              key={name}
              className="rounded bg-muted-bg px-1 py-0.5 font-mono text-[10px] text-foreground"
            >
              {name}
            </code>
          ))
        )}
      </div>
    </div>
  );
}

function VariableStatusBadges({ row }: { row: PromptDebugVariableRow }) {
  return (
    <div className="flex flex-wrap gap-1">
      <Badge tone={row.referenced ? "primary" : "muted"} className="px-1.5 py-0 text-[10px]">
        {row.referenced ? "模板引用" : "模板未引用"}
      </Badge>
      <Badge tone={row.passed ? "success" : "danger"} className="px-1.5 py-0 text-[10px]">
        {row.passed ? "已传入" : "未传入"}
      </Badge>
      {row.auto_injected && (
        <Badge tone="info" className="px-1.5 py-0 text-[10px]">
          自动注入
        </Badge>
      )}
      {row.fallback_injected && (
        <Badge tone="info" className="px-1.5 py-0 text-[10px]">
          兜底注入
        </Badge>
      )}
      {row.passed && row.empty && (
        <Badge tone="warning" className="px-1.5 py-0 text-[10px]">
          空值
        </Badge>
      )}
      {row.truncated && (
        <Badge tone="warning" className="px-1.5 py-0 text-[10px]">
          已截断
        </Badge>
      )}
      {row.missing && (
        <Badge tone="danger" className="px-1.5 py-0 text-[10px]">
          缺失
        </Badge>
      )}
      {row.unused && (
        <Badge tone="warning" className="px-1.5 py-0 text-[10px]">
          未使用
        </Badge>
      )}
      {!row.in_catalog && (
        <Badge tone="warning" className="px-1.5 py-0 text-[10px]">
          契约未登记
        </Badge>
      )}
    </div>
  );
}

function CallSiteCard({ site }: { site: PromptDebugCallSite }) {
  return (
    <div
      className={cn(
        "rounded-md border p-2.5 text-[12px]",
        site.ok ? "border-border" : "border-warning/40 bg-warning-bg/20",
      )}
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge tone={site.kind === "service" ? "info" : "primary"}>
          {site.kind === "service" ? "服务调用" : "管线阶段"}
        </Badge>
        <code className="font-mono text-[10.5px] text-foreground">{site.id}</code>
        <Badge tone={site.ok ? "success" : "warning"} className="ml-auto">
          {site.ok ? "变量一致" : "存在差异"}
        </Badge>
      </div>
      <div className="mt-1 font-mono text-[10.5px] text-muted">
        {site.file} · {site.function} · 传入 {site.variable_count} 个变量
      </div>
      {site.missing.length > 0 && (
        <div className="mt-1.5 text-[11px] leading-relaxed text-warning">
          模板需要但调用方未传入：
          <span className="font-mono">{site.missing.join(", ")}</span>
        </div>
      )}
      {site.unused.length > 0 && (
        <div className="mt-1 text-[11px] leading-relaxed text-muted">
          调用方传入但模板未引用：
          <span className="font-mono">{site.unused.join(", ")}</span>
        </div>
      )}
    </div>
  );
}

/**
 * Prompt 在线调试面板：纯本地 Jinja2 测试渲染 + 变量注入检查。
 * 不调用真实模型；界面明确区分原始模板 / 输入变量 / 最终渲染 Prompt / 版本 / 渲染错误。
 */
export function PromptDebugPanel({ templateKey }: { templateKey: string }) {
  const pushToast = useUiStore((s) => s.pushToast);
  const [variablesText, setVariablesText] = useState("{}");
  const [localError, setLocalError] = useState("");
  const [modelOverride, setModelOverride] = useState("");
  const initializedRef = useRef(false);

  const runMutation = useMutation({
    mutationFn: (variables: Record<string, unknown>) =>
      api.debugRunPrompt(templateKey, {
        variables,
        model: modelOverride.trim() || undefined,
      }),
    onSuccess: () => setLocalError(""),
    onError: (error) => {
      setLocalError((error as ApiError).message || "模型调试请求失败");
    },
  });

  const parseVariables = (): Record<string, unknown> | null => {
    let parsed: unknown;
    try {
      parsed = JSON.parse(variablesText || "{}");
    } catch (error) {
      setLocalError(`测试变量 JSON 解析失败：${(error as Error).message}`);
      return null;
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      setLocalError("测试变量必须是 JSON 对象（变量名 → 值）");
      return null;
    }
    return parsed as Record<string, unknown>;
  };

  const handleRunModel = () => {
    const parsed = parseVariables();
    if (!parsed) return;
    runMutation.mutate(parsed);
  };

  const debugMutation = useMutation({
    mutationFn: (variables?: Record<string, unknown>) =>
      api.debugRenderPrompt(
        templateKey,
        variables === undefined ? {} : { variables },
      ),
    onSuccess: (result) => {
      setLocalError("");
      setVariablesText(jsonText(result.variables_input));
    },
    onError: (error) => {
      setLocalError((error as ApiError).message || "测试渲染请求失败");
    },
  });

  useEffect(() => {
    if (initializedRef.current) return;
    initializedRef.current = true;
    debugMutation.mutate(undefined);
    // 仅在面板首次挂载时用示例变量渲染一次
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const result: PromptDebugResult | undefined = debugMutation.data;
  const requestError = debugMutation.isError
    ? (debugMutation.error as ApiError).message || "测试渲染请求失败"
    : "";

  const handleRender = () => {
    let parsed: unknown;
    try {
      parsed = JSON.parse(variablesText || "{}");
    } catch (error) {
      setLocalError(`测试变量 JSON 解析失败：${(error as Error).message}`);
      return;
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      setLocalError("测试变量必须是 JSON 对象（变量名 → 值）");
      return;
    }
    debugMutation.mutate(parsed as Record<string, unknown>);
  };

  const handleResetSamples = () => {
    setLocalError("");
    debugMutation.mutate(undefined);
  };

  const handleCopyRendered = async () => {
    if (!result?.rendered) return;
    try {
      await navigator.clipboard?.writeText(result.rendered);
      pushToast({
        tone: "success",
        title: "已复制最终渲染 Prompt",
        description: `${result.rendered_chars} 字符`,
      });
    } catch {
      pushToast({ tone: "info", title: "复制失败", description: "请手动选择文本复制" });
    }
  };

  if (debugMutation.isPending && !result) {
    return (
      <Card className="mt-3">
        <CardContent>
          <div className="flex items-center justify-center gap-2 py-12 text-[12px] text-muted">
            <Spinner /> 正在本地渲染测试 Prompt…
          </div>
        </CardContent>
      </Card>
    );
  }

  if (requestError && !result) {
    return (
      <Card className="mt-3">
        <CardContent>
          <div
            role="alert"
            className="flex items-start gap-1.5 rounded-md border border-danger/30 bg-danger-bg/50 px-2.5 py-2 text-[12px] text-danger"
          >
            <AlertTriangle size={13} className="mt-0.5 shrink-0" />
            <span>测试渲染失败：{requestError}</span>
          </div>
        </CardContent>
      </Card>
    );
  }

  if (!result) return null;

  const checks = result.checks;

  return (
    <div className="mt-3 space-y-3" data-testid="prompt-debug-panel">
      <Card>
        <CardContent className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex items-center gap-1.5 text-[13px] font-semibold">
              <FlaskConical size={14} className="text-primary" />
              Prompt 在线调试
            </div>
            <Badge tone="info">测试渲染</Badge>
            <Badge tone="success">仅本地 Jinja2 · 不调用模型</Badge>
            <code className="rounded bg-muted-bg px-1.5 py-0.5 font-mono text-[10.5px] text-muted">
              {result.template_version}
            </code>
            {result.used_sample_defaults && (
              <Badge tone="muted">当前使用调用点示例变量</Badge>
            )}
          </div>
          <div
            role="note"
            className="flex items-start gap-1.5 rounded-md border border-info/30 bg-info-bg/40 px-2.5 py-2 text-[12px] leading-relaxed text-foreground"
          >
            <AlertTriangle size={13} className="mt-0.5 shrink-0 text-info" />
            <span>
              {result.disclaimer} 测试渲染不是真实模型调用，不会写入数据库，也不代表模型输出质量。
            </span>
          </div>
          <div className="grid gap-2 text-[11px] sm:grid-cols-2 xl:grid-cols-4">
            <div className="rounded-md border border-border bg-muted-bg/20 px-2.5 py-2">
              <div className="text-[10.5px] text-muted">Prompt 版本</div>
              <div className="mt-0.5 truncate font-mono text-[11.5px] font-medium" title={result.template_version}>
                {result.template_version}
              </div>
              <div className="mt-0.5 text-[10px] text-muted">
                DB v{result.db_version} · 生效来源 {result.active_source || "—"}
              </div>
            </div>
            <div className="rounded-md border border-border bg-muted-bg/20 px-2.5 py-2">
              <div className="text-[10.5px] text-muted">原始模板</div>
              <div className="mt-0.5 text-[11.5px] font-medium">
                {result.template_chars} 字符
              </div>
              <div className="mt-0.5 text-[10px] text-muted">与最终渲染 Prompt 分开显示</div>
            </div>
            <div className="rounded-md border border-border bg-muted-bg/20 px-2.5 py-2">
              <div className="text-[10.5px] text-muted">最终渲染 Prompt</div>
              <div className="mt-0.5 text-[11.5px] font-medium">
                {result.render_error ? "渲染失败" : `${result.rendered_chars} 字符`}
              </div>
              <div className="mt-0.5 text-[10px] text-muted">
                模型调用：{result.model_called ? "是" : "否（测试渲染）"}
              </div>
            </div>
            <div className="rounded-md border border-border bg-muted-bg/20 px-2.5 py-2">
              <div className="text-[10.5px] text-muted">模板变量 / 已传入</div>
              <div className="mt-0.5 text-[11.5px] font-medium">
                {checks.template_variables.length} 个 / {checks.passed.length} 个
              </div>
              <div className="mt-0.5 text-[10px] text-muted">
                缺失 {checks.missing.length} · 为空 {checks.empty.length} · 未使用{" "}
                {checks.unused.length}
              </div>
            </div>
          </div>
          {result.author_style_fallback_injected && (
            <div className="rounded-md border border-info/30 bg-info-bg/30 px-2.5 py-1.5 text-[11.5px] text-foreground">
              模板未包含 author_style_context 占位符：已按真实 render() 同口径在阶段标记行后兜底注入作者风格块。
            </div>
          )}
          {result.warnings.length > 0 && (
            <div className="space-y-1 rounded-md border border-warning/30 bg-warning-bg/30 px-2.5 py-2 text-[11.5px] leading-relaxed">
              <div className="flex items-center gap-1.5 font-medium text-foreground">
                <AlertTriangle size={12} className="text-warning" /> 检查提示
              </div>
              {result.warnings.map((warning, index) => (
                <div key={`${warning}-${index}`} className="text-muted">
                  · {warning}
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      <div className="grid gap-3 xl:grid-cols-2">
        <Card>
          <CardContent className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <div className="text-[12.5px] font-semibold">原始模板</div>
              <Badge tone="muted">{result.template_chars} 字符</Badge>
              <code className="ml-auto rounded bg-muted-bg px-1.5 py-0.5 font-mono text-[10px] text-muted">
                {result.key}.j2
              </code>
            </div>
            <pre
              aria-label="原始模板内容"
              data-testid="debug-template-content"
              className="max-h-80 overflow-auto rounded-md border border-border bg-muted-bg/30 p-2.5 font-mono text-[11px] leading-relaxed whitespace-pre-wrap"
            >
              {result.template_content}
            </pre>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <div className="text-[12.5px] font-semibold">测试变量（输入变量，可编辑）</div>
              <Badge tone="muted">
                {Object.keys(result.variables_input).length} 个变量
              </Badge>
              <div className="ml-auto flex items-center gap-1.5">
                <Button
                  size="sm"
                  variant="outline"
                  onClick={handleResetSamples}
                  disabled={debugMutation.isPending}
                  title="恢复为按实际调用点整理的示例变量并重新渲染"
                >
                  <RotateCcw size={12} /> 恢复示例变量
                </Button>
                <Button size="sm" onClick={handleRender} disabled={debugMutation.isPending}>
                  <Play size={12} />
                  {debugMutation.isPending ? "渲染中…" : "重新渲染"}
                </Button>
              </div>
            </div>
            <textarea
              aria-label="测试变量 JSON"
              value={variablesText}
              onChange={(event) => {
                setVariablesText(event.target.value);
                setLocalError("");
              }}
              spellCheck={false}
              className="h-80 w-full resize-y rounded-md border border-border bg-background p-2.5 font-mono text-[11px] leading-relaxed outline-none focus:border-primary"
            />
            {(localError || requestError) && (
              <div
                role="alert"
                className="flex items-start gap-1.5 rounded-md border border-danger/30 bg-danger-bg/50 px-2.5 py-1.5 text-[11.5px] text-danger"
              >
                <AlertTriangle size={12} className="mt-0.5 shrink-0" />
                <span>{localError || requestError}</span>
              </div>
            )}
            <p className="text-[11px] leading-relaxed text-muted">
              修改 JSON 后点击「重新渲染」即可独立完成本地渲染。测试变量不会写入数据库，也不会调用任何模型；删除某个变量可验证模板缺失变量时的真实表现。
            </p>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardContent className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex items-center gap-1.5 text-[12.5px] font-semibold">
              <Braces size={13} /> 最终渲染 Prompt
            </div>
            {result.render_error ? (
              <Badge tone="danger">渲染错误</Badge>
            ) : (
              <Badge tone="success">{result.rendered_chars} 字符</Badge>
            )}
            <Badge tone="muted">测试渲染结果 · 非模型输出</Badge>
            {result.rendered && (
              <Button
                size="sm"
                variant="outline"
                className="ml-auto"
                onClick={handleCopyRendered}
              >
                <Copy size={12} /> 复制渲染结果
              </Button>
            )}
          </div>
          {result.render_error ? (
            <div
              role="alert"
              data-testid="debug-render-error"
              className="space-y-1 rounded-md border border-danger/30 bg-danger-bg/50 px-3 py-2.5 text-[12px] text-danger"
            >
              <div className="flex items-center gap-1.5 font-semibold">
                <AlertTriangle size={13} />
                {RENDER_ERROR_LABELS[result.render_error.type] ?? "渲染错误"}
                <code className="rounded bg-danger-bg px-1 font-mono text-[10px]">
                  {result.render_error.type}
                </code>
              </div>
              <div className="leading-relaxed break-all">{result.render_error.message}</div>
              <div className="text-[11px] opacity-80">
                渲染失败时不会产生最终 Prompt，也不会调用模型。
              </div>
            </div>
          ) : (
            <pre
              aria-label="最终渲染结果"
              data-testid="debug-rendered"
              className="max-h-[32rem] overflow-auto rounded-md border border-border bg-muted-bg/30 p-3 font-mono text-[11.5px] leading-relaxed whitespace-pre-wrap"
            >
              {result.rendered ?? ""}
            </pre>
          )}
          <p className="text-[11px] leading-relaxed text-muted">
            上方展示的是模板经过 Jinja2 渲染后的完整 Prompt 文本（与真实调用同一渲染口径），仅用于检查变量注入效果；这里没有调用模型，也不产生 Token 费用。
          </p>
        </CardContent>
      </Card>

      <Card>
        <CardContent className="space-y-3" data-testid="prompt-model-debug">
          <div className="flex flex-wrap items-center gap-2">
            <div className="text-[12.5px] font-semibold">调用模型测试（单阶段）</div>
            <Badge tone="warning">真实调用模型 · 消耗 Token</Badge>
            <Badge tone="info">不写库 · 不创建 Run</Badge>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <input
              aria-label="覆盖模型名"
              value={modelOverride}
              onChange={(event) => setModelOverride(event.target.value)}
              placeholder="模型（留空使用当前配置）"
              className="h-8 w-56 rounded-md border border-border bg-background px-2 text-[12px] outline-none focus:border-primary"
            />
            <Button
              size="sm"
              onClick={handleRunModel}
              disabled={runMutation.isPending || Boolean(result.render_error)}
            >
              <Play size={12} /> {runMutation.isPending ? "调用中…" : "用当前配置调用模型"}
            </Button>
            {runMutation.isPending && <Spinner />}
          </div>
          <p className="text-[11px] leading-relaxed text-muted">
            使用上方「测试变量」对应的渲染结果按当前模型配置发起一次真实请求；返回模型输出、Token 与耗时，敏感配置已脱敏。
          </p>
          {runMutation.data && (
            <div className="space-y-2">
              {runMutation.data.debug_error && (
                <div
                  role="alert"
                  className="rounded-md border border-danger/30 bg-danger-bg/50 px-2.5 py-1.5 text-[11.5px] text-danger"
                >
                  模型调用失败：{runMutation.data.debug_error}
                </div>
              )}
              <div className="flex flex-wrap gap-1.5">
                <Badge tone="muted">模型 {runMutation.data.model || "—"}</Badge>
                <Badge tone="muted">Provider {runMutation.data.provider || "—"}</Badge>
                <Badge tone="muted">输入 Token {runMutation.data.input_tokens ?? "—"}</Badge>
                <Badge tone="muted">输出 Token {runMutation.data.output_tokens ?? "—"}</Badge>
                <Badge tone="muted">耗时 {runMutation.data.latency_ms ?? "—"} ms</Badge>
              </div>
              {runMutation.data.model_output && (
                <pre
                  data-testid="debug-model-output"
                  className="max-h-96 overflow-auto rounded-md border border-border bg-muted-bg/30 p-2.5 font-mono text-[11px] leading-relaxed whitespace-pre-wrap"
                >
                  {runMutation.data.model_output}
                </pre>
              )}
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardContent className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <div className="text-[12.5px] font-semibold">变量注入检查</div>
            <Badge tone={checks.missing.length > 0 ? "danger" : "success"}>
              模板缺失 {checks.missing.length}
            </Badge>
            <Badge tone={checks.caller_missing.length > 0 ? "warning" : "success"}>
              调用点缺口 {checks.caller_missing.length}
            </Badge>
            <Badge tone={checks.unused.length > 0 ? "warning" : "muted"}>
              未使用变量 {checks.unused.length}
            </Badge>
            <Badge tone={checks.truncated.length > 0 ? "warning" : "muted"}>
              截断 {checks.truncated.length}
            </Badge>
            {!result.catalog_known && <Badge tone="warning">变量契约未登记</Badge>}
          </div>

          <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
            <CheckItem
              label="模板引用的变量"
              names={checks.template_variables}
              tone="info"
            />
            <CheckItem
              label="已传入的变量"
              names={checks.passed}
              tone="success"
              hint="含测试输入与 PromptManager 自动注入"
            />
            <CheckItem
              label="模板需要但未传入"
              names={checks.missing}
              tone="danger"
              hint="模板引用了该变量，但本次测试变量与自动注入都没有提供"
            />
            <CheckItem
              label="已传入但为空"
              names={checks.empty}
              tone="warning"
              hint="传入了 null / 空字符串 / 空数组 / 空对象"
            />
            <CheckItem
              label="超过调用点截断上限"
              names={checks.truncated}
              tone="warning"
              hint="实际调用会按调用点规则截断"
            />
            <CheckItem
              label="未使用变量（传入但模板未引用）"
              names={checks.unused}
              tone="warning"
            />
            <CheckItem
              label="调用方需要但没传（按调用点）"
              names={checks.caller_missing}
              tone="warning"
              hint="模板引用，但实际调用点代码未传入"
            />
            <CheckItem
              label="调用方传了但模板未引用（按调用点）"
              names={checks.caller_unused}
              tone="muted"
            />
          </div>

          <div className="space-y-1.5">
            <div className="text-[12px] font-semibold">调用点变量契约（来自实际调用代码）</div>
            {result.call_sites.length === 0 ? (
              <div className="rounded-md border border-border bg-muted-bg/30 p-3 text-[12px] text-muted">
                该模板没有现役调用方（历史模板），调用点检查不适用；变量清单仅来自模板本身。
              </div>
            ) : (
              <div className="grid gap-2 lg:grid-cols-2">
                {result.call_sites.map((site) => (
                  <CallSiteCard key={site.id} site={site} />
                ))}
              </div>
            )}
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardContent className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <div className="text-[12.5px] font-semibold">可用变量列表与变量管理</div>
            <Badge tone="muted">{result.variable_rows.length} 个变量</Badge>
            <span className="text-[11px] text-muted">
              类型 / 说明 / 示例值 / 截断规则来自实际调用点代码
            </span>
          </div>
          <div className="overflow-x-auto rounded-md border border-border">
            <table className="w-full min-w-[960px] border-collapse text-left text-[11.5px]">
              <thead className="bg-muted-bg/40 text-[11px] text-muted">
                <tr>
                  <th className="px-2.5 py-2 font-medium">变量</th>
                  <th className="px-2.5 py-2 font-medium">变量类型</th>
                  <th className="px-2.5 py-2 font-medium">说明 / 截断规则 / 示例</th>
                  <th className="px-2.5 py-2 font-medium">变量实际值</th>
                  <th className="px-2.5 py-2 font-medium">字符长度</th>
                  <th className="px-2.5 py-2 font-medium">注入检查</th>
                </tr>
              </thead>
              <tbody>
                {result.variable_rows.map((row) => (
                  <tr
                    key={row.name}
                    data-testid={`debug-var-${row.name}`}
                    className="border-t border-border align-top"
                  >
                    <td className="px-2.5 py-2">
                      <code className="font-mono text-[11px] font-medium text-foreground">
                        {row.name}
                      </code>
                      <div className="mt-1 text-[10px] text-muted">
                        {INPUT_SOURCE_LABELS[row.input_source] ?? row.input_source}
                      </div>
                    </td>
                    <td className="px-2.5 py-2">
                      <div>{row.type_label}</div>
                      <div className="mt-0.5 text-[10px] text-muted">
                        实际值类型：{row.value_type_label}
                      </div>
                    </td>
                    <td className="max-w-[22rem] px-2.5 py-2">
                      <div className="leading-relaxed text-foreground">{row.description}</div>
                      {row.truncation_rule && (
                        <div className="mt-1 text-[10px] leading-relaxed text-muted">
                          截断规则：{row.truncation_rule}
                          {row.truncation_limit !== null
                            ? `（上限 ${row.truncation_limit} 字符）`
                            : ""}
                        </div>
                      )}
                      <div className="mt-1 line-clamp-2 text-[10px] text-muted" title={jsonText(row.sample)}>
                        示例：{jsonText(row.sample)}
                      </div>
                    </td>
                    <td className="max-w-[20rem] px-2.5 py-2">
                      {!row.passed ? (
                        <span className="text-danger">未传入</span>
                      ) : row.empty ? (
                        <span className="text-warning">（空值）</span>
                      ) : (
                        <pre className="max-h-28 overflow-auto rounded bg-muted-bg/30 p-1.5 font-mono text-[10.5px] leading-relaxed whitespace-pre-wrap break-all">
                          {row.value_preview}
                          {row.value_preview_truncated ? "\n…（预览已截断，完整值见测试变量）" : ""}
                        </pre>
                      )}
                    </td>
                    <td className="px-2.5 py-2 font-mono tabular-nums">
                      {row.value_chars}
                      {row.truncated && (
                        <div className="mt-0.5 max-w-[12rem] font-sans text-[10px] leading-relaxed text-warning">
                          {row.truncation_note}
                        </div>
                      )}
                    </td>
                    <td className="px-2.5 py-2">
                      <VariableStatusBadges row={row} />
                      {row.fallback_injected && (
                        <div className="mt-1 flex items-center gap-1 text-[10px] text-info">
                          <CheckCircle2 size={10} /> 渲染期兜底注入生效
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="text-[11px] leading-relaxed text-muted">
            变量清单与调用点来自实际调用代码（管线阶段与各服务），不是按模板名称猜测；修改模板后若出现新的变量，会在检查中标记为「契约未登记」。
          </p>
        </CardContent>
      </Card>
    </div>
  );
}
