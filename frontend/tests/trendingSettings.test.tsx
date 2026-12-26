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

const CATALOG = [
  ["hackernews", "Hacker News", "news", false],
  ["v2ex", "V2EX", "news", false],
  ["demo", "Demo（离线演示）", "news", false],
  ["github", "GitHub Trending", "github", false],
  ["rss", "RSS", "news", true],
  ["custom_rss", "自定义 RSS", "news", true],
  ["reddit", "Reddit", "news", true],
  ["producthunt", "Product Hunt", "news", true],
  ["x", "X / Twitter", "news", true],
].map(([name, label, group, configurable]) => ({
  name,
  label,
  group,
  configurable,
  enabled: false,
}));

function baseTrending(overrides: Record<string, unknown> = {}) {
  return {
    enabled: true,
    sources: ["hackernews", "v2ex", "demo"],
    max_per_source: 15,
    schedule_interval_minutes: 180,
    rss_feeds: [],
    custom_rss_feeds: [],
    reddit: { enabled: false, subreddits: ["programming"] },
    producthunt: { enabled: false, token: "" },
    x_enabled: false,
    x_query: "(AI OR opensource) -is:retweet",
    ...overrides,
  };
}

function stubFetch(options: {
  trending: Record<string, unknown>;
  twitter?: Record<string, unknown>;
}) {
  const calls: Call[] = [];
  let trending = structuredClone(options.trending);
  const twitter = options.twitter ?? { bearer_token: "", extract_base_url: "" };

  const makeSettings = () => ({
    ai: {
      provider: "mock",
      timeout_seconds: 120,
      openai: { api_key: "", model: "gpt-4o-mini", base_url: "" },
      anthropic: { api_key: "", model: "claude-sonnet-4-20250514", base_url: "" },
      openai_compatible: { api_key: "", model: "", base_url: "" },
    },
    trending,
    backup: { interval_hours: 24, retention: 10 },
    github: {},
    reader: { enabled: true, base_url: "https://r.jina.ai", api_key: "" },
    twitter,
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
  });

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
        return jsonResponse(makeSettings());
      }
      if (url.pathname === "/api/v1/settings/trending" && method === "PUT") {
        trending = { ...trending, ...(body ?? {}) };
        return jsonResponse({ ok: true });
      }
      if (url.pathname === "/api/v1/settings/ai" && method === "PUT") {
        return jsonResponse({ ok: true });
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
        return jsonResponse(CATALOG);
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

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <SettingsPage />
    </QueryClientProvider>,
  );
}

