import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { RunTraceWorkbench } from "@/components/run/RunTraceWorkbench";
import { RunDetailPage } from "@/pages/RunDetailPage";
import type { GenerationRunItem, StageTrace, StageTraceStage } from "@/lib/types";

function makeCall(overrides: Partial<StageTraceStage["calls"][number]> = {}) {
  return {
    attempt: 1,
    call_index: 1,
    item_key: "",
    status: "SUCCESS",
    template_key: "article",
    template_version: "v7:dbv3",
    prompt_hash: "a".repeat(64),
    prompt_source: "database",
    prompt_meta: { active_source: "database", db_version: 3 },
    prompt_content: "【章节 1】真实渲染后的 Prompt：请围绕 WAL 模式写作。",
    prompt_truncated: false,
    model: "scripted-model",
    provider_name: "scripted",
    model_params: { temperature: 0.7, max_tokens: 8000, json_mode: false },
    input_tokens: 1200,
    output_tokens: 400,
    token_usage: { input: 1200, output: 400, total: 1600 },
    duration_ms: 850,
    input_hash: "b".repeat(64),
    input_chars: 4200,
    raw_output: "### 章节 1\n\n原始模型输出：WAL 模式提升顺序写速度。",
    raw_output_recorded: true,
    output_hash: "c".repeat(64),
    output_chars: 86,
    parsed_output: { section_id: "section-1", chars: 86 },
    context_audit: {
      input_budget: 38400,
      actual_input_chars: 4200,
      actual_input_tokens: 2100,
      context_usage: 0.109,
      source_count: 1,
      file_count: 3,
      evidence_count: 4,
      fact_count: 2,
      truncated: false,
      omitted_items: [],
      included_file_paths: ["src/db/engine.py", "src/db/wal.py"],
      included_evidence_ids: ["ev-1", "ev-2"],
      warnings: [],
    },
    section_audit: null,
    error_code: "",
    error_message: null,
    started_at: "2026-12-21T00:00:00Z",
    finished_at: "2026-12-21T00:00:01Z",
    local: false,
    missing_fields: [],
    not_applicable: [],
    ...overrides,
  };
}

function makeStage(
  stageKey: string,
  label: string,
  options: { local?: boolean; missing?: boolean; article?: string | null } = {},
): StageTraceStage {
  const missing = options.missing ?? false;
  const call = makeCall({
    prompt_content: missing ? null : `【${label}】实际 Prompt 全文`,
    raw_output: missing ? null : `【${label}】模型原始输出`,
    raw_output_recorded: !missing,
    output_hash: missing ? "" : "c".repeat(64),
    output_chars: missing ? null : 86,
    context_audit: missing ? null : makeCall().context_audit,
    missing_fields: missing ? ["raw_output", "output_hash"] : [],
  });
  return {
    stage_key: stageKey,
    label,
    order: 0,
    status: "SUCCESS",
    local: options.local ?? false,
    has_ai: !options.local,
    call_count: 1,
    template_key: options.local ? "" : "article",
    template_version: options.local ? "local" : "v7:dbv3",
    prompt_hash: options.local ? "" : "a".repeat(64),
    prompt_source: options.local ? "local" : "database",
    prompt_meta: options.local ? { local: true } : { active_source: "database" },
    prompt_content: call.prompt_content,
    prompt_truncated: false,
    model: options.local ? "" : "scripted-model",
    provider_name: options.local ? "" : "scripted",
    model_params: options.local ? {} : call.model_params,
    input_tokens: options.local ? null : 1200,
    output_tokens: options.local ? null : 400,
    token_usage: options.local ? null : call.token_usage,
    duration_ms: options.local ? 12 : 850,
    input_hash: options.local ? "" : "b".repeat(64),
    input_chars: options.local ? null : 4200,
    raw_output: call.raw_output,
    raw_output_recorded: call.raw_output_recorded,
    output_hash: call.output_hash,
    output_chars: call.output_chars,
    parsed_output: options.local ? { local: true } : call.parsed_output,
    stage_output: options.local ? { content: "组装后的文章" } : { content: options.article ?? "阶段正文" },
    article_content: options.article === undefined ? "阶段正文内容" : options.article,
    article_chars: options.article === null ? null : (options.article ?? "阶段正文内容").length,
    style_signals: {
      chars: (options.article ?? "阶段正文内容").length,
      ai_flavor_issues: stageKey === "deai" ? 1 : 4,
      ai_flavor_density: stageKey === "deai" ? 0.01 : 0.05,
      recorded: true,
    },
    fact_signals: { facts_total: 8, facts_verified: 6, claim_counts: { total: 5 }, recorded: true },
    next_stage: null,
    calls: options.local ? [{ ...call, local: true, prompt_content: null, raw_output: null }] : [call],
    missing_fields: call.missing_fields,
    not_applicable: options.local ? ["prompt_content", "raw_output"] : [],
  };
}

