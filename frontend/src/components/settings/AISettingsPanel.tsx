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
  Pencil,
  Plug,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  ShieldCheck,
  Sparkles,
  Timer,
  Trash2,
  type LucideIcon,
} from "lucide-react";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Card";
import { Input, Select } from "@/components/ui/Input";
import {
  activeProviderEntry,
  isProviderKind,
  nextProviderId,
  normalizeAiSettings,
  PROVIDER_KIND_LABELS,
  PROVIDER_KINDS,
  validateAiSettings,
} from "@/lib/aiConfig";
import { api, ApiError } from "@/lib/api";
import type {
  AIProviderEntry,
  AISettings,
  ProviderInfo,
  ProviderKind,
} from "@/lib/types";
import { cn } from "@/lib/utils";

export { normalizeAiSettings };

interface KindMeta {
  title: string;
  description: string;
  icon: LucideIcon;
  accent: string;
  defaultModel: string;
  modelPresets: string[];
  keyPlaceholder: string;
  baseUrlPlaceholder: string;
  baseUrlRequired?: boolean;
}

const KIND_META: Record<ProviderKind, KindMeta> = {
  openai: {
    title: "OpenAI",
    description: "调用 OpenAI 官方 API，可自填 Base URL 走代理或中转。",
    icon: Sparkles,
    accent: "bg-info-bg text-info",
    defaultModel: "gpt-4o-mini",
    modelPresets: ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"],
    keyPlaceholder: "sk-...",
    baseUrlPlaceholder: "https://api.openai.com/v1",
  },
  anthropic: {
    title: "Anthropic",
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
    description:
      "兼容 /chat/completions 协议的第三方服务（DeepSeek、硅基流动、OpenRouter 等）或 Ollama / vLLM 本地服务。",
    icon: Plug,
    accent: "bg-primary/10 text-primary",
    defaultModel: "",
    modelPresets: ["deepseek-chat", "deepseek-reasoner", "qwen2.5:14b", "llama3.1:8b"],
    keyPlaceholder: "服务端密钥（本地模型可留空）",
    baseUrlPlaceholder: "https://api.deepseek.com/v1",
    baseUrlRequired: true,
  },
};

const MOCK_META = {
  title: "Mock 离线演示",
  description: "内置可预期的模拟模型，离线也能跑通全部生成阶段，适合首次体验与流程验证。",
  icon: Cpu as LucideIcon,
  accent: "bg-success-bg text-success",
};

function isMasked(value: string): boolean {
  return value.includes("****") || (/^\*+$/.test(value) && value.length > 0);
}

function kindLabel(kind: string): string {
  return isProviderKind(kind) ? PROVIDER_KIND_LABELS[kind] : kind;
}

function entryConfigured(entry: AIProviderEntry): boolean {
  if (entry.kind === "openai_compatible") {
    return Boolean(entry.api_key.trim() || entry.base_url.trim());
  }
  return Boolean(entry.api_key.trim());
}

interface TestResult {
  ok: boolean;
  message: string;
  provider?: string;
  provider_id?: string;
  provider_name?: string;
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
  const current = normalizeAiSettings(ai);
  const savedNorm = normalizeAiSettings(saved);
  const activeEntry = activeProviderEntry(current);
  const savedActiveEntry = activeProviderEntry(savedNorm);
  const draftActiveEntry = current.providers.find(
    (p) => p.id === current.active_provider_id,
  );

