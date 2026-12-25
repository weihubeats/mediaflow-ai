import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useParams } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PromptsPage } from "@/pages/PromptsPage";
import { RunDetailPage } from "@/pages/RunDetailPage";
import { StudioPage } from "@/pages/StudioPage";
import type { GenerationJobDetail } from "@/lib/types";
import { useUiStore } from "@/stores/ui";

vi.mock("@/components/prompts/PromptCodeEditor", () => ({
  PromptCodeEditor: ({
    value,
    onChange,
    ariaLabel,
  }: {
    value: string;
    onChange: (value: string) => void;
    ariaLabel?: string;
  }) => (
    <textarea
      aria-label={ariaLabel}
      value={value}
      onChange={(event) => onChange(event.target.value)}
    />
  ),
}));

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

function stubFetch(handler: (url: URL, init: RequestInit | undefined) => Response | undefined) {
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
      const response = handler(url, init);
      return response ?? jsonResponse({ detail: `unhandled ${method} ${url.pathname}` }, 404);
    }),
  );
  return calls;
}

function renderApp(element: React.ReactNode, initialPath: string) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[initialPath]}>{element}</MemoryRouter>
    </QueryClientProvider>,
  );
}

const CATALOG = {
  stages: [
    {
      key: "task_config",
      label: "任务配置",
      reads: [],
      writes: "task_config",
      output_schema: "TaskConfig",
    },
    {
      key: "factual_validation",
      label: "事实核查",
      reads: ["article_drafting"],
      writes: "validation_report",
      output_schema: "ValidationReport",
    },
  ],
  article_types: [
    {
      key: "project_recommendation",
      label: "项目推荐",
      description: "帮目标读者判断一个项目是否值得尝试",
      writing_goal: "帮目标读者判断一个项目是否值得尝试",
      target_reader: "正在评估的开发者",
      core_content: ["读者痛点", "核心亮点"],
      recommended_structure: [
        { role: "pain_point", title: "痛点开场", purpose: "建立阅读动机" },
      ],
      required_sections: ["pain_point", "recommendation"],
      forbidden_content: ["性能口径审计"],
      recommended_words: 1500,
      word_range: [1000, 2500],
      quality_criteria: ["推荐结论明确"],
    },
    {
      key: "deep_analysis",
      label: "深度分析",
      description: "深入源码与架构",
      writing_goal: "沿源码与证据解释技术如何工作",
      target_reader: "有基础的开发者",
      core_content: ["架构", "实现"],
      recommended_structure: [
        { role: "architecture_overview", title: "总体架构", purpose: "说明模块" },
      ],
      required_sections: ["architecture_overview", "conclusion"],
      forbidden_content: ["营销式推荐"],
      recommended_words: 3000,
      word_range: [1800, 6000],
      quality_criteria: ["结论有证据支撑"],
    },
  ],
  default_article_type: "project_recommendation",
};

