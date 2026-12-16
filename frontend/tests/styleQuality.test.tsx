import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { StylePage } from "@/pages/StylePage";
import type {
  StyleABTestItem,
  StyleConflict,
  StyleProfile,
  StyleRuleItem,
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

function makeRule(overrides: Partial<StyleRuleItem> = {}): StyleRuleItem {
  return {
    id: "r-1",
    category: "LANGUAGE",
    rule: "先说结论，短句为主",
    fingerprint: "fp1",
    source: "final_draft",
    confidence: 0.9,
    weight: 1.4,
    evidence_count: 2,
    evidence: [],
    supporting_examples: [
      { article_title: "终稿一", excerpt: "先说结论：WAL 模式更快" },
    ],
    contradicting_examples: [],
    last_confirmed_at: "2026-12-15T10:00:00Z",
    injectable: true,
    enabled: true,
    platform: "generic",
    article_type: "",
    conflict_with: null,
    created_at: "2026-12-14T10:00:00Z",
    updated_at: "2026-12-15T10:00:00Z",
    ...overrides,
  };
}

function makeProfile(): StyleProfile {
  return {
    total_rules: 2,
    enabled_rules: 2,
    injectable_rules: 1,
    low_confidence_rules: 1,
    summary:
      "基于 2 篇已确认终稿与 2 条启用规则（其中 1 条达到自动注入阈值）的确定性统计生成；画像只陈述可核对的写作证据，不包含 AI 对性格的推测。",
    by_category: {
      LANGUAGE: { total: 1, enabled: 1, avg_confidence: 0.9, rules: [makeRule()] },
    },
    platforms: ["blog", "wechat"],
    dimensions: {
      language: {
        key: "language",
        label: "语言风格",
        rule_count: 1,
        items: [
          { text: "先说结论，短句为主", evidence: "终稿学习 · 证据 2 次 · 置信度 0.90", source: "rule" },
          { text: "平均句长 18.5 字，短句（≤15 字）占比 50%", evidence: "基于 2 篇终稿统计", source: "corpus" },
        ],
      },
      structure: {
        key: "structure",
        label: "结构习惯",
        rule_count: 0,
        items: [
          { text: "平均每篇 4 段，开头类型分布：question 1 篇、statement 1 篇", evidence: "基于 2 篇终稿统计", source: "corpus" },
        ],
      },
      technical_depth: {
        key: "technical_depth",
        label: "技术深度",
        rule_count: 0,
        items: [
          { text: "每千字代码块 1.5 个、列表项 2 个、数字/参数 3 处", evidence: "基于 2 篇终稿统计", source: "corpus" },
        ],
      },
      opinion: {
        key: "opinion",
        label: "观点表达",
        rule_count: 0,
        items: [
          { text: "个人判断标记出现 2 次，不确定措辞出现 1 次", evidence: "基于 2 篇终稿统计", source: "corpus" },
        ],
      },
      title: {
        key: "title",
        label: "标题习惯",
        rule_count: 0,
        items: [{ text: "疑问句标题占比 50%", evidence: "基于 2 篇终稿统计", source: "corpus" }],
      },
      formatting: {
        key: "formatting",
        label: "排版习惯",
        rule_count: 0,
        items: [{ text: "平均段长 60 字", evidence: "基于 2 篇终稿统计", source: "corpus" }],
      },
      platforms: {
        key: "platforms",
        label: "平台差异",
        rule_count: 0,
        items: [
          { text: "公众号（1 篇）：平均句长 16 字", evidence: "基于 公众号 1 篇终稿统计", source: "corpus" },
        ],
      },
    },
    platform_differences: [
      {
        platform: "wechat",
        platform_label: "公众号",
        drafts: 1,
        avg_sentence_len: 16,
        short_sentence_ratio: 0.6,
        avg_paragraph_len: 50,
        question_heading_ratio: 0.5,
        code_blocks_per_1000: 1,
        opening_types: { question: 1 },
        hollow_ending_ratio: 0,
      },
      {
        platform: "blog",
        platform_label: "博客",
        drafts: 1,
        avg_sentence_len: 21,
        short_sentence_ratio: 0.4,
        avg_paragraph_len: 70,
        question_heading_ratio: 0,
        code_blocks_per_1000: 2,
        opening_types: { statement: 1 },
        hollow_ending_ratio: 1,
      },
    ],
    evidence: {
      final_drafts: 2,
      enabled_rules: 2,
      injectable_rules: 1,
      low_confidence_rules: 1,
      platforms: ["blog", "wechat"],
      generated_at: "2026-12-15T10:00:00Z",
    },
  };
}

function makeABTest(overrides: Partial<StyleABTestItem> = {}): StyleABTestItem {
  const plainText = "在当今技术快速发展的时代，SQLite 成为备受关注的话题。首先，让我们一起来了解一下它的背景与意义。";
  const styledText = "先说结论：关于 SQLite 性能调优，最值得关注的是它的第一手体验。";
  return {
    id: "ab-1",
    test_id: "ab-1",
    topic: "SQLite 性能调优",
    platform: "generic",
    article_type: "",
    plain: plainText,
    styled: styledText,
    chosen: "",
    chosen_at: null,
    created_at: "2026-12-15T10:00:00Z",
    model: "mock-1",
    provider: "mock",
    rules_injected: [makeRule()],
    rule_hits: [
      {
        rule_id: "r-1",
        rule: "先说结论，短句为主",
        category: "LANGUAGE",
        hit: true,
        evidence: "命中关键词：先说结论",
      },
    ],
    style_context: {},
    disclaimer: "试写为模型即时输出，用于对比个人风格是否生效；正式创作请在创作工作台走完整管线",
    comparison: {
      structure: {
        label: "结构差异",
        plain: { paragraphs: 2, avg_paragraph_len: 30, headings: 0, question_heading_ratio: 0, list_items: 0 },
        styled: { paragraphs: 1, avg_paragraph_len: 28, headings: 0, question_heading_ratio: 0, list_items: 0 },
        delta: { paragraphs: -1, avg_paragraph_len: -2, headings: 0, question_heading_ratio: 0, list_items: 0 },
      },
      sentence: {
        label: "句式差异",
        plain: { sentences: 2, avg_sentence_len: 28, short_sentence_ratio: 0, question_sentence_ratio: 0 },
        styled: { sentences: 1, avg_sentence_len: 26, short_sentence_ratio: 0, question_sentence_ratio: 0 },
        delta: { sentences: -1, avg_sentence_len: -2, short_sentence_ratio: 0, question_sentence_ratio: 0 },
      },
      language: {
        label: "语言表达",
        plain: { mechanical_phrases: 2, first_person: 0, uncertainty: 0, judgment: 0 },
        styled: { mechanical_phrases: 0, first_person: 0, uncertainty: 0, judgment: 0 },
        delta: { mechanical_phrases: -2, first_person: 0, uncertainty: 0, judgment: 0 },
      },
      information_density: {
        label: "信息密度",
        plain: { chars: 48, numbers: 0, inline_code: 0, code_blocks: 0, list_items: 0, info_density: 10 },
        styled: { chars: 27, numbers: 0, inline_code: 0, code_blocks: 0, list_items: 0, info_density: 12 },
        delta: { chars: -21, numbers: 0, inline_code: 0, code_blocks: 0, list_items: 0, info_density: 2 },
      },
      title: {
        label: "标题风格",
        plain: { headings: 0, question_heading_ratio: 0, title_question: false },
        styled: { headings: 0, question_heading_ratio: 0, title_question: false },
        delta: { headings: 0, question_heading_ratio: 0 },
      },
      rule_hits: [
        {
          rule_id: "r-1",
          rule: "先说结论，短句为主",
          category: "LANGUAGE",
          hit: true,
          evidence: "命中关键词：先说结论",
        },
      ],
      rule_hit_summary: { total: 1, hit: 1 },
      highlights: ["平均句长：A 28 字 → B 26 字", "机械/套话表达：A 2 处 → B 0 处", "个人风格规则命中：1/1 条"],
      metrics: { plain: {}, styled: {} },
    },
    ...overrides,
  };
}

function makeConflict(): StyleConflict {
  return {
    rule_a: makeRule({ id: "r-1", rule: "开头避免使用首先" }),
    rule_b: makeRule({ id: "r-2", rule: "开头优先使用首先", confidence: 0.8 }),
    similarity: 0.75,
    topic_similarity: 1,
    kind: "contradiction",
    reason: "两条规则方向相反（一条倡导、一条避免），可能互相冲突",
  };
}

function stubFetch() {
  const calls: Call[] = [];
  let rules: StyleRuleItem[] = [
    makeRule(),
    makeRule({
      id: "r-low",
      rule: "偶尔用感叹号",
      confidence: 0.45,
      injectable: false,
      supporting_examples: [],
    }),
  ];
  const proposals = [
    {
      id: "p-1",
      category: "LANGUAGE",
      rule: "避免机械开场词「首先」",
      fingerprint: "fp-p1",
      status: "PENDING",
      confidence: 0.65,
      evidence: [
        { article_title: "终稿一", excerpt: "原：首先，我们来安装 → 改：我们来安装" },
        { article_title: "终稿二", excerpt: "原：首先，这个工具… → 改：这个工具…" },
      ],
      occurrences: 2,
      suggested_action: "后续写作直接删除该类开场词",
      source: "final_draft",
      platform: "generic",
      article_type: "",
      created_at: "2026-12-15T10:00:00Z",
    },
  ];
  const abTest = makeABTest();
  let chosen = "";

  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const method = (init?.method ?? "GET").toUpperCase();
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : null;
      calls.push({ method, path: url.pathname + url.search, body });

      if (method === "GET" && url.pathname === "/api/v1/style/profile") {
        return jsonResponse(makeProfile());
      }
      if (method === "GET" && url.pathname === "/api/v1/style/rules") {
        return jsonResponse(rules);
      }
      if (method === "GET" && url.pathname === "/api/v1/style/conflicts") {
        return jsonResponse([makeConflict()]);
      }
      if (method === "GET" && url.pathname === "/api/v1/style/proposals") {
        return jsonResponse(proposals);
      }
      if (method === "GET" && url.pathname === "/api/v1/style/ab/history") {
        return jsonResponse(chosen ? [{ ...abTest, chosen }] : []);
      }
      if (method === "POST" && url.pathname === "/api/v1/style/ab/run") {
        return jsonResponse(abTest);
      }
      if (method === "POST" && url.pathname === "/api/v1/style/ab/ab-1/choose") {
        chosen = String(body?.choice ?? "");
        return jsonResponse({
          test: { ...abTest, chosen },
          updated_rules: [
            makeRule({
              confidence: chosen === "B" ? 0.92 : 0.85,
              supporting_examples:
                chosen === "B"
                  ? [{ source: "ab_test", topic: "SQLite 性能调优", note: "A/B 试写选择 B" }]
                  : [],
              contradicting_examples:
                chosen === "A" ? [{ source: "ab_test", note: "A/B 试写选择 A" }] : [],
            }),
          ],
        });
      }
      if (method === "POST" && /\/api\/v1\/style\/rules\/.+\/contradiction$/.test(url.pathname)) {
        const id = url.pathname.split("/")[5];
        rules = rules.map((rule) =>
          rule.id === id
            ? {
                ...rule,
                confidence: 0.82,
                contradicting_examples: [{ note: String(body?.note ?? "") }],
              }
            : rule,
        );
        return jsonResponse(rules.find((rule) => rule.id === id));
      }
      if (method === "POST" && /\/api\/v1\/style\/rules\/.+\/merge\/.+/.test(url.pathname)) {
        return jsonResponse(makeRule({ rule: "开头避免使用首先", evidence_count: 2 }));
      }
      if (method === "POST" && /\/api\/v1\/style\/proposals\/.+\/approve$/.test(url.pathname)) {
        return jsonResponse({ approved: true, rule: makeRule() });
      }
      if (method === "GET" && url.pathname === "/api/v1/articles") {
        return jsonResponse({
          items: [
            {
              id: "a-1",
              title: "SQLite 缓存实践",
              status: "draft",
              tags: [],
              current_version_no: 1,
              created_at: null,
              updated_at: null,
              last_version_at: null,
            },
          ],
          total: 1,
          limit: 50,
          offset: 0,
        });
      }
      if (method === "GET" && url.pathname === "/api/v1/style/articles/a-1/rules") {
        return jsonResponse({
          article_id: "a-1",
          title: "SQLite 缓存实践",
          run_id: "run-1",
          platform: "generic",
          article_type: "",
          used_style: true,
          rules: [makeRule()],
          rule_count: 1,
          context_sources: ["SQLite 缓存实践"],
          style_context: "【个人风格规则】\n- [LANGUAGE] 先说结论，短句为主",
          author_brand: { author_name: "阿伟", tone: "理性克制" },
          writing_context: {
            version: 1,
            author_profile: { author_name: "阿伟", author_positioning: "一线后端工程师", target_readers: "后端开发者" },
            writing_personality: { tone: "理性克制，先给结论" },
            article_preferences: { ending_habit: "给明确判断" },
            mode: "creative",
            platform: "generic",
            article_type: "",
            allow_colloquial: false,
          },
          corpus_samples: [
            { draft_id: "d-1", title: "SQLite 缓存实践", section: "opening", platform: "generic", article_type: "" },
          ],
          prompt_versions: { writing: { template: "article", version: "3" } },
          mode: "creative",
          created_at: "2026-12-15T10:00:00Z",
          message: "",
        });
      }
      if (method === "GET" && url.pathname === "/api/v1/style/evolution/history") {
        return jsonResponse([]);
      }
      if (method === "GET" && url.pathname === "/api/v1/style/final-drafts") {
        return jsonResponse([]);
      }
      if (method === "GET" && url.pathname === "/api/v1/style/imported") {
        return jsonResponse([]);
      }
      return jsonResponse({ code: "not_found", message: `未模拟: ${method} ${url.pathname}` }, 404);
    }),
  );
  return { calls };
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <StylePage />
    </QueryClientProvider>,
  );
}

