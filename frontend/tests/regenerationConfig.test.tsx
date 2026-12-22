import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { RegenerateRunDialog } from "@/components/generation/RegenerateRunDialog";
import type { ArticleTypeCatalogItem, GenerationJobDetail } from "@/lib/types";

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function makeJob(): GenerationJobDetail {
  return {
    id: "job-1",
    article_id: "art-1",
    task_id: "task-1",
    status: "SUCCEEDED",
    current_stage: "publishing",
    article_type: "deep_analysis",
    platform: "wechat",
    target_words: 3000,
    target_audience: "架构师",
    content_goal: "分析实现机制",
    tone: "专业",
    source_ids: [],
    config: {
      article_type: "deep_analysis",
      platform: "wechat",
      target_words: 3000,
      target_audience: "架构师",
      content_goal: "分析实现机制",
      tone: "专业",
      author_profile: {
        enabled: true,
        tone: "专业",
        colloquial_level: "低",
        paragraph_habit: "长段落",
        title_habit: "信息型标题",
        opinion_expression: "先证据后判断",
      },
      model: "",
      model_parameters: { max_tokens: 8192, temperature: 0.4, disable_thinking: false },
      manual_text: "原始素材内容",
    },
    custom_instruction: "沿源码深入分析",
    model: "mock-model",
    provider_name: "mock",
    total_input_tokens: 0,
    total_output_tokens: 0,
    total_duration_ms: 0,
    retry_count: 0,
    error_code: "",
    error_message: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    artifacts: {},
    stage_runs: [],
    stages: [],
    validation: null,
    final_article: null,
  };
}

const ARTICLE_TYPES: ArticleTypeCatalogItem[] = [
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
  {
    key: "deep_analysis",
    label: "深度分析",
    description: "",
    writing_goal: "",
    target_reader: "",
    core_content: [],
    recommended_structure: [],
    required_sections: [],
    forbidden_content: [],
    recommended_words: 3000,
    word_range: [1800, 6000],
    quality_criteria: [],
  },
];

const BUILTIN_TEMPLATES = {
  items: [
    {
      id: "builtin-wechat-project-recommendation",
      name: "微信公众号项目推荐",
      description: "1500 字项目推荐",
      builtin: true,
      config: {
        article_type: "project_recommendation",
        platform: "wechat",
        target_words: 1500,
        target_audience: "想快速判断项目价值的开发者",
        content_goal: "给出明确推荐结论",
        tone: "自然口语",
        custom_instruction: "场景化开头",
        author_profile: {
          enabled: true,
          colloquial_level: "高：像资深开发者面对面讲解",
          paragraph_habit: "短段落：每段 1-2 句",
          title_habit: "场景型标题",
          opinion_expression: "明确给出推荐结论",
        },
      },
    },
  ],
  templates: [],
  builtin: [],
  custom: [],
  total: 1,
};

function renderDialog(onCreated = vi.fn()) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <RegenerateRunDialog
        open
        onClose={vi.fn()}
        job={makeJob()}
        articleTypes={ARTICLE_TYPES}
        onCreated={onCreated}
      />
    </QueryClientProvider>,
  );
  return onCreated;
}

