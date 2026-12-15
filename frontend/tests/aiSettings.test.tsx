import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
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
        const sections = ["openai", "anthropic", "openai_compatible"] as const;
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
            model: "gpt-4o",
            latency_ms: 321,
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

describe("SettingsPage AI 服务优化", () => {
  it("展示 Provider 卡片，切换并测试/保存未保存的 AI 配置", async () => {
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

    expect(await screen.findByText("当前生效：Mock 离线演示")).toBeInTheDocument();
    expect(screen.getByText("配置已保存")).toBeInTheDocument();
    expect(screen.getAllByRole("radio")).toHaveLength(4);
    expect(screen.queryByLabelText("API Key")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("radio", { name: /OpenAI 兼容接口/ }));
    expect(await screen.findByText("待切换为 OpenAI 兼容接口")).toBeInTheDocument();
    expect(screen.getByLabelText("Base URL")).toBeInTheDocument();
    expect(screen.getByText("必填")).toBeInTheDocument();

    // 切换到 OpenAI 并填写未保存的配置
    fireEvent.click(screen.getByRole("radio", { name: /^OpenAI 未配置/ }));
    expect(await screen.findByText("待切换为 OpenAI")).toBeInTheDocument();

    const keyInput = screen.getByLabelText("API Key") as HTMLInputElement;
    expect(keyInput.type).toBe("password");
    fireEvent.change(keyInput, { target: { value: "sk-test-12345678" } });
    expect(screen.getByText("待切换为 OpenAI")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "gpt-4o" }));

    // 显示/隐藏密钥切换
    fireEvent.click(screen.getByRole("button", { name: "显示 API Key" }));
    expect((screen.getByLabelText("API Key") as HTMLInputElement).type).toBe("text");

    // 测试连通使用当前表单（未保存）的配置
    fireEvent.click(screen.getByRole("button", { name: /测试连通/ }));
    expect(await screen.findByText("连通测试通过 · OpenAI / gpt-4o")).toBeInTheDocument();
    expect(screen.getByText(/延迟 321 ms/)).toBeInTheDocument();
    const testCall = calls.find((c) => c.path === "/api/v1/ai/test");
    expect(testCall?.body).toMatchObject({
      provider: "openai",
      timeout_seconds: 120,
      openai: { api_key: "sk-test-12345678", model: "gpt-4o" },
    });

    // 保存后回填脱敏密钥并回到已保存状态
    fireEvent.click(screen.getByRole("button", { name: /保存 AI 设置/ }));
    await waitFor(() => {
      expect(
        calls.some((c) => c.method === "PUT" && c.path === "/api/v1/settings/ai"),
      ).toBe(true);
    });
    const saveCall = calls.find(
      (c) => c.method === "PUT" && c.path === "/api/v1/settings/ai",
    );
    expect(saveCall?.body).toMatchObject({
      provider: "openai",
      openai: { api_key: "sk-test-12345678", model: "gpt-4o" },
    });

    expect(await screen.findByText("当前生效：OpenAI")).toBeInTheDocument();
    expect(await screen.findByText("已保存密钥（脱敏显示）。保持不动即可；输入新值将覆盖旧密钥，保存后接口仅返回脱敏值。")).toBeInTheDocument();
    expect((screen.getByLabelText("API Key") as HTMLInputElement).value).toBe(
      "sk-t****5678",
    );
    expect(await screen.findByText("配置已保存")).toBeInTheDocument();
  });

  it("已保存的脱敏密钥可显示、清除，并展示连通失败结果", async () => {
    const calls = stubFetch({
      ai: {
        provider: "openai",
        timeout_seconds: 60,
        openai: { api_key: "sk-r****abcd", model: "gpt-4o-mini", base_url: "" },
        anthropic: { api_key: "", model: "claude-sonnet-4-20250514", base_url: "" },
        openai_compatible: { api_key: "", model: "", base_url: "" },
      },
      testResponse: {
        ok: false,
        message: "openai 返回 401: invalid api key",
        provider: "openai",
        model: "gpt-4o-mini",
        latency_ms: 12,
      },
    });
    renderPage(<SettingsPage />);

    expect(await screen.findByText("当前生效：OpenAI")).toBeInTheDocument();
    const keyInput = (await screen.findByLabelText("API Key")) as HTMLInputElement;
    expect(keyInput.value).toBe("sk-r****abcd");

    fireEvent.click(screen.getByRole("button", { name: /测试连通/ }));
    expect(await screen.findByText("连通测试失败 · OpenAI / gpt-4o-mini")).toBeInTheDocument();
    expect(screen.getByText(/openai 返回 401: invalid api key/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "清除已保存密钥" }));
    expect((screen.getByLabelText("API Key") as HTMLInputElement).value).toBe("");
    fireEvent.click(screen.getByRole("button", { name: /保存 AI 设置/ }));
    await waitFor(() => {
      expect(
        calls.some((c) => c.method === "PUT" && c.path === "/api/v1/settings/ai"),
      ).toBe(true);
    });
    const saveCall = calls.find(
      (c) => c.method === "PUT" && c.path === "/api/v1/settings/ai",
    );
    expect(saveCall?.body).toMatchObject({ openai: { api_key: "" } });
  });
});
