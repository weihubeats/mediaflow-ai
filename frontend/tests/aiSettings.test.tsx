import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SettingsPage } from "@/pages/SettingsPage";

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

interface Call {
  method: string;
  path: string;
  body: Record<string, unknown> | null;
}

function maskKey(value: string): string {
  if (!value) return "";
  if (value.includes("****")) return value;
  if (value.length <= 8) return "*".repeat(value.length);
  return `${value.slice(0, 4)}****${value.slice(-4)}`;
}

function baseProviders() {
  return [
    {
      name: "mock",
      label: "Mock（离线演示）",
      requires_key: false,
      requires_base_url: false,
      default_model: "mock-1",
    },
    {
      name: "openai",
      label: "OpenAI",
      requires_key: true,
      requires_base_url: false,
      default_model: "gpt-4o-mini",
    },
    {
      name: "anthropic",
      label: "Anthropic",
      requires_key: true,
      requires_base_url: false,
      default_model: "claude-sonnet-4-20250514",
    },
    {
      name: "openai_compatible",
      label: "OpenAI-Compatible（自定义接口）",
      requires_key: true,
      requires_base_url: true,
      default_model: "",
    },
  ];
}

function makeSettings(ai: Record<string, unknown>) {
  return {
    ai,
    trending: {
      enabled: false,
      sources: [],
      max_per_source: 10,
      schedule_interval_minutes: 0,
      rss_feeds: [],
      custom_rss_feeds: [],
    },
    backup: { interval_hours: 24, retention: 10 },
    github: {},
    reader: { enabled: true, base_url: "https://r.jina.ai", api_key: "" },
    twitter: { bearer_token: "", extract_base_url: "" },
    publish: {
      wechat: {
        app_id: "",
        app_secret: "",
        thumb_media_id: "",
        author: "",
        publish_mode: "publish",
      },
      twitter: {
        consumer_key: "",
        consumer_secret: "",
        access_token: "",
        access_token_secret: "",
      },
      wordpress: {
        base_url: "",
        username: "",
        application_password: "",
        default_status: "publish",
      },
    },
  };
}

function stubFetch(options: {
  ai: Record<string, unknown>;
  testResponse?: Record<string, unknown>;
  modelsResponse?: Record<string, unknown>;
  modelsStatus?: number;
}) {
  const calls: Call[] = [];
  let savedAi = structuredClone(options.ai);

  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: unknown, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const method = init?.method ?? "GET";
      const body =
        init?.body && typeof init.body === "string"
          ? (JSON.parse(init.body) as Record<string, unknown>)
          : null;
      calls.push({ method, path: url.pathname + url.search, body });

      if (url.pathname === "/api/v1/settings" && method === "GET") {
        return jsonResponse(makeSettings(structuredClone(savedAi)));
      }
      if (url.pathname === "/api/v1/settings/ai" && method === "PUT") {
        const patch = body ?? {};
        const next = structuredClone(savedAi) as Record<string, unknown>;
        const prevProviders = Array.isArray(next.providers)
          ? (next.providers as Array<Record<string, unknown>>)
          : [];
        const sections = ["openai", "anthropic", "openai_compatible"] as const;

        if (Array.isArray(patch.providers)) {
          next.providers = (patch.providers as Array<Record<string, unknown>>).map(
            (item) => {
              const prev = prevProviders.find((p) => p.id === item.id) ?? {};
              const rawKey = item.api_key;
              let apiKey: string;
              if (rawKey === undefined) {
                apiKey = String(prev.api_key ?? "");
              } else if (typeof rawKey === "string" && rawKey.includes("****")) {
                apiKey = String(prev.api_key ?? rawKey);
              } else {
                apiKey = maskKey(String(rawKey ?? ""));
              }
              return { ...item, api_key: apiKey };
            },
          );
        }
        if (typeof patch.active_provider_id === "string") {
          next.active_provider_id = patch.active_provider_id;
        }
        if (typeof patch.provider === "string") next.provider = patch.provider;
        if (typeof patch.timeout_seconds === "number") {
          next.timeout_seconds = patch.timeout_seconds;
        }
        for (const name of sections) {
          const sec = patch[name] as Record<string, unknown> | undefined;
          if (!sec) continue;
          const prev = (next[name] as Record<string, unknown>) ?? {};
          next[name] = {
            ...prev,
            ...sec,
            api_key:
              typeof sec.api_key === "string" && !sec.api_key.includes("****")
                ? maskKey(sec.api_key)
                : (prev.api_key ?? ""),
          };
        }
        savedAi = next;
        return jsonResponse({ ok: true });
      }
      if (url.pathname === "/api/v1/ai/providers") {
        return jsonResponse({ providers: baseProviders(), modes: ["create"] });
      }
      if (url.pathname === "/api/v1/ai/test" && method === "POST") {
        return jsonResponse(
          options.testResponse ?? {
            ok: true,
            message: "连通正常，模型 gpt-4o",
            provider: "openai",
            provider_id: "openai",
            provider_name: "OpenAI",
            model: "gpt-4o",
            latency_ms: 321,
          },
        );
      }
      if (url.pathname === "/api/v1/ai/models" && method === "POST") {
        if (options.modelsStatus && options.modelsStatus >= 400) {
          return jsonResponse({ code: "external_service_error", message: "上游拉取失败" }, options.modelsStatus);
        }
        return jsonResponse(
          options.modelsResponse ?? {
            provider: "openai_compatible",
            models: ["sensenova-6.8-flash-lite", "sensenova-6.8-pro"],
          },
        );
      }
      if (url.pathname === "/api/v1/trending/sources") {
        return jsonResponse([]);
      }
      if (url.pathname === "/api/v1/system/info") {
        return jsonResponse({
          version: "1.0.0",
          data_home: "/tmp/mediaflow",
          dirs: {},
          database_size_bytes: 1024,
          storage: { files: 0, bytes: 0 },
          counts: { articles: 0, assets: 0, topics: 0 },
          tasks_by_status: {},
          worker: { running: 0, concurrency: 2 },
          host: "127.0.0.1",
          port: 8200,
        });
      }
      if (url.pathname === "/api/v1/system/backups") {
        return jsonResponse([]);
      }
      return jsonResponse(
        { code: "not_found", message: `未模拟: ${url.pathname}` },
        404,
      );
    }),
  );
  return calls;
}