function makeJobDetail(overrides: Partial<GenerationJobDetail> = {}): GenerationJobDetail {
  return {
    id: "job-1",
    article_id: "art-1",
    task_id: "task-1",
    status: "SUCCEEDED",
    current_stage: "publishing",
    article_type: "project_recommendation",
    platform: "wechat",
    target_words: 1500,
    target_audience: "一线后端工程师",
    content_goal: "帮读者判断是否值得尝试",
    tone: "专业克制",
    source_ids: ["src-1"],
    config: {},
    custom_instruction: "突出架构设计",
    model: "mock-model",
    provider_name: "mock",
    total_input_tokens: 100,
    total_output_tokens: 200,
    total_duration_ms: 1234,
    retry_count: 0,
    error_code: "",
    error_message: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:01:00Z",
    artifacts: {
      fact_check: { facts: [] },
      final_quality_gate: {
        status: "WARNING",
        publishable: true,
        requires_confirmation: true,
        blocked: false,
        layers: {
          factual: "PASSED",
          editorial: "WARNING",
          structural: "PASSED",
          platform: "PASSED",
        },
        blockers: [],
        warnings: [
          {
            issue_id: "q-001",
            category: "editorial",
            code: "repetition",
            message: "数字缺少精确来源",
            severity: "warning",
            location: "section-2",
            fix_suggestion: "删除重复段落",
            revision_status: "unresolved",
          },
        ],
        suggestions: [],
        fix_tasks: [],
        summary: "质量状态 WARNING",
        content_hash: "hash-123",
      },
      final_article: {
        title: "最终标题",
        content: "最终正文内容",
        word_count: 6,
        gate_status: "WARNING",
        evidence_used: ["ev-1"],
        content_hash: "hash-123",
      },
    },
    stage_runs: [
      {
        id: "sr-1",
        job_id: "job-1",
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
        input_snapshot: { evidence: [] },
        output: { issues: [] },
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
    ],
    validation: {
      status: "WARNING",
      publishable: true,
      requires_confirmation: true,
      blocked: false,
      layers: {
        factual: "PASSED",
        editorial: "WARNING",
        structural: "PASSED",
        platform: "PASSED",
      },
      issues: [],
      blockers: [],
      warnings: [
        {
          issue_id: "q-001",
          category: "editorial",
          code: "repetition",
          message: "数字缺少精确来源",
          severity: "warning",
          location: "section-2",
          fix_suggestion: "删除重复段落",
          revision_status: "unresolved",
        },
      ],
      suggestions: [],
      fix_tasks: [],
      revised_content: "最终正文内容",
      summary: "质量状态 WARNING",
      content_hash: "hash-123",
    },
    final_article: {
      title: "最终标题",
      content: "最终正文内容",
      word_count: 6,
      gate_status: "PASS",
      evidence_used: ["ev-1"],
      content_hash: "hash-123",
    },
    ...overrides,
  };
}

describe("创作中心：新建生成任务", () => {
  it("选择已采集素材并填写要求后创建 16 阶段生成任务并跳转详情", async () => {
    const calls = stubFetch((url, init) => {
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.pathname === "/api/v1/generation/stages") return jsonResponse(CATALOG);
      if (url.pathname === "/api/v1/sources") {
        return jsonResponse({
          items: [
            {
              id: "src-1",
              url: "https://github.com/demo/repo",
              source_type: "github",
              title: "演示仓库",
              fetch_status: "FETCHED",
            },
          ],
          total: 1,
        });
      }
      if (url.pathname === "/api/v1/generation/jobs" && method === "POST") {
        return jsonResponse({ job: { id: "job-new" }, task_id: "task-new" });
      }
      if (url.pathname === "/api/v1/generation/jobs" && method === "GET") {
        return jsonResponse({ items: [], total: 0 });
      }
      return undefined;
    });

    renderApp(
      <Routes>
        <Route path="/studio" element={<StudioPage />} />
        <Route path="/studio/runs/:runId" element={<RunRoute />} />
      </Routes>,
      "/studio",
    );

    const stepTitles = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(stepTitles.slice(0, 2)).toEqual([
      expect.stringContaining("素材来源"),
      expect.stringContaining("写作定位"),
    ]);
    const sourceTitle = await screen.findByText("演示仓库");
    const sourceLabel = sourceTitle.closest("label");
    expect(sourceLabel).not.toBeNull();
    const checkbox = sourceLabel!.querySelector('input[type="checkbox"]') as HTMLInputElement;
    fireEvent.click(checkbox);

    fireEvent.change(screen.getByLabelText("创作要求"), {
      target: { value: "突出架构设计与取舍" },
    });
    fireEvent.change(screen.getByLabelText("目标读者"), {
      target: { value: "一线后端工程师" },
    });
    fireEvent.change(screen.getByLabelText("发布目的"), {
      target: { value: "帮读者判断是否值得尝试" },
    });
    fireEvent.change(screen.getByLabelText("语气"), {
      target: { value: "专业克制" },
    });

    fireEvent.click(screen.getByRole("button", { name: /创建生成任务/ }));

    await waitFor(() => {
      const post = calls.find(
        (call) => call.method === "POST" && call.path === "/api/v1/generation/jobs",
      );
      expect(post).toBeDefined();
      expect(post!.body).toMatchObject({
        article_type: "project_recommendation",
        platform: "wechat",
        word_mode: "free",
        custom_instruction: "突出架构设计与取舍",
        target_audience: "一线后端工程师",
        content_goal: "帮读者判断是否值得尝试",
        tone: "专业克制",
        author_profile: { enabled: true },
        source_ids: ["src-1"],
      });
    });
    expect(await screen.findByText("RUN_ROUTE:job-new")).toBeInTheDocument();
  });

  it("创作要求标签可点击加入与移除，素材可搜索、全选与按已选过滤", async () => {
    stubFetch((url) => {
      if (url.pathname === "/api/v1/generation/stages") return jsonResponse(CATALOG);
      if (url.pathname === "/api/v1/generation/templates") return jsonResponse({ items: [] });
      if (url.pathname === "/api/v1/generation/jobs") return jsonResponse({ items: [], total: 0 });
      if (url.pathname === "/api/v1/sources") {
        return jsonResponse({
          items: [
            {
              id: "src-1",
              url: "https://github.com/demo/alpha",
              source_type: "github",
              title: "Alpha 项目",
              fetch_status: "FETCHED",
            },
            {
              id: "src-2",
              url: "https://example.com/beta",
              source_type: "blog",
              title: "Beta 文章",
              fetch_status: "FETCHED",
            },
          ],
          total: 2,
        });
      }
      return undefined;
    });

    renderApp(
      <Routes>
        <Route path="/studio" element={<StudioPage />} />
      </Routes>,
      "/studio",
    );

    const chip = screen.getByRole("button", { name: /面向一线后端工程师，开头直接给结论/ });
    fireEvent.click(chip);
    expect(screen.getByLabelText("创作要求")).toHaveValue("面向一线后端工程师，开头直接给结论");
    expect(chip).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(chip);
    expect(screen.getByLabelText("创作要求")).toHaveValue("");
    expect(chip).toHaveAttribute("aria-pressed", "false");

    await screen.findByText("Alpha 项目");
    fireEvent.change(screen.getByLabelText("搜索已采集素材"), {
      target: { value: "beta" },
    });
    expect(screen.queryByText("Alpha 项目")).not.toBeInTheDocument();
    expect(screen.getByText("Beta 文章")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("搜索已采集素材"), {
      target: { value: "" },
    });
    fireEvent.click(screen.getByRole("button", { name: "全选" }));
    expect(screen.getByText("已选 2")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "已选" }));
    expect(screen.getByRole("button", { name: "清空已选" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "清空已选" }));
    expect(screen.getByText("还没有勾选素材")).toBeInTheDocument();
  });

  it("手动素材按 15 字阈值实时反馈就绪状态并控制提交", async () => {
    const calls = stubFetch((url, init) => {
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.pathname === "/api/v1/generation/stages") return jsonResponse(CATALOG);
      if (url.pathname === "/api/v1/generation/templates") return jsonResponse({ items: [] });
      if (url.pathname === "/api/v1/generation/jobs" && method === "GET") {
        return jsonResponse({ items: [], total: 0 });
      }
      if (url.pathname === "/api/v1/generation/jobs" && method === "POST") {
        return jsonResponse({ job: { id: "job-manual" }, task_id: "task-manual" });
      }
      if (url.pathname === "/api/v1/sources") return jsonResponse({ items: [], total: 0 });
      return undefined;
    });

    renderApp(
      <Routes>
        <Route path="/studio" element={<StudioPage />} />
      </Routes>,
      "/studio",
    );

    const submit = screen.getByRole("button", { name: /创建生成任务/ });
    expect(submit).toBeDisabled();
    expect(screen.getByText("还需 15 字")).toBeInTheDocument();

    const textarea = screen.getByLabelText("手动素材正文");
    fireEvent.change(textarea, { target: { value: "太短了" } });
    expect(screen.getByText("还需 12 字")).toBeInTheDocument();
    expect(submit).toBeDisabled();

    const manualText = "这是一段超过十五个字的手动参考资料正文内容用于生成测试";
    fireEvent.change(textarea, { target: { value: manualText } });
    expect(screen.getByText("已就绪")).toBeInTheDocument();
    expect(submit).toBeEnabled();

    fireEvent.click(submit);
    await waitFor(() => {
      const post = calls.find(
        (call) => call.method === "POST" && call.path === "/api/v1/generation/jobs",
      );
      expect(post?.body).toMatchObject({ manual_text: manualText, source_ids: [] });
    });
  });
});

