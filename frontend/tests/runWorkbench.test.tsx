import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { RunDetailPage } from "@/pages/RunDetailPage";
import type { ArticleDetail, GenerationJobDetail } from "@/lib/types";
import { useUiStore } from "@/stores/ui";

afterEach(() => {
  vi.unstubAllGlobals();
  useUiStore.setState({ toasts: [] });
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

interface FetchCall {
  method: string;
  path: string;
  body: unknown;
}

function stubFetch(handler: (url: URL, init?: RequestInit) => Response | undefined) {
  const calls: FetchCall[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: unknown, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const method = (init?.method ?? "GET").toUpperCase();
      let body: unknown = undefined;
      if (typeof init?.body === "string" && init.body) {
        try {
          body = JSON.parse(init.body);
        } catch {
          body = init.body;
        }
      }
      calls.push({ method, path: url.pathname, body });
      return (
        handler(url, init) ??
        jsonResponse({ detail: `unhandled ${method} ${url.pathname}` }, 404)
      );
    }),
  );
  return calls;
}

const ARTICLE_CONTENT = [
  "# 项目推荐",
  "",
  "项目提供 2 倍加速。",
  "",
  "## 实践",
  "",
  "这里是正文段落。",
].join("\n");

const ARTICLE: ArticleDetail = {
  id: "art-wb",
  title: "最终标题",
  status: "draft",
  status_label: "草稿",
  tags: [],
  tag_ids: [],
  current_version_no: 3,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:02:00Z",
  last_version_at: "2026-01-01T00:02:00Z",
  category_id: null,
  category_name: null,
  article_type: "project_recommendation",
  publish_platform: "wechat",
  creation_source: "ai",
  last_published_at: null,
  content: ARTICLE_CONTENT,
};

const TITLE_CANDIDATES = [
  {
    id: "c1",
    title: "最终标题",
    category: "experience",
    formula: "体验 + 结论",
    explanation: "突出真实体验与结论",
    score: 86,
    score_breakdown: {
      attractiveness: 8,
      specificity: 8,
      pain_point_match: 8,
      core_point_match: 9,
      factual_accuracy: 8,
      length_fit: 7,
      differentiation: 8,
    },
    target_audience: "开发团队",
    evidence_ids: ["ev-1"],
    risk_flags: [],
    source_stage: "title_finalization",
  },
  {
    id: "c2",
    title: "另一个候选标题：2 倍加速是否真实",
    category: "number_contrast",
    formula: "数字对比",
    explanation: "用数字提升悬念",
    score: 78,
    score_breakdown: {},
    target_audience: "开发团队",
    evidence_ids: ["ev-1"],
    risk_flags: ["unsupported_number"],
    source_stage: "title_finalization",
  },
];

