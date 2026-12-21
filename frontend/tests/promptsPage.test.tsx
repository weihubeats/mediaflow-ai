import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ToastViewport } from "@/components/ui/ToastViewport";
import { PromptsPage } from "@/pages/PromptsPage";

vi.mock("@/components/prompts/PromptCodeEditor", () => ({
  PromptCodeEditor: ({
    value,
    onChange,
    documentKey,
    ariaLabel,
  }: {
    value: string;
    onChange: (value: string) => void;
    documentKey: string;
    ariaLabel?: string;
  }) => (
    <textarea
      aria-label={ariaLabel ?? "Prompt 模板编辑器"}
      data-document-key={documentKey}
      data-testid="prompt-code-editor"
      value={value}
      onChange={(event) => onChange(event.target.value)}
    />
  ),
}));

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

interface Call {
  method: string;
  path: string;
  body: Record<string, unknown> | null;
}

const CATEGORIES = [
  ["material_understanding", "素材理解", 1],
  ["topic_planning", "选题策划", 2],
  ["outline", "大纲生成", 3],
  ["writing", "正文写作", 4],
  ["style_polish", "风格润色", 5],
  ["deai", "去 AI 味", 6],
  ["quality_review", "质量审查", 7],
  ["quality_revise", "质量修订", 8],
  ["technical_review", "技术审查", 9],
  ["final_validation", "最终校验", 10],
].map(([key, label, order]) => ({
  key,
  label,
  order,
  description: `${label}说明`,
}));

function makeTemplate(overrides: Record<string, unknown> = {}) {
  const content = "[mediaflow-stage:understand]\n理解 {{ title }} 与 {{ content }}";
  return {
    key: "understand",
    name: "素材理解",
    category: "material_understanding",
    category_label: "素材理解",
    description: "阅读素材内容，提炼摘要与关键数据。",
    stages: [
      { stage: "understand", label: "AI 理解素材", kind: "pipeline", detail: "stage_understand" },
    ],
    variables: ["content", "title"],
    chars: content.length,
    lines: 2,
    version: 2,
    content_hash: "dbhash1234567890",
    is_overridden: true,
    content,
    file_chars: content.length + 10,
    file_content: `${content}\n本地新增行`,
    file_hash: "filehash12345678",
    file_content_hash: "filehash12345678",
    file_version: "file@filehash1234",
    file_modified_at: "2026-12-20T10:00:00Z",
    file_exists: true,
    db_version: 2,
    db_content_hash: "dbhash1234567890",
    db_updated_at: "2026-12-20T09:00:00Z",
    active_source: "database",
    active_hash: "dbhash1234567890",
    active_full_hash: "dbhash1234567890abcdef",
    active_version: "understand@dbhash1234:dbv2",
    effective_version: "understand@dbhash1234:dbv2",
    sync_status: "db_overrides_file",
    has_sync_diff: true,
    database_overrides_file: true,
    file_changed_after_db: false,
    last_modified_at: "2026-12-20T09:00:00Z",
    source: "user",
    baseline_hash: "baseline12345678",
    is_user_modified: true,
    synced_at: "",
    template_status: "user_modified_update_available",
    update_available: true,
    auto_update_allowed: false,
    warning: "该模板已被用户修改，自动更新已跳过",
    ...overrides,
  };
}

