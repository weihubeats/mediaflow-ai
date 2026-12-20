import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { StylePage } from "@/pages/StylePage";
import type {
  StyleCompareEstimate,
  StyleCompareFeedbackItem,
  StyleCompareInjection,
  StyleCompareRunItem,
  StyleCompareVariantItem,
  StyleCompareVariantKey,
} from "@/lib/types";

afterEach(() => {
  vi.unstubAllGlobals();
});

interface ApiCall {
  method: string;
  url: string;
  path: string;
  body: Record<string, unknown> | null;
}

const INJ_A: StyleCompareInjection = {
  brand: false,
  rules: false,
  corpus: false,
  visual_habits: false,
  facts: true,
  faithful_guarded: false,
};
const INJ_B: StyleCompareInjection = {
  brand: true,
  rules: false,
  corpus: false,
  visual_habits: false,
  facts: true,
  faithful_guarded: false,
};
const INJ_C: StyleCompareInjection = {
  brand: true,
  rules: true,
  corpus: true,
  visual_habits: true,
  facts: true,
  faithful_guarded: false,
};

const META = {
  variants: [
    { key: "A", label: "基础生成", description: "不注入品牌" },
    { key: "B", label: "作者品牌生成", description: "注入作者品牌" },
    { key: "C", label: "完整个人风格生成", description: "注入品牌与规则" },
  ],
  modes: [
    { key: "creative", label: "创意创作" },
    { key: "technical", label: "技术解析" },
    { key: "summary", label: "摘要解读" },
    { key: "faithful", label: "忠实改写" },
  ],
  platforms: [
    { key: "wechat", label: "公众号" },
    { key: "blog", label: "博客" },
    { key: "generic", label: "通用" },
  ],
  article_types: [
    { key: "technical", label: "技术解析" },
    { key: "tutorial", label: "教程" },
    { key: "opinion", label: "观点评论" },
    { key: "", label: "未指定（通用）" },
  ],
  defaults: {
    temperature: 0.7,
    target_words: 1000,
    provider_name: "mock",
    model: "mock-1",
    expected_calls: 3,
  },
  structure_aspects: [
    { key: "heading", label: "小标题结构" },
    { key: "paragraph", label: "段落节奏" },
    { key: "ending", label: "结尾方式" },
    { key: "other", label: "整体结构" },
  ],
  disclaimer: "确定性指标只作辅助参考，不替代人工判断。",
  method_note: "对比指标全部为确定性文本分析，不采用模型自评分作为「C 更好」的证明。",
};

function makeEstimate(): StyleCompareEstimate {
  return {
    expected_calls: 3,
    calls: 3,
    variants: [
      {
        variant: "A",
        label: "基础生成",
        estimated_input_tokens: 1200,
        estimated_output_tokens: 1300,
        estimated_cost: 0.0038,
        currency: "USD",
        injections: INJ_A,
        context_chars: 1500,
      },
      {
        variant: "B",
        label: "作者品牌生成",
        estimated_input_tokens: 1400,
        estimated_output_tokens: 1300,
        estimated_cost: 0.0045,
        currency: "USD",
        injections: INJ_B,
        context_chars: 1900,
      },
      {
        variant: "C",
        label: "完整个人风格生成",
        estimated_input_tokens: 1800,
        estimated_output_tokens: 1300,
        estimated_cost: 0.0052,
        currency: "USD",
        injections: INJ_C,
        context_chars: 2600,
      },
    ],
    total_estimated_input_tokens: 4400,
    total_estimated_output_tokens: 3900,
    total_estimated_tokens: 8300,
    estimated_cost: 0.0135,
    currency: "USD",
    priced: true,
    pricing_configured: true,
    provider_name: "mock",
    model: "mock-1",
    temperature: 0.7,
    max_tokens: 1800,
    target_words: 1000,
    tokens_note: "Token 为事前估算，实际以模型返回为准",
    cost_note: "已按设置中的模型价格表估算费用",
    warnings: ["同平台同文章类型暂无历史终稿片段，C 仅含规则与视觉习惯"],
    disclaimer: "确定性指标只作辅助参考，不替代人工判断。",
  };
}