const JOB_DETAIL: GenerationJobDetail = {
  id: "job-wb",
  article_id: "art-wb",
  task_id: "task-wb",
  status: "SUCCEEDED",
  current_stage: "publishing",
  article_type: "project_recommendation",
  platform: "wechat",
  target_words: 1200,
  target_audience: "开发团队",
  content_goal: "判断项目是否值得尝试",
  tone: "专业克制",
  source_ids: ["src-1"],
  config: {},
  custom_instruction: "突出性能证据",
  model: "mock-model",
  provider_name: "mock",
  total_input_tokens: 120,
  total_output_tokens: 240,
  total_duration_ms: 1234,
  retry_count: 0,
  error_code: "",
  error_message: null,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:01:00Z",
  artifacts: {
    editorial_revision: {
      content: ARTICLE_CONTENT,
      task_results: [
        {
          label: "精简重复",
          task: "remove_repetition",
          changes: [
            {
              range: "第 2 段",
              description: "删除重复结论句",
              reason: "与前文重复",
            },
          ],
        },
      ],
    },
    article_drafting: {
      claim_attributions: [
        {
          claim: "项目提供 2 倍加速",
          qualification: "来源已核实",
          source_id: "ev-1",
        },
      ],
    },
    markdown_normalization: {
      changed: true,
      original_chars: 220,
      normalized_chars: 200,
    },
  },
  stage_runs: [
    {
      id: "sr-fact",
      job_id: "job-wb",
      stage_key: "factual_validation",
      attempt: 1,
      status: "SUCCESS",
      model: "mock-model",
      provider_name: "mock",
      prompt_key: "gen_factual_validation",
      prompt_version: "db:v1",
      prompt_hash: "abcdef123456",
      input_tokens: 50,
      output_tokens: 60,
      duration_ms: 500,
      input_snapshot: {},
      output: {},
      trace: {
        calls: [
          {
            prompt_key: "gen_factual_validation",
            model: "mock-model",
            duration_ms: 500,
            prompt_content: "核查提示词",
            raw_output: "{}",
          },
        ],
      },
      error_code: "",
      error_message: null,
      started_at: "2026-01-01T00:00:10Z",
      finished_at: "2026-01-01T00:00:11Z",
    },
  ],
  stages: [
    {
      key: "task_config",
      label: "任务配置",
      reads: [],
      writes: "task_config",
      output_schema: "TaskConfig",
      status: "SUCCESS",
      attempt: 1,
      error_code: "",
      error_message: null,
      duration_ms: 5,
      model: "",
    },
    {
      key: "factual_validation",
      label: "事实核查",
      reads: ["article_drafting"],
      writes: "validation_report",
      output_schema: "ValidationReport",
      status: "SUCCESS",
      attempt: 1,
      error_code: "",
      error_message: null,
      duration_ms: 500,
      model: "mock-model",
    },
    {
      key: "title_planning",
      label: "标题候选规划",
      reads: ["outline"],
      writes: "title_plan_set",
      output_schema: "TitleSet",
      status: "SUCCESS",
      attempt: 1,
      error_code: "",
      error_message: null,
      duration_ms: 300,
      model: "mock-model",
    },
    {
      key: "title_finalization",
      label: "标题定稿",
      reads: ["title_plan_set"],
      writes: "title_set",
      output_schema: "TitleSet",
      status: "SUCCESS",
      attempt: 1,
      error_code: "",
      error_message: null,
      duration_ms: 200,
      model: "mock-model",
    },
  ],
  validation: {
    status: "WARNING",
    publishable: true,
    requires_confirmation: true,
    blocked: false,
    layers: {
      factual: "PASSED",
      structural: "WARNING",
      editorial: "WARNING",
      platform: "PASSED",
    },
    issues: [
      {
        issue_id: "i-fact",
        category: "factual",
        code: "number_source",
        message: "数字 2 倍缺少精确来源",
        severity: "warning",
        location: "line 3",
        excerpt: "项目提供 2 倍加速",
        fix_suggestion: "补充数字对应的源码证据",
        revision_status: "unresolved",
      },
      {
        issue_id: "i-struct",
        category: "structural",
        code: "heading_level",
        message: "小标题层级需要检查",
        severity: "warning",
        location: "section-2",
        fix_suggestion: "调整小标题层级",
      },
      {
        issue_id: "i-editorial",
        category: "editorial",
        code: "repetition",
        message: "重复表达同一结论",
        severity: "suggestion",
        location: "section-3",
        fix_suggestion: "合并重复段落",
      },
      {
        issue_id: "i-platform",
        category: "platform",
        code: "paragraph_long",
        message: "段落超过公众号建议长度",
        severity: "warning",
        location: "section-2",
        fix_suggestion: "拆分长段落",
      },
    ],
    blockers: [],
    warnings: [],
    suggestions: [],
    summary: "质量状态 WARNING",
    content_hash: "fingerprint-xyz-123",
  },
  final_article: {
    title: "最终标题",
    content: ARTICLE_CONTENT,
    word_count: 43,
    gate_status: "WARNING",
    evidence_used: ["ev-1"],
    content_hash: "fingerprint-xyz-123",
    title_candidate_id: "c1",
  },
  title_set: {
    candidates: TITLE_CANDIDATES,
    recommended_candidate_id: "c1",
    selected_candidate_id: "c1",
    generation_model: "mock-model",
    prompt_version: "db:v3",
    generation_status: "SUCCESS",
    instruction: "突出证据",
  },
  title_plan_set: {
    candidates: TITLE_CANDIDATES,
    recommended_candidate_id: "c1",
    selected_candidate_id: "",
    generation_model: "mock-model",
    prompt_version: "db:v2",
    generation_status: "SUCCESS",
    instruction: "",
  },
  evidence_trace: {
    facts: [
      {
        fact_id: "fact-1",
        claim: "项目提供 2 倍加速",
        criticality: "critical",
        section_id: "s1",
        paragraph_index: 0,
        numbers: ["2"],
        units: ["倍"],
        evidence_ids: ["ev-1"],
        article_excerpt: "项目提供 2 倍加速",
        used_in_article: true,
        official_claim: false,
        source_verified: true,
        human_confirmed: true,
        missing_evidence_ids: [],
      },
    ],
    evidence: [
      {
        evidence_id: "ev-1",
        claim: "源码实现",
        content: "def build(): ...",
        source_id: "src-1",
        source_type: "github",
        source_url: "https://github.com/demo/repo",
        source_file: "src/engine.py",
        file_path: "src/engine.py",
        commit_sha: "abc1234",
        line_range: [10, 20],
        line_start: 10,
        line_end: 20,
        location: "src/engine.py:10-20",
        evidence_type: "source_implementation",
        verification_status: "verified",
        official_claim: false,
        source_verified: true,
        human_confirmed: true,
        metadata: {},
        used_fact_ids: ["fact-1"],
        used_in_sections: ["s1"],
        used_in_stages: ["article_drafting"],
        used_in_article: true,
      },
    ],
    summary: {
      fact_count: 1,
      evidence_count: 1,
      source_evidence_count: 1,
      used_evidence_count: 1,
      official_claim_count: 0,
      source_verified_count: 1,
      human_confirmed_count: 1,
      lost_source_evidence_count: 0,
      missing_evidence_id_count: 0,
    },
    stage_coverage: {},
    lost_source_evidence: [],
    missing_evidence_ids: [],
    missing_fact_evidence: [],
  },
};

