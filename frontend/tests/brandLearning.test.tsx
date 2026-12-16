import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { BrandLearningPanel } from "@/components/style/BrandLearningPanel";
import { StylePage } from "@/pages/StylePage";
import { AUTHOR_BRAND_DEFAULTS } from "@/lib/authorBrand";
import type { BrandProposalItem, BrandRevision, BrandLearningRun } from "@/lib/types";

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

function makeProposal(overrides: Partial<BrandProposalItem> = {}): BrandProposalItem {
  return {
    id: "bp-1",
    kind: "opening",
    field: "opening_template",
    value: "大家好，我是阿伟，专注后端架构分享。",
    description: "固定开头：在 2 篇终稿中重复出现（全平台/全类型）",
    rule: "固定开头：在 2 篇终稿中重复出现（全平台/全类型）",
    excerpt: "大家好，我是阿伟，专注后端架构分享。",
    fingerprint: "fp-opening",
    status: "PENDING",
    status_label: "待审核",
    confidence: 0.82,
    low_confidence: false,
    suggestion_only: false,
    occurrences: 2,
    platform: "",
    platform_label: "全平台",
    article_type: "",
    article_type_label: "全类型",
    temporary: false,
    edited: false,
    evidence: [],
    sample_articles: [
      {
        draft_id: "d-1",
        article_id: "a-1",
        article_title: "SQLite 并发写入实践",
        platform: "wechat",
        article_type: "technical",
        excerpt: "大家好，我是阿伟，专注后端架构分享。",
      },
      {
        draft_id: "d-2",
        article_id: "a-2",
        article_title: "PostgreSQL 索引优化笔记",
        platform: "wechat",
        article_type: "technical",
        excerpt: "大家好，我是阿伟，专注后端架构分享。",
      },
    ],
    sample_count: 2,
    suggested_action: "采纳后设为固定开头模板",
    source: "final_draft",
    article_id: "a-1",
    run_id: "run-1",
    manual_override: false,
    manual_conflict: false,
    current_value: AUTHOR_BRAND_DEFAULTS.opening_template,
    created_at: "2026-12-16T10:00:00Z",
    updated_at: "2026-12-16T10:00:00Z",
    decided_at: null,
    ...overrides,
  };
}

function makeRuns(): BrandLearningRun[] {
  return [
    {
      id: "run-1",
      trigger: "final_draft",
      platform: "",
      article_type: "",
      articles_analyzed: 3,
      proposals_created: 2,
      proposals_updated: 1,
      proposals_skipped: 0,
      article_ids: ["a-1", "a-2", "a-3"],
      highlights: [
        {
          kind: "opening",
          field: "opening_template",
          value: "大家好，我是阿伟，专注后端架构分享。",
          description: "固定开头",
          confidence: 0.82,
          occurrences: 3,
          platform: "",
          article_type: "",
          temporary: false,
          low_confidence: false,
          sample_titles: ["SQLite 并发写入实践", "PostgreSQL 索引优化笔记"],
          excerpt: "大家好，我是阿伟，专注后端架构分享。",
        },
      ],
      created_at: "2026-12-16T10:00:00Z",
    },
  ];
}

function makeRevisions(): BrandRevision[] {
  return [
    {
      id: "rev-manual",
      action: "manual_update",
      summary: "手动修改作者品牌配置：opening_template",
      fields: ["opening_template"],
      snapshot: { opening_template: "手动开头" },
      restore_of: null,
      created_at: "2026-12-16T11:00:00Z",
    },
    {
      id: "rev-baseline",
      action: "baseline",
      summary: "初始作者品牌配置",
      fields: [],
      snapshot: {},
      restore_of: null,
      created_at: "2026-12-16T09:00:00Z",
    },
  ];
}

