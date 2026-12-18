import type { AIProviderEntry, AISettings, ProviderKind } from "./types";

export const PROVIDER_KINDS: ProviderKind[] = ["openai", "anthropic", "openai_compatible"];

export const PROVIDER_KIND_LABELS: Record<ProviderKind, string> = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  openai_compatible: "OpenAI 兼容接口",
};

export const PROVIDER_KIND_DEFAULT_MODELS: Record<ProviderKind, string> = {
  openai: "gpt-4o-mini",
  anthropic: "claude-sonnet-4-20250514",
  openai_compatible: "",
};

export function isProviderKind(value: unknown): value is ProviderKind {
  return typeof value === "string" && (PROVIDER_KINDS as string[]).includes(value);
}

function cleanModels(raw: unknown): string[] {
  if (!Array.isArray(raw)) return [];
  const out: string[] = [];
  for (const item of raw) {
    if (typeof item !== "string") continue;
    const value = item.trim();
    if (value && !out.includes(value)) out.push(value);
  }
  return out;
}

export function normalizeProviderEntry(
  raw: unknown,
  fallbackId: string,
): AIProviderEntry | null {
  if (!raw || typeof raw !== "object") return null;
  const obj = raw as Record<string, unknown>;
  const kind: ProviderKind = isProviderKind(obj.kind) ? obj.kind : "openai_compatible";
  const id = typeof obj.id === "string" && obj.id.trim() ? obj.id.trim() : fallbackId;
  if (id === "mock") return null; // Mock 是内置选项，不进入用户供应商列表
  const name =
    typeof obj.name === "string" && obj.name.trim()
      ? obj.name.trim()
      : PROVIDER_KIND_LABELS[kind];
  const models = cleanModels(obj.models);
  const rawModel = typeof obj.model === "string" ? obj.model.trim() : "";
  const model = rawModel || models[0] || PROVIDER_KIND_DEFAULT_MODELS[kind];
  if (model && !models.includes(model)) models.unshift(model);
  return {
    id,
    name,
    kind,
    api_key: typeof obj.api_key === "string" ? obj.api_key : "",
    base_url: typeof obj.base_url === "string" ? obj.base_url : "",
    model,
    models,
  };
}

function legacyEntries(obj: Record<string, unknown>): AIProviderEntry[] {
  const entries: AIProviderEntry[] = [];
  for (const kind of PROVIDER_KINDS) {
    const section = (obj[kind] && typeof obj[kind] === "object"
      ? obj[kind]
      : {}) as Record<string, unknown>;
    if (
      kind === "openai_compatible" &&
      !section.api_key &&
      !section.base_url &&
      !section.model &&
      !(Array.isArray(section.models) && section.models.length > 0)
    ) {
      // 旧结构里完全没配置过的 openai_compatible 空槽位不派生成条目，
      // 否则「兼容接口必须填 Base URL」的校验会被它永久拦住
      continue;
    }
    const entry = normalizeProviderEntry(
      {
        id: kind,
        name: PROVIDER_KIND_LABELS[kind],
        kind,
        api_key: section.api_key,
        base_url: section.base_url,
        model: section.model,
        models: section.models,
      },
      kind,
    );
    if (entry) entries.push(entry);
  }
  return entries;
}