function makeVariant(
  variant: StyleCompareVariantKey,
  label: string,
  status: string,
  overrides: Partial<StyleCompareVariantItem> = {},
): StyleCompareVariantItem {
  const injections = variant === "A" ? INJ_A : variant === "B" ? INJ_B : INJ_C;
  const base: StyleCompareVariantItem = {
    id: `v-${variant}`,
    run_id: "run-1",
    variant,
    label,
    status,
    title: `${variant} 标题`,
    content: `${variant} 版本正文内容`,
    injections,
    prompt_snapshot: `[mediaflow-stage:style_compare]\n本次生成模式：${variant}\n${variant} prompt`,
    prompt_version: `style_compare@v1:${variant}`,
    input_tokens: variant === "A" ? 1200 : variant === "B" ? 1400 : 1800,
    output_tokens: 1300,
    estimated_cost: variant === "A" ? 0.0038 : variant === "B" ? 0.0045 : 0.0052,
    currency: "USD",
    duration_ms: 320,
    finish_reason: "stop",
    model: "mock-1",
    provider_name: "mock",
    attempt: 1,
    error_message: "",
    started_at: "2026-12-16T10:00:01Z",
    finished_at: "2026-12-16T10:00:02Z",
    updated_at: "2026-12-16T10:00:02Z",
  };
  if (variant === "A") {
    return {
      ...base,
      title: "SQLite 性能调优",
      content: "在当今技术快速发展的时代，SQLite 性能调优值得关注。首先……综上所述……",
      ...overrides,
    };
  }
  if (variant === "B") {
    return {
      ...base,
      title: "SQLite 性能调优：我的实战判断",
      content: "大家好，我是阿伟。\n\n我认为这个方案值得关注。",
      ...overrides,
    };
  }
  return {
    ...base,
    title: "SQLite 性能调优：先给结论",
    content:
      "大家好，我是阿伟。\n\n先说结论：写入速度提升 42%。\n\n## 为什么值得重新看？\n\n> 素材原文\n\n- **数据点**：42%\n\n—— 阿伟 · 写代码也写复盘",
    ...overrides,
  };
}

