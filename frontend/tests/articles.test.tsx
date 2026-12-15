import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ArticlesPage } from "@/pages/ArticlesPage";
import type { ArticleListItem } from "@/lib/types";

const category = {
  id: "cat-1",
  name: "技术深度",
  color: "#4f46e5",
  sort_order: 0,
  article_count: 3,
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
};

const tag = {
  id: "tag-1",
  name: "SQLite",
  color: "",
  article_count: 5,
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
};

const article: ArticleListItem = {
  id: "a1",
  title: "SQLite FTS5 实战",
  status: "draft",
  status_label: "草稿",
  tags: ["SQLite"],
  tag_ids: ["tag-1"],
  current_version_no: 2,
  created_at: "2026-12-10T08:00:00Z",
  updated_at: "2026-12-15T08:00:00Z",
  last_version_at: "2026-12-15T08:00:00Z",
  category_id: "cat-1",
  category_name: "技术深度",
  article_type: "deep_review",
  publish_platform: "wechat",
  creation_source: "pipeline",
  last_published_at: "2026-12-14T09:00:00Z",
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ArticlesPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

type FetchCall = { url: string; init?: RequestInit };

function installFetch(handlers?: { total?: number }) {
  const calls: FetchCall[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init });
    let body: unknown = {};
    if (url.startsWith("/api/v1/article-categories")) {
      body = [category];
    } else if (url.startsWith("/api/v1/article-tags")) {
      body = [tag];
    } else if (url.startsWith("/api/v1/articles?") || url === "/api/v1/articles") {
      const total = handlers?.total ?? 45;
      body = { items: [article], total, limit: 20, offset: 0 };
    } else if (url.includes("/batch/archive")) {
      body = { updated: 1, ids: ["a1"], missing: [], status: "archived" };
    } else if (url.includes("/batch/delete")) {
      body = { deleted: ["a1"], deleted_count: 1, missing: [] };
    } else if (url.includes("/batch/export")) {
      body = {
        format: "markdown",
        filename: "articles-export.md",
        content: "# SQLite FTS5 实战",
        count: 1,
      };
    } else if (url.startsWith("/api/v1/articles/a1")) {
      body = { ...article, content: "正文", lineage: {} };
    }
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls, fetchMock };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("Prompt 06 文章管理页面", () => {
  it("renders category nav, tags, metadata, server pagination and page navigation", async () => {
    const { calls } = installFetch({ total: 45 });
    renderPage();

    expect(await screen.findByText("SQLite FTS5 实战")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /全部文章/ })).toBeInTheDocument();
    expect(screen.getAllByText("技术深度").length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: /SQLite/ })).toBeInTheDocument();
    expect(screen.getByText("深度评测")).toBeInTheDocument();
    expect(screen.getByText("生成管线")).toBeInTheDocument();
    expect(screen.getByText("平台：公众号")).toBeInTheDocument();
    expect(screen.getByText("共 45 篇 · 第 1 / 3 页")).toBeInTheDocument();

    // 首次请求走服务端分页（limit=20），不会一次性拉 100 条
    const listCall = calls.find((c) => c.url.startsWith("/api/v1/articles?"));
    expect(listCall?.url).toContain("limit=20");
    expect(listCall?.url).toContain("offset=0");
    expect(listCall?.url).not.toContain("limit=100");

    fireEvent.click(screen.getByRole("button", { name: /下一页/ }));
    await waitFor(() => {
      expect(calls.some((c) => c.url.includes("offset=20"))).toBe(true);
    });
  });

  it("sends combined filters (search, status, category, multi-tags) to backend", async () => {
    const { calls } = installFetch();
    renderPage();
    await screen.findByText("SQLite FTS5 实战");

    fireEvent.change(screen.getByPlaceholderText(/全文搜索/), {
      target: { value: "SQLite" },
    });
    fireEvent.click(screen.getByRole("button", { name: /搜索/ }));
    fireEvent.change(screen.getByLabelText("按状态筛选"), { target: { value: "draft" } });
    fireEvent.click(screen.getByRole("button", { name: /技术深度/ }));
    fireEvent.click(screen.getByRole("button", { name: /SQLite/ }));

    await waitFor(() => {
      const filtered = calls.some(
        (c) =>
          c.url.includes("q=SQLite") &&
          c.url.includes("status=draft") &&
          c.url.includes("category_id=cat-1") &&
          c.url.includes("tag_ids=tag-1"),
      );
      expect(filtered).toBe(true);
    });
  });

  it("supports batch archive, export and confirmed batch delete", async () => {
    const { calls } = installFetch();
    renderPage();
    await screen.findByText("SQLite FTS5 实战");

    fireEvent.click(screen.getByLabelText("选择文章 SQLite FTS5 实战"));
    expect(await screen.findByText("已选择 1 篇")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /批量归档/ }));
    await waitFor(() => {
      const call = calls.find((c) => c.url.includes("/batch/archive"));
      expect(call).toBeTruthy();
      expect(call?.init?.method).toBe("POST");
      expect(JSON.parse(String(call?.init?.body))).toEqual({ ids: ["a1"] });
    });

    // 归档成功后清空选择，重新勾选再导出
    fireEvent.click(await screen.findByLabelText("选择文章 SQLite FTS5 实战"));
    expect(await screen.findByText("已选择 1 篇")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /批量导出/ }));
    await waitFor(() => {
      const call = calls.find((c) => c.url.includes("/batch/export"));
      expect(call).toBeTruthy();
    });

    // 删除必须先弹确认框；点击确认后才发请求且 confirm=true
    fireEvent.click(screen.getByRole("button", { name: /批量删除/ }));
    expect(screen.getByText(/将删除所选文章及其版本/)).toBeInTheDocument();
    expect(calls.some((c) => c.url.includes("/batch/delete"))).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "确认批量删除" }));
    await waitFor(() => {
      const call = calls.find((c) => c.url.includes("/batch/delete"));
      expect(call).toBeTruthy();
      expect(JSON.parse(String(call?.init?.body))).toEqual({ ids: ["a1"], confirm: true });
    });
  });

  it("toggles between list and card views and manages categories/tags", async () => {
    const { calls } = installFetch();
    renderPage();
    await screen.findByText("SQLite FTS5 实战");

    expect(screen.getByRole("table")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "卡片视图" }));
    await waitFor(() => {
      expect(screen.queryByRole("table")).not.toBeInTheDocument();
    });
    expect(screen.getByText("SQLite FTS5 实战")).toBeInTheDocument();
    // 与具体文章文本区分后仍有内容
    expect(screen.getAllByText("草稿").length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole("button", { name: /分类与标签/ }));
    expect(await screen.findByText("分类与标签管理")).toBeInTheDocument();
    fireEvent.change(screen.getByPlaceholderText("输入新分类名称"), {
      target: { value: "产品观察" },
    });
    fireEvent.click(screen.getByRole("button", { name: /添加/ }));
    await waitFor(() => {
      const call = calls.find((c) => c.url === "/api/v1/article-categories" && c.init?.method === "POST");
      expect(call).toBeTruthy();
      expect(JSON.parse(String(call?.init?.body))).toEqual({ name: "产品观察" });
    });
  });
});
