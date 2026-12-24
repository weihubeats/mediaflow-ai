import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ExperimentsPage } from "@/pages/ExperimentsPage";
import { RunComparePage } from "@/pages/RunComparePage";
import { RunDetailPage } from "@/pages/RunDetailPage";
import type { GenerationExperiment, GenerationJob, RunComparison } from "@/lib/types";

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function stubFetch(handler: (url: URL) => Response | undefined) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: unknown) => {
      const url = new URL(String(input), "http://localhost");
      return handler(url) ?? jsonResponse({ detail: `unhandled ${url.pathname}` }, 404);
    }),
  );
}

function renderRoute(element: React.ReactNode, initialPath: string) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[initialPath]}>{element}</MemoryRouter>
    </QueryClientProvider>,
  );
}

const JOB_A: GenerationJob = {
  id: "job-a",
  article_id: "art-a",
  task_id: "task-a",
  status: "SUCCEEDED",
  current_stage: "publishing",
  article_type: "project_recommendation",
  platform: "wechat",
  target_words: 1500,
  target_audience: "开发者",
  content_goal: "判断是否值得尝试",
  tone: "",
  source_ids: [],
  config: {},
  custom_instruction: "",
  model: "mock-1",
  provider_name: "mock",
  total_input_tokens: 10,
  total_output_tokens: 20,
  total_duration_ms: 1000,
  retry_count: 0,
  error_code: "",
  error_message: null,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:01:00Z",
};

const COMPARISON: RunComparison = {
  left: {
    id: "job-a",
    status: "SUCCEEDED",
    quality_status: "PASSED",
    title: "项目推荐标题",
    article_type: "project_recommendation",
    platform: "wechat",
    model: "mock-1",
    created_at: "2026-01-01T00:00:00Z",
    article_id: "art-a",
  },
  right: {
    id: "job-b",
    status: "SUCCEEDED",
    quality_status: "WARNING",
    title: "深度分析标题",
    article_type: "deep_analysis",
    platform: "wechat",
    model: "mock-1",
    created_at: "2026-01-01T00:01:00Z",
    article_id: "art-b",
  },
  differences: [
    {
      field: "article_type",
      label: "文章类型",
      left: "project_recommendation",
      right: "deep_analysis",
    },
  ],
  same_source: true,
  metrics: [
    {
      key: "title",
      label: "标题",
      left_value: "项目推荐标题",
      right_value: "深度分析标题",
      left: "项目推荐标题",
      right: "深度分析标题",
      delta: null,
      winner: "different",
      note: "标题文本是否变化",
    },
    {
      key: "length",
      label: "文章长度",
      left_value: 500,
      right_value: 650,
      left: { word_count: 500, target_words: 600 },
      right: { word_count: 650, target_words: 600 },
      delta: 150,
      winner: "right",
      note: "",
    },
    {
      key: "reader_value",
      label: "读者价值",
      left_value: 100,
      right_value: 92,
      left: { score: 100, quality_status: "PASSED" },
      right: { score: 92, quality_status: "WARNING" },
      delta: -8,
      winner: "left",
      note: "",
    },
    {
      key: "repetition_rate",
      label: "重复率",
      left_value: 0.05,
      right_value: 0.12,
      left: { rate: 0.05, duplicate_paragraphs: 0, duplicate_sentences: 1 },
      right: { rate: 0.12, duplicate_paragraphs: 1, duplicate_sentences: 2 },
      delta: 0.07,
      winner: "left",
      note: "",
    },
  ],
  paragraph_diff: {
    left_paragraph_count: 2,
    right_paragraph_count: 2,
    similarity: 0.5,
    ops: [
      {
        type: "replace",
        left_start: 0,
        left_end: 1,
        right_start: 0,
        right_end: 1,
        left: ["A 的第一段"],
        right: ["B 的第一段"],
        similarity: 0.4,
      },
      {
        type: "insert",
        left_start: 1,
        left_end: 1,
        right_start: 1,
        right_end: 2,
        left: [],
        right: ["B 新增段落"],
        similarity: null,
      },
    ],
  },
  summary: {
    changed_fields: ["article_type"],
    left_quality_status: "PASSED",
    right_quality_status: "WARNING",
    left_word_count: 500,
    right_word_count: 650,
  },
};