describe("重新生产配置体验", () => {
  it("可从按原配置切换到重新配置任务，选择模板并展示差异与预检后提交新配置", async () => {
    const calls: Array<{ method: string; path: string; body: unknown }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: unknown, init?: RequestInit) => {
        const url = new URL(String(input), "http://localhost");
        const method = (init?.method ?? "GET").toUpperCase();
        let body: unknown;
        if (typeof init?.body === "string" && init.body) {
          try {
            body = JSON.parse(init.body);
          } catch {
            body = init.body;
          }
        }
        calls.push({ method, path: url.pathname, body });
        if (url.pathname === "/api/v1/generation/templates" && method === "GET") {
          return jsonResponse(BUILTIN_TEMPLATES);
        }
        if (url.pathname === "/api/v1/settings" && method === "GET") {
          return jsonResponse({
            ai: {
              active_provider_id: "mock",
              providers: [
                {
                  id: "mock",
                  name: "Mock",
                  kind: "openai",
                  api_key: "",
                  base_url: "",
                  model: "mock-model",
                  models: ["mock-model", "gpt-4o-mini"],
                },
              ],
            },
          });
        }
        if (
          url.pathname === "/api/v1/generation/jobs/job-1/regenerate/preview" &&
          method === "POST"
        ) {
          const payload = (body ?? {}) as Record<string, unknown>;
          return jsonResponse({
            job_id: "job-1",
            source_job_id: "job-1",
            mode: payload.mode,
            old_config: { article_type: "deep_analysis", target_words: 3000 },
            new_config: payload,
            effective_config: payload,
            diff: {
              changed_fields: [
                {
                  key: "article_type",
                  label: "文章类型",
                  old: "deep_analysis",
                  new: "project_recommendation",
                  old_summary: "deep_analysis",
                  new_summary: "project_recommendation",
                },
                {
                  key: "target_words",
                  label: "目标字数",
                  old: 3000,
                  new: 1500,
                  old_summary: "3000 字",
                  new_summary: "1500 字",
                },
              ],
              changed_keys: ["article_type", "target_words"],
              structure_changed: true,
              style_changed: true,
              is_simple_polish: false,
              impact_level: "high",
              summary: "共 2 项创作配置发生变化",
              message: "这次重新生成将改变文章结构和表达方式，不是简单润色。",
            },
            preflight: {
              ok: true,
              checks: [],
              warnings: [
                {
                  key: "platform_type_fit",
                  label: "文章类型与目标平台",
                  severity: "warning",
                  message: "测试预警信息",
                  suggestion: "测试建议",
                },
              ],
              suggestions: ["测试建议"],
              conflicts: [],
            },
            template: BUILTIN_TEMPLATES.items[0],
            config_snapshot: {},
          });
        }
        if (
          url.pathname === "/api/v1/generation/jobs/job-1/regenerate" &&
          method === "POST"
        ) {
          return jsonResponse({ job: { id: "job-2" }, task_id: "t2" });
        }
        return jsonResponse({ detail: "unhandled" }, 404);
      }),
    );

    const onCreated = renderDialog();
    expect(
      await screen.findByRole("radio", { name: /重新配置创作任务/ }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: /重新配置创作任务/ }));

    await waitFor(() => {
      expect(screen.getByLabelText("创作模板")).toHaveValue("");
    });
    fireEvent.change(screen.getByLabelText("创作模板"), {
      target: { value: "builtin-wechat-project-recommendation" },
    });

    expect(screen.getByLabelText("重新生产文章类型")).toHaveValue("project_recommendation");
    expect(screen.getByLabelText("重新生产目标字数")).toHaveValue(1500);
    expect(screen.getByLabelText("口语化程度")).toHaveValue("高：像资深开发者面对面讲解");

    expect(await screen.findByText(/不是简单润色/)).toBeInTheDocument();
    expect(await screen.findByText(/测试预警信息/)).toBeInTheDocument();
    expect(screen.getByText(/建议：测试建议/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "开始重新生产" }));
    await waitFor(() => {
      const post = calls.find(
        (call) =>
          call.method === "POST" &&
          call.path === "/api/v1/generation/jobs/job-1/regenerate",
      );
      expect(post).toBeDefined();
      expect(post!.body).toMatchObject({
        mode: "reconfigure",
        template_id: "builtin-wechat-project-recommendation",
        article_type: "project_recommendation",
        platform: "wechat",
        target_words: 1500,
        author_profile: {
          enabled: true,
          colloquial_level: "高：像资深开发者面对面讲解",
        },
        model_parameters: { max_tokens: 8192, temperature: 0.4, disable_thinking: false },
      });
    });
    await waitFor(() => expect(onCreated).toHaveBeenCalledWith("job-2"));
  });

  it("可把当前重新配置保存为创作模板", async () => {
    const calls: Array<{ method: string; path: string; body: unknown }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: unknown, init?: RequestInit) => {
        const url = new URL(String(input), "http://localhost");
        const method = (init?.method ?? "GET").toUpperCase();
        let body: unknown;
        if (typeof init?.body === "string" && init.body) {
          try {
            body = JSON.parse(init.body);
          } catch {
            body = init.body;
          }
        }
        calls.push({ method, path: url.pathname, body });
        if (url.pathname === "/api/v1/generation/templates" && method === "GET") {
          return jsonResponse(BUILTIN_TEMPLATES);
        }
        if (url.pathname === "/api/v1/settings" && method === "GET") {
          return jsonResponse({ ai: { active_provider_id: "mock", providers: [] } });
        }
        if (url.pathname === "/api/v1/generation/templates" && method === "POST") {
          return jsonResponse({
            template: {
              id: "custom-1",
              name: "我的模板",
              description: "",
              builtin: false,
              config: (body as { config?: unknown })?.config ?? {},
            },
          });
        }
        if (url.pathname.endsWith("/regenerate/preview") && method === "POST") {
          return jsonResponse({
            job_id: "job-1",
            source_job_id: "job-1",
            mode: "reconfigure",
            old_config: {},
            new_config: {},
            effective_config: {},
            diff: {
              changed_fields: [],
              changed_keys: [],
              structure_changed: false,
              style_changed: false,
              is_simple_polish: true,
              impact_level: "low",
              summary: "未检测到配置差异",
              message: "沿用原有配置",
            },
            preflight: {
              ok: true,
              checks: [],
              warnings: [],
              suggestions: [],
              conflicts: [],
            },
            template: null,
            config_snapshot: {},
          });
        }
        return jsonResponse({ detail: "unhandled" }, 404);
      }),
    );

    renderDialog();
    fireEvent.click(await screen.findByRole("radio", { name: /重新配置创作任务/ }));
    fireEvent.change(screen.getByLabelText("模板名称"), {
      target: { value: "我的模板" },
    });
    fireEvent.click(screen.getByRole("button", { name: "保存当前配置为模板" }));
    await waitFor(() => {
      const post = calls.find(
        (call) => call.method === "POST" && call.path === "/api/v1/generation/templates",
      );
      expect(post).toBeDefined();
      expect(post!.body).toMatchObject({
        name: "我的模板",
        config: {
          article_type: "deep_analysis",
          target_words: 3000,
          platform: "wechat",
        },
      });
    });
  });
});