function stubBrandFetch() {
  const calls: Call[] = [];
  let config = {
    ...AUTHOR_BRAND_DEFAULTS,
    platform_overrides: {},
    article_type_overrides: {},
    article_overrides: {},
  };
  const opening = makeProposal();
  const visual = makeProposal({
    id: "bp-2",
    kind: "visual_habit",
    field: "visual_habits",
    value: "偏好短段落",
    description: "偏好短段落：在 2/2 篇终稿的修改中出现",
    confidence: 0.72,
    occurrences: 2,
    manual_override: true,
    manual_conflict: true,
    current_value: "手动配置的排版习惯",
  });
  const temporary = makeProposal({
    id: "bp-3",
    kind: "signature",
    field: "signature_template",
    value: "作者：老周 | 公众号：老周聊后端",
    description: "疑似临时/一次性作者签名，仅出现 1 篇，低置信度建议",
    confidence: 0.3,
    low_confidence: true,
    suggestion_only: true,
    occurrences: 1,
    temporary: true,
  });

  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: unknown, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const method = init?.method ?? "GET";
      const body = init?.body ? JSON.parse(String(init.body)) : null;
      calls.push({ method, path: url.pathname, body });

      if (url.pathname === "/api/v1/style/profile") {
        return jsonResponse({
          total_rules: 0,
          enabled_rules: 0,
          injectable_rules: 0,
          low_confidence_rules: 0,
          by_category: {},
          platforms: [],
          summary: "",
          evidence: { final_drafts: 0, enabled_rules: 0, injectable_rules: 0, low_confidence_rules: 0, platforms: [] },
        });
      }
      if (url.pathname === "/api/v1/style/proposals" && method === "GET") {
        return jsonResponse([]);
      }
      if (url.pathname === "/api/v1/style/brand/overview" && method === "GET") {
        return jsonResponse({
          config: { ...config, _meta: AUTHOR_BRAND_DEFAULTS._meta },
          field_meta: [
            { key: "|opening_template", field: "opening_template", scope: "", source: "manual" },
          ],
          manual_fields: ["opening_template"],
          visual_habits: ["偏好短段落"],
          pending_proposals: 3,
          has_revisions: true,
        });
      }
      if (url.pathname === "/api/v1/style/brand/proposals" && method === "GET") {
        return jsonResponse([opening, visual, temporary]);
      }
      if (url.pathname === "/api/v1/style/brand/runs" && method === "GET") {
        return jsonResponse(makeRuns());
      }
      if (url.pathname === "/api/v1/style/brand/revisions" && method === "GET") {
        return jsonResponse(makeRevisions());
      }
      if (url.pathname === "/api/v1/branding" && method === "PUT") {
        config = { ...config, ...(body as object) } as typeof config;
        return jsonResponse({ ...config, _meta: AUTHOR_BRAND_DEFAULTS._meta });
      }
      if (url.pathname === "/api/v1/style/brand/proposals/bp-1/approve" && method === "POST") {
        return jsonResponse({ approved: true, proposal: { ...opening, status: "APPROVED" }, config, revision: null });
      }
      if (url.pathname === "/api/v1/style/brand/proposals/bp-1/reject" && method === "POST") {
        return jsonResponse({ ...opening, status: "REJECTED" });
      }
      if (url.pathname === "/api/v1/style/brand/proposals/bp-1/disable" && method === "POST") {
        return jsonResponse({ ...opening, status: "DISABLED" });
      }
      if (url.pathname === "/api/v1/style/brand/proposals/bp-1" && method === "PATCH") {
        return jsonResponse({ ...opening, value: String(body?.value), edited: true });
      }
      if (url.pathname === "/api/v1/style/brand/learn" && method === "POST") {
        return jsonResponse({
          run_id: "run-2",
          trigger: "manual",
          articles_analyzed: 3,
          proposals_created: 1,
          proposals_updated: 2,
          proposals_skipped: 0,
          low_confidence_count: 1,
          highlights: makeRuns()[0].highlights,
          proposals: [],
          config_changed: false,
        });
      }
      if (url.pathname === "/api/v1/style/brand/revisions/rev-manual/restore" && method === "POST") {
        return jsonResponse({ restored: true, revision: makeRevisions()[0], config });
      }
      return jsonResponse({ code: "not_found", message: `未模拟: ${method} ${url.pathname}` }, 404);
    }),
  );
  return calls;
}

function renderPanel(ui: React.ReactNode = <BrandLearningPanel />) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

