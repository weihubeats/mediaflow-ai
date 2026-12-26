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

function stubFetch() {
  const calls: Call[] = [];
  let settings: Record<string, unknown> = {
    ai: {
      provider: "mock",
      timeout_seconds: 120,
      openai: { api_key: "", model: "gpt-4o-mini", base_url: "" },
      anthropic: { api_key: "", model: "claude-sonnet-4-20250514", base_url: "" },
      openai_compatible: { api_key: "", model: "", base_url: "" },
    },
    trending: {
      enabled: true,
      sources: ["hackernews"],
      max_per_source: 15,
      schedule_interval_minutes: 180,
      rss_feeds: [],
      custom_rss_feeds: [],
      reddit: { enabled: false, subreddits: ["programming"] },
      producthunt: { enabled: false, token: "" },
      x_enabled: false,
      x_query: "(AI OR opensource) -is:retweet",
    },
    backup: { interval_hours: 24, retention: 10 },
    github: { token: "" },
    reader: { enabled: true, base_url: "https://r.jina.ai", api_key: "" },
    twitter: { bearer_token: "", extract_base_url: "https://api.fxtwitter.com" },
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
        return jsonResponse(settings);
      }
      if (method === "PUT" && url.pathname.startsWith("/api/v1/settings/")) {
        const key = url.pathname.split("/").pop() as string;
        const prev = (settings[key] as Record<string, unknown>) ?? {};
        settings = { ...settings, [key]: { ...prev, ...(body ?? {}) } };
        return jsonResponse(settings[key]);
      }
      if (url.pathname === "/api/v1/ai/providers") {
        return jsonResponse({
          providers: [
            {
              name: "mock",
              label: "Mock",
              requires_key: false,
              requires_base_url: false,
              default_model: "mock-1",
            },
          ],
          modes: ["create"],
        });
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
      return jsonResponse({ code: "not_found", message: `未模拟: ${url.pathname}` }, 404);
    }),
  );
  return calls;
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <SettingsPage />
    </QueryClientProvider>,
  );
}

describe("SettingsPage 外部服务配置 UI", () => {
  it("公共数据源默认生效，卡片切换并分别保存 GitHub / Reader / X 配置", async () => {
    const calls = stubFetch();
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "外部服务与采集凭证" }));
    expect(
      await screen.findByText("公共数据源优先，缺失凭证才需自行配置"),
    ).toBeInTheDocument();
    expect(screen.getByText("3 项使用公共默认")).toBeInTheDocument();
    expect(screen.getByText("60 次 / 小时")).toBeInTheDocument();
    expect(screen.getByText("5,000 次 / 小时")).toBeInTheDocument();

    // GitHub：从公共匿名 API 切换到 Token
    const servicesTabs = screen.getByRole("tablist", { name: "外部服务" });
    const githubToken = screen.getByLabelText(
      "Personal Access Token（可选）",
    ) as HTMLInputElement;
    fireEvent.change(githubToken, { target: { value: "ghp_abcdefgh1234" } });
    expect(screen.getAllByText(/有未保存修改/).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: /保存 GitHub 设置/ }));
    await waitFor(() => {
      const save = calls.find(
        (c) => c.method === "PUT" && c.path === "/api/v1/settings/github",
      );
      expect(save?.body).toEqual({ token: "ghp_abcdefgh1234" });
    });

    // Reader：公共默认地址 + 自定义后一键恢复
    fireEvent.click(within(servicesTabs).getByRole("tab", { name: /Reader/ }));
    const readerUrl = screen.getByLabelText(/Reader API 地址/) as HTMLInputElement;
    expect(readerUrl.value).toBe("https://r.jina.ai");
    fireEvent.change(readerUrl, { target: { value: "https://reader.example.com" } });
    expect(screen.getByText("自定义")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "使用公共 Reader" }));
    expect((screen.getByLabelText(/Reader API 地址/) as HTMLInputElement).value).toBe(
      "https://r.jina.ai",
    );
    fireEvent.click(screen.getByRole("switch", { name: "启用 Reader 降级抓取" }));
    fireEvent.click(screen.getByRole("button", { name: /保存 Reader 设置/ }));
    await waitFor(() => {
      const save = calls.find(
        (c) => c.method === "PUT" && c.path === "/api/v1/settings/reader",
      );
      expect(save?.body).toMatchObject({
        enabled: false,
        base_url: "https://r.jina.ai",
        api_key: "",
      });
    });

    // X / Twitter：公共提取服务默认 + 官方 Token 可叠加
    fireEvent.click(within(servicesTabs).getByRole("tab", { name: /X \/ Twitter/ }));
    const extractUrl = screen.getByLabelText(/提取服务地址/) as HTMLInputElement;
    expect(extractUrl.value).toBe("https://api.fxtwitter.com");
    expect(screen.getAllByText("公共默认").length).toBeGreaterThan(0);
    fireEvent.change(screen.getByLabelText("官方 API Bearer Token（可选）"), {
      target: { value: "tw-bearer-secret" },
    });
    fireEvent.click(screen.getByRole("button", { name: /保存 Twitter 设置/ }));
    await waitFor(() => {
      const save = calls.find(
        (c) => c.method === "PUT" && c.path === "/api/v1/settings/twitter",
      );
      expect(save?.body).toMatchObject({
        bearer_token: "tw-bearer-secret",
        extract_base_url: "https://api.fxtwitter.com",
      });
    });
  });

  it("发布平台凭证以卡片切换，未配置平台提示不会假装发布", async () => {
    const calls = stubFetch();
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "发布平台凭证" }));
    await screen.findByText("发布平台凭证（发布中心）");
    expect(screen.getByText("尚未配置真实发布平台")).toBeInTheDocument();
    expect(screen.getByText("仅手动导出")).toBeInTheDocument();

    const publishTabs = screen.getByRole("tablist", { name: "发布平台" });
    fireEvent.click(within(publishTabs).getByRole("tab", { name: /X \/ Twitter/ }));
    expect(screen.getByLabelText("Consumer Key")).toBeInTheDocument();
    expect(screen.getByLabelText("Consumer Secret")).toBeInTheDocument();
    expect(screen.getByLabelText("Access Token")).toBeInTheDocument();
    expect(screen.getByLabelText("Access Token Secret")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Consumer Key"), {
      target: { value: "ck-123" },
    });
    fireEvent.change(screen.getByLabelText("Consumer Secret"), {
      target: { value: "cs-123" },
    });
    fireEvent.change(screen.getByLabelText("Access Token"), {
      target: { value: "at-123" },
    });
    fireEvent.change(screen.getByLabelText("Access Token Secret"), {
      target: { value: "ats-123" },
    });
    fireEvent.click(screen.getByRole("button", { name: "保存发布平台凭证" }));
    await waitFor(() => {
      const save = calls.find(
        (c) => c.method === "PUT" && c.path === "/api/v1/settings/publish",
      );
      expect(save?.body).toMatchObject({
        twitter: {
          consumer_key: "ck-123",
          consumer_secret: "cs-123",
          access_token: "at-123",
          access_token_secret: "ats-123",
        },
      });
    });
  });
});
