import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { RunFactCheckPanel } from "@/components/run/RunFactCheckPanel";
import type { GenerationRunItem } from "@/lib/types";
import { useUiStore } from "@/stores/ui";

afterEach(() => {
  vi.unstubAllGlobals();
  useUiStore.setState({ toasts: [] });
});

function makeRun(): GenerationRunItem {
  return {
    id: "run-1",
    article_id: null,
    source_id: null,
    mode: "creative",
    status: "SUCCESS",
    current_stage: "",
    stage_progress: "",
    completed_stages: [],
    config_snapshot: {},
    prompt_versions: {},
    model: "",
    provider_name: "",
    total_input_tokens: 0,
    total_output_tokens: 0,
    instruction: "",
    target_words: 1000,
    selected_title: null,
    error_message: null,
    task_id: null,
    created_at: null,
    updated_at: null,
    stage_outputs: {
      fact_extraction: {
        facts: [
          {
            fact_id: "fact-1",
            fact_text: "顺序写速度提升 42%",
            fact_type: "performance",
            source_id: "s1",
            source_url: "https://example.com/post",
            source_title: "测试文章",
            source_location: "第 1 行",
            source_excerpt: "实测顺序写速度提升 42%",
            source_file_path: "",
            source_line_start: 1,
            source_line_end: 1,
            evidence_type: "BLOG",
            confidence: 0.95,
            verification_status: "VERIFIED",
            verification_note: "已在来源中找到明确证据",
          },
          {
            fact_id: "fact-2",
            fact_text: "支持 100 个节点",
            fact_type: "numeric",
            source_id: "s1",
            source_url: "https://example.com/post",
            source_title: "测试文章",
            source_location: "第 2 行",
            source_excerpt: "支持 100 个节点",
            source_file_path: "",
            source_line_start: 2,
            source_line_end: 2,
            evidence_type: "BLOG",
            confidence: 0.55,
            verification_status: "CONFLICTED",
            verification_note: "不同来源存在冲突数据",
            conflicts: [
              {
                source_title: "来源 B",
                value: "200",
                source_location: "第 1 行",
                source_excerpt: "支持 200 个节点",
              },
            ],
          },
        ],
        verification_summary: {
          total: 2,
          verified: 1,
          partially_verified: 0,
          unverified: 0,
          conflicted: 1,
        },
      },
      final_validation: {
        fact_coverage: {
          facts_total: 2,
          facts_referenced: 1,
          coverage_ratio: 0.5,
          unsupported_claims: [
            { sentence: "性能提升 300%。", line: 3, numbers: ["300%"] },
          ],
          uncertain_claims: [],
          unverified_facts: [],
          unreferenced_facts: [],
        },
      },
    },
  } as unknown as GenerationRunItem;
}

function renderPanel(run: GenerationRunItem) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <RunFactCheckPanel run={run} />
    </QueryClientProvider>,
  );
}

describe("RunFactCheckPanel", () => {
  it("lists facts with evidence, conflicts and unsupported claims", () => {
    renderPanel(makeRun());
    expect(screen.getByText("顺序写速度提升 42%")).toBeInTheDocument();
    expect(screen.getByText("支持 100 个节点")).toBeInTheDocument();
    expect(screen.getAllByText(/不同来源存在冲突数据/).length).toBeGreaterThan(0);
    expect(screen.getByText("支持 200 个节点")).toBeInTheDocument();
    expect(screen.getByText(/正文中有 1 处缺少来源的数字断言/)).toBeInTheDocument();
    expect(screen.getByText(/正文引用覆盖率/)).toBeInTheDocument();

    fireEvent.click(screen.getAllByText("查看证据原文摘录")[0]);
    expect(screen.getByText("实测顺序写速度提升 42%")).toBeInTheDocument();
  });

  it("sends manual override request when confirming a fact", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(makeRun()), {
      status: 200,
      headers: { "content-type": "application/json" },
    }));
    vi.stubGlobal("fetch", fetchMock);
    renderPanel(makeRun());
    fireEvent.click(screen.getAllByRole("button", { name: /确认属实/ })[0]);
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/v1/pipeline/runs/run-1/facts/fact-1");
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(String(init.body))).toEqual({ manual_override: "confirmed" });
  });
});