const EXPERIMENT: GenerationExperiment = {
  id: "exp-1",
  name: "文章类型 A/B",
  variable: "article_type",
  status: "SUCCEEDED",
  error_message: null,
  base_config: {},
  fixed_fields: {
    source: { source_ids: [], article_id: null, manual_title: "素材", manual_text: "同一份素材" },
    model: "mock-1",
    model_parameters: { temperature: 0.4 },
    article_type: "project_recommendation",
    platform: "wechat",
    author_profile: {},
  },
  arms: [
    {
      label: "A",
      value: "project_recommendation",
      job_id: "job-a",
      status: "SUCCEEDED",
      job_status: "SUCCEEDED",
      quality_status: "PASSED",
      title: "项目推荐标题",
      word_count: 500,
    },
    {
      label: "B",
      value: "deep_analysis",
      job_id: "job-b",
      status: "SUCCEEDED",
      job_status: "SUCCEEDED",
      quality_status: "WARNING",
      title: "深度分析标题",
      word_count: 650,
    },
  ],
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:01:00Z",
};

const CATALOG = {
  stages: [],
  article_types: [
    {
      key: "project_recommendation",
      label: "项目推荐",
      description: "",
      writing_goal: "",
      target_reader: "",
      core_content: [],
      recommended_structure: [],
      required_sections: [],
      forbidden_content: [],
      recommended_words: 1500,
      word_range: [1000, 2500],
      quality_criteria: [],
    },
  ],
  default_article_type: "project_recommendation",
};

