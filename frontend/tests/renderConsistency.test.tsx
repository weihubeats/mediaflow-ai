import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EditorRenderPreviewPanel } from "@/components/editor/RenderPreviewPanel";
import { PublishPage } from "@/pages/PublishPage";
import type { RenderCatalog, RenderPreviewResult } from "@/lib/types";
import { useRenderStore } from "@/stores/render";
import { useUiStore } from "@/stores/ui";

const SAMPLE_MARKDOWN = `## 统一排版样本

正文 **加粗重点** 与 \`inline code\`。

> 引用段落

\`\`\`python
print("hi")
\`\`\`

| 列 | 值 |
| --- | --- |
| A | 1 |

![配图](/files/images/2026/11/demo.png)

- 列表一
- 列表二
`;

const CATALOG: RenderCatalog = {
  default_theme: "default",
  themes: [
    { key: "default", label: "默认", description: "" },
    { key: "clean", label: "清爽", description: "" },
    { key: "serif", label: "衬线", description: "" },
  ],
  platforms: [
    {
      platform: "generic",
      label: "通用文章（完整文档）",
      html_mode: "document",
      supports: {},
      degradations: [],
    },
    {
      platform: "wechat",
      label: "微信公众号",
      html_mode: "inline_html",
      supports: {},
      degradations: [
        "公众号会剥离 class 与自定义 CSS，主题统一降级为内联样式（字体回退为系统字体）",
      ],
    },
    {
      platform: "zhihu",
      label: "知乎",
      html_mode: "inline_html",
      supports: {},
      degradations: ["知乎会覆盖自定义字体与页面背景"],
    },
    {
      platform: "wordpress",
      label: "WordPress",
      html_mode: "semantic_html",
      supports: {},
      degradations: [],
    },
    {
      platform: "x",
      label: "X / Twitter",
      html_mode: "plain_text",
      supports: { headings: false },
      degradations: ["标题层级、表格、代码块、引用样式降级为纯文本"],
    },
  ],
};

interface Call {
  method: string;
  path: string;
  body: Record<string, unknown> | null;
}

function blobText(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(reader.error);
    reader.readAsText(blob);
  });
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function resetPrefs() {
  localStorage.clear();
  useRenderStore.setState({
    theme: null,
    editorPlatform: "generic",
    previewViewport: "desktop",
  });
  useUiStore.setState({ toasts: [] });
}