function buildTrace(): StageTrace {
  const stages = [
    makeStage("writing", "分章节写作", { article: "# 初稿\n\n顺序写速度提升 42%。" }),
    makeStage("article_assembly", "组装文章", { local: true, article: "# 初稿\n\n顺序写速度提升 42%。" }),
    makeStage("style_polish", "作者风格润色", {
      article: "# 初稿\n\n顺序写速度提升 42%，来自 WAL 模式。",
    }),
    makeStage("deai", "去 AI 味", { article: "# 初稿\n\n顺序写提升 42%，来自 WAL 模式。" }),
    makeStage("quality_revise", "按问题清单修订", { missing: true, article: null }),
    makeStage("final_validation", "最终校验", { article: "# 终稿\n\n顺序写提升 42%。" }),
  ];
  stages.forEach((stage, index) => {
    stage.next_stage = stages[index + 1]
      ? {
          stage_key: stages[index + 1].stage_key,
          label: stages[index + 1].label,
          local: stages[index + 1].local,
          template_key: stages[index + 1].template_key,
          prompt_content: stages[index + 1].prompt_content,
          prompt_truncated: false,
          input_hash: stages[index + 1].input_hash,
          input_chars: stages[index + 1].input_chars,
          context_audit: null,
          recorded: Boolean(stages[index + 1].prompt_content),
        }
      : null;
  });
  return {
    available: true,
    generated_from: "pipeline_stage_runs + stage_outputs",
    stages,
    chain: ["writing", "style_polish", "deai", "quality_revise", "final_validation"],
    summary: {
      stage_count: stages.length,
      ai_stage_count: 5,
      call_count: 6,
      complete_ai_stage_count: 4,
      incomplete_stage_keys: ["quality_revise"],
      legacy_stage_keys: [],
    },
  };
}