describe("Run 详情可观测性界面", () => {
  it("展示执行时间线、问题定位与证据反向追踪", async () => {
    const detail = {
      ...JOB_A,
      artifacts: {},
      stages: [],
      stage_runs: [],
      validation: null,
      final_article: null,
      trace: {
        job_id: "job-a",
        status: "SUCCEEDED",
        quality_status: "PASSED",
        timeline: [
          {
            stage_key: "article_drafting",
            label: "分章节写作",
            reads: [],
            writes: "draft_sections",
            output_schema: "DraftSections",
            status: "SUCCESS",
            attempt: 1,
            attempt_count: 1,
            retry_count: 0,
            started_at: "2026-01-01T00:00:00Z",
            finished_at: "2026-01-01T00:00:01Z",
            duration_ms: 1000,
            model: "mock-1",
            provider_name: "mock",
            prompt_key: "gen_article_drafting",
            prompt_version: "file:abc",
            prompt_hash: "hash",
            input_tokens: 100,
            output_tokens: 150,
            error_code: "",
            error_message: null,
            input_snapshot: { task_config: { article_type: "project_recommendation" } },
            output: { content: "正文" },
            calls: [
              {
                stage_key: "article_drafting",
                attempt: 1,
                call_index: 0,
                prompt_key: "gen_article_drafting",
                prompt_version: "file:abc",
                rendered_prompt: "[mediaflow-stage:gen_article_drafting] 实际渲染",
                variables_snapshot: { target_words: 600 },
                model: "mock-1",
                model_parameters: { temperature: 0.4 },
                input_tokens: 100,
                output_tokens: 150,
                duration_ms: 1000,
                raw_output: "模型输出",
              },
            ],
            attempts: [],
          },
        ],
        calls: [],
        summary: {
          stage_count: 1,
          status_counts: { SUCCESS: 1 },
          retry_count: 0,
          call_count: 1,
          input_tokens: 100,
          output_tokens: 150,
          first_failed_stage: "",
          first_error_code: "",
        },
      },
      diagnostics: [
        {
          code: "source_evidence_lost",
          severity: "warning",
          stage_key: "outline_generation",
          title: "源码证据未进入最终文章：ev-2",
          message: "证据在 evidence_extraction 阶段仍被引用，到 outline_generation 阶段丢失",
        },
      ],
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
            used_in_stages: ["evidence_extraction", "article_drafting"],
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
    stubFetch((url) => {
      if (url.pathname === "/api/v1/generation/jobs/job-a") return jsonResponse(detail);
      if (url.pathname === "/api/v1/generation/jobs") return jsonResponse({ items: [JOB_A], total: 1 });
      return undefined;
    });
    renderRoute(
      <Routes>
        <Route path="/studio/runs/:runId" element={<RunDetailPage />} />
      </Routes>,
      "/studio/runs/job-a",
    );
    await waitFor(() => expect(screen.getByText("16 阶段执行进度")).toBeTruthy());
    fireEvent.click(screen.getByText("执行时间线"));
    await waitFor(() => expect(screen.getByText("阶段执行时间线")).toBeTruthy());
    expect(screen.getByText("问题定位（1）")).toBeTruthy();
    expect(screen.getByText("源码证据未进入最终文章：ev-2")).toBeTruthy();
    fireEvent.click(screen.getByText("证据追踪"));
    await waitFor(() => expect(screen.getByText("关键事实反向追踪（1）")).toBeTruthy());
    expect(screen.getAllByText(/src\/engine\.py/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/abc1234/).length).toBeGreaterThan(0);
    expect(screen.getAllByText("人工确认").length).toBeGreaterThan(0);
  });
});

describe("Run 对比与 A/B 实验界面", () => {
  it("展示指标、配置差异与正文逐段 Diff", async () => {
    stubFetch((url) => {
      if (url.pathname === "/api/v1/generation/jobs") {
        return jsonResponse({ items: [JOB_A, { ...JOB_A, id: "job-b", article_type: "deep_analysis" }], total: 2 });
      }
      if (url.pathname === "/api/v1/generation/compare") {
        return jsonResponse(COMPARISON);
      }
      return undefined;
    });
    renderRoute(
      <Routes>
        <Route path="/studio/compare" element={<RunComparePage />} />
      </Routes>,
      "/studio/compare?left=job-a&right=job-b",
    );
    await waitFor(() => expect(screen.getByText("质量与内容指标")).toBeTruthy());
    expect(screen.getByText("正文逐段 Diff")).toBeTruthy();
    expect(screen.getByText("文章类型")).toBeTruthy();
    expect(screen.getAllByText("段落替换").length).toBeGreaterThan(0);
    expect(screen.getAllByText("B 新增段落").length).toBeGreaterThan(0);
    expect(screen.getAllByText("A 更好").length).toBeGreaterThan(0);
  });

  it("展示 A/B 实验记录与进入两个 Run 的入口", async () => {
    stubFetch((url) => {
      if (url.pathname === "/api/v1/generation/stages") return jsonResponse(CATALOG);
      if (url.pathname === "/api/v1/generation/experiments/meta") {
        return jsonResponse({
          variables: [
            { key: "article_type", label: "文章类型", description: "对比类型", value_type: "string" },
          ],
          fixed_fields: ["source", "model", "model_parameters", "article_type", "platform", "author_profile"],
        });
      }
      if (url.pathname === "/api/v1/sources") return jsonResponse({ items: [], total: 0 });
      if (url.pathname === "/api/v1/generation/experiments") {
        return jsonResponse({ items: [EXPERIMENT], total: 1 });
      }
      return undefined;
    });
    renderRoute(
      <Routes>
        <Route path="/studio/experiments" element={<ExperimentsPage />} />
      </Routes>,
      "/studio/experiments",
    );
    await waitFor(() => expect(screen.getByText("A/B 实验记录（1）")).toBeTruthy());
    expect(screen.getByText("文章类型 A/B")).toBeTruthy();
    expect(screen.getByText("对比 A / B")).toBeTruthy();
    expect(screen.getAllByText("打开 Run Trace →").length).toBe(2);
  });
});