function makeComparison() {
  return {
    method_note: META.method_note,
    variants: {},
    dimensions: [
      {
        key: "title",
        label: "标题",
        values: {
          A: { text: "SQLite 性能调优", length: 11, is_question: false },
          B: { text: "SQLite 性能调优：我的实战判断", length: 17, is_question: false },
          C: { text: "SQLite 性能调优：先给结论", length: 15, is_question: false },
        },
      },
      {
        key: "opening",
        label: "开头",
        values: {
          A: { type: "statement", chars: 42, first_person_count: 1, self_intro: false },
          B: { type: "statement", chars: 10, first_person_count: 1, self_intro: true, contains_configured_opening: true },
          C: { type: "statement", chars: 10, first_person_count: 1, self_intro: true, contains_configured_opening: true },
        },
      },
      {
        key: "first_person",
        label: "第一人称表达",
        values: {
          A: { count: 3, per_k: 5.2 },
          B: { count: 8, per_k: 14.1 },
          C: { count: 10, per_k: 17.3 },
        },
      },
      {
        key: "opinion",
        label: "观点表达",
        values: {
          A: { judgment_count: 0, judgment_per_k: 0, uncertainty_count: 0 },
          B: { judgment_count: 2, judgment_per_k: 3.5, uncertainty_count: 0 },
          C: { judgment_count: 4, judgment_per_k: 6.9, uncertainty_count: 1 },
        },
      },
      {
        key: "structure",
        label: "文章结构",
        values: {
          A: { heading_count: 3, question_heading_ratio: 0 },
          B: { heading_count: 3, question_heading_ratio: 0 },
          C: { heading_count: 3, question_heading_ratio: 1 },
        },
      },
      {
        key: "paragraph_rhythm",
        label: "段落节奏",
        values: {
          A: { paragraphs: 6, avg_paragraph_len: 120, avg_sentence_len: 26, short_sentence_ratio: 0.18 },
          B: { paragraphs: 7, avg_paragraph_len: 80, avg_sentence_len: 21, short_sentence_ratio: 0.33 },
          C: { paragraphs: 8, avg_paragraph_len: 62, avg_sentence_len: 17, short_sentence_ratio: 0.47 },
        },
      },
      {
        key: "visual_structure",
        label: "视觉结构",
        values: {
          A: { code_blocks: 0, list_items: 0, blockquotes: 0, bold: 0 },
          B: { code_blocks: 0, list_items: 2, blockquotes: 0, bold: 0 },
          C: { code_blocks: 0, list_items: 2, blockquotes: 1, bold: 1 },
        },
      },
      {
        key: "ending",
        label: "结尾",
        values: {
          A: { text: "综上所述，未来可期。", hollow: true },
          B: { text: "我是阿伟，我们下篇见。", hollow: false, contains_configured_ending: true },
          C: { text: "我是阿伟，我们下篇见。", hollow: false, contains_configured_ending: true },
        },
      },
      {
        key: "signature",
        label: "作者签名",
        values: {
          A: { configured: true, present: false, signature_like: "" },
          B: { configured: true, present: true, signature_like: "—— 阿伟 · 写代码也写复盘" },
          C: { configured: true, present: true, signature_like: "—— 阿伟 · 写代码也写复盘" },
        },
      },
      {
        key: "facts",
        label: "事实准确性",
        values: {
          A: { fabricated_count: 0, coverage_ratio: 0.5, variant_number_count: 4, material_number_count: 8 },
          B: { fabricated_count: 0, coverage_ratio: 0.5, variant_number_count: 4, material_number_count: 8 },
          C: { fabricated_count: 0, coverage_ratio: 0.5, variant_number_count: 4, material_number_count: 8 },
        },
      },
      {
        key: "rule_hits",
        label: "规则命中",
        values: {
          A: { hit: 0, total: 0 },
          B: { hit: 0, total: 0 },
          C: { hit: 2, total: 2 },
        },
      },
    ],
    feature_deltas: {},
    pairwise: {
      A_B: {
        text_similarity: 0.456,
        different: true,
        identical: false,
        metric_gaps: {},
        signature_gap: 1,
        opening_gap: 1,
      },
      A_C: {
        text_similarity: 0.378,
        different: true,
        identical: false,
        metric_gaps: {},
        signature_gap: 1,
        opening_gap: 1,
      },
      B_C: {
        text_similarity: 0.581,
        different: true,
        identical: false,
        metric_gaps: {},
        signature_gap: 0,
        opening_gap: 0,
      },
    },
    reference: {
      provided: true,
      title: "SQLite 性能调优：先给结论",
      closer: "C",
      ranking: ["C", "B", "A"],
      deltas: { C_minus_A: 32.4, C_minus_B: 12.1 },
      closeness: {
        A: {
          score: 41.2,
          style_distance: 0.52,
          style_similarity: 0.48,
          structure_similarity: 0,
          opening_similarity: 0.12,
          ending_similarity: 0,
          title_similarity: 0.3,
          signature_consistency: 0,
          rule_hits: 0,
        },
        B: {
          score: 68.3,
          style_distance: 0.32,
          style_similarity: 0.68,
          structure_similarity: 0.4,
          opening_similarity: 1,
          ending_similarity: 1,
          title_similarity: 0.5,
          signature_consistency: 1,
          rule_hits: 0,
        },
        C: {
          score: 81.6,
          style_distance: 0.21,
          style_similarity: 0.79,
          structure_similarity: 1,
          opening_similarity: 1,
          ending_similarity: 1,
          title_similarity: 1,
          signature_consistency: 1,
          rule_hits: 2,
        },
      },
      reference_metrics: {},
    },
    rule_hits: { C: [] },
    highlights: [
      "版本差异真实存在：A_B 文本相似度 0.456；A_C 文本相似度 0.378；B_C 文本相似度 0.581",
      "与人工终稿的确定性接近度：C(81.6) > B(68.3) > A(41.2)，最接近 C",
    ],
    warnings: [],
    fact_accuracy: {
      A: { material_number_count: 8, variant_number_count: 4, fabricated_numbers: [], fabricated_count: 0, coverage_ratio: 0.5, passed: true },
      B: { material_number_count: 8, variant_number_count: 4, fabricated_numbers: [], fabricated_count: 0, coverage_ratio: 0.5, passed: true },
      C: { material_number_count: 8, variant_number_count: 4, fabricated_numbers: [], fabricated_count: 0, coverage_ratio: 0.5, passed: true },
    },
  };
}