function installApi() {
  const calls: Call[] = [];
  let template = makeTemplate();
  let versions = [
    {
      version: 2,
      created_at: "2026-12-20T09:00:00Z",
      content: template.content,
      source: "user",
      note: "手动调整",
      content_hash: template.db_content_hash,
      chars: template.content.length,
      is_current: true,
    },
    {
      version: 1,
      created_at: "2026-12-19T09:00:00Z",
      content: "旧版本 {{ title }}",
      source: "system",
      note: "首次初始化",
      content_hash: "oldhash123456789",
      chars: 14,
      is_current: false,
    },
  ];
  const fetchMock = vi.fn(async (input: unknown, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const method = (init?.method ?? "GET").toUpperCase();
    const body =
      typeof init?.body === "string"
        ? (JSON.parse(init.body) as Record<string, unknown>)
        : null;
    calls.push({ method, path: url.pathname + url.search, body });

    if (url.pathname === "/api/v1/prompts" && method === "GET") {
      return jsonResponse({
        templates: [template],
        style_rules: "",
        categories: CATEGORIES,
        summary: {
          templates_total: 1,
          database_overrides_file_keys: ["understand"],
          synced: 0,
          needs_attention: ["understand"],
          by_template_status: { user_modified_update_available: ["understand"] },
          auto_update_candidates: [],
        },
      });
    }
    if (url.pathname === "/api/v1/prompts/understand/sync-status" && method === "GET") {
      return jsonResponse({
        ...template,
        diff: "--- db\n+++ file\n+本地新增行",
        file_content: template.file_content,
        db_content: template.content,
      });
    }
    if (url.pathname === "/api/v1/prompts/understand/versions" && method === "GET") {
      return jsonResponse(versions);
    }
    if (url.pathname === "/api/v1/prompts/validate" && method === "POST") {
      const content = String(body?.content ?? "");
      if (content.includes("{% if broken")) {
        return jsonResponse({
          valid: false,
          error: "模板语法错误: unexpected end of template",
          variables: [],
          lines: 1,
          chars: content.length,
        });
      }
      return jsonResponse({
        valid: true,
        error: "",
        variables: ["content", "title"],
        lines: content.split("\n").length,
        chars: content.length,
      });
    }
    if (url.pathname === "/api/v1/prompts/understand" && method === "PUT") {
      const content = String(body?.content ?? "");
      template = {
        ...template,
        content,
        content_hash: "newdbhash1234567",
        db_content_hash: "newdbhash1234567",
        active_hash: "newdbhash1234567",
        version: template.version + 1,
        db_version: template.version + 1,
        chars: content.length,
      };
      versions = [
        {
          version: template.version,
          created_at: "2026-12-21T09:00:00Z",
          content,
          source: "user",
          note: "",
          content_hash: template.db_content_hash,
          chars: content.length,
          is_current: true,
        },
        ...versions.map((item) => ({ ...item, is_current: false })),
      ];
      return jsonResponse({
        key: "understand",
        version: template.version,
        content_hash: template.db_content_hash,
        changed: true,
      });
    }
    if (url.pathname === "/api/v1/prompts/understand/sync-from-file" && method === "POST") {
      const content = template.file_content;
      template = {
        ...template,
        content,
        content_hash: "syncedhash123456",
        db_content_hash: "syncedhash123456",
        active_hash: "syncedhash123456",
        version: template.version + 1,
        db_version: template.version + 1,
        is_user_modified: false,
        source: "system",
        has_sync_diff: false,
        sync_status: "synced",
        template_status: "synced",
        warning: "",
      };
      versions = [
        {
          version: template.version,
          created_at: "2026-12-21T10:00:00Z",
          content,
          source: "system",
          note: "从本地 .j2 文件同步",
          content_hash: template.db_content_hash,
          chars: content.length,
          is_current: true,
        },
        ...versions.map((item) => ({ ...item, is_current: false })),
      ];
      return jsonResponse({ ...template, changed: true });
    }
    if (
      url.pathname === "/api/v1/prompts/understand/versions/1/restore" &&
      method === "POST"
    ) {
      const target = versions.find((item) => item.version === 1);
      const content = target?.content ?? "旧版本 {{ title }}";
      template = {
        ...template,
        content,
        content_hash: "restoredhash12345",
        db_content_hash: "restoredhash12345",
        active_hash: "restoredhash12345",
        version: template.version + 1,
        db_version: template.version + 1,
        is_user_modified: true,
        source: "user",
      };
      versions = [
        {
          version: template.version,
          created_at: "2026-12-21T11:00:00Z",
          content,
          source: "rollback",
          note: "回滚到 v1",
          content_hash: template.db_content_hash,
          chars: content.length,
          is_current: true,
        },
        ...versions.map((item) => ({ ...item, is_current: false })),
      ];
      return jsonResponse({
        key: "understand",
        version: template.version,
        content_hash: template.db_content_hash,
        changed: true,
        restored_from: 1,
      });
    }
    if (url.pathname === "/api/v1/prompts/sync-system" && method === "POST") {
      return jsonResponse({
        scanned: 1,
        seeded: [],
        auto_updated: [],
        skipped_user_modified: ["understand"],
        skipped_legacy: [],
        skipped_dirty: [],
        unchanged: [],
        file_missing: [],
        errors: [],
      });
    }
    return jsonResponse({ message: `unhandled ${method} ${url.pathname}` }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls };
}

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <PromptsPage />
      <ToastViewport />
    </QueryClientProvider>,
  );
}

