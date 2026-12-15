import { useMutation } from "@tanstack/react-query";
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  Cpu,
  Eye,
  EyeOff,
  Globe,
  Info,
  KeyRound,
  Plug,
  RotateCcw,
  Save,
  ShieldCheck,
  Sparkles,
  Timer,
  type LucideIcon,
} from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import type { AISettings, ProviderConfig, ProviderInfo } from "@/lib/types";
import { cn } from "@/lib/utils";

export const PROVIDER_ORDER = ["mock", "openai", "anthropic", "openai_compatible"] as const;
export type ProviderName = (typeof PROVIDER_ORDER)[number];

interface ProviderMeta {
  title: string;
  subtitle: string;
  description: string;
  icon: LucideIcon;
  accent: string;
  defaultModel: string;
  modelPresets: string[];
  keyPlaceholder: string;
  baseUrlPlaceholder: string;
  baseUrlRequired?: boolean;
}

const PROVIDER_META: Record<ProviderName, ProviderMeta> = {
  mock: {
    title: "Mock 离线演示",
    subtitle: "免配置",
    description: "内置可预期的模拟模型，离线也能跑通全部 12 个生成阶段，适合首次体验与流程验证。",
    icon: Cpu,
    accent: "bg-success-bg text-success",
    defaultModel: "mock-1",
    modelPresets: [],
    keyPlaceholder: "",
    baseUrlPlaceholder: "",
  },
  openai: {
    title: "OpenAI",
    subtitle: "GPT 系列",
    description: "调用 OpenAI 官方 API 生成正文、大纲与改写内容。",
    icon: Sparkles,
    accent: "bg-info-bg text-info",
    defaultModel: "gpt-4o-mini",
    modelPresets: ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"],
    keyPlaceholder: "sk-...",
    baseUrlPlaceholder: "https://api.openai.com/v1",
  },
  anthropic: {
    title: "Anthropic",
    subtitle: "Claude 系列",
    description: "调用 Anthropic 官方 API，适合长文写作与风格模仿。",
    icon: Bot,
    accent: "bg-warning-bg text-warning",
    defaultModel: "claude-sonnet-4-20250514",
    modelPresets: [
      "claude-sonnet-4-20250514",
      "claude-3-5-sonnet-20241022",
      "claude-3-5-haiku-20241022",
    ],
    keyPlaceholder: "sk-ant-...",
    baseUrlPlaceholder: "https://api.anthropic.com",
  },
  openai_compatible: {
    title: "OpenAI 兼容接口",
    subtitle: "自定义网关 / 本地模型",
    description:
      "兼容 /chat/completions 协议的代理网关、第三方服务，或 Ollama / vLLM 等本地服务。",
    icon: Plug,
    accent: "bg-primary/10 text-primary",
    defaultModel: "",
    modelPresets: ["deepseek-chat", "qwen2.5:14b", "llama3.1:8b"],
    keyPlaceholder: "服务端密钥（本地模型可留空）",
    baseUrlPlaceholder: "http://127.0.0.1:11434/v1",
    baseUrlRequired: true,
  },
};

function normalizeSection(raw: unknown): ProviderConfig {
  const sec = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  return {
    api_key: typeof sec.api_key === "string" ? sec.api_key : "",
    model: typeof sec.model === "string" ? sec.model : "",
    base_url: typeof sec.base_url === "string" ? sec.base_url : "",
  };
}

export function normalizeAiSettings(raw: unknown): AISettings {
  const obj = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const timeout = Number(obj.timeout_seconds);
  return {
    provider: typeof obj.provider === "string" && obj.provider ? obj.provider : "mock",
    timeout_seconds: Number.isFinite(timeout) && timeout > 0 ? Math.round(timeout) : 120,
    openai: normalizeSection(obj.openai),
    anthropic: normalizeSection(obj.anthropic),
    openai_compatible: normalizeSection(obj.openai_compatible),
  };
}

function isMasked(value: string): boolean {
  return value.includes("****") || (/^\*+$/.test(value) && value.length > 0);
}

function providerLabel(name: string): string {
  return PROVIDER_META[name as ProviderName]?.title ?? name;
}

interface TestResult {
  ok: boolean;
  message: string;
  provider?: string;
  model?: string;
  latency_ms?: number;
}