describe("SettingsPage 热点采集 UI 优化", () => {
  it("以卡片组织来源与调度，支持 RSS/Reddit 配置并保存完整载荷", async () => {
    const calls = stubFetch({ trending: baseTrending() });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "热点采集" }));

    expect(await screen.findByText("定时采集运行中 · 每 3 小时")).toBeInTheDocument();
    expect(screen.getByText("已启用 3 个来源")).toBeInTheDocument();
    expect(screen.getByText("采集设置已保存")).toBeInTheDocument();
    expect(screen.getAllByRole("switch")).toHaveLength(10); // 9 个来源 + 调度开关
    expect(screen.queryByText("RSS 订阅源")).not.toBeInTheDocument();

    // 调度开关与预设
    fireEvent.click(screen.getByRole("switch", { name: "定时采集" }));
    expect(await screen.findByText("定时采集已暂停")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("switch", { name: "定时采集" }));
    expect(await screen.findByText("定时采集运行中 · 每 3 小时")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "1 小时" }));
    expect(await screen.findByText("定时采集运行中 · 每 1 小时")).toBeInTheDocument();

    // 启用 GitHub Trending 与 RSS
    fireEvent.click(screen.getByRole("switch", { name: "GitHub Trending" }));
    expect(screen.getByText("已启用 4 个来源")).toBeInTheDocument();
    expect(screen.getByText("采集设置有修改")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("switch", { name: "RSS" }));
    expect(await screen.findByText("RSS 订阅源")).toBeInTheDocument();
    expect(screen.getAllByText("缺少订阅源").length).toBeGreaterThan(0);
    expect(screen.getByText(/1 个来源缺少配置/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /添加订阅源/ }));
    fireEvent.change(screen.getByLabelText("订阅源 1 名称"), {
      target: { value: "少数派" },
    });
    fireEvent.change(screen.getByLabelText("订阅源 1 地址"), {
      target: { value: "https://sspai.com/feed" },
    });
    expect(await screen.findByText("已配置 1 条")).toBeInTheDocument();
    expect(screen.queryByText(/个来源缺少配置/)).not.toBeInTheDocument();

    // 启用 Reddit 并用标签编辑器维护 subreddit
    fireEvent.click(screen.getByRole("switch", { name: "Reddit" }));
    expect(await screen.findByRole("button", { name: "移除 r/programming" })).toBeInTheDocument();
    const subInput = screen.getByLabelText("添加 subreddit");
    fireEvent.change(subInput, { target: { value: "MachineLearning" } });
    fireEvent.keyDown(subInput, { key: "Enter" });
    expect(await screen.findByText("r/MachineLearning")).toBeInTheDocument();
    expect(screen.getByText("2 个社区")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "移除 r/programming" }));
    expect(await screen.findByText("1 个社区")).toBeInTheDocument();

    // 保存
    fireEvent.click(screen.getByRole("button", { name: /保存热点设置/ }));
    await waitFor(() => {
      expect(
        calls.some((c) => c.method === "PUT" && c.path === "/api/v1/settings/trending"),
      ).toBe(true);
    });
    const saveCall = calls.find(
      (c) => c.method === "PUT" && c.path === "/api/v1/settings/trending",
    );
    expect(saveCall?.body).toMatchObject({
      enabled: true,
      sources: ["hackernews", "v2ex", "demo", "github", "rss", "reddit"],
      max_per_source: 15,
      schedule_interval_minutes: 60,
      rss_feeds: [{ name: "少数派", url: "https://sspai.com/feed" }],
      custom_rss_feeds: [],
      reddit: { enabled: true, subreddits: ["MachineLearning"] },
      producthunt: { enabled: false, token: "" },
      x_enabled: false,
      x_query: "(AI OR opensource) -is:retweet",
    });
    expect(await screen.findByText("采集设置已保存")).toBeInTheDocument();
  });

  it("展示 Product Hunt 脱敏 Token 与 X/Twitter 配置状态，并可修改查询", async () => {
    const calls = stubFetch({
      trending: baseTrending({
        sources: ["producthunt", "x"],
        producthunt: { enabled: true, token: "ph_s****abcd" },
        x_enabled: true,
      }),
    });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "热点采集" }));

    expect(await screen.findByText(/1 个来源缺少配置/)).toBeInTheDocument();
    expect(screen.getByText("Token 已配置")).toBeInTheDocument();

    const tokenInput = (await screen.findByLabelText("API Token")) as HTMLInputElement;
    expect(tokenInput.value).toBe("ph_s****abcd");
    expect(tokenInput.type).toBe("password");
    fireEvent.click(screen.getByRole("button", { name: "显示 Product Hunt Token" }));
    expect((screen.getByLabelText("API Token") as HTMLInputElement).type).toBe("text");

    const xQueryInput = (await screen.findByLabelText("搜索查询")) as HTMLInputElement;
    expect(xQueryInput.value).toBe("(AI OR opensource) -is:retweet");
    expect(screen.getAllByText("缺少 Bearer Token").length).toBeGreaterThan(0);
    const tokenLink = screen.getByRole("link", { name: /前往 X \/ Twitter 设置填写 Token/ });
    expect(tokenLink).toHaveAttribute("href", "#settings-twitter");

    fireEvent.click(screen.getByRole("button", { name: "AI agent" }));
    expect((screen.getByLabelText("搜索查询") as HTMLInputElement).value).toBe("AI agent");
    expect(screen.getByText("采集设置有修改")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "24 小时" }));
    expect(await screen.findByText("定时采集运行中 · 每 24 小时")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /保存热点设置/ }));
    await waitFor(() => {
      expect(
        calls.some((c) => c.method === "PUT" && c.path === "/api/v1/settings/trending"),
      ).toBe(true);
    });
    const saveCall = calls.find(
      (c) => c.method === "PUT" && c.path === "/api/v1/settings/trending",
    );
    expect(saveCall?.body).toMatchObject({
      sources: ["producthunt", "x"],
      schedule_interval_minutes: 1440,
      producthunt: { enabled: true, token: "ph_s****abcd" },
      x_enabled: true,
      x_query: "AI agent",
    });
  });
});