export function normalizeAiSettings(raw: unknown): AISettings {
  const obj = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const rawProviders = Array.isArray(obj.providers) ? obj.providers : null;
  let providers: AIProviderEntry[];
  if (rawProviders) {
    // 不静默重命名用户 id：重复 id 交由 validateAiSettings 明确报错，由用户自行修正
    providers = rawProviders
      .map((item, index) => normalizeProviderEntry(item, `provider-${index + 1}`))
      .filter((entry): entry is AIProviderEntry => entry !== null);
  } else {
    providers = legacyEntries(obj);
  }
  const timeout = Number(obj.timeout_seconds);
  const rawActive =
    typeof obj.active_provider_id === "string" && obj.active_provider_id.trim()
      ? obj.active_provider_id.trim()
      : "";
  const legacyProvider = typeof obj.provider === "string" ? obj.provider : "";
  let active = rawActive;
  if (!active) {
    if (legacyProvider === "mock" || !legacyProvider) {
      active = "mock";
    } else {
      const match = providers.find(
        (p) => p.id === legacyProvider || p.kind === legacyProvider,
      );
      active = match?.id ?? (providers[0]?.id || "mock");
    }
  }
  if (active !== "mock" && !providers.some((p) => p.id === active)) {
    const legacyMatch = providers.find(
      (p) => p.id === legacyProvider || p.kind === legacyProvider,
    );
    active = legacyMatch?.id ?? (providers[0]?.id || "mock");
  }
  return {
    active_provider_id: active,
    provider: active === "mock" ? "mock" : (providers.find((p) => p.id === active)?.kind ?? "mock"),
    timeout_seconds: Number.isFinite(timeout) && timeout > 0 ? timeout : 120,
    providers,
  };
}

/** 当前生效的供应商条目；Mock 生效时返回 null */
export function activeProviderEntry(ai: AISettings): AIProviderEntry | null {
  if (ai.active_provider_id === "mock") return null;
  return ai.providers.find((p) => p.id === ai.active_provider_id) ?? null;
}

/** 生成一个未被占用的供应商 id */
export function nextProviderId(kind: ProviderKind, existing: string[]): string {
  const base = kind === "openai_compatible" ? "custom" : kind;
  let index = 1;
  let id = `${base}-${index}`;
  while (existing.includes(id) || id === "mock") {
    index += 1;
    id = `${base}-${index}`;
  }
  return id;
}

const PROVIDER_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;

/** 校验当前草稿里的供应商配置，返回错误信息；空数组表示可保存 */
export function validateAiSettings(ai: AISettings): string[] {
  const errors: string[] = [];
  const ids = new Set<string>();
  for (const entry of ai.providers) {
    const label = entry.name?.trim() || entry.id;
    if (ids.has(entry.id)) errors.push(`供应商 id 重复：${entry.id}`);
    ids.add(entry.id);
    if (!PROVIDER_ID_PATTERN.test(entry.id) || entry.id === "mock") {
      errors.push(`供应商 id 非法：${entry.id || "(空)"}（1–64 位字母、数字、下划线或连字符）`);
    }
    if (!entry.name?.trim() || entry.name.trim().length > 80) {
      errors.push("供应商名称长度必须在 1–80 字符之间");
    }
    if (!isProviderKind(entry.kind)) {
      errors.push(`「${label}」的供应商类型不受支持：${entry.kind}`);
    }
    if (entry.api_key.length > 4096) errors.push(`「${label}」的 API Key 不能超过 4096 字符`);
    const baseUrl = entry.base_url.trim();
    if (baseUrl.length > 2048) errors.push(`「${label}」的 Base URL 不能超过 2048 字符`);
    if (baseUrl && !/^https?:\/\//i.test(baseUrl)) {
      errors.push(`「${label}」的 Base URL 必须以 http:// 或 https:// 开头`);
    }
    if (entry.kind === "openai_compatible" && !baseUrl) {
      errors.push(`「${label}」是 OpenAI 兼容接口，必须填写 Base URL`);
    }
    if (entry.models.length > 100) errors.push(`「${label}」的模型列表最多 100 个`);
    for (const model of entry.models) {
      if (!model.trim() || model.trim().length > 200) {
        errors.push(`「${label}」包含非法模型 ID`);
        break;
      }
    }
    if (entry.model.length > 200) errors.push(`「${label}」的当前模型 ID 不能超过 200 字符`);
  }
  const timeout = Number(ai.timeout_seconds);
  if (!Number.isFinite(timeout) || timeout <= 0 || timeout > 3600) {
    errors.push("请求超时必须在 0–3600 秒之间");
  }
  if (ai.active_provider_id !== "mock" && !ids.has(ai.active_provider_id)) {
    errors.push("当前生效的供应商不存在，请重新选择");
  }
  return errors;
}