describe("风格工场 · 作者品牌标签页", () => {
  it("展示待审核建议的置信度、出现次数、作用域、样本文章，并支持采纳/拒绝/禁用", async () => {
    const calls = stubBrandFetch();
    renderPanel();

    expect(await screen.findByText("作者品牌与写作习惯")).toBeInTheDocument();
    expect(screen.getByText("待审核风格建议（3）")).toBeInTheDocument();

    const firstCard = screen.getByTestId("brand-proposal-bp-1");
    expect(within(firstCard).getByText("固定开头")).toBeInTheDocument();
    expect(within(firstCard).getByText("置信度 0.82")).toBeInTheDocument();
    expect(within(firstCard).getByText("出现 2 篇")).toBeInTheDocument();

    // 低置信度 / 临时表达建议展示「仅建议」标记
    const tempCard = screen.getByTestId("brand-proposal-bp-3");
    expect(within(tempCard).getByText("临时/一次性表达")).toBeInTheDocument();
    expect(within(tempCard).getByText("低置信度 · 仅建议")).toBeInTheDocument();

    // 手动配置冲突提示
    const visualCard = screen.getByTestId("brand-proposal-bp-2");
    expect(within(visualCard).getByText("与手动配置冲突 · 手动配置优先")).toBeInTheDocument();

    // 展开样本文章
    fireEvent.click(within(firstCard).getByText("查看样本文章（2）"));
    expect(within(firstCard).getByText("《SQLite 并发写入实践》")).toBeInTheDocument();
    expect(within(firstCard).getByText(/PostgreSQL 索引优化笔记/)).toBeInTheDocument();

    // 采纳 / 拒绝 / 禁用
    fireEvent.click(within(firstCard).getByRole("button", { name: /采纳/ }));
    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST" && c.path === "/api/v1/style/brand/proposals/bp-1/approve")).toBe(true);
    });
    fireEvent.click(within(firstCard).getByRole("button", { name: /拒绝/ }));
    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST" && c.path === "/api/v1/style/brand/proposals/bp-1/reject")).toBe(true);
    });
    fireEvent.click(within(firstCard).getByRole("button", { name: /禁用/ }));
    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST" && c.path === "/api/v1/style/brand/proposals/bp-1/disable")).toBe(true);
    });
  });

  it("支持采纳前手动修改建议内容", async () => {
    const calls = stubBrandFetch();
    renderPanel();
    const card = await screen.findByTestId("brand-proposal-bp-1");
    fireEvent.click(within(card).getByRole("button", { name: /手动修改/ }));
    const textarea = within(card).getByLabelText("修改建议内容");
    fireEvent.change(textarea, { target: { value: "手动润色后的固定开头" } });
    fireEvent.click(within(card).getByRole("button", { name: /保存修改/ }));
    await waitFor(() => {
      const patch = calls.find((c) => c.method === "PATCH" && c.path === "/api/v1/style/brand/proposals/bp-1");
      expect(patch?.body?.value).toBe("手动润色后的固定开头");
    });
  });

  it("提供作者身份/模板/排版习惯/主题偏好编辑并保存手动配置", async () => {
    const calls = stubBrandFetch();
    renderPanel();
    await screen.findByText("作者品牌与写作习惯");

    // 手动字段标记
    expect(screen.getAllByText("手动配置优先").length).toBeGreaterThan(0);
    expect(screen.getAllByText("偏好短段落").length).toBeGreaterThan(0);

    fireEvent.change(screen.getByLabelText("品牌作者名称"), { target: { value: "阿伟" } });
    fireEvent.change(screen.getByLabelText("品牌固定开头模板"), {
      target: { value: "大家好，我是手动配置的开头。" },
    });
    fireEvent.change(screen.getByLabelText("品牌主题偏好"), { target: { value: "clean" } });
    fireEvent.click(screen.getByLabelText("启用品牌固定开头"));
    fireEvent.click(screen.getByRole("button", { name: /保存品牌配置/ }));

    await waitFor(() => {
      const put = calls.find((c) => c.method === "PUT" && c.path === "/api/v1/branding");
      expect(put?.body?.author_name).toBe("阿伟");
      expect(put?.body?.opening_template).toBe("大家好，我是手动配置的开头。");
      expect(put?.body?.default_theme).toBe("clean");
      expect(put?.body?.opening_enabled).toBe(true);
    });
    expect(await screen.findByText(/作者品牌配置已保存/)).toBeInTheDocument();
  });

  it("展示学习记录、重新分析历史终稿，并可恢复历史版本", async () => {
    const calls = stubBrandFetch();
    renderPanel();
    expect(await screen.findByText("历史学习记录（1）")).toBeInTheDocument();
    expect(screen.getByText(/分析 3 篇 · 新增建议 2/)).toBeInTheDocument();
    expect(screen.getByText(/样本：SQLite 并发写入实践、PostgreSQL 索引优化笔记/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /重新分析历史终稿/ }));
    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST" && c.path === "/api/v1/style/brand/learn")).toBe(true);
    });
    expect(await screen.findByText(/已分析 3 篇历史终稿/)).toBeInTheDocument();

    expect(screen.getByText("历史版本（2）")).toBeInTheDocument();
    const restoreButtons = screen.getAllByRole("button", { name: /恢复此版本/ });
    fireEvent.click(restoreButtons[0]);
    await waitFor(() => {
      expect(calls.some((c) => c.method === "POST" && c.path === "/api/v1/style/brand/revisions/rev-manual/restore")).toBe(true);
    });
  });

  it("风格工场新增作者品牌标签页入口", async () => {
    stubBrandFetch();
    renderPanel(<StylePage />);
    const tabButton = await screen.findByRole("button", { name: "作者品牌" });
    fireEvent.click(tabButton);
    expect(await screen.findByText("作者品牌与写作习惯")).toBeInTheDocument();
  });
});