function renderRoute() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/studio/runs/job-wb"]}>
        <Routes>
          <Route path="/studio/runs/:runId" element={<RunDetailPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function mockApi() {
  let currentArticle: ArticleDetail = { ...ARTICLE };
  const calls = stubFetch((url, init) => {
    const method = (init?.method ?? "GET").toUpperCase();
    if (url.pathname === "/api/v1/generation/jobs/job-wb") return jsonResponse(JOB_DETAIL);
    if (url.pathname === "/api/v1/generation/jobs" && method === "GET") {
      return jsonResponse({ items: [], total: 0 });
    }
    if (url.pathname === "/api/v1/articles/art-wb" && method === "GET") {
      return jsonResponse(currentArticle);
    }
    if (url.pathname === "/api/v1/articles/art-wb" && method === "PATCH") {
      const payload = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
      currentArticle = {
        ...currentArticle,
        content: typeof payload.content === "string" ? payload.content : currentArticle.content,
        title: typeof payload.title === "string" ? payload.title : currentArticle.title,
        updated_at: "2026-01-01T00:03:00Z",
      };
      return jsonResponse(currentArticle);
    }
    if (url.pathname === "/api/v1/articles/art-wb/versions" && method === "POST") {
      currentArticle = {
        ...currentArticle,
        current_version_no: currentArticle.current_version_no + 1,
        updated_at: "2026-01-01T00:04:00Z",
      };
      return jsonResponse({
        version_no: currentArticle.current_version_no,
        title: currentArticle.title,
        source: "manual",
        note: "RunDetailPage 手动保存版本",
        created_at: "2026-01-01T00:04:00Z",
        content: currentArticle.content,
      });
    }
    return undefined;
  });
  return { calls };
}

describe("RunDetailPage 文章创作工作台", () => {
  it("在六区工作台内完成概览、标题、正文编辑、质量诊断、Trace 与素材核查", async () => {
    const { calls } = mockApi();
    renderRoute();

    const nav = await screen.findByRole("tablist", { name: "文章创作工作台" });
    for (const label of [
      "创作概览",
      "标题管理",
      "正文编辑与预览",
      "质量诊断",
      "阶段 Trace",
      "素材与证据",
    ]) {
      expect(within(nav).getByRole("tab", { name: label })).toBeTruthy();
    }

    // 创作概览：核心指标 + 当前阶段调用追踪
    expect(await screen.findByText("文章 v3")).toBeTruthy();
    expect(screen.getAllByText("技术项目推荐").length).toBeGreaterThan(0);
    expect(screen.getAllByText("微信公众号").length).toBeGreaterThan(0);
    // 未设置 word_mode 的 run 按自由写作展示（不宣称字数目标）
    expect(screen.getByText("实际字数（自由写作）")).toBeTruthy();
    expect(screen.getByText("1.2s")).toBeTruthy();
    expect(screen.getAllByText("模型").length).toBeGreaterThan(0);
    expect(screen.getByText("生成版本")).toBeTruthy();
    expect(screen.getByText(/模型调用追踪/)).toBeTruthy();
    expect(screen.getAllByText("gen_factual_validation").length).toBeGreaterThan(0);

    // 标题管理
    fireEvent.click(within(nav).getByRole("tab", { name: "标题管理" }));
    expect(await screen.findByText("候选标题（2 个）")).toBeTruthy();
    expect(screen.getAllByText("最终标题").length).toBeGreaterThan(0);
    expect(screen.getAllByText("评分细节").length).toBeGreaterThan(0);
    expect(screen.getAllByText("事实风险").length).toBeGreaterThan(0);
    expect(screen.getByText("数字无证据")).toBeTruthy();
    expect(screen.getByRole("button", { name: /重新生成/ })).toBeTruthy();

    // 正文编辑与预览
    fireEvent.click(within(nav).getByRole("tab", { name: "正文编辑与预览" }));
    const editor = (await screen.findByLabelText("Markdown 正文编辑器")) as HTMLTextAreaElement;
    expect(editor.value).toBe(ARTICLE_CONTENT);
    expect(screen.getByText("实时预览")).toBeTruthy();
    expect(screen.getByText("章节导航")).toBeTruthy();
    expect(screen.getByRole("button", { name: "项目推荐" })).toBeTruthy();
    expect(screen.getByText("编辑前后 Diff")).toBeTruthy();
    expect(screen.getByText(/质量检查结果（4）/)).toBeTruthy();

    fireEvent.change(editor, { target: { value: `${ARTICLE_CONTENT}\n\n新增段落内容` } });
    expect((await screen.findAllByText("新增段落内容")).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: /保存正文/ }));
    await waitFor(() => {
      const patch = calls.find(
        (call) => call.method === "PATCH" && call.path === "/api/v1/articles/art-wb",
      );
      expect(patch).toBeTruthy();
      const payload = patch!.body as Record<string, unknown>;
      expect(String(payload.content)).toContain("新增段落内容");
      expect(payload.title).toBeUndefined();
    });
    await waitFor(() => expect(screen.getAllByText(/已保存/).length).toBeGreaterThan(0));

    // 质量诊断：四分类 + 查看原因 + 定位正文/跳转修改
    fireEvent.click(within(nav).getByRole("tab", { name: "质量诊断" }));
    expect(await screen.findByText("数字 2 倍缺少精确来源")).toBeTruthy();
    expect(screen.getAllByText("事实问题").length).toBeGreaterThan(0);
    expect(screen.getAllByText("结构问题").length).toBeGreaterThan(0);
    expect(screen.getAllByText("表达问题").length).toBeGreaterThan(0);
    expect(screen.getAllByText("平台适配问题").length).toBeGreaterThan(0);
    const reasonButtons = screen.getAllByRole("button", { name: /查看原因/ });
    fireEvent.click(reasonButtons[0]);
    expect(
      await screen.findByText(/补充数字对应的源码证据/),
    ).toBeTruthy();
    const locateButtons = screen.getAllByRole("button", { name: /定位正文/ });
    fireEvent.click(locateButtons[0]);
    const locatedEditor = (await screen.findByLabelText(
      "Markdown 正文编辑器",
    )) as HTMLTextAreaElement;
    expect(locatedEditor.value).toContain("项目提供 2 倍加速");
    expect(await screen.findByText(/已定位到正文/)).toBeTruthy();

    // 阶段 Trace：标题阶段、选择记录、规范化、编辑操作、发布指纹
    fireEvent.click(within(nav).getByRole("tab", { name: "阶段 Trace" }));
    expect(await screen.findByText("标题候选生成阶段")).toBeTruthy();
    expect(screen.getAllByText("标题候选规划").length).toBeGreaterThan(0);
    expect(screen.getAllByText("标题定稿").length).toBeGreaterThan(0);
    expect(screen.getByText("标题选择记录")).toBeTruthy();
    expect(screen.getByText("Markdown 规范化记录")).toBeTruthy();
    expect(screen.getByText(/编辑操作记录（/)).toBeTruthy();
    expect(screen.getByText("保存正文修改")).toBeTruthy();
    expect(screen.getByText("最终发布内容指纹")).toBeTruthy();
    expect(screen.getByText("fingerprint-xyz-123")).toBeTruthy();

    // 素材与证据
    fireEvent.click(within(nav).getByRole("tab", { name: "素材与证据" }));
    expect(await screen.findByText("来源素材清单")).toBeTruthy();
    expect(screen.getAllByText("src-1").length).toBeGreaterThan(0);
    expect(screen.getByText("断言归因记录（1）")).toBeTruthy();
    expect(screen.getAllByText("项目提供 2 倍加速").length).toBeGreaterThan(0);
    expect(screen.getByText(/关键事实反向追踪（1）/)).toBeTruthy();
    expect(screen.getByText(/src\/engine.py:10-20/)).toBeTruthy();
  });

  it("质量诊断的问题可跳转到正文编辑并保留编辑上下文", async () => {
    mockApi();
    renderRoute();
    const nav = await screen.findByRole("tablist", { name: "文章创作工作台" });
    fireEvent.click(within(nav).getByRole("tab", { name: "质量诊断" }));
    const jumpButtons = await screen.findAllByRole("button", { name: /跳转修改/ });
    fireEvent.click(jumpButtons[0]);
    expect(await screen.findByLabelText("Markdown 正文编辑器")).toBeTruthy();
    expect(screen.getByText(/已定位到正文/)).toBeTruthy();
  });
});
