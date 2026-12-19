import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { StylePage } from "@/pages/StylePage";
import type {
  StyleABTestItem,
  StyleReferenceImportResult,
  StyleReferenceProfile,
} from "@/lib/types";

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

function makeReferenceProfile(): StyleReferenceProfile {
  return {
    total_articles: 1,
    total_rules: 1,
    high_confidence_rules: 0,
    low_confidence_rules: 1,
    by_article_type: { technical: 1 },
    by_platform: { wechat: 1 },
    metrics: { articles: 1, avg_sentence_len: 18 },
    dimensions: {
      opening: {
        key: "opening",
        label: "开头",
        summary: "首段以问句开场",
        article_count: 1,
        items: [
          {
            trait: "opening_question",
            dimension: "opening",
            category: "STRUCTURE",
            rule: "开头用提问切入，首段抛出问题",
            summary: "首段以问句开场",
            occurrences: 1,
            confidence: 0.45,
            low_confidence: true,
            article_ids: ["imp-1"],
            evidence: [
              {
                imported_article_id: "imp-1",
                excerpt: "你有没有发现，数据量一上来，接口就开始变慢？",
              },
            ],
          },
        ],
      },
    },
    rules: [
      {
        fingerprint: "fp-1",
        rule: "开头用提问切入，首段抛出问题",
        category: "STRUCTURE",
        dimension: "opening",
        trait: "opening_question",
        occurrences: 1,
        confidence: 0.45,
        low_confidence: true,
        injectable: false,
        article_ids: ["imp-1"],
        evidence: [
          {
            imported_article_id: "imp-1",
            excerpt: "你有没有发现，数据量一上来，接口就开始变慢？",
          },
        ],
      },
    ],
    representative_samples: {
      opening: [
        {
          text: "你有没有发现，数据量一上来，接口就开始变慢？",
          reason: "开篇段落",
          article_id: "imp-1",
        },
      ],
    },
    evidence: [],
    articles: [],
    summary: "共分析 1 篇历史范文：聚合出 1 条写法规则，其中 0 条达到注入阈值，1 条为单篇低置信度建议。",
  };
}

function makeImportResult(): StyleReferenceImportResult {
  const profile = makeReferenceProfile();
  return {
    imported_count: 1,
    imported_ids: ["imp-1"],
    duplicates: [],
    fetch_errors: [],
    manual_required: false,
    proposals_created: 1,
    proposals_updated: 0,
    proposal_ids: ["p-1"],
    style_rules: ["开头用提问切入，首段抛出问题"],
    low_confidence_proposals: 1,
    articles: [],
    profile,
    representative_samples: profile.representative_samples,
  };
}

function makeTrialResult(): StyleABTestItem {
  return {
    id: "trial-1",
    topic: "SQLite 索引优化",
    platform: "wechat",
    article_type: "technical",
    plain: "在当今技术快速发展的时代，SQLite 索引优化成为备受关注的话题。",
    styled: "先说结论：关于 SQLite 索引优化，最值得关注的是它的第一手体验。",
    chosen: "",
    chosen_at: null,
    created_at: "2026-12-18T10:00:00Z",
    model: "mock-1",
    provider: "mock",
    rules_injected: [],
    rule_hits: [],
    style_context: {},
    mode: "reference",
    reference_article_id: "imp-1",
    reference_title: "为什么你的 SQLite 查询总是慢半拍？",
    applied_rules: [
      {
        rule: "开头用提问切入，首段抛出问题",
        category: "STRUCTURE",
        confidence: 0.45,
        source: "reference_sample",
        matched: true,
        evidence: "命中关键词：提问",
      },
    ],
    unapplied_rules: [
      {
        rule: "结尾有固定签名或关注引导",
        category: "FORMATTING",
        confidence: 0.45,
        source: "reference_sample",
        reason: "固定签名/关注引导属于作者个人模板，新主题试写不套用",
      },
    ],
    diff_explanation: {
      summary: [
        "原始版本（A）不注入任何风格；风格化版本（B）参考历史范文《为什么你的 SQLite 查询总是慢半拍？》生成。",
        "规则命中：1/1 条；未应用规则 1 条（原因见 unapplied_rules）。",
      ],
      applied_count: 1,
      unapplied_count: 1,
      rule_hits: [],
    },
    comparison: {
      structure: { label: "结构差异", plain: {}, styled: {}, delta: {} },
      sentence: { label: "句式差异", plain: {}, styled: {}, delta: {} },
      language: { label: "语言表达", plain: {}, styled: {}, delta: {} },
      information_density: { label: "信息密度", plain: {}, styled: {}, delta: {} },
      title: { label: "标题风格", plain: {}, styled: {}, delta: {} },
      rule_hits: [],
      rule_hit_summary: { total: 1, hit: 1 },
      highlights: ["平均句长：A 28 字 → B 24 字"],
      metrics: { plain: {}, styled: {} },
    },
    disclaimer: "试写为模型即时输出，用于对比个人风格是否生效",
  };
}