function makeRun(trace = buildTrace()): GenerationRunItem {
  return {
    id: "run-trace",
    article_id: null,
    source_id: null,
    mode: "creative",
    status: "SUCCESS",
    current_stage: "",
    stage_progress: "",
    stage_outputs: {},
    completed_stages: [],
    config_snapshot: {},
    prompt_versions: {},
    model: "scripted-model",
    provider_name: "scripted",
    total_input_tokens: 1200,
    total_output_tokens: 400,
    instruction: "AI 调试测试",
    target_words: 1200,
    selected_title: null,
    error_message: null,
    task_id: null,
    created_at: "2026-12-21T00:00:00Z",
    updated_at: "2026-12-21T00:00:01Z",
    stage_trace: trace,
  } as GenerationRunItem;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("RunTraceWorkbench", () => {
  it("展示阶段详情的真实 Prompt / 哈希 / Token / 下一阶段接收数据", () => {
    render(<RunTraceWorkbench run={makeRun()} />);
    expect(screen.getByTestId("trace-stage-writing")).toBeInTheDocument();
    const row = screen.getByTestId("trace-stage-writing");
    fireEvent.click(within(row).getByRole("button", { name: /分章节写作/ }));

    const grid = within(row).getByTestId("trace-meta-grid-writing");
    expect(within(grid).getByText("Prompt 模板 key")).toBeInTheDocument();
    expect(within(grid).getByText("article")).toBeInTheDocument();
    expect(within(grid).getByText("输入 Token")).toBeInTheDocument();
    expect(within(grid).getByText("1200")).toBeInTheDocument();
    expect(within(grid).getByText("输入 Hash")).toBeInTheDocument();
    expect(within(row).getByTestId("trace-next-writing")).toHaveTextContent("组装文章");
  });

  it("三视图：Prompt 全文、Input 注入审计、Output 原始与解析结果", () => {
    render(<RunTraceWorkbench run={makeRun()} />);
    const row = screen.getByTestId("trace-stage-writing");
    fireEvent.click(within(row).getByRole("button", { name: /分章节写作/ }));
    fireEvent.click(within(row).getByRole("button", { name: /查看 Prompt（视图 A）/ }));
    expect(screen.getByTestId("trace-prompt-text")).toHaveTextContent("实际 Prompt 全文");

    fireEvent.click(screen.getByRole("tab", { name: "Input（视图 B）" }));
    expect(screen.getByTestId("trace-view-input")).toHaveTextContent("src/db/engine.py");
    expect(screen.getByTestId("trace-view-input")).toHaveTextContent("事实 2");

    fireEvent.click(screen.getByRole("tab", { name: "Output（视图 C）" }));
    expect(screen.getByTestId("trace-raw-output")).toHaveTextContent("模型原始输出");
    expect(screen.getByTestId("trace-parsed-output")).toHaveTextContent("顺序写速度提升");
  });

  it("缺字段明确标记数据未记录，不伪造原始输出", () => {
    render(<RunTraceWorkbench run={makeRun()} />);
    fireEvent.click(screen.getByRole("tab", { name: "Output（视图 C）" }));
    fireEvent.change(screen.getByLabelText("调试阶段"), { target: { value: "quality_revise" } });
    expect(screen.getByTestId("trace-missing")).toHaveTextContent("数据未记录");
    expect(screen.queryByTestId("trace-raw-output")).not.toBeInTheDocument();
  });

  it("阶段对比支持连续链、输入/输出/正文差异与风格/事实指标", () => {
    render(<RunTraceWorkbench run={makeRun()} />);
    fireEvent.click(screen.getByRole("tab", { name: "阶段对比" }));
    expect(screen.getByTestId("trace-chain")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /作者风格润色 → 去 AI 味/ }));

    expect(screen.getByTestId("trace-diff-input")).toBeInTheDocument();
    expect(screen.getByTestId("trace-diff-output")).toBeInTheDocument();
    expect(screen.getByTestId("trace-diff-article")).toHaveTextContent("42%");
    expect(within(screen.getByTestId("trace-style-metrics")).getByText("AI 味规则命中")).toBeInTheDocument();
    expect(within(screen.getByTestId("trace-fact-metrics")).getByText("Claim 总数")).toBeInTheDocument();

    // quality_revise 缺少原始输出时，差异对比同样诚实标记
    fireEvent.change(screen.getByLabelText("对比后阶段"), { target: { value: "quality_revise" } });
    expect(within(screen.getByTestId("trace-diff-output")).getByTestId("trace-missing")).toBeInTheDocument();
  });
});

describe("RunDetailPage AI 调试入口", () => {
  it("从历史 Run 详情打开调试抽屉并展示工作台", async () => {
    const run = makeRun();
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      let body: unknown = {};
      if (url.includes("/pipeline/runs/run-trace")) body = run;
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
        <MemoryRouter initialEntries={["/studio/runs/run-trace"]}>
          <Routes>
            <Route path="/studio/runs/:runId" element={<RunDetailPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const button = await screen.findByRole("button", { name: /AI 调试/ });
    fireEvent.click(button);
    expect(screen.getByRole("region", { name: "Run 全链路 AI 调试" })).toBeInTheDocument();
    expect(screen.getByTestId("run-trace-workbench")).toBeInTheDocument();
  });
});
