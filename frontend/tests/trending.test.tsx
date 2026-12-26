import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TrendingPage } from "@/pages/TrendingPage";

const topic = {
  id: "topic-1",
  source: "github",
  title: "acme/local-first-kit",
  url: "https://github.com/acme/local-first-kit",
  metric: 1234,
  summary: "A local-first toolkit",
  summary_zh: "本地优先工具包，帮助开发者在离线场景下管理本地数据。",
  bookmarked: false,
  category: "opensource",
  language: "en",
  hot_score: 77.6,
  published_at: "2026-12-15T08:00:00Z",
  status: "new",
  ai_summary: "中文摘要（模型推断）",
  relevance_score: 0.8,
  collected_at: "2026-12-15T09:00:00Z",
  source_metadata: {},
  ai_analysis: {
    origin: {
      title: "acme/local-first-kit",
      source: "github",
      url: "https://github.com/acme/local-first-kit",
      summary: "A local-first toolkit",
      metric: 1234,
      label: "来源原文",
    },
    inference: {
      summary_zh: "中文摘要（模型推断）",
      background: "背景推断内容",
      core_event: "核心事件推断",
      technical_value: "技术价值推断",
      potential_impact: "潜在影响推断",
      article_angles: [{ name: "解读 acme/local-first-kit", reason: "值得写" }],
      titles: ["推荐标题一"],
      relevance_score: 0.8,
    },
    disclaimer: "摘要、背景、影响和标题是模型推断，不等于来源已证实的事实。",
  },
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <TrendingPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Prompt 06 热点探索页面", () => {
  it("renders views, card fields and AI analysis dialog separating facts from inference", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      let body: unknown = {};
      if (url.includes("/api/v1/trending/sources")) {
        body = [
          {
            name: "github",
            label: "GitHub Trending",
            group: "github",
            configurable: false,
            enabled: true,
          },
        ];
      } else if (url.includes("/api/v1/trending?")) {
        body = { items: [topic], total: 1, limit: 80, offset: 0 };
      } else if (url.includes("/api/v1/tasks?")) {
        body = { items: [], total: 0, limit: 6, offset: 0 };
      }
      return new Response(JSON.stringify(body), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    renderPage();

    for (const label of ["今日热点", "GitHub 热榜", "技术资讯", "AI 话题", "我的选题", "已生成文章"]) {
      expect(screen.getByRole("button", { name: label })).toBeInTheDocument();
    }

    expect(await screen.findByText("acme/local-first-kit")).toBeInTheDocument();
    expect(screen.getAllByText("GitHub Trending").length).toBeGreaterThan(0);
    expect(screen.getAllByText("开源项目").length).toBeGreaterThan(0);
    expect(screen.getByText(/热度 78/)).toBeInTheDocument();
    expect(screen.getByText(/原始指标 1234/)).toBeInTheDocument();
    expect(screen.getByText(/本地优先工具包，帮助开发者在离线场景下管理本地数据/)).toBeInTheDocument();
    expect(screen.getByText(/来源原文：A local-first toolkit/)).toBeInTheDocument();
    expect(screen.getByText(/推荐创作角度：解读 acme\/local-first-kit/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /查看 AI 分析/ }));
    expect(screen.getByText("原始来源信息（事实，不经模型改写）")).toBeInTheDocument();
    expect(screen.getByText("背景推断内容")).toBeInTheDocument();
    expect(screen.getByText("技术价值推断")).toBeInTheDocument();
    expect(screen.getByText("推荐标题一")).toBeInTheDocument();
    expect(screen.getAllByText(/不等于来源已证实的事实/).length).toBeGreaterThan(0);
  });

  it("sets a custom category for a topic via the dialog", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      let body: unknown = {};
      if (url.includes("/api/v1/trending/sources")) {
        body = [
          {
            name: "github",
            label: "GitHub Trending",
            group: "github",
            configurable: false,
            enabled: true,
          },
        ];
      } else if (url.includes("/api/v1/trending?") && url.includes("?")) {
        body = { items: [topic], total: 1, limit: 80, offset: 0 };
      } else if (url.includes("/api/v1/tasks?")) {
        body = { items: [], total: 0, limit: 6, offset: 0 };
      } else if (url.includes("/api/v1/trending/topic-1/status") && init?.method === "PATCH") {
        const parsed = JSON.parse(String(init.body ?? "{}")) as { category?: string; status?: string };
        body = { ...topic, status: parsed.status ?? topic.status, category: parsed.category ?? topic.category };
      }
      return new Response(JSON.stringify(body), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    renderPage();
    await screen.findByText("acme/local-first-kit");

    fireEvent.click(screen.getByRole("button", { name: /^分类$/ }));
    const input = screen.getByPlaceholderText("例如：前端工程化");
    fireEvent.change(input, { target: { value: "前端工程化" } });
    fireEvent.click(screen.getByRole("button", { name: "保存分类" }));

    await waitFor(() => {
      const patchCall = fetchMock.mock.calls.find(
        ([, init]) => (init as RequestInit | undefined)?.method === "PATCH",
      );
      expect(patchCall).toBeTruthy();
      const body = JSON.parse(String((patchCall?.[1] as RequestInit).body)) as {
        category?: string;
        status?: string;
      };
      expect(body.category).toBe("前端工程化");
      expect(body.status).toBe("new");
    });
  });

  it("enables a disabled source in place and explores a single topic into materials", async () => {
    let explored = false;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      let body: unknown = {};
      if (url.includes("/api/v1/trending/sources")) {
        body = [
          {
            name: "github",
            label: "GitHub Trending",
            group: "github",
            configurable: false,
            enabled: explored,
          },
        ];
      } else if (url.includes("/api/v1/trending?")) {
        body = {
          items: [
            {
              ...topic,
              source_metadata: explored
                ? { explored_source_id: "src-1", explored_content_chars: 1200 }
                : {},
            },
          ],
          total: 1,
          limit: 80,
          offset: 0,
        };
      } else if (url.includes("/api/v1/tasks?")) {
        body = { items: [], total: 0, limit: 12, offset: 0 };
      } else if (url.includes("/api/v1/settings") && method === "GET") {
        body = { trending: { sources: ["hackernews", "demo"] } };
      } else if (url.includes("/api/v1/settings/trending") && method === "PUT") {
        body = JSON.parse(String(init?.body ?? "{}"));
      } else if (url.includes("/api/v1/trending/topic-1/explore")) {
        explored = true;
        body = {
          id: "task-explore",
          type: "trending_explore",
          payload: { topic_id: "topic-1" },
          status: "SUCCESS",
          priority: 1,
          progress: 100,
          attempts: 1,
          max_attempts: 3,
          timeout_seconds: 180,
          result: { source_id: "src-1", content_chars: 1200 },
        };
      } else if (url.includes("/api/v1/tasks/task-explore")) {
        body = {
          id: "task-explore",
          type: "trending_explore",
          payload: { topic_id: "topic-1" },
          status: "SUCCESS",
          priority: 1,
          progress: 100,
          attempts: 1,
          max_attempts: 3,
          timeout_seconds: 180,
          result: { source_id: "src-1", content_chars: 1200 },
        };
      }
      return new Response(JSON.stringify(body), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    renderPage();
    await screen.findByText("acme/local-first-kit");

    fireEvent.click(screen.getByRole("button", { name: /GitHub Trending · 启用/ }));
    await waitFor(() => {
      const putCall = fetchMock.mock.calls.find(([, init]) => (init as RequestInit | undefined)?.method === "PUT");
      expect(putCall).toBeTruthy();
      const payload = JSON.parse(String((putCall?.[1] as RequestInit).body)) as { sources: string[] };
      expect(payload.sources).toContain("github");
    });

    fireEvent.click(screen.getByRole("button", { name: /单独探索采集/ }));
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(([callUrl, init]) =>
          String(callUrl).includes("/api/v1/trending/topic-1/explore") &&
          (init as RequestInit | undefined)?.method === "POST",
        ),
      ).toBe(true);
      expect(screen.getByRole("link", { name: /查看素材 \(1200 字\)/ })).toBeInTheDocument();
    });
  });
});