function stubFetch() {
  const calls: Call[] = [];
  const importedItem = {
    id: "imp-1",
    url: "",
    title: "为什么你的 SQLite 查询总是慢半拍？",
    author: "老周",
    platform: "wechat",
    article_type: "technical",
    usage: "style_reference",
    source_kind: "paste",
    content_hash: "hash-1",
    style_rules: ["开头用提问切入，首段抛出问题"],
    content_preview: "你有没有发现，数据量一上来，接口就开始变慢？",
    created_at: "2026-12-18T10:00:00Z",
    analysis_summary: {
      summary: "《为什么你的 SQLite 查询总是慢半拍？》提取 1 条低置信度风格建议",
      dimensions: { opening: "首段以问句开场" },
      rule_count: 1,
      image_count: 1,
      subheading_count: 3,
      quote_count: 1,
      block_count: 1,
      low_confidence: true,
    },
  };

  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const method = (init?.method ?? "GET").toUpperCase();
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : null;
      calls.push({ method, path: url.pathname + url.search, body });

      if (method === "GET" && url.pathname === "/api/v1/style/proposals") {
        return jsonResponse([]);
      }
      if (method === "GET" && url.pathname === "/api/v1/style/imported") {
        return jsonResponse([importedItem]);
      }
      if (method === "GET" && url.pathname === "/api/v1/style/reference-profile") {
        return jsonResponse(makeReferenceProfile());
      }
      if (method === "GET" && url.pathname === "/api/v1/style/imported/imp-1") {
        return jsonResponse({
          ...importedItem,
          content: "你有没有发现，数据量一上来，接口就开始变慢？",
          analysis: {
            dimensions: {
              opening: {
                key: "opening",
                label: "开头",
                summary: "首段以问句开场",
                traits: [
                  {
                    trait: "opening_question",
                    category: "STRUCTURE",
                    rule: "开头用提问切入，首段抛出问题",
                    summary: "首段以问句开场",
                    excerpts: ["你有没有发现，数据量一上来，接口就开始变慢？"],
                  },
                ],
              },
            },
            metrics: {},
            rule_proposals: [],
            evidence: [],
            representative_samples: {},
          },
        });
      }
      if (method === "POST" && url.pathname === "/api/v1/style/import") {
        return jsonResponse(makeImportResult());
      }
      if (method === "POST" && url.pathname === "/api/v1/style/ab/run") {
        return jsonResponse(makeTrialResult());
      }
      if (method === "DELETE" && url.pathname === "/api/v1/style/imported/imp-1") {
        return jsonResponse({
          deleted: "imp-1",
          proposals_updated: 0,
          proposals_removed: 1,
          rules_updated: 0,
          rules_removed: 0,
        });
      }
      if (method === "GET" && url.pathname === "/api/v1/style/profile") {
        return jsonResponse({
          total_rules: 0,
          enabled_rules: 0,
          by_category: {},
          platforms: [],
          dimensions: {},
          platform_differences: [],
          evidence: { final_drafts: 0, enabled_rules: 0, injectable_rules: 0, low_confidence_rules: 0, platforms: [] },
        });
      }
      return jsonResponse({});
    }),
  );
  return { calls };
}