function makeRun(status = "SUCCESS", withFeedback = false): StyleCompareRunItem {
  const estimate = makeEstimate();
  const variants =
    status === "RUNNING"
      ? [
          makeVariant("A", "基础生成", "SUCCESS"),
          makeVariant("B", "作者品牌生成", "RUNNING", {
            title: "",
            content: "",
            input_tokens: 0,
            output_tokens: 0,
            estimated_cost: null,
            duration_ms: 0,
          }),
          makeVariant("C", "完整个人风格生成", "PENDING", {
            title: "",
            content: "",
            input_tokens: 0,
            output_tokens: 0,
            estimated_cost: null,
            duration_ms: 0,
          }),
        ]
      : status === "CANCELLED"
        ? [
            makeVariant("A", "基础生成", "SUCCESS"),
            makeVariant("B", "作者品牌生成", "CANCELLED", {
              title: "",
              content: "",
              input_tokens: 0,
              output_tokens: 0,
              error_message: "任务已取消",
            }),
            makeVariant("C", "完整个人风格生成", "CANCELLED", {
              title: "",
              content: "",
              input_tokens: 0,
              output_tokens: 0,
              error_message: "任务已取消",
            }),
          ]
        : [
            makeVariant("A", "基础生成", "SUCCESS"),
            makeVariant("B", "作者品牌生成", "SUCCESS"),
            makeVariant("C", "完整个人风格生成", "SUCCESS"),
          ];
  const feedback: StyleCompareFeedbackItem | null = withFeedback
    ? {
        id: "fb-1",
        run_id: "run-1",
        favorite_variant: "C",
        most_like_me: ["B", "C"],
        disliked_sentences: [],
        disliked_structures: [],
        notes: "",
        learning_status: "PENDING_PROPOSALS",
        proposal_ids: ["p1"],
        submitted_at: "2026-12-16T10:05:00Z",
        updated_at: "2026-12-16T10:05:00Z",
      }
    : null;
  return {
    id: "run-1",
    run_id: "run-1",
    topic: "SQLite 性能调优",
    platform: "wechat",
    article_type: "technical",
    mode: "creative",
    source_type: "manual",
    source_id: null,
    article_id: null,
    material_title: "SQLite 性能调优",
    instruction: "",
    target_words: 1000,
    reference_source: "manual",
    reference_draft_id: null,
    reference_title: "SQLite 性能调优：先给结论",
    has_reference: true,
    provider_name: "mock",
    provider: "mock",
    model: "mock-1",
    temperature: 0.7,
    max_tokens: 1800,
    params: {},
    status,
    task_id: "task-12345678",
    estimated_calls: 3,
    expected_calls: 3,
    estimate,
    total_input_tokens: 4400,
    total_output_tokens: 3900,
    total_tokens: 8300,
    total_calls: 3,
    successful_calls: status === "SUCCESS" ? 3 : 0,
    estimated_cost: 0.0135,
    currency: "USD",
    priced: true,
    error_message: status === "CANCELLED" ? "任务已取消" : "",
    prompt_versions: { A: "style_compare@v1:A", B: "style_compare@v1:B", C: "style_compare@v1:C" },
    created_at: "2026-12-16T10:00:00Z",
    started_at: "2026-12-16T10:00:01Z",
    finished_at: status === "SUCCESS" ? "2026-12-16T10:00:05Z" : null,
    updated_at: "2026-12-16T10:00:05Z",
    reference_closer: "C",
    favorite_variant: withFeedback ? "C" : "",
    has_feedback: withFeedback,
    disclaimer: META.disclaimer,
    method_note: META.method_note,
    learning_hint: "反馈只作为学习证据；加入待学习建议仅生成 PENDING 提案，需人工审核采纳后才会更新规则",
    material_text: "SQLite 性能调优记录：开启 WAL 模式后，顺序写速度提升 42%。",
    material_hash: "hash-1",
    material_truncated: false,
    reference_text: "# SQLite 性能调优：先给结论\n\n大家好，我是阿伟。",
    context_snapshot: {
      platform: "wechat",
      article_type: "technical",
      mode: "creative",
      faithful_guarded: false,
      injections: { A: INJ_A, B: INJ_B, C: INJ_C },
      writing_context: {},
      writing_context_text: "",
      style_context: {},
      style_context_text: "",
      style_rule_snapshots: [],
      style_rule_ids: ["r1", "r2"],
      corpus_sources: ["博客技术终稿"],
      corpus_samples: [],
      visual_habits: {
        configured: { visual_habits: "重要数据用加粗与列表" },
        draft_count: 1,
        stats: { headings_per_k: 2 },
        scope: { platform: "wechat", article_type: "technical" },
      },
      visual_habits_text: "- 视觉排版习惯：重要数据用加粗与列表",
      brand_segments: { opening: "大家好，我是阿伟。" },
      effective_brand: {},
      facts: ["顺序写速度提升 42%"],
      warnings: ["同平台同文章类型暂无历史终稿片段，C 仅含规则与视觉习惯"],
    },
    variants,
    comparison: status === "SUCCESS" ? (makeComparison() as unknown as StyleCompareRunItem["comparison"]) : undefined,
    feedback,
  };
}

