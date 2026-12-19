import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ContextDiagnosticsPanel } from "@/components/run/ContextDiagnosticsPanel";
import { RunDetailPage } from "@/pages/RunDetailPage";
import type { ContextDiagnostics, GenerationRunItem } from "@/lib/types";

const README_ONLY_NOTICE = "当前章节基于 README 资料生成，未读取相关源码";

function buildDiagnostics(overrides: Partial<ContextDiagnostics> = {}): ContextDiagnostics {
  const selected = Array.from({ length: 12 }, (_, i) => `src/module_${String(i).padStart(2, "0")}.py`);
  const collected = Array.from(
    { length: 37 },
    (_, i) => `src/module_${String(i).padStart(2, "0")}.py`,
  );
  const excluded = collected.slice(12);
  const omittedEvidence = Array.from({ length: 25 }, (_, i) => `ev-${i + 12}`);
  const section = {
    section_id: "section-1",
    section_title: "核心架构",
    section_index: 1,
    section_total: 4,
    selected_file_paths: selected,
    selected_evidence_ids: selected.map((_, i) => `ev-${i}`),
    selected_fact_ids: ["fact-1", "fact-2"],
    omitted_file_paths: excluded,
    omitted_evidence_ids: omittedEvidence,
    omitted_fact_ids: ["fact-9"],
    selected_file_count: 12,
    selected_evidence_count: 12,
    selected_fact_count: 2,
    omitted_file_count: 25,
    omitted_evidence_count: 25,
    omitted_fact_count: 1,
    evidence_complete: false,
    incomplete_reasons: ["important_evidence_dropped", "facts_omitted_by_budget"],
    readme_only: false,
    has_source_code: true,
    missing_evidence: false,
    affected_by_dropped_evidence: true,
    warnings: [
      "章节「核心架构」有重要证据因上下文预算被省略（省略文件 25 个、证据 25 条），该章节未标记为证据完整",
    ],
    call_status: "SUCCESS",
  };
  const stageSummary = {
    stage_key: "writing",
    calls: 4,
    models: ["scripted-1"],
    model: "scripted-1",
    input_budget: 38400,
    actual_input_chars: 27000,
    actual_input_tokens: 13500,
    context_usage: 0.7031,
    source_count: 1,
    file_count: 12,
    evidence_count: 12,
    fact_count: 8,
    truncated: true,
    truncated_calls: 4,
    over_budget: true,
    truncation_count: 50,
    omitted_item_count: 50,
    warnings: ["上下文截断（writing·第1章事实清单）：保留 2/4 条完整事实，省略 2 条"],
  };
  return {
    available: true,
    generated_from: "stage_runs.context_audit",
    github_overview: {
      collected_files: collected,
      collected_files_count: 37,
      collected_evidence_count: 37,
      has_source_code: true,
      has_readme: true,
      readme_only: false,
      selected_files: selected,
      selected_files_count: 12,
      writing_files: selected,
      writing_files_count: 12,
      prompt_files: selected,
      prompt_files_count: 12,
      excluded_files: excluded,
      excluded_files_count: 25,
      excluded_by_budget_files: excluded,
      excluded_by_budget_count: 25,
      excluded_evidence_ids: omittedEvidence,
      excluded_evidence_count: 25,
      cited_files: ["src/module_00.py", "src/module_01.py", "src/module_02.py"],
      cited_files_count: 3,
      funnel: [
        { key: "collected", label: "采集文件", count: 37 },
        { key: "selected", label: "写作入选", count: 12 },
        { key: "prompt", label: "Prompt 包含源码摘录", count: 12 },
        { key: "cited", label: "模型引用", count: 3 },
      ],
    },
    github_collection: {
      collected_files_count: 37,
      readme_only: false,
      has_source_code: true,
    },
    stage_audits: [
      {
        stage_key: "writing",
        item_key: "section-1",
        model: "scripted-1",
        input_budget: 9600,
        actual_input_chars: 7000,
        actual_input_tokens: 3500,
        context_usage: 0.7292,
        over_budget: true,
        source_count: 1,
        file_count: 12,
        evidence_count: 12,
        fact_count: 2,
        truncated: true,
        omitted_items: [
          { stage: "writing", kind: "evidence", id: "ev-12", reason: "budget" },
          { stage: "writing", kind: "fact", count: 1, ids: ["fact-9"], reason: "budget" },
        ],
        warnings: ["上下文截断（writing·第1章事实清单）：保留 2/4 条完整事实，省略 2 条"],
        included_file_paths: selected,
        excerpt_file_paths: selected,
        dropped_file_paths: excluded,
        dropped_evidence_ids: omittedEvidence,
        section_id: "section-1",
        call_status: "SUCCESS",
      },
    ],
    stage_summaries: [stageSummary],
    section_audits: [section],
    budget_usage: {
      stages: [stageSummary],
      totals: {
        calls: 4,
        input_budget: 38400,
        actual_input_chars: 27000,
        actual_input_tokens: 13500,
        context_usage: 0.7031,
        truncation_count: 50,
        truncated_calls: 4,
        over_budget: true,
        truncated: true,
      },
    },
    truncations: [
      {
        stage_key: "writing",
        item_key: "section-1",
        kind: "evidence",
        id: "ev-12",
        reason: "budget",
        model: "scripted-1",
      },
      {
        stage_key: "writing",
        item_key: "section-1",
        kind: "fact",
        count: 1,
        ids: ["fact-9"],
        reason: "budget",
        model: "scripted-1",
      },
    ],
    truncation_count: 2,
    over_budget: true,
    truncated: true,
    readme_only: false,
    readme_only_notice: README_ONLY_NOTICE,
    warnings: [
      {
        kind: "evidence_dropped",
        severity: "warning",
        message: "重要证据因上下文预算被省略，影响章节：核心架构；相关章节未标记为证据完整",
        affected_sections: ["section-1"],
        affected_section_titles: ["核心架构"],
      },
      {
        kind: "readme_only",
        severity: "info",
        message: README_ONLY_NOTICE,
        affected_sections: [],
        affected_section_titles: [],
      },
    ],
    evidence_warnings: [],
    run_warnings: [],
    sections_complete: false,
    ...overrides,
  };
}