function RunRoute() {
  const { runId = "" } = useParams();
  return <div>RUN_ROUTE:{runId}</div>;
}

function JobRoute() {
  const { runId = "" } = useParams();
  if (runId === "job-1") return <RunDetailPage />;
  return <div>RUN_ROUTE:{runId}</div>;
}

describe("生成任务详情", () => {
  it("展示阶段、调用追踪、校验报告与终稿，并可打开关联文章", async () => {
    const detail = makeJobDetail();
    stubFetch((url) => {
      if (url.pathname === "/api/v1/generation/jobs/job-1") return jsonResponse(detail);
      if (url.pathname === "/api/v1/generation/jobs") {
        return jsonResponse({ items: [detail], total: 1 });
      }
      return undefined;
    });

    renderApp(
      <Routes>
        <Route path="/studio/runs/:runId" element={<RunDetailPage />} />
      </Routes>,
      "/studio/runs/job-1",
    );

    expect(await screen.findByText("16 阶段执行进度")).toBeInTheDocument();
    expect(screen.getAllByText("事实核查").length).toBeGreaterThan(0);

    // 阶段详情默认展示公开调用追踪
    expect(await screen.findByText(/模型调用追踪/)).toBeInTheDocument();
    expect(screen.getAllByText("gen_factual_validation").length).toBeGreaterThan(0);

    // 校验报告
    fireEvent.click(screen.getByRole("button", { name: "校验报告" }));
    expect(await screen.findByText("数字缺少精确来源")).toBeInTheDocument();
    expect(screen.getByText("质量状态 WARNING")).toBeInTheDocument();

    // 终稿
    fireEvent.click(screen.getByRole("button", { name: "终稿" }));
    expect(await screen.findByText("最终标题")).toBeInTheDocument();
    expect(screen.getByText("最终正文内容")).toBeInTheDocument();

    // 打开关联文章链接
    const articleLink = screen.getByRole("link", { name: /打开文章/ });
    expect(articleLink).toHaveAttribute("href", "/articles/art-1");
  });

  it("失败任务可重试（默认从失败阶段）并可重新生产跳转新任务", async () => {
    const failed = makeJobDetail({
      status: "FAILED",
      current_stage: "factual_validation",
      error_code: "model_call_failed",
      error_message: "模型调用失败",
      stages: makeJobDetail().stages.map((stage) =>
        stage.key === "factual_validation"
          ? { ...stage, status: "FAILED", error_code: "model_call_failed" }
          : stage,
      ),
    });
    const calls = stubFetch((url, init) => {
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.pathname === "/api/v1/generation/jobs/job-1" && method === "GET") {
        return jsonResponse(failed);
      }
      if (url.pathname === "/api/v1/generation/jobs" && url.searchParams.get("limit") === "30") {
        return jsonResponse({ items: [failed], total: 1 });
      }
      if (url.pathname === "/api/v1/generation/jobs/job-1/retry" && method === "POST") {
        return jsonResponse({ job: { ...failed, status: "PENDING" }, task_id: "task-r" });
      }
      if (url.pathname === "/api/v1/generation/jobs/job-1/regenerate" && method === "POST") {
        return jsonResponse({ job: { ...failed, id: "job-2", status: "PENDING" }, task_id: "t2" });
      }
      if (url.pathname === "/api/v1/generation/stages") return jsonResponse(CATALOG);
      return undefined;
    });

    renderApp(
      <Routes>
        <Route path="/studio/runs/:runId" element={<JobRoute />} />
      </Routes>,
      "/studio/runs/job-1",
    );

    expect(await screen.findByText("模型调用失败")).toBeInTheDocument();

    // 重试
    fireEvent.click(screen.getByRole("button", { name: /重试/ }));
    const dialog = await screen.findByRole("dialog", { name: "重试生成任务" });
    expect(dialog).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "确认重试" }));
    await waitFor(() => {
      const post = calls.find((c) => c.path === "/api/v1/generation/jobs/job-1/retry");
      expect(post).toBeDefined();
      expect(post!.body).toEqual({ from_stage: "factual_validation" });
    });

    // 重新生产
    fireEvent.click(screen.getByRole("button", { name: /重新生产/ }));
    const regenDialog = await screen.findByRole("dialog", {
      name: /重新生产/,
    });
    expect(regenDialog).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "开始重新生产" }));
    await waitFor(() => {
      const post = calls.find((c) => c.path === "/api/v1/generation/jobs/job-1/regenerate");
      expect(post).toBeDefined();
      expect(post!.body).toMatchObject({
        custom_instruction: "突出架构设计",
        target_words: 1500,
        word_mode: "free",
        article_type: "project_recommendation",
      });
    });
    expect(await screen.findByText(/RUN_ROUTE:job-2/)).toBeInTheDocument();
  });

  it("运行中任务可取消", async () => {
    const running = makeJobDetail({ status: "RUNNING", current_stage: "factual_validation" });
    const calls = stubFetch((url, init) => {
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.pathname === "/api/v1/generation/jobs/job-1" && method === "GET") {
        return jsonResponse(running);
      }
      if (url.pathname === "/api/v1/generation/jobs" && url.searchParams.get("limit") === "30") {
        return jsonResponse({ items: [running], total: 1 });
      }
      if (url.pathname === "/api/v1/generation/jobs/job-1/cancel" && method === "POST") {
        return jsonResponse({ job: { ...running, status: "CANCELLED" } });
      }
      return undefined;
    });

    renderApp(
      <Routes>
        <Route path="/studio/runs/:runId" element={<RunDetailPage />} />
      </Routes>,
      "/studio/runs/job-1",
    );

    fireEvent.click(await screen.findByRole("button", { name: /取消任务/ }));
    await waitFor(() => {
      expect(
        calls.some((c) => c.method === "POST" && c.path === "/api/v1/generation/jobs/job-1/cancel"),
      ).toBe(true);
    });
  });
});