describe("StylePage 风格质量升级", () => {
  it("展示基于终稿证据的可读画像与平台差异", async () => {
    stubFetch();
    renderPage();

    expect(await screen.findByText("个人写作画像（基于终稿证据）")).toBeInTheDocument();
    expect(screen.getByText(/不包含 AI 对性格的推测/)).toBeInTheDocument();
    expect(screen.getByText("语言风格")).toBeInTheDocument();
    expect(screen.getByText("观点表达")).toBeInTheDocument();
    expect(screen.getByText("平均句长 18.5 字，短句（≤15 字）占比 50%")).toBeInTheDocument();
    expect(screen.getAllByText("依据：基于 2 篇终稿统计").length).toBeGreaterThan(0);
    expect(screen.getByText("平台差异（确定性统计）")).toBeInTheDocument();
    expect(screen.getByText("低置信度（不自动注入）1")).toBeInTheDocument();
  });

  it("规则页展示低置信度提示、支持/反例证据，并可记录反例", async () => {
    const { calls } = stubFetch();
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "规则" }));

    expect(await screen.findByText("低置信度 · 不自动注入")).toBeInTheDocument();
    expect(screen.getByText("证据（支持 1 / 反例 0）")).toBeInTheDocument();

    fireEvent.click(screen.getByText("证据（支持 1 / 反例 0）"));
    expect(screen.getByText(/《终稿一》：先说结论：WAL 模式更快/)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("反例说明"), {
      target: { value: "这篇需要展开解释" },
    });
    fireEvent.click(screen.getByRole("button", { name: "添加反例" }));

    await waitFor(() => {
      expect(
        calls.some(
          (call) =>
            call.method === "POST" &&
            call.path === "/api/v1/style/rules/r-1/contradiction" &&
            call.body?.note === "这篇需要展开解释",
        ),
      ).toBe(true);
    });
    expect(await screen.findByText("置信度 0.82")).toBeInTheDocument();
  });

  it("冲突页区分方向冲突与语义相近，支持保留任一方合并或停用", async () => {
    const { calls } = stubFetch();
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "规则" }));

    expect(await screen.findByText("规则冲突（1）")).toBeInTheDocument();
    expect(screen.getByText("方向冲突")).toBeInTheDocument();
    expect(screen.getByText(/两条规则方向相反/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /保留 A 并合并/ }));
    await waitFor(() => {
      expect(
        calls.some(
          (call) =>
            call.method === "POST" && call.path === "/api/v1/style/rules/r-1/merge/r-2",
        ),
      ).toBe(true);
    });
  });

  it("待审核页展示提案证据与出现次数，并支持采纳", async () => {
    const { calls } = stubFetch();
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: /待审核/ }));

    expect(await screen.findByText("待审核规则提案（1）")).toBeInTheDocument();
    expect(screen.getByText(/证据 2 条 · 建议：后续写作直接删除该类开场词/)).toBeInTheDocument();
    expect(screen.getByText(/《终稿二》：原：首先，这个工具…/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /采纳/ }));
    await waitFor(() => {
      expect(
        calls.some(
          (call) =>
            call.method === "POST" && call.path === "/api/v1/style/proposals/p-1/approve",
        ),
      ).toBe(true);
    });
  });

  it("A/B 试写展示对比指标与规则命中，并可选择 B 版本", async () => {
    const { calls } = stubFetch();
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "A/B 试写" }));

    fireEvent.change(await screen.findByLabelText("A/B 试写主题"), {
      target: { value: "SQLite 性能调优" },
    });
    fireEvent.click(screen.getByRole("button", { name: /生成 A\/B/ }));

    expect(await screen.findByText("A · 不注入个人风格")).toBeInTheDocument();
    expect(screen.getByText("B · 注入个人风格")).toBeInTheDocument();
    expect(screen.getByText(/机械\/套话表达：A 2 处 → B 0 处/)).toBeInTheDocument();
    expect(screen.getByText("用户偏好规则命中（1/1）")).toBeInTheDocument();
    expect(screen.getByText("命中")).toBeInTheDocument();
    expect(screen.getByText(/命中关键词：先说结论/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /选择 B 更接近我/ }));
    await waitFor(() => {
      expect(
        calls.some(
          (call) =>
            call.method === "POST" &&
            call.path === "/api/v1/style/ab/ab-1/choose" &&
            call.body?.choice === "B",
        ),
      ).toBe(true);
    });
    expect(await screen.findByText(/已选择版本 B/)).toBeInTheDocument();
    expect(screen.getByText("已选择")).toBeInTheDocument();
  });

  it("文章规则页可查看某篇文章使用了哪些风格规则与终稿来源", async () => {
    stubFetch();
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "文章规则" }));

    const select = await screen.findByLabelText("选择文章");
    await screen.findByRole("option", { name: "SQLite 缓存实践" });
    fireEvent.change(select, { target: { value: "a-1" } });

    expect(await screen.findByText("《SQLite 缓存实践》")).toBeInTheDocument();
    expect(screen.getByText(/注入规则 1 条/)).toBeInTheDocument();
    expect(screen.getByText("先说结论，短句为主")).toBeInTheDocument();
    expect(screen.getByText(/参考的终稿片段来源：SQLite 缓存实践/)).toBeInTheDocument();
    // Prompt 02：作者身份快照、示例用途与模板版本都可追溯
    expect(screen.getByText("生成时的作者身份（快照，不随配置修改变化）")).toBeInTheDocument();
    expect(screen.getByText("作者：阿伟")).toBeInTheDocument();
    expect(screen.getByText("语气：理性克制，先给结论")).toBeInTheDocument();
    expect(screen.getByText(/作者示例用途：开头示例《SQLite 缓存实践》/)).toBeInTheDocument();
    expect(screen.getByText(/模板版本：writing@3/)).toBeInTheDocument();
  });
});
