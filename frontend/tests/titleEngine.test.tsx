import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TitleCandidatesPanel } from "@/components/editor/TitleCandidatesPanel";
import { RunDetailPage } from "@/pages/RunDetailPage";
import type { GenerationJobDetail, TitleSet } from "@/lib/types";

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const TITLE_SET: TitleSet = {
  candidates: [
    {
      id: "title-001",
      title: "启动 0.9 秒、内存 169 MB：OpenIDEA 与 IntelliJ IDEA 的差距",
      category: "number_contrast",
      formula: "数字差距 + 对比对象",
      explanation: "用素材中的真实数字建立对比",
      score: 8.8,
      score_breakdown: {
        attractiveness: 8.8,
        specificity: 9.0,
        pain_point_match: 8.2,
        core_point_match: 9.0,
        factual_accuracy: 9.0,
        length_fit: 9.0,
        differentiation: 8.5,
      },
      target_audience: "开发者",
      evidence_ids: ["ev-0002"],
      risk_flags: [],
      source_stage: "title_finalization",
    },
    {
      id: "title-002",
      title: "OpenIDEA 值得关注，但要先看清适用边界",
      category: "strong_opinion",
      formula: "明确判断 + 风险边界",
      explanation: "给出清晰判断，同时保留适用边界",
      score: 8.4,
      score_breakdown: {
        attractiveness: 8.4,
        specificity: 8.5,
        pain_point_match: 8.0,
        core_point_match: 8.5,
        factual_accuracy: 9.0,
        length_fit: 9.0,
        differentiation: 8.0,
      },
      target_audience: "开发者",
      evidence_ids: ["ev-0001"],
      risk_flags: ["marketing_hype"],
      source_stage: "title_finalization",
    },
  ],
  recommended_candidate_id: "title-001",
  selected_candidate_id: "title-001",
  generation_model: "mock-1",
  prompt_version: "file:abc",
  generation_status: "SUCCESS",
  instruction: "",
};

function renderWithClient(element: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(<QueryClientProvider client={client}>{element}</QueryClientProvider>);
}

describe("统一标题引擎界面", () => {
  it("展示全部候选、类型、评分维度与证据，并选择最终标题", async () => {
    const fetchMock = vi.fn(async (input: unknown, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      if (url.pathname === "/api/v1/generation/jobs/job-a/titles/select") {
        const body = JSON.parse(String(init?.body ?? "{}"));
        expect(body.candidate_id).toBe("title-002");
        return jsonResponse({
          job: {},
          title_set: { ...TITLE_SET, selected_candidate_id: "title-002" },
        });
      }
      return jsonResponse({ detail: `unhandled ${url.pathname}` }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);
    const onSelectTitle = vi.fn();
    renderWithClient(
      <TitleCandidatesPanel
        jobId="job-a"
        titleSet={TITLE_SET}
        currentTitle={TITLE_SET.candidates[0].title}
        onSelectTitle={onSelectTitle}
      />,
    );

    expect(screen.getByText("数字对比")).toBeTruthy();
    expect(screen.getByText("明确观点")).toBeTruthy();
    expect(screen.getAllByText("吸引力").length).toBeGreaterThan(0);
    expect(screen.getAllByText("标题差异度").length).toBeGreaterThan(0);
    expect(screen.getAllByText("ev-0002").length).toBeGreaterThan(0);
    expect(screen.getByText("营销词")).toBeTruthy();
    expect(screen.getByText(/不是真实点击率预测/)).toBeTruthy();

    const selectButtons = screen.getAllByRole("button", { name: /选择/ });
    fireEvent.click(selectButtons[selectButtons.length - 1]);
    await waitFor(() => expect(onSelectTitle).toHaveBeenCalledWith(
      "OpenIDEA 值得关注，但要先看清适用边界",
      "title-002",
    ));
    expect(fetchMock).toHaveBeenCalled();
  });

  it("输入标题偏好后重新生成独立 TitleSet", async () => {
    const refreshed: TitleSet = {
      ...TITLE_SET,
      candidates: [
        {
          ...TITLE_SET.candidates[1],
          id: "title-new",
          title: "OpenIDEA 上手前，先看清启动与内存取舍",
          category: "experience",
        },
      ],
      recommended_candidate_id: "title-new",
      selected_candidate_id: "",
      instruction: "突出上手体验",
    };
    const fetchMock = vi.fn(async (input: unknown, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      if (url.pathname === "/api/v1/generation/jobs/job-a/titles/regenerate") {
        const body = JSON.parse(String(init?.body ?? "{}"));
        expect(body.instruction).toBe("突出上手体验");
        return jsonResponse({ job: {}, title_set: refreshed });
      }
      return jsonResponse({ detail: `unhandled ${url.pathname}` }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderWithClient(
      <TitleCandidatesPanel
        jobId="job-a"
        titleSet={TITLE_SET}
        currentTitle={TITLE_SET.candidates[0].title}
        onSelectTitle={vi.fn()}
      />,
    );

    fireEvent.change(screen.getByPlaceholderText(/输入标题偏好/), {
      target: { value: "突出上手体验" },
    });
    fireEvent.click(screen.getByRole("button", { name: /重新生成/ }));
    await waitFor(() =>
      expect(screen.getByText("OpenIDEA 上手前，先看清启动与内存取舍")).toBeTruthy(),
    );
    expect(screen.getByText("体验推荐")).toBeTruthy();
  });

  it("Run 详情终稿区直接展示标题候选", async () => {
    const job = {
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
      artifacts: {},
      stage_runs: [],
      stages: [],
      validation: null,
      final_article: {
        title: TITLE_SET.candidates[0].title,
        content: "## 正文\n\n内容",
        word_count: 10,
        gate_status: "PASSED",
        evidence_used: ["ev-0002"],
        content_hash: "hash",
        title_candidate_id: "title-001",
      },
      title_set: TITLE_SET,
      title_plan_set: null,
    } as unknown as GenerationJobDetail;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: unknown) => {
        const url = new URL(String(input), "http://localhost");
        if (url.pathname === "/api/v1/generation/jobs/job-a") return jsonResponse(job);
        if (url.pathname === "/api/v1/generation/jobs") {
          return jsonResponse({ items: [job], total: 1 });
        }
        return jsonResponse({ detail: `unhandled ${url.pathname}` }, 404);
      }),
    );
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={["/studio/runs/job-a"]}>
          <Routes>
            <Route path="/studio/runs/:runId" element={<RunDetailPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await waitFor(() => expect(screen.getByText("终稿")).toBeTruthy());
    fireEvent.click(screen.getByText("终稿"));
    await waitFor(() =>
      expect(screen.getByText(/标题候选（2 个/)).toBeTruthy(),
    );
    expect(
      screen.getAllByText("OpenIDEA 值得关注，但要先看清适用边界").length,
    ).toBeGreaterThan(0);
  });
});