describe("Prompt 管理页面", () => {
  it("渲染 10 个分类、模板元数据、变量与调用阶段", async () => {
    installApi();
    renderPage();

    await screen.findByRole("heading", { name: "Prompt 管理" });
    for (const [, label] of CATEGORIES.map((item) => [item.key, item.label])) {
      expect(screen.getAllByText(new RegExp(String(label))).length).toBeGreaterThan(0);
    }
    await waitFor(() => {
      expect(screen.getAllByText("understand").length).toBeGreaterThan(0);
    });
    expect(screen.getAllByText(/DB v2/).length).toBeGreaterThan(0);
    expect(screen.getAllByText("file@filehash1234").length).toBeGreaterThan(0);
    expect(screen.getAllByText("生效:DB").length).toBeGreaterThan(0);
    expect(screen.getAllByText("用户已改").length).toBeGreaterThan(0);
    expect(screen.getAllByText("同步差异").length).toBeGreaterThan(0);
    expect(screen.getByText(/该模板已被用户修改，自动更新已跳过/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /变量与调用/ }));
    expect(screen.getByText("{{ title }}")).toBeInTheDocument();
    expect(screen.getByText("{{ content }}")).toBeInTheDocument();
    expect(screen.getByText(/stage_understand/)).toBeInTheDocument();
    expect(screen.getByText("AI 理解素材")).toBeInTheDocument();
  });

  it("保存前执行 Jinja2 语法校验，非法语法阻止保存", async () => {
    const { calls } = installApi();
    renderPage();
    const editor = await screen.findByLabelText("Prompt 模板编辑器");

    fireEvent.change(editor, { target: { value: "{% if broken %}" } });
    fireEvent.click(screen.getByRole("button", { name: /保存/ }));

    await waitFor(() => {
      expect(screen.getAllByText(/语法校验失败/).length).toBeGreaterThan(0);
    });
    expect(calls.some((call) => call.method === "PUT")).toBe(false);
    expect(calls.some((call) => call.path === "/api/v1/prompts/validate")).toBe(true);
  });

  it("校验通过后保存并反馈新版本", async () => {
    const { calls } = installApi();
    renderPage();
    const editor = await screen.findByLabelText("Prompt 模板编辑器");

    fireEvent.change(editor, {
      target: { value: "新内容 {{ title }} {{ content }}" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^保存$/ }));

    await waitFor(() => {
      expect(screen.getAllByText(/已保存为 v3/).length).toBeGreaterThan(0);
    });
    const validateIndex = calls.findIndex(
      (call) => call.path === "/api/v1/prompts/validate",
    );
    const putIndex = calls.findIndex(
      (call) => call.method === "PUT" && call.path === "/api/v1/prompts/understand",
    );
    expect(validateIndex).toBeGreaterThanOrEqual(0);
    expect(putIndex).toBeGreaterThan(validateIndex);
    expect(calls[putIndex].body?.content).toBe("新内容 {{ title }} {{ content }}");
  });

  it("展示数据库与本地文件 Diff，并可同步本地文件到数据库", async () => {
    const { calls } = installApi();
    renderPage();
    await screen.findByLabelText("Prompt 模板编辑器");

    fireEvent.click(screen.getByRole("tab", { name: /本地文件 Diff/ }));
    await waitFor(() => {
      expect(screen.getAllByText(/本地新增行/).length).toBeGreaterThan(0);
    });
    fireEvent.click(screen.getByRole("button", { name: /同步本地文件到数据库/ }));
    fireEvent.click(screen.getByRole("button", { name: "确认同步" }));

    await waitFor(() => {
      expect(screen.getAllByText(/已从本地文件同步为 v3/).length).toBeGreaterThan(0);
    });
    expect(
      calls.some(
        (call) =>
          call.method === "POST" &&
          call.path === "/api/v1/prompts/understand/sync-from-file",
      ),
    ).toBe(true);
  });

  it("查看历史版本来源、版本 Diff 并回滚到指定版本", async () => {
    const { calls } = installApi();
    renderPage();
    await screen.findByLabelText("Prompt 模板编辑器");

    fireEvent.click(screen.getByRole("tab", { name: /历史版本/ }));
    await waitFor(() => {
      expect(screen.getAllByText("用户修改").length).toBeGreaterThan(0);
    });
    expect(screen.getAllByText("系统模板").length).toBeGreaterThan(0);
    expect(screen.getByText(/旧版本 \{\{ title \}\}/)).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "基准版本" })).toBeInTheDocument();

    const restoreButtons = screen.getAllByRole("button", { name: /回滚到此版本/ });
    const enabled = restoreButtons.find((button) => !(button as HTMLButtonElement).disabled);
    expect(enabled).toBeTruthy();
    fireEvent.click(enabled!);
    fireEvent.click(screen.getByRole("button", { name: "确认回滚" }));

    await waitFor(() => {
      expect(screen.getAllByText(/已回滚到 v1/).length).toBeGreaterThan(0);
    });
    expect(
      calls.some(
        (call) =>
          call.method === "POST" &&
          call.path === "/api/v1/prompts/understand/versions/1/restore",
      ),
    ).toBe(true);
  });
});