function installApi(initialStatus = "SUCCESS", options: { estimatePriced?: boolean } = {}) {
  const calls: ApiCall[] = [];
  const store = {
    run: makeRun(initialStatus, initialStatus === "SUCCESS" && false) as StyleCompareRunItem,
    history: [] as StyleCompareRunItem[],
    createStatus: 200,
    feedbackResponse: null as Record<string, unknown> | null,
  };
  store.history = [store.run];

  const fetchMock = vi.fn(async (input: unknown, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const body =
      typeof init?.body === "string" ? (JSON.parse(init.body) as Record<string, unknown>) : null;
    const parsed = new URL(url, "http://localhost");
    const path = parsed.pathname;
    calls.push({ method, url, path, body });
    const json = (payload: unknown, status = 200) =>
      new Response(JSON.stringify(payload), {
        status,
        headers: { "content-type": "application/json" },
      });

    if (path === "/api/v1/style/profile" && method === "GET") {
      return json({
        total_rules: 0,
        enabled_rules: 0,
        injectable_rules: 0,
        low_confidence_rules: 0,
        summary: "",
        by_category: {},
        platforms: [],
        dimensions: {},
        evidence: { final_drafts: 0, imported_articles: 0 },
      });
    }
    if (path === "/api/v1/style/proposals" && method === "GET") {
      return json([]);
    }
    if (path === "/api/v1/style/final-drafts" && method === "GET") {
      return json([]);
    }
    if (path === "/api/v1/style/compare/meta" && method === "GET") {
      return json(META);
    }
    if (path === "/api/v1/style/compare/estimate" && method === "POST") {
      const estimate = makeEstimate();
      if (options.estimatePriced === false) {
        estimate.priced = false;
        estimate.pricing_configured = false;
        estimate.estimated_cost = null;
        estimate.currency = "";
        estimate.cost_note = "未配置该 provider/model 的价格，无法估算费用（只统计 Token）";
        estimate.variants = estimate.variants.map((item) => ({
          ...item,
          estimated_cost: null,
          currency: "",
        }));
      }
      return json(estimate);
    }
    if (path === "/api/v1/style/compare/runs" && method === "GET") {
      return json(store.history);
    }
    if (path === "/api/v1/style/compare/runs" && method === "POST") {
      if (store.createStatus !== 200) {
        return json(
          { code: "invalid_state", message: "相同素材与配置的对比任务正在运行（run_id=run-1），请等待完成或先取消，避免重复消耗 Token" },
          store.createStatus,
        );
      }
      store.run = makeRun("SUCCESS");
      store.history = [store.run];
      return json(store.run);
    }
    if (path === "/api/v1/style/compare/runs/run-1" && method === "GET") {
      return json(store.run);
    }
    if (path === "/api/v1/style/compare/runs/run-1/cancel" && method === "POST") {
      store.run = makeRun("CANCELLED");
      store.history = [store.run];
      return json({ ...store.run, cancelled: true });
    }
    if (path === "/api/v1/style/compare/runs/run-1/resume" && method === "POST") {
      store.run = makeRun("SUCCESS");
      store.history = [store.run];
      return json({ ...store.run, resumed: true, skipped_variants: ["A"] });
    }
    if (path === "/api/v1/style/compare/runs/run-1/feedback" && method === "POST") {
      const favorite = String(body?.favorite_variant ?? "");
      const most = (body?.most_like_me as string[] | undefined) ?? [];
      const sentences = (body?.disliked_sentences as Array<Record<string, string>> | undefined) ?? [];
      const structures = (body?.disliked_structures as Array<Record<string, string>> | undefined) ?? [];
      const feedback: StyleCompareFeedbackItem = {
        id: "fb-1",
        run_id: "run-1",
        favorite_variant: favorite,
        most_like_me: most,
        disliked_sentences: sentences.map((item) => ({
          variant: item.variant ?? "",
          text: item.text ?? "",
          reason: item.reason ?? "",
        })),
        disliked_structures: structures.map((item) => ({
          variant: item.variant ?? "",
          aspect: item.aspect ?? "other",
          note: item.note ?? "",
        })),
        notes: String(body?.notes ?? ""),
        learning_status: body?.add_to_learning ? "PENDING_PROPOSALS" : "NONE",
        proposal_ids: body?.add_to_learning ? ["p1", "p2"] : [],
        submitted_at: "2026-12-16T10:05:00Z",
        updated_at: "2026-12-16T10:05:00Z",
      };
      store.run = { ...store.run, feedback, has_feedback: true, favorite_variant: favorite };
      store.history = [store.run];
      const proposals = body?.add_to_learning
        ? [
            {
              id: "p1",
              category: "LANGUAGE",
              rule: "避免使用「在当今技术快速发展」这类表达",
              fingerprint: "fp1",
              status: "PENDING",
              confidence: 0.45,
              source: "compare_feedback",
              platform: "wechat",
              article_type: "technical",
              suggested_action: "人工审核后可启用为个人语言表达规则",
            },
            {
              id: "p2",
              category: "STRUCTURE",
              rule: "避免结尾方式：结尾太空泛",
              fingerprint: "fp2",
              status: "PENDING",
              confidence: 0.45,
              source: "compare_feedback",
              platform: "wechat",
              article_type: "technical",
              suggested_action: "人工审核后可启用为对应类别的风格规则",
            },
          ]
        : [];
      const learning = body?.add_to_learning
        ? {
            run_id: "run-1",
            created: proposals.length,
            skipped: [],
            proposals,
            learning_status: "PENDING_PROPOSALS",
            message: `已生成 ${proposals.length} 条待审核建议（PENDING），未修改任何现有规则或全局配置；请到「待审核」中确认采纳或拒绝`,
            rules_modified: false,
          }
        : null;
      store.feedbackResponse = { feedback, proposals, learning };
      return json(store.feedbackResponse);
    }
    return json({ message: `unexpected ${method} ${path}` }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls, store, fetchMock };
}

function renderStyleCompare() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <StylePage />
    </QueryClientProvider>,
  );
}