describe("Prompt 管理（gen_* 模板）", () => {
  it("列出模板、加载正文并保存修改", async () => {
    const catalogItem = {
      key: "gen_angle_planning",
      version: "builtin:v1",
      content_hash: "hash-1",
      content: "初始模板正文",
      source: "builtin",
    };
    const calls = stubFetch((url, init) => {
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.pathname === "/api/v1/prompts" && method === "GET") {
        return jsonResponse({ items: [catalogItem] });
      }
      if (url.pathname === "/api/v1/prompts/gen_angle_planning" && method === "GET") {
        return jsonResponse(catalogItem);
      }
      if (url.pathname === "/api/v1/prompts/gen_angle_planning" && method === "PUT") {
        return jsonResponse({
          ...catalogItem,
          version: "db:v2",
          content_hash: "hash-2",
          content: "修改后的模板正文",
          source: "db",
        });
      }
      return undefined;
    });

    renderApp(
      <Routes>
        <Route path="/prompts" element={<PromptsPage />} />
      </Routes>,
      "/prompts",
    );

    const editor = await screen.findByLabelText("gen_angle_planning Prompt 编辑器");
    expect(editor).toHaveValue("初始模板正文");

    fireEvent.change(editor, { target: { value: "修改后的模板正文" } });
    fireEvent.change(screen.getByLabelText("Prompt 保存说明"), {
      target: { value: "优化角度规划提示" },
    });
    fireEvent.click(screen.getByRole("button", { name: /保存/ }));

    await waitFor(() => {
      const put = calls.find(
        (c) => c.method === "PUT" && c.path === "/api/v1/prompts/gen_angle_planning",
      );
      expect(put).toBeDefined();
      expect(put!.body).toEqual({
        content: "修改后的模板正文",
        note: "优化角度规划提示",
      });
    });
    expect(await screen.findByText("已与数据库版本一致")).toBeInTheDocument();
  });
});