beforeEach(() => {
  resetPrefs();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function renderWithClient(ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

function buildRenderResult(body: Record<string, unknown>): RenderPreviewResult {
  const platform = String(body.platform ?? "generic");
  const theme = String(body.theme ?? "serif");
  const capability =
    CATALOG.platforms.find((item) => item.platform === platform) ?? CATALOG.platforms[0];
  const html = `<section data-platform="${platform}" data-theme="${theme}"><p>RENDERED_MARKER</p></section>`;
  return {
    platform,
    theme,
    title: String(body.title ?? ""),
    format: platform === "x" ? "plain_text" : `${platform}_html`,
    preview_html: `<!DOCTYPE html><html><body class="mf-theme-${theme} mf-platform-${platform}"><div class="mf-canvas">${html}</div></body></html>`,
    platform_html: platform === "x" ? "" : html,
    text: `纯文本 ${theme}`,
    markdown: String(body.markdown ?? ""),
    capabilities: capability,
    degradations: capability.degradations,
    warnings: [],
    errors: [],
    images: [],
    links: [],
    char_count: 100,
    max_length: null,
    length_unit: "chars",
    theme_source: body.theme ? "explicit" : "author_brand",
  };
}

describe("文章渲染器预览（编辑器实时预览）", () => {
  it("切换主题/平台/窄屏只改渲染配置，不修改文章正文", async () => {
    const calls: Call[] = [];
    const fetchMock = vi.fn(async (input: unknown, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const method = init?.method ?? "GET";
      const body =
        init?.body && typeof init.body === "string"
          ? (JSON.parse(init.body) as Record<string, unknown>)
          : null;
      calls.push({ method, path: url.pathname, body });

      if (url.pathname === "/api/v1/render/catalog") return jsonResponse(CATALOG);
      if (url.pathname === "/api/v1/branding") {
        return jsonResponse({
          default_theme: "serif",
          author_name: "阿伟",
          author_signature: "",
          default_platform: "wechat",
        });
      }
      if (url.pathname === "/api/v1/render/preview" && method === "POST") {
        return jsonResponse(buildRenderResult(body ?? {}));
      }
      return jsonResponse({ code: "not_found", message: `未模拟: ${method} ${url.pathname}` }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithClient(
      <EditorRenderPreviewPanel title="统一测试文章" markdown={SAMPLE_MARKDOWN} />,
    );

    // 初始实时预览来自 /render/preview，主题跟随作者品牌默认（serif）
    await waitFor(() => {
      const frame = screen.getByTestId("render-preview-iframe");
      expect(frame.getAttribute("srcdoc")).toContain('data-theme="serif"');
      expect(frame.getAttribute("srcdoc")).toContain("RENDERED_MARKER");
    });
    expect(screen.getByLabelText("目标平台")).toHaveValue("generic");
    expect(screen.getByLabelText("排版主题")).toHaveValue("");
    const resetButton = screen.getByRole("button", { name: /恢复默认主题/ });
    expect(resetButton).toBeDisabled();

    // 切换主题 → 重新按新主题渲染，正文 Markdown 原样传入
    fireEvent.change(screen.getByLabelText("排版主题"), { target: { value: "clean" } });
    await waitFor(() => {
      const last = calls.filter((c) => c.path === "/api/v1/render/preview").at(-1);
      expect(last?.body?.theme).toBe("clean");
      expect(last?.body?.markdown).toBe(SAMPLE_MARKDOWN);
      expect(screen.getByTestId("render-preview-iframe").getAttribute("srcdoc")).toContain(
        'data-theme="clean"',
      );
    });

    // 切换目标平台 → 公众号内联样式渲染 + 显式降级说明
    fireEvent.change(screen.getByLabelText("目标平台"), { target: { value: "wechat" } });
    await waitFor(() => {
      const last = calls.filter((c) => c.path === "/api/v1/render/preview").at(-1);
      expect(last?.body?.platform).toBe("wechat");
      expect(screen.getByTestId("render-preview-iframe").getAttribute("srcdoc")).toContain(
        'data-platform="wechat"',
      );
    });
    expect(screen.getByTestId("render-preview-degradations")).toHaveTextContent("公众号会剥离 class");

    // 公众号阅读效果：微信 + 375px 窄屏
    fireEvent.click(screen.getByRole("button", { name: "公众号阅读效果" }));
    await waitFor(() => {
      expect(screen.getByTestId("render-preview-device")).toBeInTheDocument();
      expect(screen.getByTestId("render-preview").getAttribute("data-viewport")).toBe("mobile");
    });

    // 切回桌面预览
    fireEvent.click(screen.getByRole("button", { name: "桌面" }));
    await waitFor(() => {
      expect(screen.queryByTestId("render-preview-device")).not.toBeInTheDocument();
      expect(screen.getByTestId("render-preview").getAttribute("data-viewport")).toBe("desktop");
    });

    // 一键恢复默认主题：回到作者品牌默认主题（不带显式 theme）
    fireEvent.click(screen.getByRole("button", { name: /恢复默认主题/ }));
    await waitFor(() => {
      const last = calls.filter((c) => c.path === "/api/v1/render/preview").at(-1);
      expect(last?.body?.theme).toBeUndefined();
      expect(last?.body?.markdown).toBe(SAMPLE_MARKDOWN);
      expect(screen.getByTestId("render-preview-iframe").getAttribute("srcdoc")).toContain(
        'data-theme="serif"',
      );
    });
    expect(screen.getByRole("button", { name: /恢复默认主题/ })).toBeDisabled();

    // 所有渲染请求的正文均与编辑区完全一致，且没有任何文章写操作
    const renderCalls = calls.filter((c) => c.path === "/api/v1/render/preview");
    expect(renderCalls.length).toBeGreaterThan(0);
    expect(renderCalls.every((c) => c.body?.markdown === SAMPLE_MARKDOWN)).toBe(true);
    expect(
      calls.some(
        (c) =>
          c.path.startsWith("/api/v1/articles") &&
          ["POST", "PATCH", "PUT", "DELETE"].includes(c.method),
      ),
    ).toBe(false);
  });
});

describe("编辑器预览全屏放大", () => {
  function installPreviewFetch() {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: unknown, init?: RequestInit) => {
        const url = new URL(String(input), "http://localhost");
        const method = init?.method ?? "GET";
        const body =
          init?.body && typeof init.body === "string"
            ? (JSON.parse(init.body) as Record<string, unknown>)
            : null;
        if (url.pathname === "/api/v1/render/catalog") return jsonResponse(CATALOG);
        if (url.pathname === "/api/v1/branding") {
          return jsonResponse({
            default_theme: "serif",
            author_name: "阿伟",
            author_signature: "",
            default_platform: "wechat",
          });
        }
        if (url.pathname === "/api/v1/render/preview" && method === "POST") {
          return jsonResponse(buildRenderResult(body ?? {}));
        }
        return jsonResponse({ code: "not_found", message: `未模拟: ${method} ${url.pathname}` }, 404);
      }),
    );
  }

  it("放大后铺满全屏、共用同一渲染结果，Esc 退出且不改动正文", async () => {
    installPreviewFetch();
    renderWithClient(
      <EditorRenderPreviewPanel title="放大测试文章" markdown={SAMPLE_MARKDOWN} />,
    );

    await waitFor(() => {
      expect(screen.getByTestId("render-preview-iframe")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("render-preview-expanded")).not.toBeInTheDocument();

    // 放大：portal 全屏层出现，body 滚动被锁定
    fireEvent.click(screen.getByRole("button", { name: "放大预览" }));
    await waitFor(() => {
      expect(screen.getByTestId("render-preview-expanded")).toBeInTheDocument();
    });
    expect(document.body.style.overflow).toBe("hidden");
    const expandedFrame = await screen.findByTestId("render-preview-expanded-frame-iframe");
    expect(expandedFrame.getAttribute("srcdoc")).toContain("RENDERED_MARKER");
    expect(screen.getByTestId("render-preview-expanded-frame-root")).toHaveAttribute(
      "data-render-updating",
      "false",
    );

    // 退出全屏：覆盖层移除、滚动锁恢复
    fireEvent.click(screen.getByRole("button", { name: "退出全屏" }));
    await waitFor(() => {
      expect(screen.queryByTestId("render-preview-expanded")).not.toBeInTheDocument();
    });
    expect(document.body.style.overflow).not.toBe("hidden");

    // Esc 退出
    fireEvent.click(screen.getByRole("button", { name: "放大预览" }));
    await screen.findByTestId("render-preview-expanded");
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => {
      expect(screen.queryByTestId("render-preview-expanded")).not.toBeInTheDocument();
    });

    const renders = vi
      .mocked(fetch)
      .mock.calls.filter((call) => String(call[0]).includes("/api/v1/render/preview"));
    expect(renders.length).toBeGreaterThan(0);
    for (const call of renders) {
      const body = JSON.parse(String(call[1]?.body)) as Record<string, unknown>;
      expect(body.markdown).toBe(SAMPLE_MARKDOWN);
    }
    expect(
      vi
        .mocked(fetch)
        .mock.calls.some(
          (call) =>
            String(call[0]).includes("/api/v1/articles") &&
            ["POST", "PATCH", "PUT", "DELETE"].includes(String(call[1]?.method)),
        ),
    ).toBe(false);
  });
});

describe("发布中心与编辑器共用同一渲染结果", () => {
  const COPY_HTML =
    '<section id="mediaflow-wechat-content" style="font-size:16px"><h2>统一排版样本</h2><p>复制内容标记</p></section>';

  function installPublishFetch(calls: Call[]) {
    const fetchMock = vi.fn(async (input: unknown, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const method = init?.method ?? "GET";
      const body =
        init?.body && typeof init.body === "string"
          ? (JSON.parse(init.body) as Record<string, unknown>)
          : null;
      calls.push({ method, path: url.pathname, body });

      if (url.pathname === "/api/v1/articles" && method === "GET") {
        return jsonResponse({
          items: [
            {
              id: "art-1",
              title: "统一测试文章",
              status: "draft",
              tags: [],
              current_version_no: 1,
              created_at: "2026-12-15T07:00:00Z",
              updated_at: "2026-12-15T08:00:00Z",
              last_version_at: "2026-12-15T08:00:00Z",
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      if (url.pathname === "/api/v1/articles/art-1" && method === "GET") {
        return jsonResponse({
          id: "art-1",
          title: "统一测试文章",
          status: "draft",
          tags: [],
          current_version_no: 1,
          content: SAMPLE_MARKDOWN,
          created_at: "2026-12-15T07:00:00Z",
          updated_at: "2026-12-15T08:00:00Z",
          last_version_at: "2026-12-15T08:00:00Z",
        });
      }
      if (url.pathname === "/api/v1/render/catalog") return jsonResponse(CATALOG);
      if (url.pathname === "/api/v1/publish/providers") {
        return jsonResponse({
          providers: [
            {
              platform: "wechat",
              name: "wechat",
              label: "微信公众号",
              description: "公众号发布",
              implementation: "real_publish",
              mode: "requires_authorization",
              status: "requires_authorization",
              status_label: "需要用户授权",
              reason: "缺少凭证",
              configured: false,
              missing: ["app_id", "app_secret"],
              required_fields: ["app_id", "app_secret"],
              can_publish: false,
              supports_manual_export: true,
              manual_export_formats: [],
              formats: ["wechat_html"],
              limits: {},
              warnings: [],
            },
            {
              platform: "local_markdown",
              name: "local_markdown",
              label: "本地导出",
              description: "本地导出",
              implementation: "manual_export",
              mode: "manual_export_only",
              status: "manual_export_only",
              status_label: "仅支持手动导出",
              reason: "本地导出",
              configured: true,
              missing: [],
              required_fields: [],
              can_publish: false,
              supports_manual_export: true,
              manual_export_formats: ["markdown"],
              formats: ["markdown"],
              limits: {},
              warnings: [],
            },
          ],
          export_formats: [{ key: "markdown", label: "Markdown" }],
        });
      }
      if (url.pathname === "/api/v1/publish/records") return jsonResponse([]);
      if (url.pathname === "/api/v1/publish/requests") return jsonResponse([]);
      if (url.pathname === "/api/v1/publish/preview" && method === "POST") {
        const platform = String(body?.platform ?? "local_markdown");
        const options = (body?.options ?? {}) as Record<string, unknown>;
        const theme = String(options.theme ?? "serif");
        if (platform === "wechat") {
          return jsonResponse({
            article_id: "art-1",
            article_title: "统一测试文章",
            platform: "wechat",
            provider: "微信公众号",
            format: "wechat_html",
            title: "统一测试文章",
            content: COPY_HTML,
            html: COPY_HTML,
            platform_html: COPY_HTML,
            preview_html: `<!DOCTYPE html><html><body class="mf-theme-${theme} mf-platform-wechat"><div class="mf-canvas"><h1 class="mf-title">统一测试文章</h1>${COPY_HTML}</div></body></html>`,
            text: "复制内容标记",
            markdown: SAMPLE_MARKDOWN,
            theme,
            degradations: ["公众号会剥离 class 与自定义 CSS"],
            char_count: 120,
            max_length: 20000,
            length_unit: "chars",
            warnings: [],
            errors: [],
            images: [],
            links: [],
            capability: {
              platform: "wechat",
              label: "微信公众号",
              mode: "requires_authorization",
              can_publish: false,
            },
            publishable: false,
          });
        }
        return jsonResponse({
          article_id: "art-1",
          article_title: "统一测试文章",
          platform: "local_markdown",
          provider: "本地导出",
          format: "markdown",
          title: "统一测试文章",
          content: `# 统一测试文章\n\n${SAMPLE_MARKDOWN}`,
          char_count: 120,
          max_length: null,
          length_unit: "chars",
          warnings: [],
          errors: [],
          images: [],
          links: [],
          capability: {
            platform: "local_markdown",
            label: "本地导出",
            mode: "manual_export_only",
            can_publish: false,
          },
          publishable: false,
        });
      }
      return jsonResponse({ code: "not_found", message: `未模拟: ${method} ${url.pathname}` }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);
  }

  it("发布中心展示统一 preview_html，复制使用平台 HTML 而非展示 DOM", async () => {
    const calls: Call[] = [];
    installPublishFetch(calls);

    const clipboardStore: Record<string, Blob>[] = [];
    class FakeClipboardItem {
      items: Record<string, Blob>;
      constructor(items: Record<string, Blob>) {
        this.items = items;
      }
    }
    vi.stubGlobal("ClipboardItem", FakeClipboardItem);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: {
        write: vi.fn(async (items: FakeClipboardItem[]) => {
          clipboardStore.push(...items.map((item) => item.items));
        }),
        writeText: vi.fn(async () => undefined),
      },
    });

    renderWithClient(<PublishPage />);
    await screen.findByText("发布平台");
    // 等主题目录加载出可选项（主题清单来自统一渲染目录）
    await screen.findByRole("option", { name: "清爽" });

    // 切换排版主题（与编辑器共享 store）→ 发布预览按同一主题重新渲染
    fireEvent.change(screen.getByLabelText("排版主题"), { target: { value: "clean" } });
    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.path === "/api/v1/publish/preview" &&
            (c.body?.options as Record<string, unknown> | undefined)?.theme === "clean",
        ),
      ).toBe(true);
    });

    // 切到微信公众号：预览 iframe 直接展示统一 Renderer 的 preview_html
    fireEvent.click(screen.getByRole("button", { name: /微信公众号/ }));
    await waitFor(() => {
      const frame = screen.getByTestId("publish-preview-iframe");
      const srcdoc = frame.getAttribute("srcdoc") ?? "";
      expect(srcdoc).toContain("mf-theme-clean");
      expect(srcdoc).toContain(COPY_HTML);
    });
    expect(screen.getByTestId("publish-degradations")).toHaveTextContent("公众号会剥离 class");

    // 复制到公众号：写入剪贴板的 HTML 精确等于 Renderer 的 platform_html
    fireEvent.click(screen.getByRole("button", { name: /复制到微信公众号/ }));
    await waitFor(() => expect(clipboardStore.length).toBeGreaterThan(0));
    const htmlBlob = clipboardStore.at(-1)?.["text/html"];
    expect(htmlBlob).toBeTruthy();
    const copiedHtml = await blobText(htmlBlob as Blob);
    expect(copiedHtml).toBe(COPY_HTML);
  });

  it("编辑器选择的主题会传递到发布中心预览", async () => {
    useRenderStore.setState({ theme: "clean" });
    const calls: Call[] = [];
    installPublishFetch(calls);
    renderWithClient(<PublishPage />);
    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.path === "/api/v1/publish/preview" &&
            (c.body?.options as Record<string, unknown> | undefined)?.theme === "clean",
        ),
      ).toBe(true);
    });
  });
});