function makeRun(diagnostics: ContextDiagnostics): GenerationRunItem {
  return {
    id: "run-ctx",
    article_id: null,
    source_id: "source-1",
    mode: "technical",
    status: "SUCCESS",
    current_stage: "",
    stage_progress: "",
    stage_outputs: {},
    completed_stages: [],
    config_snapshot: {},
    prompt_versions: {},
    model: "scripted-1",
    provider_name: "scripted",
    total_input_tokens: 13500,
    total_output_tokens: 2000,
    instruction: "上下文诊断测试",
    target_words: 1200,
    selected_title: "GitHub 项目技术解读",
    error_message: null,
    task_id: null,
    created_at: "2026-12-19T00:00:00Z",
    updated_at: "2026-12-19T00:00:00Z",
    context_diagnostics: diagnostics,
  } as unknown as GenerationRunItem;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("ContextDiagnosticsPanel", () => {
  it("renders collected/selected/prompt/cited funnel and matches backend injection records", () => {
    const diagnostics = buildDiagnostics();
    render(<ContextDiagnosticsPanel run={makeRun(diagnostics)} />);

    expect(within(screen.getByTestId("funnel-collected")).getByText("37")).toBeInTheDocument();
    expect(within(screen.getByTestId("funnel-selected")).getByText("12")).toBeInTheDocument();
    expect(within(screen.getByTestId("funnel-prompt")).getByText("12")).toBeInTheDocument();
    expect(within(screen.getByTestId("funnel-cited")).getByText("3")).toBeInTheDocument();

    // 25 个预算排除文件与后端真实 Prompt 注入记录一致
    const budgetExcluded = screen.getByTestId("overview-excluded-by-budget");
    expect(within(budgetExcluded).getByText("25")).toBeInTheDocument();
    expect(within(screen.getByTestId("overview-excluded-files")).getByText("25")).toBeInTheDocument();

    // 预算：限额、实际、Token、截断数、超预算状态
    expect(screen.getByTestId("budget-total-limit")).toHaveTextContent("38,400");
    expect(screen.getByTestId("budget-total-chars")).toHaveTextContent("27,000");
    expect(screen.getByTestId("budget-total-tokens")).toHaveTextContent("13,500");
    expect(screen.getByTestId("budget-total-usage")).toHaveTextContent("70.3% · 50 项");
    expect(screen.getByText("存在超预算调用")).toBeInTheDocument();
    const writingRow = screen.getByTestId("budget-stage-writing");
    expect(writingRow).toHaveTextContent("分章节写作");
    expect(writingRow).toHaveTextContent("38,400");
    expect(writingRow).toHaveTextContent("27,000");
    expect(writingRow).toHaveTextContent("超预算");

    // 重要证据被省略告警：明确影响章节，且章节绝不标记证据完整
    const warning = screen.getByTestId("diagnostics-warning-evidence_dropped");
    expect(warning).toHaveTextContent("重要证据因上下文预算被省略");
    expect(warning).toHaveTextContent("核心架构");
    const section = screen.getByTestId("section-audit-section-1");
    expect(section).toHaveTextContent("证据不完整");
    expect(section).toHaveTextContent("重要证据被预算省略");
    expect(section).toHaveTextContent("注入文件");
    expect(section).toHaveTextContent("12");
    expect(screen.getByText("存在证据不完整章节")).toBeInTheDocument();

    // 展开章节明细：选中/省略文件与证据可追溯
    fireEvent.click(within(section).getByRole("button", { name: /展开章节明细/ }));
    expect(screen.getByTestId("section-detail-section-1")).toBeInTheDocument();
    expect(within(screen.getByTestId("section-selected-files-section-1")).getByText("src/module_00.py")).toBeInTheDocument();
    expect(within(screen.getByTestId("section-omitted-evidence-section-1")).getByText("ev-12")).toBeInTheDocument();
    expect(within(screen.getByTestId("section-selected-facts-section-1")).getByText("fact-1")).toBeInTheDocument();

    // 展开截断明细：被省略的证据/事实可展开查看
    fireEvent.click(screen.getByRole("button", { name: /截断与省略明细/ }));
    const truncations = screen.getByTestId("truncations-detail");
    expect(truncations).toHaveTextContent("证据：ev-12");
    expect(truncations).toHaveTextContent("事实：省略 1 条（fact-9）");
  });

  it("shows README-only notice and failed/pending sections without marking them complete", () => {
    const base = buildDiagnostics();
    const diagnostics: ContextDiagnostics = {
      ...base,
      over_budget: false,
      readme_only: true,
      readme_only_notice: README_ONLY_NOTICE,
      github_overview: {
        ...base.github_overview,
        collected_files: ["README.md"],
        collected_files_count: 1,
        collected_evidence_count: 1,
        has_source_code: false,
        has_readme: true,
        readme_only: true,
        selected_files: ["README.md"],
        selected_files_count: 1,
        prompt_files: ["README.md"],
        prompt_files_count: 1,
        excluded_files: [],
        excluded_files_count: 0,
        excluded_by_budget_files: [],
        excluded_by_budget_count: 0,
        excluded_evidence_ids: [],
        excluded_evidence_count: 0,
        cited_files: [],
        cited_files_count: 0,
        funnel: [
          { key: "collected", label: "采集文件", count: 1 },
          { key: "selected", label: "写作入选", count: 1 },
          { key: "prompt", label: "Prompt 包含源码摘录", count: 1 },
          { key: "cited", label: "模型引用", count: 0 },
        ],
      },
      warnings: [
        {
          kind: "readme_only",
          severity: "info",
          message: README_ONLY_NOTICE,
          affected_sections: ["section-1"],
          affected_section_titles: ["项目介绍"],
        },
        {
          kind: "section_incomplete",
          severity: "warning",
          message: "以下章节写作未完成或调用失败：核心架构、尚未开始章节；未标记为证据完整",
          affected_sections: ["section-2", "section-3"],
          affected_section_titles: ["核心架构", "尚未开始章节"],
        },
      ],
      section_audits: [
        {
          ...base.section_audits[0],
          section_id: "section-1",
          section_title: "项目介绍",
          readme_only: true,
          readme_notice: README_ONLY_NOTICE,
          evidence_complete: false,
          incomplete_reasons: ["readme_only"],
          warnings: [README_ONLY_NOTICE],
        },
        {
          ...base.section_audits[0],
          section_id: "section-2",
          section_title: "核心架构",
          section_index: 2,
          call_status: "FAILED",
          evidence_complete: false,
          incomplete_reasons: ["section_call_failed"],
          warnings: ["章节「核心架构」写作调用失败（未标记为证据完整）"],
          omitted_file_paths: [],
          omitted_evidence_ids: [],
        },
        {
          ...base.section_audits[0],
          section_id: "section-3",
          section_title: "尚未开始章节",
          section_index: 3,
          call_status: "NOT_STARTED",
          evidence_complete: false,
          incomplete_reasons: ["not_started"],
          warnings: ["章节「尚未开始章节」尚未完成写作（未标记为证据完整）"],
        },
      ],
      sections_complete: false,
    };
    render(<ContextDiagnosticsPanel run={makeRun(diagnostics)} />);

    expect(screen.getByTestId("readme-only-notice")).toHaveTextContent(README_ONLY_NOTICE);
    expect(within(screen.getByTestId("section-readme-notice-section-1")).getByText(README_ONLY_NOTICE)).toBeInTheDocument();
    const failed = screen.getByTestId("section-audit-section-2");
    expect(failed).toHaveTextContent("调用失败");
    expect(failed).toHaveTextContent("证据不完整");
    expect(failed).toHaveTextContent("章节写作调用失败");
    const pending = screen.getByTestId("section-audit-section-3");
    expect(pending).toHaveTextContent("未开始");
    expect(pending).toHaveTextContent("证据不完整");
    expect(screen.getByTestId("diagnostics-warning-section_incomplete")).toHaveTextContent("核心架构");
    expect(screen.getByTestId("diagnostics-warning-section_incomplete")).toHaveTextContent("尚未开始章节");
    expect(screen.getAllByText("仅基于 README").length).toBeGreaterThan(0);
  });

  it("renders unavailable state for legacy runs without audit records", () => {
    const run = makeRun(buildDiagnostics({ available: false }));
    render(<ContextDiagnosticsPanel run={run} />);
    expect(screen.getByText("暂无上下文诊断数据")).toBeInTheDocument();
  });
});

describe("RunDetailPage context diagnostics entry", () => {
  it("opens independent context diagnostics drawer from run detail page", async () => {
    const diagnostics = buildDiagnostics();
    const run = makeRun(diagnostics);
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      let body: unknown = {};
      if (url.includes("/pipeline/runs/run-ctx")) body = run;
      else if (url.includes("/pipeline/runs")) body = { items: [run], total: 1, limit: 30, offset: 0 };
      return new Response(JSON.stringify(body), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={["/studio/runs/run-ctx"]}>
          <Routes>
            <Route path="/studio/runs/:runId" element={<RunDetailPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const button = await screen.findByRole("button", { name: /上下文诊断/ });
    fireEvent.click(button);
    expect(screen.getByRole("region", { name: "上下文诊断" })).toBeInTheDocument();
    expect(screen.getByTestId("context-diagnostics-panel")).toBeInTheDocument();
    expect(within(screen.getByTestId("funnel-collected")).getByText("37")).toBeInTheDocument();
  });
});