async function openCompareTab() {
  fireEvent.click(screen.getByRole("button", { name: /^A\/B\/C 对比$/ }));
  await screen.findByText("A/B/C 作者风格生成效果对比");
}

async function fillMaterial(text = "SQLite 性能调优记录：开启 WAL 模式后，顺序写速度提升 42%。") {
  fireEvent.change(screen.getByLabelText("对比素材正文"), { target: { value: text } });
  fireEvent.change(screen.getByLabelText("素材标题"), { target: { value: "SQLite 性能调优" } });
}

describe("StyleComparePanel（Prompt 05 A/B/C 对比）", () => {
  it("估算调用与费用、发起对比并展示三版本、确定性对比表与人工终稿接近度", async () => {
    const { calls, store } = installApi("SUCCESS");
    renderStyleCompare();
    await openCompareTab();

    // 未填素材时按钮禁用
    const estimateButton = screen.getByRole("button", { name: /估算调用与费用/ });
    const createButton = screen.getByRole("button", { name: /开始 A\/B\/C 对比/ });
    expect(estimateButton).toBeDisabled();
    expect(createButton).toBeDisabled();

    // faithful 模式提示
    fireEvent.change(screen.getByLabelText("对比生成模式"), { target: { value: "faithful" } });
    expect(screen.getByText(/faithful 模式：只保留表达偏好/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("对比生成模式"), { target: { value: "creative" } });

    await fillMaterial();

    // 人工终稿参照（粘贴）
    fireEvent.change(screen.getByLabelText("人工终稿参照方式"), { target: { value: "manual" } });
    fireEvent.change(screen.getByLabelText("人工终稿正文"), {
      target: { value: "# SQLite 性能调优：先给结论\n\n大家好，我是阿伟。" },
    });

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /估算调用与费用/ })).not.toBeDisabled();
    });
    fireEvent.click(screen.getByRole("button", { name: /估算调用与费用/ }));

    await screen.findByText("预计调用 3 次");
    expect(screen.getByText("预计费用 USD 0.013500")).toBeInTheDocument();
    expect(screen.getByText(/预计输入 4,400 tokens/)).toBeInTheDocument();
    expect(screen.getByText(/预计输出 3,900 tokens/)).toBeInTheDocument();
    expect(screen.getByText("模型 mock/mock-1 · 温度 0.7")).toBeInTheDocument();
    expect(screen.getByText(/同平台同文章类型暂无历史终稿片段/)).toBeInTheDocument();
    // 预计注入标签
    expect(screen.getAllByText("结构化视觉习惯").length).toBeGreaterThanOrEqual(1);
    const estimateCall = calls.find((call) => call.path === "/api/v1/style/compare/estimate");
    expect(estimateCall?.body).toMatchObject({
      material_title: "SQLite 性能调优",
      platform: "wechat",
      article_type: "deep_analysis",
      mode: "creative",
      target_words: 1000,
      reference_text: "# SQLite 性能调优：先给结论\n\n大家好，我是阿伟。",
    });
    expect(estimateCall?.body).not.toHaveProperty("temperature");

    // 开始对比
    fireEvent.click(screen.getByRole("button", { name: /开始 A\/B\/C 对比/ }));
    await screen.findByText("本次对比");
    await screen.findAllByText("已完成");

    // 三列版本卡片
    expect(screen.getAllByText("A · 基础生成").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("B · 作者品牌生成").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("C · 完整个人风格生成").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("SQLite 性能调优：我的实战判断")).toBeInTheDocument();
    expect(screen.getByText("SQLite 性能调优：先给结论")).toBeInTheDocument();
    expect(screen.getByText(/预计调用 3 次 · 实际调用 3 次 · 成功 3 个版本/)).toBeInTheDocument();
    expect(screen.getByText(/Token：输入 4,400 \/ 输出 3,900（合计 8,300）/)).toBeInTheDocument();
    expect(screen.getByText("费用 USD 0.013500")).toBeInTheDocument();
    expect(screen.getByText(/模型 mock\/mock-1 · 温度 0.7 · max_tokens 1800/)).toBeInTheDocument();
    expect(screen.getAllByText(/查看 Prompt 快照/).length).toBe(3);

    // 确定性对比：11 维度 + 两两差异真实
    expect(screen.getByText(/确定性对比（标题 \/ 开头 \/ 第一人称/)).toBeInTheDocument();
    for (const label of ["标题", "开头", "第一人称表达", "观点表达", "文章结构", "段落节奏", "视觉结构", "结尾", "作者签名", "事实准确性", "规则命中"]) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
    expect(screen.getByText(/A_B 相似度 0.456（差异真实）/)).toBeInTheDocument();
    expect(screen.getByText(/A_C 相似度 0.378（差异真实）/)).toBeInTheDocument();
    expect(screen.getByText(/B_C 相似度 0.581（差异真实）/)).toBeInTheDocument();

    // 人工终稿接近度
    expect(screen.getByText("与人工终稿《SQLite 性能调优：先给结论》的确定性接近度")).toBeInTheDocument();
    expect(screen.getByText("最接近：C")).toBeInTheDocument();
    expect(screen.getByText("C_minus_A: +32.4")).toBeInTheDocument();
    expect(screen.getByText("C_minus_B: +12.1")).toBeInTheDocument();

    // 人工反馈区只在终态显示
    expect(screen.getByText("人工反馈（只作为学习证据，不会直接覆盖全局规则）")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "保存并加入待学习建议" })).toBeInTheDocument();

    // 历史列表
    expect(screen.getByText("历史对比记录（1）")).toBeInTheDocument();
    expect(screen.getByText(/最接近人工终稿 C/)).toBeInTheDocument();

    // 请求体与状态一致
    const createCall = calls.find(
      (call) => call.method === "POST" && call.path === "/api/v1/style/compare/runs",
    );
    expect(createCall?.body?.material_text).toContain("顺序写速度提升 42%");
    expect(createCall?.body?.reference_text).toContain("SQLite 性能调优：先给结论");

    // 完成时轮询详情请求不重复触发模型（前端仅 GET）
    expect(
      calls.filter((call) => call.method === "POST" && call.path === "/api/v1/style/compare/runs"),
    ).toHaveLength(1);
    expect(store.run.status).toBe("SUCCESS");
  });

  it("展示未配置价格与重复运行错误，并支持取消/恢复任务", async () => {
    const { calls, store } = installApi("RUNNING", { estimatePriced: false });
    renderStyleCompare();
    await openCompareTab();
    await fillMaterial();

    fireEvent.click(screen.getByRole("button", { name: /估算调用与费用/ }));
    await screen.findByText("未配置模型价格");
    expect(screen.getByText(/未配置该 provider\/model 的价格，无法估算费用/)).toBeInTheDocument();

    // 重复运行错误提示
    store.createStatus = 409;
    fireEvent.click(screen.getByRole("button", { name: /开始 A\/B\/C 对比/ }));
    await screen.findByText(/相同素材与配置的对比任务正在运行/);
    store.createStatus = 200;

    // 历史里的 RUNNING 任务可打开：显示取消按钮
    const viewButtons = screen.getAllByRole("button", { name: "查看对比" });
    fireEvent.click(viewButtons[0]);
    const cancelButton = await screen.findByRole("button", { name: /取消任务/ });
    expect(screen.getByText("本次对比")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /恢复任务/ })).not.toBeInTheDocument();

    fireEvent.click(cancelButton);
    await screen.findAllByText("已取消");
    const cancelCall = calls.find((call) => call.path.endsWith("/cancel"));
    expect(cancelCall?.method).toBe("POST");
    expect(screen.getAllByText(/任务已取消/).length).toBeGreaterThanOrEqual(1);

    // 取消后出现恢复按钮，同时不再显示取消按钮
    const resumeButton = await screen.findByRole("button", { name: /恢复任务（跳过已成功版本）/ });
    expect(screen.queryByRole("button", { name: /取消任务/ })).not.toBeInTheDocument();
    fireEvent.click(resumeButton);
    await screen.findAllByText("已完成");
    const resumeCall = calls.find((call) => call.path.endsWith("/resume"));
    expect(resumeCall?.method).toBe("POST");
    expect(store.run.status).toBe("SUCCESS");
  });

  it("保存人工反馈并加入待学习建议：只生成 PENDING 提案，不直接改规则", async () => {
    const { calls } = installApi("SUCCESS");
    renderStyleCompare();
    await openCompareTab();
    await fillMaterial();
    fireEvent.click(screen.getByRole("button", { name: /开始 A\/B\/C 对比/ }));
    await screen.findAllByText("已完成");

    fireEvent.change(screen.getByLabelText("最喜欢的版本"), { target: { value: "C" } });
    fireEvent.click(screen.getByLabelText("更像我的表达-B"));
    fireEvent.click(screen.getByLabelText("更像我的表达-C"));

    fireEvent.click(screen.getByRole("button", { name: /添加句子/ }));
    fireEvent.change(screen.getByLabelText("不喜欢句子内容-0"), {
      target: { value: "在当今技术快速发展的时代" },
    });
    fireEvent.change(screen.getByLabelText("不喜欢句子原因-0"), {
      target: { value: "套话开场" },
    });

    fireEvent.click(screen.getByRole("button", { name: /添加结构反馈/ }));
    fireEvent.change(screen.getByLabelText("不喜欢结构维度-0"), {
      target: { value: "ending" },
    });
    fireEvent.change(screen.getByLabelText("不喜欢结构说明-0"), {
      target: { value: "结尾太空泛" },
    });
    fireEvent.change(screen.getByLabelText("反馈备注"), {
      target: { value: "C 更像我的表达" },
    });

    fireEvent.click(screen.getByRole("button", { name: "保存并加入待学习建议" }));

    await screen.findByText(/已生成 2 条待审核建议（PENDING），未修改任何现有规则或全局配置/);
    expect(
      screen.getByText(/\[LANGUAGE\] 避免使用「在当今技术快速发展」这类表达（PENDING，置信度 0.45）/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/\[STRUCTURE\] 避免结尾方式：结尾太空泛（PENDING，置信度 0.45）/),
    ).toBeInTheDocument();

    const feedbackCall = calls.find(
      (call) => call.method === "POST" && call.path === "/api/v1/style/compare/runs/run-1/feedback",
    );
    expect(feedbackCall?.body).toMatchObject({
      favorite_variant: "C",
      most_like_me: ["B", "C"],
      disliked_sentences: [
        { variant: "A", text: "在当今技术快速发展的时代", reason: "套话开场" },
      ],
      disliked_structures: [{ variant: "A", aspect: "ending", note: "结尾太空泛" }],
      notes: "C 更像我的表达",
      add_to_learning: true,
    });
    // 没有调用任何直接修改规则的接口
    expect(calls.some((call) => call.path.startsWith("/api/v1/style/rules"))).toBe(false);
    expect(calls.some((call) => call.path.includes("/proposals/"))).toBe(false);
  });
});