function renderStylePage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <StylePage />
    </QueryClientProvider>,
  );
}

describe("StylePage 范文导入与风格试写", () => {
  it("导入粘贴范文后展示风格画像、证据与代表样本，并支持基于范文试写", async () => {
    const { calls } = stubFetch();
    renderStylePage();

    fireEvent.click(screen.getByText("范文导入"));
    await waitFor(() => {
      expect(screen.getByText("公众号范文导入与个人写作风格提取")).toBeTruthy();
    });

    fireEvent.change(screen.getByLabelText("粘贴范文正文"), {
      target: {
        value: "你有没有发现，数据量一上来，接口就开始变慢？\n\n其实问题往往在索引。",
      },
    });
    fireEvent.click(screen.getByText("导入并分析范文"));

    await waitFor(() => {
      expect(screen.getByText("本次导入风格画像（StyleProfile）")).toBeTruthy();
    });
    expect(screen.getByText(/已导入 1 篇范文/)).toBeTruthy();
    expect(screen.getAllByText(/开头用提问切入，首段抛出问题/).length).toBeGreaterThan(0);
    expect(screen.getAllByText("RepresentativeSamples（代表样本）").length).toBeGreaterThan(0);

    const importCall = calls.find(
      (call) => call.method === "POST" && call.path === "/api/v1/style/import",
    );
    expect(importCall?.body?.platform).toBe("wechat");
    const articles = importCall?.body?.articles as Array<Record<string, unknown>>;
    expect(articles[0].content).toContain("数据量一上来");
    expect(articles[0].source_kind).toBe("paste");

    // 风格试写：选择历史范文 + 新主题
    fireEvent.change(screen.getByLabelText("选择历史范文"), {
      target: { value: "imp-1" },
    });
    fireEvent.change(screen.getByLabelText("风格试写主题"), {
      target: { value: "SQLite 索引优化" },
    });
    fireEvent.click(screen.getByText("开始风格试写"));

    await waitFor(() => {
      expect(screen.getByText("差异说明")).toBeTruthy();
    });
    expect(screen.getByText("实际应用的规则（1）")).toBeTruthy();
    expect(screen.getByText("未应用的规则及原因（1）")).toBeTruthy();
    expect(screen.getByText(/固定签名\/关注引导属于作者个人模板/)).toBeTruthy();
    expect(screen.getByText(/参考范文：《为什么你的 SQLite 查询总是慢半拍？》/)).toBeTruthy();

    const trialCall = calls.find(
      (call) => call.method === "POST" && call.path === "/api/v1/style/ab/run",
    );
    expect(trialCall?.body?.reference_article_id).toBe("imp-1");
    expect(trialCall?.body?.topic).toBe("SQLite 索引优化");
  });

  it("删除引用样本前弹出确认并调用删除接口", async () => {
    const { calls } = stubFetch();
    renderStylePage();

    fireEvent.click(screen.getByText("范文导入"));
    await waitFor(() => {
      expect(screen.getByText("历史范文引用样本（1）")).toBeTruthy();
    });
    fireEvent.click(screen.getByLabelText("删除引用样本"));
    await waitFor(() => {
      expect(screen.getByText("删除引用样本")).toBeTruthy();
    });
    // ConfirmDialog 的确认按钮
    const buttons = screen.getAllByRole("button", { name: "删除" });
    fireEvent.click(buttons[buttons.length - 1]);
    await waitFor(() => {
      expect(
        calls.some(
          (call) => call.method === "DELETE" && call.path === "/api/v1/style/imported/imp-1",
        ),
      ).toBe(true);
    });
  });
});
