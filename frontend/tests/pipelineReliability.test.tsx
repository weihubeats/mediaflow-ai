import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { RunPipelineSidebar } from "@/components/run/RunPipelineSidebar";
import { PricingPanel } from "@/components/settings/PricingPanel";
import type { GenerationRunItem } from "@/lib/types";
import { formatCost, formatDuration } from "@/lib/utils";

describe("formatDuration / formatCost", () => {
  it("formats durations without fake precision", () => {
    expect(formatDuration(null)).toBe("-");
    expect(formatDuration(-1)).toBe("-");
    expect(formatDuration(850)).toBe("850ms");
    expect(formatDuration(1500)).toBe("1.5s");
    expect(formatDuration(12345)).toBe("12s");
    expect(formatDuration(65000)).toBe("1m 5s");
  });

  it("returns null when cost is unavailable and formats configured costs", () => {
    expect(formatCost(null)).toBeNull();
    expect(formatCost(undefined, "USD")).toBeNull();
    expect(formatCost(0.0042, "USD")).toBe("$0.0042");
    expect(formatCost(1.5, "CNY")).toBe("¥1.50");
    expect(formatCost(2, "EUR")).toBe("EUR 2.00");
    expect(formatCost(0.5, "")).toBe("0.50");
  });
});

describe("PricingPanel", () => {
  it("saves provider/model prices in per-million structure", () => {
    const onSave = vi.fn();
    render(<PricingPanel value={{ default_currency: "USD", models: {} }} saving={false} onSave={onSave} />);
    expect(screen.getByLabelText("默认币种")).toHaveValue("USD");
    expect(screen.getByRole("button", { name: /保存价格表/ })).toBeDisabled();

    fireEvent.change(screen.getByLabelText("价格行 1 Provider"), { target: { value: "openai" } });
    fireEvent.change(screen.getByLabelText("价格行 1 模型"), { target: { value: "gpt-4o-mini" } });
    fireEvent.change(screen.getByLabelText("价格行 1 输入单价"), { target: { value: "0.15" } });
    fireEvent.change(screen.getByLabelText("价格行 1 输出单价"), { target: { value: "0.6" } });
    fireEvent.click(screen.getByRole("button", { name: /保存价格表/ }));

    expect(onSave).toHaveBeenCalledTimes(1);
    expect(onSave).toHaveBeenCalledWith({
      default_currency: "USD",
      models: {
        openai: {
          "gpt-4o-mini": {
            input_per_million: 0.15,
            output_per_million: 0.6,
            currency: "USD",
          },
        },
      },
    });
  });

  it("rejects invalid rows without calling onSave", () => {
    const onSave = vi.fn();
    render(<PricingPanel value={{ default_currency: "USD", models: {} }} saving={false} onSave={onSave} />);
    fireEvent.change(screen.getByLabelText("价格行 1 Provider"), { target: { value: "openai" } });
    fireEvent.change(screen.getByLabelText("价格行 1 输入单价"), { target: { value: "0.1" } });
    fireEvent.change(screen.getByLabelText("价格行 1 输出单价"), { target: { value: "0.2" } });
    fireEvent.click(screen.getByRole("button", { name: /保存价格表/ }));
    expect(onSave).not.toHaveBeenCalled();
    expect(screen.getByText(/需要填写 Provider 与模型名称/)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("价格行 1 模型"), { target: { value: "gpt-4o-mini" } });
    fireEvent.change(screen.getByLabelText("价格行 1 输入单价"), { target: { value: "-1" } });
    fireEvent.click(screen.getByRole("button", { name: /保存价格表/ }));
    expect(onSave).not.toHaveBeenCalled();
    expect(screen.getByText(/必须是非负数字/)).toBeInTheDocument();
  });

  it("loads existing prices and preserves explicit currency overrides", () => {
    const onSave = vi.fn();
    render(
      <PricingPanel
        value={{
          default_currency: "CNY",
          models: {
            anthropic: {
              "claude-sonnet": {
                input_per_million: 3,
                output_per_million: 15,
                currency: "USD",
              },
            },
          },
        }}
        saving={false}
        onSave={onSave}
      />,
    );
    expect(screen.getByLabelText("价格行 1 Provider")).toHaveValue("anthropic");
    expect(screen.getByLabelText("价格行 1 模型")).toHaveValue("claude-sonnet");
    expect(screen.getByLabelText("价格行 1 币种")).toHaveValue("USD");
    expect(screen.getByText("价格表已保存")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("价格行 1 输出单价"), { target: { value: "16" } });
    fireEvent.click(screen.getByRole("button", { name: /保存价格表/ }));
    expect(onSave).toHaveBeenCalledWith({
      default_currency: "CNY",
      models: {
        anthropic: {
          "claude-sonnet": {
            input_per_million: 3,
            output_per_million: 16,
            currency: "USD",
          },
        },
      },
    });
  });
});

function renderSidebar(run: GenerationRunItem) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <RunPipelineSidebar run={run} />
    </QueryClientProvider>,
  );
}