interface AISettingsPanelProps {
  ai: AISettings;
  saved: AISettings;
  providers: ProviderInfo[];
  onChange: (next: AISettings) => void;
  onSave: (payload: AISettings) => void;
  saving: boolean;
  onReset: () => void;
}

export function AISettingsPanel({
  ai,
  saved,
  providers,
  onChange,
  onSave,
  saving,
  onReset,
}: AISettingsPanelProps) {
  const [showKey, setShowKey] = useState(false);
  const [testResult, setTestResult] = useState<TestResult | null>(null);

  const current = normalizeAiSettings(ai);
  const savedNorm = normalizeAiSettings(saved);
  const selected = (PROVIDER_ORDER as readonly string[]).includes(current.provider)
    ? (current.provider as ProviderName)
    : "mock";
  const meta = PROVIDER_META[selected];
  const providerInfo = providers.find((item) => item.name === selected);
  const defaultModel = providerInfo?.default_model || meta.defaultModel;
  const section = current[selected as "openai" | "anthropic" | "openai_compatible"];
  const savedSection = savedNorm[selected as "openai" | "anthropic" | "openai_compatible"];
  const savedMeta = PROVIDER_META[
    (PROVIDER_ORDER as readonly string[]).includes(savedNorm.provider)
      ? (savedNorm.provider as ProviderName)
      : "mock"
  ];
  const savedSectionForActive = savedNorm[
    savedNorm.provider as "openai" | "anthropic" | "openai_compatible"
  ];
  const savedKeyConfigured =
    savedNorm.provider === "mock" ||
    Boolean(savedSectionForActive?.api_key?.trim()) ||
    (savedNorm.provider === "openai_compatible" &&
      Boolean(savedSectionForActive?.base_url?.trim()));
  const dirty = JSON.stringify(current) !== JSON.stringify(savedNorm);

  const testAi = useMutation({
    mutationFn: (config: AISettings) => api.aiTest(config),
    onSuccess: (result) => {
      setTestResult({
        ok: result.ok,
        message: result.message,
        provider: (result as TestResult).provider,
        model: (result as TestResult).model,
        latency_ms: (result as TestResult).latency_ms,
      });
    },
    onError: (error) => {
      setTestResult({ ok: false, message: (error as ApiError).message });
    },
  });

  const updateDraft = (patch: Partial<AISettings>) => {
    setTestResult(null);
    onChange({ ...current, ...patch });
  };

  const selectProvider = (name: ProviderName) => {
    if (name === selected) return;
    setTestResult(null);
    setShowKey(false);
    onChange({ ...current, provider: name });
  };

  const updateSection = (patch: Partial<ProviderConfig>) => {
    if (selected === "mock") return;
    setTestResult(null);
    onChange({
      ...current,
      [selected]: { ...current[selected as "openai" | "anthropic" | "openai_compatible"], ...patch },
    });
  };

  const runTest = () => {
    setTestResult(null);
    testAi.mutate(current);
  };

  const configuredOf = (name: ProviderName): boolean => {
    if (name === "mock") return true;
    const sec = current[name];
    if (name === "openai_compatible") {
      return Boolean(sec.api_key.trim() || sec.base_url.trim());
    }
    return Boolean(sec.api_key.trim());
  };

  const keySaved = selected !== "mock" && Boolean(savedSection?.api_key?.trim());
  const keyMasked = selected !== "mock" && isMasked(section?.api_key ?? "");

  return (
    <div>
      {/* 当前生效状态 */}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-muted-bg/50 px-3 py-2.5">
        <div className="flex min-w-0 items-center gap-2.5">
          <span
            className={cn(
              "flex h-8 w-8 shrink-0 items-center justify-center rounded-md",
              savedMeta.accent,
            )}
          >
            <savedMeta.icon size={16} />
          </span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-1.5 text-[13px] font-medium">
              <span>当前生效：{savedMeta.title}</span>
              <span className="truncate text-[12px] font-normal text-muted">
                {savedNorm.provider === "mock"
                  ? "离线演示模型"
                  : savedSectionForActive?.model || savedMeta.defaultModel
                    ? `· 模型 ${savedSectionForActive?.model || savedMeta.defaultModel}`
                    : "· 默认模型"}
              </span>
            </div>
            <div className="mt-0.5 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11px] text-muted">
              <span className="inline-flex items-center gap-1">
                <Timer size={11} /> 超时 {savedNorm.timeout_seconds}s
              </span>
              <span className="inline-flex items-center gap-1">
                <KeyRound size={11} />
                {savedNorm.provider === "mock"
                  ? "无需密钥"
                  : savedKeyConfigured
                    ? "凭证已配置"
                    : "尚未配置凭证"}
              </span>
            </div>
          </div>
        </div>
        <Badge tone={dirty ? "warning" : "success"}>
          {dirty
            ? current.provider !== savedNorm.provider
              ? `待切换为 ${providerLabel(current.provider)}`
              : "有未保存修改"
            : "配置已保存"}
        </Badge>
      </div>

      {/* Provider 选择 */}
      <div className="mb-1 text-[12px] font-medium text-foreground">模型提供方</div>
      <div
        role="radiogroup"
        aria-label="AI Provider"
        className="mb-4 grid grid-cols-1 gap-2 sm:grid-cols-2"
      >
        {PROVIDER_ORDER.map((name) => {
          const item = PROVIDER_META[name];
          const ItemIcon = item.icon;
          const active = selected === name;
          const configured = configuredOf(name);
          const isSavedActive = savedNorm.provider === name;
          return (
            <button
              key={name}
              type="button"
              role="radio"
              aria-checked={active}
              onClick={() => selectProvider(name)}
              className={cn(
                "group relative flex items-start gap-2.5 rounded-lg border p-3 text-left transition-all cursor-pointer",
                active
                  ? "border-primary bg-primary/5 ring-1 ring-primary"
                  : "border-border bg-white hover:border-primary/40 hover:bg-muted-bg/40",
              )}
            >
              <span
                className={cn(
                  "mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-md",
                  item.accent,
                )}
              >
                <ItemIcon size={16} />
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-[13px] font-semibold">{item.title}</span>
                  {isSavedActive ? (
                    <Badge tone="primary" className="shrink-0">
                      使用中
                    </Badge>
                  ) : configured ? (
                    <Badge tone="success" className="shrink-0">
                      已配置
                    </Badge>
                  ) : (
                    <Badge tone="muted" className="shrink-0">
                      未配置
                    </Badge>
                  )}
                </div>
                <div className="mt-0.5 text-[11px] text-muted">{item.subtitle}</div>
                <div className="mt-1.5 text-[11px] leading-relaxed text-muted/85">
                  {item.description}
                </div>
              </div>
              <span
                className={cn(
                  "absolute right-3 bottom-3 flex h-4 w-4 items-center justify-center rounded-full border",
                  active ? "border-primary bg-primary" : "border-border bg-white",
                )}
                aria-hidden="true"
              >
                {active && <span className="h-1.5 w-1.5 rounded-full bg-white" />}
              </span>
            </button>
          );
        })}
      </div>

      {/* 当前 Provider 配置 */}
      <div className="rounded-lg border border-border bg-white">
        <div className="flex items-center justify-between gap-2 border-b border-border px-3.5 py-2.5">
          <div className="flex items-center gap-2">
            <span className="text-[13px] font-semibold">{meta.title} 配置</span>
            <code className="rounded bg-muted-bg px-1.5 py-0.5 text-[10px] text-muted">
              provider: {selected}
            </code>
          </div>
          {selected === "mock" ? (
            <Badge tone="success">始终可用</Badge>
          ) : keySaved || keyMasked ? (
            <Badge tone="success">凭证已保存</Badge>
          ) : (
            <Badge tone="warning">缺少凭证</Badge>
          )}
        </div>

        <div className="p-3.5">
          {selected === "mock" ? (
            <div className="flex items-start gap-2.5 rounded-md border border-success/25 bg-success-bg/50 px-3 py-2.5 text-[12px] leading-relaxed text-foreground">
              <Info size={15} className="mt-0.5 shrink-0 text-success" />
              <div>
                Mock 模式无需任何凭证，所有阶段返回可预期的演示内容。
                切换到其他 Provider 并保存后，新发起的生成任务会调用真实模型；已有任务结果不受影响。
              </div>
            </div>
          ) : (
            <>
              <div className="mb-3">
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label htmlFor="ai-api-key" className="text-[12px] font-medium">
                    API Key
                  </label>
                  {keySaved && (
                    <button
                      type="button"
                      className="text-[11px] text-muted underline-offset-2 hover:text-danger hover:underline cursor-pointer"
                      onClick={() => updateSection({ api_key: "" })}
                    >
                      清除已保存密钥
                    </button>
                  )}
                </div>
                <div className="relative">
                  <Input
                    id="ai-api-key"
                    type={showKey ? "text" : "password"}
                    className="pr-9 font-mono text-[12px]"
                    autoComplete="off"
                    spellCheck={false}
                    placeholder={meta.keyPlaceholder}
                    value={section?.api_key ?? ""}
                    onChange={(e) => updateSection({ api_key: e.target.value })}
                  />
                  <button
                    type="button"
                    aria-label={showKey ? "隐藏 API Key" : "显示 API Key"}
                    className="absolute top-1/2 right-1.5 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded text-muted transition-colors hover:bg-muted-bg hover:text-foreground cursor-pointer"
                    onClick={() => setShowKey((value) => !value)}
                  >
                    {showKey ? <EyeOff size={14} /> : <Eye size={14} />}
                  </button>
                </div>
                <div className="mt-1.5 flex items-start gap-1.5 text-[11px] leading-relaxed text-muted">
                  {keyMasked ? (
                    <>
                      <ShieldCheck size={12} className="mt-0.5 shrink-0 text-success" />
                      <span>
                        已保存密钥（脱敏显示）。保持不动即可；输入新值将覆盖旧密钥，保存后接口仅返回脱敏值。
                      </span>
                    </>
                  ) : keySaved ? (
                    <>
                      <ShieldCheck size={12} className="mt-0.5 shrink-0 text-success" />
                      <span>已保存密钥；输入框留空不会清除已保存的密钥。</span>
                    </>
                  ) : section?.api_key ? (
                    <>
                      <KeyRound size={12} className="mt-0.5 shrink-0 text-warning" />
                      <span>已填写新密钥，尚未保存；保存后立即生效。</span>
                    </>
                  ) : (
                    <>
                      <Info size={12} className="mt-0.5 shrink-0" />
                      <span>尚未配置密钥。密钥仅保存在本地数据库 settings 表，接口返回与日志均不暴露明文。</span>
                    </>
                  )}
                </div>
              </div>

              <div className="mb-3 grid gap-3 sm:grid-cols-2">
                <div>
                  <div className="mb-1 flex items-center gap-1.5">
                    <label htmlFor="ai-model" className="text-[12px] font-medium">
                      模型
                    </label>
                    <span className="text-[11px] text-muted">
                      默认 {defaultModel || "需填写"}
                    </span>
                  </div>
                  <Input
                    id="ai-model"
                    placeholder={defaultModel || "如 deepseek-chat / qwen2.5:14b"}
                    value={section?.model ?? ""}
                    onChange={(e) => updateSection({ model: e.target.value })}
                  />
                  {meta.modelPresets.length > 0 && (
                    <div className="mt-1.5 flex flex-wrap gap-1.5">
                      {meta.modelPresets.map((preset) => (
                        <button
                          key={preset}
                          type="button"
                          onClick={() => updateSection({ model: preset })}
                          className={cn(
                            "rounded-full border px-2 py-0.5 text-[11px] transition-colors cursor-pointer",
                            section?.model === preset
                              ? "border-primary bg-primary/10 text-primary"
                              : "border-border text-muted hover:border-primary/50 hover:text-foreground",
                          )}
                        >
                          {preset}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
                <div>
                  <div className="mb-1 flex items-center gap-1.5">
                    <label htmlFor="ai-timeout" className="text-[12px] font-medium">
                      请求超时
                    </label>
                    <span className="text-[11px] text-muted">秒</span>
                  </div>
                  <div className="relative">
                    <Input
                      id="ai-timeout"
                      type="number"
                      min={10}
                      max={600}
                      step={5}
                      className="pr-8"
                      value={current.timeout_seconds}
                      onChange={(e) =>
                        updateDraft({
                          timeout_seconds: e.target.value === "" ? 0 : Number(e.target.value),
                        })
                      }
                      onBlur={() =>
                        updateDraft({
                          timeout_seconds: Math.min(
                            600,
                            Math.max(10, Math.round(Number(current.timeout_seconds) || 120)),
                          ),
                        })
                      }
                    />
                    <Timer
                      size={13}
                      className="pointer-events-none absolute top-1/2 right-2.5 -translate-y-1/2 text-muted"
                    />
                  </div>
                  <div className="mt-1.5 text-[11px] leading-relaxed text-muted">
                    单次 AI 请求的最长等待时间，范围 10–600 秒。
                  </div>
                </div>
              </div>

              <div className="mb-1">
                <div className="mb-1 flex items-center gap-1.5">
                  <label htmlFor="ai-base-url" className="text-[12px] font-medium">
                    Base URL
                  </label>
                  {meta.baseUrlRequired ? (
                    <Badge tone="danger">必填</Badge>
                  ) : (
                    <span className="text-[11px] text-muted">可选</span>
                  )}
                </div>
                <div className="relative">
                  <Globe
                    size={13}
                    className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted"
                  />
                  <Input
                    id="ai-base-url"
                    className="pl-7 font-mono text-[12px]"
                    placeholder={
                      meta.baseUrlRequired
                        ? meta.baseUrlPlaceholder
                        : `${meta.baseUrlPlaceholder}（留空使用官方地址）`
                    }
                    value={section?.base_url ?? ""}
                    onChange={(e) => updateSection({ base_url: e.target.value })}
                  />
                </div>
                <div className="mt-1.5 text-[11px] leading-relaxed text-muted">
                  {meta.baseUrlRequired
                    ? "需指向兼容 OpenAI /chat/completions 协议的接口地址，通常以 /v1 结尾。"
                    : "留空使用官方地址；使用代理、中转服务或自建网关时可在此覆盖。"}
                </div>
              </div>
            </>
          )}

          {/* 操作栏 */}
          <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-border pt-3.5">
            <Button onClick={() => onSave(current)} disabled={saving}>
              <Save size={14} />
              {saving ? "保存中..." : "保存 AI 设置"}
            </Button>
            <Button
              variant="outline"
              onClick={runTest}
              disabled={testAi.isPending}
              title="使用当前表单中的配置（含未保存修改）发起一次连通性测试"
            >
              <Plug size={14} />
              {testAi.isPending ? "测试中..." : "测试连通"}
            </Button>
            <Button variant="ghost" onClick={onReset} disabled={!dirty || saving}>
              <RotateCcw size={13} />
              恢复已保存
            </Button>
            <span className="ml-auto text-[11px] text-muted">
              {dirty ? "存在未保存修改，保存后对新任务生效" : "修改配置后请保存"}
            </span>
          </div>

          {testResult && (
            <div
              role="status"
              className={cn(
                "mt-3 flex items-start gap-2 rounded-md border px-3 py-2 text-[12px]",
                testResult.ok
                  ? "border-success/30 bg-success-bg/60 text-success"
                  : "border-danger/30 bg-danger-bg/60 text-danger",
              )}
            >
              {testResult.ok ? (
                <CheckCircle2 size={15} className="mt-0.5 shrink-0" />
              ) : (
                <AlertTriangle size={15} className="mt-0.5 shrink-0" />
              )}
              <div className="min-w-0">
                <div className="font-medium">
                  {testResult.ok ? "连通测试通过" : "连通测试失败"}
                  {testResult.provider ? ` · ${providerLabel(testResult.provider)}` : ""}
                  {testResult.model ? ` / ${testResult.model}` : ""}
                </div>
                <div className="mt-0.5 break-words opacity-90">
                  {testResult.message}
                  {testResult.ok && typeof testResult.latency_ms === "number"
                    ? ` · 延迟 ${testResult.latency_ms} ms`
                    : ""}
                </div>
              </div>
            </div>
          )}
        </div>
      </div>

      <p className="mt-3 text-[11px] leading-relaxed text-muted/80">
        测试连通会使用当前表单里的配置（包括未保存的修改）；密钥保存在本地数据库 settings 表，
        API 返回时脱敏；不配置时使用 Mock 可离线体验。
      </p>
    </div>
  );
}