describe("热点中文简介入口", () => {
  it("shows per-card Chinese summary action for topics without one and calls summarize API", async () => {
    const rawTopic = {
      ...topic,
      summary_zh: null,
      ai_summary: null,
      ai_analysis: null,
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      let body: unknown = {};
      if (url.includes("/api/v1/trending/sources")) {
        body = [];
      } else if (url.includes("/api/v1/trending?")) {
        body = { items: [rawTopic], total: 1, limit: 80, offset: 0 };
      } else if (url.includes("/api/v1/tasks?")) {
        body = { items: [], total: 0, limit: 12, offset: 0 };
      } else if (url.includes("/api/v1/trending/summarize") && method === "POST") {
        body = {
          id: "task-zh",
          type: "trending_summarize_zh",
          payload: { topic_ids: ["topic-1"] },
          status: "SUCCESS",
          priority: 1,
          progress: 100,
          attempts: 1,
          max_attempts: 3,
          timeout_seconds: 240,
          result: { processed: 1, updated: 1, failed: 0 },
        };
      } else if (url.includes("/api/v1/tasks/task-zh")) {
        body = {
          id: "task-zh",
          type: "trending_summarize_zh",
          payload: { topic_ids: ["topic-1"] },
          status: "SUCCESS",
          priority: 1,
          progress: 100,
          attempts: 1,
          max_attempts: 3,
          timeout_seconds: 240,
          result: { processed: 1, updated: 1, failed: 0 },
        };
      }
      return new Response(JSON.stringify(body), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    renderPage();
    expect(await screen.findByText(/来源摘要：A local-first toolkit/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /AI 中文简介/ }));
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([callUrl, callInit]) =>
        String(callUrl).includes("/api/v1/trending/summarize") &&
        (callInit as RequestInit | undefined)?.method === "POST",
      );
      expect(call).toBeTruthy();
      expect(JSON.parse(String((call?.[1] as RequestInit).body))).toEqual({
        topic_ids: ["topic-1"],
        force: false,
      });
      expect(
        fetchMock.mock.calls.some(([callUrl]) => String(callUrl).includes("/api/v1/tasks/task-zh")),
      ).toBe(true);
    });
  });
});