const ALL_STAGES = [
  "source_analysis",
  "understand",
  "source_research",
  "fact_extraction",
  "angle_selection",
  "editorial_brief",
  "outline",
  "outline_review",
  "writing",
  "article_assembly",
  "title_generation",
  "quality_review",
  "editorial_quality_review",
  "quality_revise",
  "deai",
  "technical_review",
  "final_validation",
];

function makeRun(overrides: Record<string, unknown>): GenerationRunItem {
  return {
    id: "run-1",
    article_id: "article-1",
    source_id: null,
    mode: "creative",
    status: "RUNNING",
    current_stage: "fact_extraction",
    stage_progress: "",
    completed_stages: [],
    config_snapshot: {},
    prompt_versions: {},
    model: "gpt-4o-mini",
    provider_name: "openai",
    total_input_tokens: 0,
    total_output_tokens: 0,
    instruction: "",
    target_words: 1000,
    selected_title: null,
    error_message: null,
    task_id: null,
    created_at: null,
    updated_at: null,
    stage_outputs: {},
    ...overrides,
  } as unknown as GenerationRunItem;
}

describe("RunPipelineSidebar 可观测性", () => {
  it("shows stage/token/duration/retry/remaining stages without fake percentage or ETA", () => {
    const run = makeRun({
      status: "RUNNING",
      current_stage: "fact_extraction",
      completed_stages: ["source_analysis", "understand"],
      stage_outputs: { source_analysis: { material_chars: 100 }, understand: { summary: "摘要" } },
      total_input_tokens: 1200,
      total_output_tokens: 300,
      estimated_cost: null,
      currency: "",
      total_duration_ms: 65000,
      retry_count: 2,
      observability: {
        current_stage: "fact_extraction",
        completed_stages: ["source_analysis", "understand"],
        remaining_stages: ALL_STAGES.slice(2),
        completed_count: 2,
        total_stages: 13,
        current_retry_count: 1,
        retry_count: 2,
        total_duration_ms: 65000,
        total_input_tokens: 1200,
        total_output_tokens: 300,
        estimated_cost: null,
        currency: "",
        failure: null,
      },
      cost: {
        run: {
          input_tokens: 1200,
          output_tokens: 300,
          estimated_cost: null,
          currency: "",
          priced: false,
          provider_name: "openai",
          model: "gpt-4o-mini",
        },
        article: {
          article_id: "article-1",
          runs_count: 1,
          total_input_tokens: 1200,
          total_output_tokens: 300,
          estimated_cost: null,
          currency: "",
          priced: false,
          unpriced_runs: 1,
        },
      },
      stage_summaries: [
        {
          stage_key: "source_analysis",
          status: "SUCCESS",
          attempts: 1,
          retry_count: 0,
          calls: 1,
          has_ai: false,
          provider_name: "",
          model: "",
          duration_ms: 120,
          input_tokens: 0,
          output_tokens: 0,
          estimated_cost: null,
          currency: "",
          failed_calls: 0,
          error_message: null,
          error_code: "",
        },
        {
          stage_key: "understand",
          status: "SUCCESS",
          attempts: 2,
          retry_count: 1,
          calls: 2,
          has_ai: true,
          provider_name: "openai",
          model: "gpt-4o-mini",
          duration_ms: 4200,
          input_tokens: 1200,
          output_tokens: 300,
          estimated_cost: null,
          currency: "",
          failed_calls: 1,
          error_message: "AI 调用超时（超过 120s）",
          error_code: "timeout",
        },
      ],
      stage_runs: [
        {
          stage_key: "understand",
          attempt: 2,
          call_index: 1,
          item_key: "",
          status: "SUCCESS",
          template_key: "understand",
          template_version: "1",
          model: "gpt-4o-mini",
          provider_name: "openai",
          input_tokens: 1200,
          output_tokens: 300,
          duration_ms: 4200,
          estimated_cost: null,
          currency: "",
          error_code: "timeout",
          output: null,
          error_message: "AI 调用超时（超过 120s）",
          input_preview: "",
          started_at: null,
          finished_at: null,
        },
      ],
    });
    const { container } = renderSidebar(run);
    expect(screen.getByText("已完成 2/17 阶段")).toBeInTheDocument();
    expect(screen.getByText("正在执行：提取关键事实")).toBeInTheDocument();
    expect(screen.getByText("1200/300 tk")).toBeInTheDocument();
    expect(screen.getAllByText(/耗时 1m 5s/).length).toBeGreaterThan(0);
    expect(screen.getByText("未配置模型价格（仅显示 Token）")).toBeInTheDocument();
    expect(screen.getByText(/累计重试 2 次（当前阶段 1 次）/)).toBeInTheDocument();
    expect(screen.getByText(/剩余 15 个阶段：/)).toBeInTheDocument();
    expect(screen.getByText(/单篇累计：1200\/300 tk/)).toBeInTheDocument();
    // 阶段明细：Token/耗时/重试/调用次数/Provider/错误码
    expect(screen.getByText("输入 1,200 tk")).toBeInTheDocument();
    expect(screen.getByText("输出 300 tk")).toBeInTheDocument();
    expect(screen.getByText("未配置价格")).toBeInTheDocument();
    expect(screen.getByText("本地处理阶段（无模型调用）")).toBeInTheDocument();
    expect(screen.getByText("重试 1 次")).toBeInTheDocument();
    expect(screen.getByText("调用 2 次")).toBeInTheDocument();
    expect(screen.getByText("openai / gpt-4o-mini")).toBeInTheDocument();
    expect(screen.getByText(/\[timeout\] AI 调用超时/)).toBeInTheDocument();
    // 不出现虚假百分比或 ETA
    const text = container.textContent ?? "";
    expect(text).not.toContain("%");
    expect(text).not.toMatch(/ETA/i);
    expect(text).not.toMatch(/预计剩余/);
  });

  it("shows configured estimated cost for run and article", () => {
    const run = makeRun({
      status: "SUCCESS",
      current_stage: "final_validation",
      completed_stages: ALL_STAGES,
      total_input_tokens: 5000,
      total_output_tokens: 2000,
      estimated_cost: 0.0042,
      currency: "USD",
      total_duration_ms: 12000,
      retry_count: 0,
      observability: {
        current_stage: "final_validation",
        completed_stages: ALL_STAGES,
        remaining_stages: [],
        completed_count: 12,
        total_stages: 13,
        current_retry_count: 0,
        retry_count: 0,
        total_duration_ms: 12000,
        total_input_tokens: 5000,
        total_output_tokens: 2000,
        estimated_cost: 0.0042,
        currency: "USD",
        failure: null,
      },
      cost: {
        run: {
          input_tokens: 5000,
          output_tokens: 2000,
          estimated_cost: 0.0042,
          currency: "USD",
          priced: true,
          provider_name: "openai",
          model: "gpt-4o-mini",
        },
        article: {
          article_id: "article-1",
          runs_count: 2,
          total_input_tokens: 9000,
          total_output_tokens: 4000,
          estimated_cost: 0.0078,
          currency: "USD",
          priced: true,
          unpriced_runs: 0,
        },
      },
      stage_summaries: [
        {
          stage_key: "understand",
          status: "SUCCESS",
          attempts: 1,
          retry_count: 0,
          calls: 1,
          provider_name: "openai",
          model: "gpt-4o-mini",
          duration_ms: 1200,
          input_tokens: 5000,
          output_tokens: 2000,
          estimated_cost: 0.0042,
          currency: "USD",
          failed_calls: 0,
          error_message: null,
          error_code: "",
        },
      ],
    });
    renderSidebar(run);
    expect(screen.getByText("全部阶段已完成")).toBeInTheDocument();
    expect(screen.getByText("估算费用 $0.0042")).toBeInTheDocument();
    expect(screen.getByText(/单篇累计：9000\/4000 tk · 估算 \$0.0078 · 共 2 次生成/)).toBeInTheDocument();
    expect(screen.getByText("费用 $0.0042")).toBeInTheDocument();
  });

  it("marks mixed-currency costs as unmerged instead of inventing a total", () => {
    const run = makeRun({
      status: "SUCCESS",
      current_stage: "final_validation",
      completed_stages: ALL_STAGES,
      total_input_tokens: 1000,
      total_output_tokens: 500,
      estimated_cost: null,
      currency: "",
      total_duration_ms: 3000,
      retry_count: 1,
      cost: {
        run: {
          input_tokens: 1000,
          output_tokens: 500,
          estimated_cost: null,
          currency: "",
          priced: false,
          mixed_currency: true,
          provider_name: "openai",
          model: "gpt-4o-mini",
        },
        article: {
          article_id: "article-1",
          runs_count: 2,
          total_input_tokens: 2000,
          total_output_tokens: 1000,
          estimated_cost: null,
          currency: "",
          priced: false,
          mixed_currency: true,
          unpriced_runs: 0,
        },
      },
      stage_summaries: [
        {
          stage_key: "title_generation",
          status: "SUCCESS",
          attempts: 2,
          retry_count: 1,
          calls: 2,
          has_ai: true,
          provider_name: "openai",
          model: "gpt-4o-mini",
          duration_ms: 1000,
          input_tokens: 300,
          output_tokens: 100,
          estimated_cost: null,
          currency: "",
          mixed_currency: true,
          failed_calls: 0,
          error_message: null,
          error_code: "",
        },
      ],
    });
    renderSidebar(run);
    expect(screen.getByText("多币种费用未合并（仅显示 Token）")).toBeInTheDocument();
    expect(screen.getByText(/单篇累计：2000\/1000 tk · 多币种未合并/)).toBeInTheDocument();
    expect(screen.getByText("多币种未合并")).toBeInTheDocument();
    expect(screen.queryByText("未配置模型价格（仅显示 Token）")).not.toBeInTheDocument();
  });
});
