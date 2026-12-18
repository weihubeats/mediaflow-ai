import { describe, expect, it } from "vitest";

import {
  activeProviderEntry,
  nextProviderId,
  normalizeAiSettings,
  validateAiSettings,
} from "@/lib/aiConfig";
import type { AIProviderEntry, AISettings } from "@/lib/types";

const deepseek: AIProviderEntry = {
  id: "deepseek",
  name: "DeepSeek",
  kind: "openai_compatible",
  api_key: "sk-deep-11112222",
  base_url: "https://api.deepseek.com/v1",
  model: "deepseek-chat",
  models: ["deepseek-chat", "deepseek-reasoner"],
};
const silicon: AIProviderEntry = {
  id: "siliconflow",
  name: "硅基流动",
  kind: "openai_compatible",
  api_key: "sk-sili-33334444",
  base_url: "https://api.siliconflow.cn/v1",
  model: "v3",
  models: ["v3"],
};

function settings(overrides: Partial<AISettings> = {}): AISettings {
  return {
    active_provider_id: "deepseek",
    provider: "openai_compatible",
    timeout_seconds: 120,
    providers: [deepseek, silicon],
    ...overrides,
  };
}

describe("多 Provider 配置校验与 ID 一致性", () => {
  it("重复 id 明确报错，normalize 不静默改名", () => {
    const raw = settings({ providers: [deepseek, { ...silicon, id: "deepseek" }] });
    const normalized = normalizeAiSettings(raw);
    // 不静默重命名：两个 id 仍是重复的原始输入
    expect(normalized.providers.map((p) => p.id)).toEqual(["deepseek", "deepseek"]);
    expect(validateAiSettings(normalized)).toContain("供应商 id 重复：deepseek");
  });

  it("active_provider_id 指向不存在的供应商明确报错", () => {
    const errors = validateAiSettings(settings({ active_provider_id: "ghost" }));
    expect(errors).toContain("当前生效的供应商不存在，请重新选择");
  });

  it("非法 id 字符/长度、name 长度、超时、base_url 均报错", () => {
    expect(validateAiSettings(settings({ providers: [{ ...deepseek, id: "has space" }] }))).toEqual(
      expect.arrayContaining([expect.stringContaining("供应商 id 非法")]),
    );
    expect(validateAiSettings(settings({ providers: [{ ...deepseek, id: "mock" }] }))).toEqual(
      expect.arrayContaining([expect.stringContaining("供应商 id 非法")]),
    );
    expect(validateAiSettings(settings({ providers: [{ ...deepseek, name: "x".repeat(81) }] }))).toEqual(
      expect.arrayContaining([expect.stringContaining("供应商名称长度")]),
    );
    expect(validateAiSettings(settings({ timeout_seconds: 9999 }))).toEqual(
      expect.arrayContaining([expect.stringContaining("请求超时")]),
    );
    expect(
      validateAiSettings(settings({ providers: [{ ...deepseek, base_url: "ftp://evil" }] })),
    ).toEqual(expect.arrayContaining([expect.stringContaining("Base URL")]));
  });

  it("未知 kind 在校验中明确报错，不自动转为兼容接口", () => {
    const raw = settings();
    const providers = [{ ...deepseek, kind: "gemini" }] as unknown as AIProviderEntry[];
    const errors = validateAiSettings({ ...raw, providers });
    expect(errors.some((e) => e.includes("不受支持") && e.includes("gemini"))).toBe(true);
  });

  it("删除当前供应商时 active 自动回退到剩余第一条", () => {
    const removed = normalizeAiSettings({
      ...settings(),
      active_provider_id: "siliconflow",
      providers: [deepseek], // siliconflow 已删除
    });
    expect(removed.active_provider_id).toBe("deepseek");
    expect(activeProviderEntry(removed)?.id).toBe("deepseek");
    expect(validateAiSettings(removed)).toEqual([]);
  });

  it("删除非当前供应商时 active 保持不变", () => {
    const kept = normalizeAiSettings({ ...settings(), providers: [deepseek] });
    expect(kept.active_provider_id).toBe("deepseek");
  });

  it("旧结构（provider + 三槽位）可迁移并正确指向 active", () => {
    const legacy = normalizeAiSettings({
      provider: "openai",
      openai: { api_key: "sk-real", model: "gpt-4o", base_url: "" },
      timeout_seconds: 60,
    });
    expect(legacy.active_provider_id).toBe("openai");
    expect(activeProviderEntry(legacy)?.model).toBe("gpt-4o");
    expect(legacy.providers.map((p) => p.id)).toEqual(["openai", "anthropic"]);
    expect(validateAiSettings(legacy)).toEqual([]);
  });

  it("nextProviderId 生成未占用 id", () => {
    expect(nextProviderId("openai_compatible", ["custom-1", "custom-2"])).toBe("custom-3");
    expect(nextProviderId("openai", ["openai-1"])).toBe("openai-2");
  });
});
