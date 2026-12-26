import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SettingsPage } from "@/pages/SettingsPage";

afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function stubFetch(githubToken = "") {
  const calls: { method: string; path: string; body: Record<string, unknown> | null }[] = [];
  const settings = {
    ai: {
      provider: "mock",
      timeout_seconds: 120,
      openai: { api_key: "", model: "gpt-4o-mini", base_url: "" },
      anthropic: { api_key: "", model: "claude-sonnet-4-20250514", base_url: "" },
      openai_compatible: { api_key: "", model: "", base_url: "" },
    },
    trending: {
      enabled: true,
      sources: ["github", "hackernews"],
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
    github: { token: githubToken },
    reader: { enabled: true, base_url: "https://r.jina.ai", api_key: "" },
    twitter: { bearer_token: "", extract_base_url: "https://api.fxtwitter.com" },
    publish: {},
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
        return jsonResponse({ ok: true });
      }
      if (url.pathname === "/api/v1/ai/providers") {
        return jsonResponse({ providers: [], modes: ["create"] });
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

describe("SettingsPage 分组导航与 GitHub Token 入口", () => {
  it("按分类切换配置，热点采集直达 GitHub Token 保存后清除提醒", async () => {
    const calls = stubFetch();
    renderPage();

    const nav = await screen.findByRole("navigation", { name: "设置分类" });
    expect(nav).toBeInTheDocument();
    // 默认仅展示 AI 服务分类，其他面板不暴露可访问角色
    expect(screen.getByText("模型供应商")).toBeInTheDocument();
    expect(screen.queryByRole("tablist", { name: "外部服务" })).not.toBeInTheDocument();
    expect(screen.getByText("需 Token")).toBeInTheDocument();

    fireEvent.click(await screen.findByRole("button", { name: "热点采集" }));
    expect(
      await screen.findByText(/GitHub 采集未配置 Token：匿名 API 仅 60 次\/小时/),
    ).toBeInTheDocument();
    const githubLink = screen.getByRole("link", { name: /前往配置 GitHub Token/ });
    expect(githubLink).toHaveAttribute("href", "#settings-github");

    fireEvent.click(githubLink);
    expect(await screen.findByLabelText("Personal Access Token（可选）")).toBeInTheDocument();
    expect(screen.getByText("60 次 / 小时")).toBeInTheDocument();
    expect(screen.getByText("5,000 次 / 小时")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Personal Access Token（可选）"), {
      target: { value: "ghp_newtoken1234" },
    });
    fireEvent.click(screen.getByRole("button", { name: /保存 GitHub 设置/ }));
    await waitFor(() => {
      expect(
        calls.some(
          (c) => c.method === "PUT" && c.path === "/api/v1/settings/github" && c.body?.token === "ghp_newtoken1234",
        ),
      ).toBe(true);
    });
    expect(await screen.findByText("GitHub 设置已保存")).toBeInTheDocument();
    expect(screen.queryByText("需 Token")).not.toBeInTheDocument();
  });

  it("携带 #settings-twitter 时自动打开外部服务并定位 X/Twitter 子标签", async () => {
    window.history.replaceState(null, "", "/settings#settings-twitter");
    stubFetch("ghp_****abcd");
    renderPage();

    expect(await screen.findByText("公共数据源优先，缺失凭证才需自行配置")).toBeInTheDocument();
    const twitterTab = await screen.findByRole("tab", { name: /X \/ Twitter/ });
    expect(twitterTab).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByText("需 Token")).not.toBeInTheDocument();
  });
});