function renderPage(ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

function putCalls(calls: Call[]) {
  return calls.filter((c) => c.method === "PUT" && c.path === "/api/v1/settings/ai");
}

describe("SettingsPage 多供应商 AI 配置", () => {
  it("添加多个供应商、保存配置并「设为当前」立即切换生效项", async () => {
    const calls = stubFetch({
      ai: {
        provider: "mock",
        timeout_seconds: 120,
        openai: { api_key: "", model: "gpt-4o-mini", base_url: "" },
        anthropic: { api_key: "", model: "claude-sonnet-4-20250514", base_url: "" },
        openai_compatible: { api_key: "", model: "", base_url: "" },
      },
    });
    renderPage(<SettingsPage />);

    expect(await screen.findByText(/当前生效：Mock 离线演示/)).toBeInTheDocument();
    expect(screen.getByText("配置已保存")).toBeInTheDocument();

    // 新增供应商：默认 openai_compatible，自动分配 id custom-1
    fireEvent.click(screen.getByRole("button", { name: "添加供应商" }));
    expect(screen.getByText("id: custom-1")).toBeInTheDocument();
    const nameInput = screen.getByLabelText("供应商名称") as HTMLInputElement;
    expect(nameInput.value).toBe("新供应商");
    fireEvent.change(nameInput, { target: { value: "DeepSeek 官方" } });

    const keyInput = screen.getByLabelText("API Key") as HTMLInputElement;
    expect(keyInput.type).toBe("password");
    fireEvent.change(keyInput, { target: { value: "sk-deepseek-12345678" } });
    fireEvent.change(screen.getByLabelText("Base URL"), {
      target: { value: "https://api.deepseek.com/v1" },
    });
    // 常用模型快捷添加
    fireEvent.click(screen.getByRole("button", { name: "+ deepseek-chat" }));
    expect((screen.getByLabelText("当前模型") as HTMLSelectElement).value).toBe(
      "deepseek-chat",
    );

    // 保存：生效项仍是 Mock，新供应商只入库不切换
    fireEvent.click(screen.getByRole("button", { name: /保存 AI 设置/ }));
    await waitFor(() => expect(putCalls(calls)).toHaveLength(1));
    expect(putCalls(calls)[0].body).toMatchObject({
      active_provider_id: "mock",
      provider: "mock",
      providers: expect.arrayContaining([
        expect.objectContaining({
          id: "custom-1",
          name: "DeepSeek 官方",
          kind: "openai_compatible",
          api_key: "sk-deepseek-12345678",
          base_url: "https://api.deepseek.com/v1",
          model: "deepseek-chat",
          models: ["deepseek-chat"],
        }),
      ]),
    });
    expect(await screen.findByText(/当前生效：Mock 离线演示/)).toBeInTheDocument();
    expect(await screen.findByText("配置已保存")).toBeInTheDocument();

    // 「设为当前」立即保存并切换生效项
    const row = screen.getByText("DeepSeek 官方").closest("div.cursor-pointer");
    expect(row).not.toBeNull();
    fireEvent.click(within(row as HTMLElement).getByRole("button", { name: "设为当前" }));
    await waitFor(() => expect(putCalls(calls)).toHaveLength(2));
    expect(putCalls(calls)[1].body).toMatchObject({
      active_provider_id: "custom-1",
      provider: "openai_compatible",
    });
    expect(
      await screen.findByText(/当前生效：DeepSeek 官方（OpenAI 兼容接口）/),
    ).toBeInTheDocument();
    expect(await screen.findByText("配置已保存")).toBeInTheDocument();
    // 保存后回填脱敏密钥
    expect((screen.getByLabelText("API Key") as HTMLInputElement).value).toBe(
      "sk-d****5678",
    );
    expect(
      screen.getByText(
        "已保存密钥（脱敏显示）。保持不动即可；输入新值将覆盖旧密钥，保存后接口仅返回脱敏值。",
      ),
    ).toBeInTheDocument();
  });

  it("同一供应商可配置多个模型：下拉切换、拉取、手动添加与移除", async () => {
    const calls = stubFetch({
      ai: {
        active_provider_id: "openai_compatible",
        provider: "openai_compatible",
        timeout_seconds: 120,
        providers: [
          {
            id: "openai",
            name: "OpenAI",
            kind: "openai",
            api_key: "",
            base_url: "",
            model: "gpt-4o-mini",
            models: ["gpt-4o-mini"],
          },
          {
            id: "openai_compatible",
            name: "SenseNova",
            kind: "openai_compatible",
            api_key: "sk-s****cdef",
            base_url: "https://token.sensenova.cn/v1",
            model: "sensenova-6.8-flash-lite",
            models: ["sensenova-6.8-flash-lite"],
          },
        ],
      },
      modelsResponse: {
        provider: "openai_compatible",
        models: ["sensenova-6.8-flash-lite", "sensenova-6.8-pro", "sensenova-6.8-max"],
      },
    });
    renderPage(<SettingsPage />);

    expect(
      await screen.findByText(/当前生效：SenseNova（OpenAI 兼容接口）/),
    ).toBeInTheDocument();
    expect((screen.getByLabelText("当前模型") as HTMLSelectElement).value).toBe(
      "sensenova-6.8-flash-lite",
    );

    // 从接口拉取模型
    fireEvent.click(screen.getByRole("button", { name: /从接口拉取模型/ }));
    expect(await screen.findByText(/接口返回 3 个模型/)).toBeInTheDocument();
    const modelsCall = calls.find((c) => c.path === "/api/v1/ai/models");
    expect(modelsCall?.body).toMatchObject({
      active_provider_id: "openai_compatible",
      provider: "openai_compatible",
      providers: expect.arrayContaining([
        expect.objectContaining({
          id: "openai_compatible",
          base_url: "https://token.sensenova.cn/v1",
          model: "sensenova-6.8-flash-lite",
        }),
      ]),
    });
    fireEvent.click(screen.getByRole("button", { name: "+ sensenova-6.8-pro" }));
    expect((screen.getByLabelText("当前模型") as HTMLSelectElement).value).toBe(
      "sensenova-6.8-pro",
    );
    expect(screen.getByText("已配置 2 个模型，可随时切换")).toBeInTheDocument();

    // 手动输入模型 ID 添加并设为当前模型
    fireEvent.change(screen.getByLabelText("添加模型"), {
      target: { value: "custom-model-v1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "添加" }));
    expect((screen.getByLabelText("当前模型") as HTMLSelectElement).value).toBe(
      "custom-model-v1",
    );
    expect(screen.getByText("已配置 3 个模型，可随时切换")).toBeInTheDocument();

    // 移除当前模型后回退到剩余列表第一个
    fireEvent.click(screen.getByRole("button", { name: "移除当前模型" }));
    expect((screen.getByLabelText("当前模型") as HTMLSelectElement).value).toBe(
      "sensenova-6.8-flash-lite",
    );
    expect(screen.getByText("已配置 2 个模型，可随时切换")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /保存 AI 设置/ }));
    await waitFor(() => expect(putCalls(calls)).toHaveLength(1));
    const body = putCalls(calls)[0].body as {
      providers: Array<Record<string, unknown>>;
    };
    const target = body.providers.find((p) => p.id === "openai_compatible");
    expect(target).toMatchObject({
      api_key: "sk-s****cdef",
      model: "sensenova-6.8-flash-lite",
      models: ["sensenova-6.8-flash-lite", "sensenova-6.8-pro"],
    });
  });

  it("已保存的脱敏密钥可测试失败、清除并删除其他供应商", async () => {
    const calls = stubFetch({
      ai: {
        active_provider_id: "openai",
        provider: "openai",
        timeout_seconds: 60,
        providers: [
          {
            id: "openai",
            name: "OpenAI 官方",
            kind: "openai",
            api_key: "sk-r****abcd",
            base_url: "",
            model: "gpt-4o-mini",
            models: ["gpt-4o-mini"],
          },
          {
            id: "custom-1",
            name: "硅基流动",
            kind: "openai_compatible",
            api_key: "sk-s****9999",
            base_url: "https://api.siliconflow.cn/v1",
            model: "deepseek-ai/DeepSeek-V3",
            models: ["deepseek-ai/DeepSeek-V3"],
          },
        ],
      },
      testResponse: {
        ok: false,
        message: "openai 返回 401: invalid api key",
        provider: "openai",
        provider_id: "openai",
        provider_name: "OpenAI 官方",
        model: "gpt-4o-mini",
        latency_ms: 12,
      },
    });
    renderPage(<SettingsPage />);

    expect(await screen.findByText(/当前生效：OpenAI 官方（OpenAI）/)).toBeInTheDocument();
    const keyInput = (await screen.findByLabelText("API Key")) as HTMLInputElement;
    expect(keyInput.value).toBe("sk-r****abcd");

    // 连通测试使用当前查看的供应商配置
    fireEvent.click(screen.getByRole("button", { name: /测试连通/ }));
    expect(
      await screen.findByText("连通测试失败 · OpenAI 官方 / gpt-4o-mini"),
    ).toBeInTheDocument();
    expect(screen.getByText(/openai 返回 401: invalid api key/)).toBeInTheDocument();
    const testCall = calls.find((c) => c.path === "/api/v1/ai/test");
    expect(testCall?.body).toMatchObject({
      active_provider_id: "openai",
      provider: "openai",
    });

    // 清除密钥 + 删除另一个供应商后保存
    fireEvent.click(screen.getByRole("button", { name: "清除已保存密钥" }));
    expect((screen.getByLabelText("API Key") as HTMLInputElement).value).toBe("");
    fireEvent.click(screen.getByRole("button", { name: "删除供应商 硅基流动" }));
    expect(screen.queryByText("硅基流动")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /保存 AI 设置/ }));
    await waitFor(() => expect(putCalls(calls)).toHaveLength(1));
    const body = putCalls(calls)[0].body as {
      active_provider_id: string;
      providers: Array<Record<string, unknown>>;
    };
    expect(body.active_provider_id).toBe("openai");
    expect(body.providers).toHaveLength(1);
    expect(body.providers[0]).toMatchObject({ id: "openai", api_key: "" });
  });

  it("删除当前生效供应商时明确显示回退结果", async () => {
    stubFetch({
      ai: {
        active_provider_id: "deepseek",
        provider: "openai_compatible",
        timeout_seconds: 120,
        providers: [
          {
            id: "deepseek",
            name: "DeepSeek",
            kind: "openai_compatible",
            api_key: "sk-d****2222",
            base_url: "https://api.deepseek.com/v1",
            model: "chat",
            models: ["chat"],
          },
          {
            id: "siliconflow",
            name: "硅基流动",
            kind: "openai_compatible",
            api_key: "sk-s****4444",
            base_url: "https://api.siliconflow.cn/v1",
            model: "v3",
            models: ["v3"],
          },
        ],
      },
    });
    renderPage(<SettingsPage />);

    expect(await screen.findByText(/当前生效：DeepSeek（OpenAI 兼容接口）/)).toBeInTheDocument();
    // 删除当前生效的 deepseek，应回退到 siliconflow 并显示明确提示
    fireEvent.click(screen.getByRole("button", { name: "删除供应商 DeepSeek" }));

    expect(
      await screen.findByText(/已删除当前生效供应商「DeepSeek」，生效项回退到「硅基流动」/),
    ).toBeInTheDocument();
  });

  it("拉取模型失败时保留已保存模型并提示，不清空当前模型", async () => {
    stubFetch({
      ai: {
        active_provider_id: "sensenova",
        provider: "openai_compatible",
        timeout_seconds: 120,
        providers: [
          {
            id: "sensenova",
            name: "SenseNova",
            kind: "openai_compatible",
            api_key: "sk-s****cdef",
            base_url: "https://token.sensenova.cn/v1",
            model: "kept-model",
            models: ["kept-model"],
          },
        ],
      },
      modelsStatus: 502,
    });
    renderPage(<SettingsPage />);

    expect(await screen.findByText(/当前生效：SenseNova/)).toBeInTheDocument();
    expect((screen.getByLabelText("当前模型") as HTMLSelectElement).value).toBe("kept-model");

    fireEvent.click(screen.getByRole("button", { name: /从接口拉取模型/ }));
    expect(await screen.findByText(/拉取模型失败：上游拉取失败/)).toBeInTheDocument();
    // 当前模型和已保存模型均未丢失
    expect((screen.getByLabelText("当前模型") as HTMLSelectElement).value).toBe("kept-model");
    expect(screen.getByText("已配置 1 个模型，可随时切换")).toBeInTheDocument();
  });

  it("拉取成功但列表为空时明确提示，且保留已有模型", async () => {
    stubFetch({
      ai: {
        active_provider_id: "sensenova",
        provider: "openai_compatible",
        timeout_seconds: 120,
        providers: [
          {
            id: "sensenova",
            name: "SenseNova",
            kind: "openai_compatible",
            api_key: "sk-s****cdef",
            base_url: "https://token.sensenova.cn/v1",
            model: "kept-model",
            models: ["kept-model"],
          },
        ],
      },
      modelsResponse: { provider: "openai_compatible", models: [] },
    });
    renderPage(<SettingsPage />);

    expect(await screen.findByText(/当前生效：SenseNova/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /从接口拉取模型/ }));
    expect(
      await screen.findByText(/接口返回空模型列表，已保留当前已保存的模型/),
    ).toBeInTheDocument();
    expect((screen.getByLabelText("当前模型") as HTMLSelectElement).value).toBe("kept-model");
  });

  it("缺少 Base URL 的兼容接口不能保存，也不能设为当前", async () => {
    const calls = stubFetch({
      ai: {
        provider: "mock",
        timeout_seconds: 120,
        openai: { api_key: "", model: "gpt-4o-mini", base_url: "" },
        anthropic: { api_key: "", model: "claude-sonnet-4-20250514", base_url: "" },
        openai_compatible: { api_key: "", model: "", base_url: "" },
      },
    });
    renderPage(<SettingsPage />);

    expect(await screen.findByText(/当前生效：Mock 离线演示/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "添加供应商" }));
    const nameInput = screen.getByLabelText("供应商名称") as HTMLInputElement;
    fireEvent.change(nameInput, {
      target: { value: "缺地址服务" },
    });
    expect(nameInput.value).toBe("缺地址服务");

    fireEvent.click(screen.getByRole("button", { name: /保存 AI 设置/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "「缺地址服务」是 OpenAI 兼容接口，必须填写 Base URL",
    );
    expect(putCalls(calls)).toHaveLength(0);

    // 「设为当前」同样被校验拦住
    const row = screen.getByText("缺地址服务").closest("div.cursor-pointer");
    expect(row).not.toBeNull();
    fireEvent.click(within(row as HTMLElement).getByRole("button", { name: "设为当前" }));
    expect(putCalls(calls)).toHaveLength(0);
    expect(await screen.findByText(/当前生效：Mock 离线演示/)).toBeInTheDocument();
  });
});