  const [selectedId, setSelectedId] = useState<string>(
    current.active_provider_id || current.providers[0]?.id || "mock",
  );
  const [showKey, setShowKey] = useState(false);
  const [testResult, setTestResult] = useState<TestResult | null>(null);
  const [modelInput, setModelInput] = useState("");
  const [fetchedModels, setFetchedModels] = useState<string[]>([]);
  const [modelsError, setModelsError] = useState<string | null>(null);
  const [modelsHint, setModelsHint] = useState<string | null>(null);
  const [activeNotice, setActiveNotice] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);

  // 切换/删除供应商时清理上一个供应商的临时测试结果与模型候选数据
  const clearTransient = () => {
    setTestResult(null);
    setFetchedModels([]);
    setModelsError(null);
    setModelsHint(null);
    setModelInput("");
  };

  // 选中的供应商被删除或尚未选择时，回退到当前生效项 / 第一条
  useEffect(() => {
    if (selectedId === "mock") return;
    if (!current.providers.some((p) => p.id === selectedId)) {
      const fallback = activeEntry?.id ?? current.providers[0]?.id ?? "mock";
      setSelectedId(fallback);
      clearTransient();
    }
  }, [current.providers, activeEntry, selectedId]);

  const selectedEntry =
    selectedId === "mock"
      ? null
      : (current.providers.find((p) => p.id === selectedId) ?? null);
  const effectiveSelectedId = selectedEntry ? selectedEntry.id : "mock";
  const savedEntry = selectedEntry
    ? savedNorm.providers.find((p) => p.id === selectedEntry.id)
    : null;

  const selectProvider = (id: string) => {
    if (id !== effectiveSelectedId) clearTransient();
    setSelectedId(id);
  };

  const meta = selectedEntry ? KIND_META[selectedEntry.kind] : null;
  const providerInfo = selectedEntry
    ? providers.find((item) => item.name === selectedEntry.kind)
    : undefined;
  const defaultModel = providerInfo?.default_model || meta?.defaultModel || "";
  const dirty = JSON.stringify(current) !== JSON.stringify(savedNorm);

  const testAi = useMutation({
    mutationFn: (config: AISettings) => api.aiTest(config),
    onSuccess: (result) => {
      setTestResult({
        ok: result.ok,
        message: result.message,
        provider: result.provider,
        provider_id: result.provider_id,
        provider_name: result.provider_name,
        model: result.model,
        latency_ms: result.latency_ms,
      });
    },
    onError: (error) => {
      setTestResult({ ok: false, message: (error as ApiError).message });
    },
  });

  const fetchModels = useMutation({
    mutationFn: (config: AISettings) => api.aiModels(config),
    onSuccess: (result) => {
      const list = (Array.isArray(result.models) ? result.models : []).filter(
        (item): item is string => typeof item === "string" && item.trim().length > 0,
      );
      setModelsError(null);
      setFetchedModels(list); // 只更新临时候选列表，绝不自动改写已保存的 models
      if (list.length === 0) {
        setModelsHint("接口返回空模型列表，已保留当前已保存的模型；可手动添加模型 ID");
      } else if (selectedEntry?.model && !list.includes(selectedEntry.model)) {
        setModelsHint(`当前模型 ${selectedEntry.model} 不在接口返回列表中，已保留原模型`);
      } else {
        setModelsHint(null);
      }
    },
    onError: (error) => {
      setModelsError((error as ApiError).message);
      setModelsHint("拉取模型失败，已保留当前已保存的模型列表");
      // 失败时保留上一次拉取的候选列表与已保存模型，只提示错误
    },
  });

  const setProviders = (nextProviders: AIProviderEntry[], nextActive?: string) => {
    const active = nextActive ?? current.active_provider_id;
    const validActive =
      active === "mock" || nextProviders.some((p) => p.id === active)
        ? active
        : (nextProviders[0]?.id ?? "mock");
    setFormError(null);
    onChange({ ...current, providers: nextProviders, active_provider_id: validActive });
  };

  const updateEntry = (patch: Partial<AIProviderEntry>) => {
    if (!selectedEntry) return;
    setTestResult(null);
    if ("api_key" in patch || "base_url" in patch || "kind" in patch) {
      // 凭证/地址/类型变了，之前拉取的模型列表不再可信
      setFetchedModels([]);
      setModelsError(null);
      setModelsHint(null);
    }
    setProviders(
      current.providers.map((p) =>
        p.id === selectedEntry.id ? { ...p, ...patch } : p,
      ),
    );
  };

  const addProvider = () => {
    const id = nextProviderId("openai_compatible", current.providers.map((p) => p.id));
    const entry: AIProviderEntry = {
      id,
      name: "新供应商",
      kind: "openai_compatible",
      api_key: "",
      base_url: "",
      model: "",
      models: [],
    };
    setProviders([...current.providers, entry]);
    setSelectedId(id);
    setShowKey(false);
    clearTransient();
  };

  const removeProvider = (id: string) => {
    const removed = current.providers.find((p) => p.id === id);
    const remaining = current.providers.filter((p) => p.id !== id);
    const wasActive = current.active_provider_id === id;
    const nextActive = wasActive ? (remaining[0]?.id ?? "mock") : current.active_provider_id;
    setProviders(remaining, nextActive);
    if (selectedId === id) {
      setSelectedId(nextActive === "mock" ? (remaining[0]?.id ?? "mock") : nextActive);
    }
    if (wasActive) {
      const fallbackName =
        nextActive === "mock"
          ? MOCK_META.title
          : (remaining.find((p) => p.id === nextActive)?.name ?? "第一条供应商");
      setActiveNotice(
        `已删除当前生效供应商「${removed?.name ?? id}」，生效项回退到「${fallbackName}」`,
      );
    } else {
      setActiveNotice(null);
    }
    clearTransient();
  };

  const switchActive = (id: string) => {
    const candidate: AISettings = {
      ...current,
      active_provider_id: id,
      provider:
        id === "mock"
          ? "mock"
          : (current.providers.find((p) => p.id === id)?.kind ?? "mock"),
    };
    const errors = validateAiSettings(candidate);
    if (errors.length > 0) {
      setFormError(errors[0]);
      return;
    }
    setFormError(null);
    setActiveNotice(null);
    clearTransient();
    onChange(candidate);
    onSave(candidate);
  };

  const saveAll = () => {
    const errors = validateAiSettings(current);
    if (errors.length > 0) {
      setFormError(errors[0]);
      return;
    }
    setFormError(null);
    onSave(current);
  };

  const runTest = () => {
    setTestResult(null);
    testAi.mutate({
      ...current,
      active_provider_id: effectiveSelectedId,
      provider: effectiveSelectedId === "mock" ? "mock" : (selectedEntry?.kind ?? "mock"),
    });
  };

  const addModel = (raw: string) => {
    if (!selectedEntry) return;
    const value = raw.trim();
    if (!value) return;
    const models = selectedEntry.models.includes(value)
      ? selectedEntry.models
      : [...selectedEntry.models, value];
    updateEntry({ models, model: value });
    setModelInput("");
  };

  const removeModel = (name: string) => {
    if (!selectedEntry) return;
    const models = selectedEntry.models.filter((item) => item !== name);
    const removingCurrent = selectedEntry.model === name;
    const fallback = models[0] ?? "";
    const model = removingCurrent ? fallback : selectedEntry.model;
    updateEntry({ models, model });
    setModelsHint(
      removingCurrent
        ? `已删除当前模型 ${name}，当前模型${fallback ? `回退为 ${fallback}` : "已清空，请手动添加模型 ID"}`
        : `已删除模型 ${name}，当前模型保持不变`,
    );
  };

  const keySaved = Boolean(savedEntry?.api_key?.trim());
  const keyMasked = Boolean(selectedEntry && isMasked(selectedEntry.api_key));
  const availablePresets =
    selectedEntry && meta
      ? meta.modelPresets.filter((preset) => !selectedEntry.models.includes(preset))
      : [];

  const resultLabel = testResult
    ? testResult.provider_name ||
      (testResult.provider_id &&
        current.providers.find((p) => p.id === testResult.provider_id)?.name) ||
      (testResult.provider ? kindLabel(testResult.provider) : "")
    : "";

  return (
    <div>
      {/* 当前生效状态 */}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-muted-bg/50 px-3 py-2.5">
        <div className="flex min-w-0 items-center gap-2.5">
          <span
            className={cn(
              "flex h-8 w-8 shrink-0 items-center justify-center rounded-md",
              savedActiveEntry ? KIND_META[savedActiveEntry.kind].accent : MOCK_META.accent,
            )}
          >
            {savedActiveEntry ? (
              (() => {
                const Icon = KIND_META[savedActiveEntry.kind].icon;
                return <Icon size={16} />;
              })()
            ) : (
              <MOCK_META.icon size={16} />
            )}
          </span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-1.5 text-[13px] font-medium">
              <span>
                当前生效：
                {savedActiveEntry
                  ? `${savedActiveEntry.name}（${kindLabel(savedActiveEntry.kind)}）`
                  : MOCK_META.title}
              </span>
              <span className="truncate text-[12px] font-normal text-muted">
                {savedActiveEntry
                  ? savedActiveEntry.model
                    ? `· 模型 ${savedActiveEntry.model}`
                    : "· 默认模型"
                  : "· 离线演示模型"}
              </span>
            </div>
            <div className="mt-0.5 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11px] text-muted">
              <span className="inline-flex items-center gap-1">
                <Timer size={11} /> 超时 {savedNorm.timeout_seconds}s
              </span>
              <span className="inline-flex items-center gap-1">
                <KeyRound size={11} />
                {!savedActiveEntry
                  ? "无需密钥"
                  : entryConfigured(savedActiveEntry)
                    ? "凭证已配置"
                    : "尚未配置凭证"}
              </span>
            </div>
          </div>
        </div>
        <Badge tone={dirty ? "warning" : "success"}>
          {dirty
            ? current.active_provider_id !== savedNorm.active_provider_id
              ? `待切换为 ${
                  draftActiveEntry?.name ??
                  (current.active_provider_id === "mock" ? MOCK_META.title : "新供应商")
                }`
              : "有未保存修改"
            : "配置已保存"}
        </Badge>
      </div>

      {activeNotice && (
        <div
          role="status"
          className="mb-3 rounded-md border border-warning/30 bg-warning-bg/50 px-3 py-2 text-[12px] text-warning"
        >
          {activeNotice}
        </div>
      )}

      {/* 供应商列表 */}
      <div className="mb-3 rounded-lg border border-border bg-white">
        <div className="flex items-center justify-between gap-2 border-b border-border px-3.5 py-2.5">
          <div>
            <div className="text-[13px] font-semibold">模型供应商</div>
            <div className="mt-0.5 text-[11px] text-muted">
              可保存多个供应商（官方 API、第三方兼容服务、本地模型），随时切换当前生效项。
            </div>
          </div>
          <Button type="button" variant="outline" size="sm" onClick={addProvider}>
            <Plus size={13} />
            添加供应商
          </Button>
        </div>
        <div className="divide-y divide-border">
          {/* Mock 内置选项 */}
          <div
            className={cn(
              "flex cursor-pointer flex-wrap items-center gap-2 px-3.5 py-2.5 transition-colors",
              effectiveSelectedId === "mock"
                ? "bg-primary/[0.03]"
                : "hover:bg-muted-bg/40",
            )}
            onClick={() => selectProvider("mock")}
          >
            <span
              className={cn(
                "flex h-7 w-7 shrink-0 items-center justify-center rounded-md",
                MOCK_META.accent,
              )}
            >
              <MOCK_META.icon size={14} />
            </span>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[12.5px] font-medium">{MOCK_META.title}</span>
                {savedNorm.active_provider_id === "mock" && (
                  <Badge tone="primary">使用中</Badge>
                )}
                {effectiveSelectedId === "mock" && <Badge tone="muted">正在查看</Badge>}
              </div>
              <div className="mt-0.5 text-[11px] text-muted">免配置 · 离线可用</div>
            </div>
            {savedNorm.active_provider_id !== "mock" && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={(e) => {
                  e.stopPropagation();
                  switchActive("mock");
                }}
                disabled={saving}
              >
                设为当前
              </Button>
            )}
          </div>

          {current.providers.length === 0 && (
            <div className="px-3.5 py-4 text-[12px] text-muted">
              还没有配置供应商。点击右上角「添加供应商」添加一个 OpenAI / Anthropic / OpenAI
              兼容接口。
            </div>
          )}

          {current.providers.map((entry) => {
            const entryMeta = KIND_META[entry.kind];
            const Icon = entryMeta.icon;
            const isActiveSaved = savedNorm.active_provider_id === entry.id;
            const isSelected = effectiveSelectedId === entry.id;
            return (
              <div
                key={entry.id}
                className={cn(
                  "flex cursor-pointer flex-wrap items-center gap-2 px-3.5 py-2.5 transition-colors",
                  isSelected ? "bg-primary/[0.03]" : "hover:bg-muted-bg/40",
                )}
                onClick={() => selectProvider(entry.id)}
              >
                <span
                  className={cn(
                    "flex h-7 w-7 shrink-0 items-center justify-center rounded-md",
                    entryMeta.accent,
                  )}
                >
                  <Icon size={14} />
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="truncate text-[12.5px] font-medium" title={entry.name}>
                      {entry.name}
                    </span>
                    <Badge tone="muted">{kindLabel(entry.kind)}</Badge>
                    {isActiveSaved && <Badge tone="primary">使用中</Badge>}
                    {isSelected && <Badge tone="muted">正在查看</Badge>}
                    {!entryConfigured(entry) && <Badge tone="warning">缺少凭证</Badge>}
                  </div>
                  <div className="mt-0.5 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11px] text-muted">
                    <span className="truncate">
                      {entry.base_url.trim() || entryMeta.baseUrlPlaceholder}
                    </span>
                    <span>模型 {entry.model || entryMeta.defaultModel || "未设置"}</span>
                    {entry.models.length > 0 && (
                      <span>{entry.models.length} 个候选模型</span>
                    )}
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  {!isActiveSaved && (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={(e) => {
                        e.stopPropagation();
                        switchActive(entry.id);
                      }}
                      disabled={saving}
                      title="切换为当前生效供应商并保存配置"
                    >
                      设为当前
                    </Button>
                  )}
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={(e) => {
                      e.stopPropagation();
                      setSelectedId(entry.id);
                    }}
                    title="编辑该供应商"
                  >
                    <Pencil size={12} />
                    编辑
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    aria-label={`删除供应商 ${entry.name}`}
                    title="删除该供应商"
                    className="text-muted hover:text-danger"
                    onClick={(e) => {
                      e.stopPropagation();
                      removeProvider(entry.id);
                    }}
                  >
                    <Trash2 size={13} />
                  </Button>
                </div>
              </div>
            );
          })}
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border px-3.5 py-2.5">
          <div className="flex items-center gap-2">
            <label htmlFor="ai-timeout" className="text-[12px] font-medium">
              请求超时
            </label>
            <div className="relative w-28">
              <Input
                id="ai-timeout"
                type="number"
                min={10}
                max={600}
                step={5}
                className="pr-8"
                value={current.timeout_seconds}
                onChange={(e) =>
                  onChange({
                    ...current,
                    timeout_seconds: e.target.value === "" ? 0 : Number(e.target.value),
                  })
                }
                onBlur={() =>
                  onChange({
                    ...current,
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
            <span className="text-[11px] text-muted">秒（全局，10–600）</span>
          </div>
          <span className="text-[11px] text-muted">
            切换供应商后对新任务生效；运行中的任务按创建时的快照继续
          </span>
        </div>
      </div>

      {/* 选中供应商的配置 */}
      <div className="rounded-lg border border-border bg-white">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-3.5 py-2.5">
          <div className="flex min-w-0 items-center gap-2">
            <span className="text-[13px] font-semibold">
              {selectedEntry ? `${selectedEntry.name} 配置` : MOCK_META.title}
            </span>
            {selectedEntry && (
              <code className="rounded bg-muted-bg px-1.5 py-0.5 text-[10px] text-muted">
                id: {selectedEntry.id}
              </code>
            )}
          </div>
          {!selectedEntry ? (
            <Badge tone="success">始终可用</Badge>
          ) : keySaved || keyMasked ? (
            <Badge tone="success">凭证已保存</Badge>
          ) : (
            <Badge tone="warning">缺少凭证</Badge>
          )}
        </div>

        <div className="p-3.5">
          {!selectedEntry ? (
            <div className="flex items-start gap-2.5 rounded-md border border-success/25 bg-success-bg/50 px-3 py-2.5 text-[12px] leading-relaxed text-foreground">
              <Info size={15} className="mt-0.5 shrink-0 text-success" />
              <div>
                Mock 模式无需任何凭证，所有阶段返回可预期的演示内容。
                切换到其他供应商并保存后，新发起的生成任务会调用真实模型；已有任务结果不受影响。
              </div>
            </div>
          ) : (
            <>
              <div className="mb-3 grid gap-3 sm:grid-cols-[1fr_190px]">
                <div>
                  <label
                    htmlFor="ai-provider-name"
                    className="mb-1 block text-[12px] font-medium"
                  >
                    供应商名称
                  </label>
                  <Input
                    id="ai-provider-name"
                    value={selectedEntry.name}
                    placeholder="如 DeepSeek 官方 / 硅基流动 / 本地 Ollama"
                    onChange={(e) => updateEntry({ name: e.target.value })}
                  />
                  <div className="mt-1.5 text-[11px] leading-relaxed text-muted">
                    仅用于区分不同供应商，不影响调用。
                  </div>
                </div>
                <div>
                  <label
                    htmlFor="ai-provider-kind"
                    className="mb-1 block text-[12px] font-medium"
                  >
                    接口类型
                  </label>
                  <Select
                    id="ai-provider-kind"
                    value={selectedEntry.kind}
                    onChange={(e) => {
                      const nextKind = e.target.value;
                      if (!isProviderKind(nextKind)) return;
                      const prevDefault = KIND_META[selectedEntry.kind].title;
                      const nextDefault = KIND_META[nextKind].title;
                      updateEntry({
                        kind: nextKind,
                        // 名称仍是默认标签时跟随类型更新
                        name:
                          selectedEntry.name === prevDefault || !selectedEntry.name.trim()
                            ? nextDefault
                            : selectedEntry.name,
                      });
                    }}
                  >
                    {PROVIDER_KINDS.map((kind) => (
                      <option key={kind} value={kind}>
                        {KIND_META[kind].title}
                      </option>
                    ))}
                  </Select>
                  <div className="mt-1.5 text-[11px] leading-relaxed text-muted">
                    {meta?.description}
                  </div>
                </div>
              </div>

              <div className="mb-3">
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label htmlFor="ai-api-key" className="text-[12px] font-medium">
                    API Key
                  </label>
                  {(keySaved || keyMasked) && (
                    <button
                      type="button"
                      className="cursor-pointer text-[11px] text-muted underline-offset-2 hover:text-danger hover:underline"
                      onClick={() => updateEntry({ api_key: "" })}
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
                    placeholder={meta?.keyPlaceholder}
                    value={selectedEntry.api_key}
                    onChange={(e) => updateEntry({ api_key: e.target.value })}
                  />
                  <button
                    type="button"
                    aria-label={showKey ? "隐藏 API Key" : "显示 API Key"}
                    className="absolute top-1/2 right-1.5 flex h-6 w-6 -translate-y-1/2 cursor-pointer items-center justify-center rounded text-muted transition-colors hover:bg-muted-bg hover:text-foreground"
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
                  ) : selectedEntry.api_key ? (
                    <>
                      <KeyRound size={12} className="mt-0.5 shrink-0 text-warning" />
                      <span>已填写新密钥，尚未保存；保存后立即生效。</span>
                    </>
                  ) : (
                    <>
                      <Info size={12} className="mt-0.5 shrink-0" />
                      <span>
                        尚未配置密钥。密钥仅保存在本地数据库 settings 表，接口返回与日志均不暴露明文。
                      </span>
                    </>
                  )}
                </div>
              </div>

              <div className="mb-3">
                <div className="mb-1 flex items-center gap-1.5">
                  <label htmlFor="ai-base-url" className="text-[12px] font-medium">
                    Base URL
                  </label>
                  {meta?.baseUrlRequired ? (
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
                      meta?.baseUrlRequired
                        ? meta.baseUrlPlaceholder
                        : `${meta?.baseUrlPlaceholder ?? ""}（留空使用官方地址）`
                    }
                    value={selectedEntry.base_url}
                    onChange={(e) => updateEntry({ base_url: e.target.value })}
                  />
                </div>
                <div className="mt-1.5 text-[11px] leading-relaxed text-muted">
                  {meta?.baseUrlRequired
                    ? "需指向兼容 OpenAI /chat/completions 协议的接口地址，通常以 /v1 结尾。"
                    : "留空使用官方地址；使用代理、中转服务或自建网关时可在此覆盖。"}
                </div>
              </div>

              {/* 多模型管理 */}
              <div className="rounded-md border border-border bg-muted-bg/30 p-3">
                <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <label htmlFor="ai-model" className="text-[12px] font-medium">
                      当前模型
                    </label>
                    <span className="truncate text-[11px] text-muted">
                      {selectedEntry.models.length > 0
                        ? `已配置 ${selectedEntry.models.length} 个模型，可随时切换`
                        : `默认 ${defaultModel || "需添加模型"}`}
                    </span>
                  </div>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => {
                      setModelsError(null);
                      fetchModels.mutate({
                        ...current,
                        active_provider_id: selectedEntry.id,
                        provider: selectedEntry.kind,
                      });
                    }}
                    disabled={fetchModels.isPending}
                    title="使用当前供应商的接口地址与密钥请求 /models 获取可用模型"
                  >
                    <RefreshCw
                      size={12}
                      className={fetchModels.isPending ? "animate-spin" : undefined}
                    />
                    {fetchModels.isPending ? "拉取中..." : "从接口拉取模型"}
                  </Button>
                </div>

                <div className="flex items-center gap-2">
                  <Select
                    id="ai-model"
                    aria-label="当前模型"
                    className="font-mono text-[12px]"
                    value={selectedEntry.model}
                    onChange={(e) => updateEntry({ model: e.target.value })}
                  >
                    {selectedEntry.models.length === 0 ? (
                      <option value="">
                        {defaultModel ? `默认模型（${defaultModel}）` : "尚未添加模型，请先添加"}
                      </option>
                    ) : (
                      selectedEntry.models.map((item) => (
                        <option key={item} value={item}>
                          {item}
                        </option>
                      ))
                    )}
                  </Select>
                  {selectedEntry.model && selectedEntry.models.length > 0 && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      aria-label="移除当前模型"
                      title="从已配置模型列表中移除当前模型"
                      className="shrink-0 text-muted hover:text-danger"
                      onClick={() => removeModel(selectedEntry.model)}
                    >
                      <Trash2 size={13} />
                    </Button>
                  )}
                </div>

                <div className="mt-2 flex items-center gap-2">
                  <Input
                    id="ai-model-input"
                    aria-label="添加模型"
                    className="font-mono text-[12px]"
                    placeholder="输入模型 ID 添加，如 deepseek-chat"
                    value={modelInput}
                    onChange={(e) => setModelInput(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        e.preventDefault();
                        addModel(modelInput);
                      }
                    }}
                  />
                  <Button
                    type="button"
                    variant="outline"
                    className="shrink-0"
                    onClick={() => addModel(modelInput)}
                    disabled={!modelInput.trim()}
                  >
                    <Plus size={13} />
                    添加
                  </Button>
                </div>

                {availablePresets.length > 0 && (
                  <div className="mt-2 flex flex-wrap items-center gap-1.5">
                    <span className="text-[11px] text-muted">常用：</span>
                    {availablePresets.map((preset) => (
                      <button
                        key={preset}
                        type="button"
                        onClick={() => addModel(preset)}
                        className="cursor-pointer rounded-full border border-border bg-white px-2 py-0.5 text-[11px] text-muted transition-colors hover:border-primary/50 hover:text-foreground"
                      >
                        + {preset}
                      </button>
                    ))}
                  </div>
                )}

                {fetchedModels.length > 0 && (
                  <div className="mt-2 rounded-md border border-border bg-white p-2">
                    <div className="mb-1.5 text-[11px] text-muted">
                      接口返回 {fetchedModels.length} 个模型，点击添加到已配置列表
                      {fetchedModels.every((item) => selectedEntry.models.includes(item))
                        ? "（已全部添加）"
                        : ""}
                    </div>
                    <div className="flex max-h-24 flex-wrap gap-1.5 overflow-y-auto">
                      {fetchedModels.map((item) => {
                        const added = selectedEntry.models.includes(item);
                        return (
                          <button
                            key={item}
                            type="button"
                            disabled={added}
                            onClick={() => addModel(item)}
                            className={cn(
                              "rounded-full border px-2 py-0.5 font-mono text-[11px] transition-colors",
                              added
                                ? "cursor-default border-success/30 bg-success-bg/50 text-success"
                                : "cursor-pointer border-border text-muted hover:border-primary/50 hover:text-foreground",
                            )}
                          >
                            {added ? "✓ " : "+ "}
                            {item}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                )}

                {modelsHint && !modelsError && (
                  <div
                    role="status"
                    className="mt-2 flex items-start gap-1.5 text-[11px] leading-relaxed text-warning"
                  >
                    <Info size={12} className="mt-0.5 shrink-0" />
                    <span className="break-words">{modelsHint}</span>
                  </div>
                )}

                {modelsError && (
                  <div
                    role="alert"
                    className="mt-2 flex items-start gap-1.5 text-[11px] leading-relaxed text-danger"
                  >
                    <AlertTriangle size={12} className="mt-0.5 shrink-0" />
                    <span className="break-words">拉取模型失败：{modelsError}</span>
                  </div>
                )}

                <p className="mt-2 text-[11px] leading-relaxed text-muted">
                  同一个 API 凭证可配置多个模型，这里选中的模型用于后续生成任务；切换模型无需重新填写密钥。
                </p>
              </div>
            </>
          )}

          {/* 操作栏 */}
          <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-border pt-3.5">
            <Button onClick={saveAll} disabled={saving}>
              <Save size={14} />
              {saving ? "保存中..." : "保存 AI 设置"}
            </Button>
            <Button
              variant="outline"
              onClick={runTest}
              disabled={testAi.isPending}
              title="使用当前供应商的表单配置（含未保存修改）发起一次连通性测试"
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

          {formError && (
            <div
              role="alert"
              className="mt-3 flex items-start gap-2 rounded-md border border-danger/30 bg-danger-bg/60 px-3 py-2 text-[12px] text-danger"
            >
              <AlertTriangle size={14} className="mt-0.5 shrink-0" />
              <span>{formError}</span>
            </div>
          )}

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
                  {resultLabel ? ` · ${resultLabel}` : ""}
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
        可保存多个供应商并随时切换当前生效项（「设为当前」会立即保存）。
        测试连通会使用当前查看的供应商配置（包括未保存的修改）；密钥保存在本地数据库 settings 表，
        API 返回时脱敏；不配置时使用 Mock 可离线体验。
      </p>
    </div>
  );
}
