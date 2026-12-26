import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PublishPage } from "@/pages/PublishPage";
import { SettingsPage } from "@/pages/SettingsPage";
import type {
  ExportRecordItem,
  PublishProviderCapability,
  PublishProvidersResponse,
} from "@/lib/types";
import { useUiStore } from "@/stores/ui";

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

function makeCap(
  platform: string,
  label: string,
  mode: PublishProviderCapability["mode"],
  extra: Partial<PublishProviderCapability> = {},
): PublishProviderCapability {
  const statusLabel =
    mode === "real_publish"
      ? "已实现真实发布"
      : mode === "requires_authorization"
        ? "需要用户授权"
        : mode === "unsupported"
          ? "当前平台 API 不支持"
          : "仅支持手动导出";
  return {
    platform,
    name: platform,
    label,
    description: `${label} 描述`,
    implementation:
      mode === "manual_export_only"
        ? "manual_export"
        : mode === "unsupported"
          ? "unsupported"
          : "real_publish",
    mode,
    status: mode,
    status_label: statusLabel,
    reason:
      mode === "requires_authorization"
        ? "缺少配置：app_id、app_secret"
        : mode === "real_publish"
          ? "授权配置完整，可调用平台官方 API 发布"
          : mode === "unsupported"
            ? "当前平台 API 不支持：未开放直接发布 API，请导出后手动发布"
            : "本地导出已实现，文件保存到 exports 目录",
    configured: mode === "real_publish" || mode === "manual_export_only" || mode === "unsupported",
    missing: mode === "requires_authorization" ? ["app_id", "app_secret"] : [],
    required_fields: mode === "requires_authorization" ? ["app_id", "app_secret"] : [],
    can_publish: mode === "real_publish",
    supports_manual_export: true,
    manual_export_formats: ["markdown", "zip", "html", "txt", "pdf", "docx"],
    formats: ["manual_text"],
    limits: {},
    warnings: [],
    ...extra,
  };
}

const CAPS: PublishProviderCapability[] = [
  makeCap("local_markdown", "本地导出", "manual_export_only"),
  makeCap("wechat", "微信公众号", "requires_authorization"),
  makeCap("twitter", "X / Twitter", "real_publish"),
  makeCap("wordpress", "WordPress", "requires_authorization"),
  makeCap("zhihu", "知乎", "unsupported"),
  makeCap("xiaohongshu", "小红书", "unsupported"),
];

const PROVIDERS: PublishProvidersResponse = {
  providers: CAPS,
  export_formats: [
    { key: "markdown", label: "Markdown" },
    { key: "zip", label: "Markdown + 图片 ZIP" },
    { key: "html", label: "HTML" },
    { key: "txt", label: "TXT" },
    { key: "pdf", label: "PDF" },
    { key: "docx", label: "DOCX" },
  ],
};

const RECORDS: ExportRecordItem[] = [
  {
    id: "rec-1",
    article_id: "art-1",
    version_no: 2,
    title: "发布中心测试文章",
    provider: "local_markdown",
    platform: "markdown",
    format: "markdown",
    status: "SUCCESS",
    location: "exports/2026-12-15/test/article.md",
    url: "/files/exports/2026-12-15/test/article.md",
    target_url: "",
    error_message: null,
    images_copied: 1,
    word_count: 120,
    created_at: "2026-12-15T08:00:00Z",
  },
  {
    id: "rec-2",
    article_id: "art-1",
    version_no: 2,
    title: "发布中心测试文章",
    provider: "wechat",
    platform: "wechat",
    format: "wechat_html",
    status: "FAILED",
    location: "",
    url: "",
    target_url: "",
    error_message: "微信公众号发布失败：invalid credential ***",
    images_copied: 0,
    word_count: 120,
    created_at: "2026-12-15T08:05:00Z",
  },
];

interface Call {
  method: string;
  path: string;
  body: Record<string, unknown> | null;
}

function buildPreview(platform: string, format: string) {
  const cap = CAPS.find((item) => item.platform === platform) ?? CAPS[0];
  const base = {
    article_id: "art-1",
    article_title: "发布中心测试文章",
    platform,
    provider: cap.label,
    title: "发布中心测试文章",
    content: "## 标题\n\n正文内容",
    char_count: 12,
    max_length: null as number | null,
    length_unit: "chars",
    warnings: [] as string[],
    errors: [] as string[],
    images: [] as string[],
    links: [],
    capability: cap,
    publishable: false,
  };
  if (platform === "local_markdown") {
    if (format === "html") {
      return {
        ...base,
        format: "markdown",
        html: "<!DOCTYPE html><html><body><h1>HTML 导出预览</h1></body></html>",
        text: "本地导出文本",
        export_format_label: "html",
      };
    }
    if (format === "txt") {
      return {
        ...base,
        content: "本地 TXT 导出文本",
        export_format_label: "txt",
      };
    }
    return {
      ...base,
      format: "markdown",
      content: "# 发布中心测试文章\n\n## 标题\n\n正文内容",
      export_format_label: format,
    };
  }
  if (platform === "wechat") {
    const wxHtml =
      '<section id="mediaflow-wechat-content" style="font-size:16px"><h2 style="font-size:19px">公众号小标题</h2><p style="line-height:1.9">公众号转换正文</p></section>';
    return {
      ...base,
      format: "wechat_html",
      content: wxHtml,
      html: wxHtml,
      platform_html: wxHtml,
      preview_html: `<!DOCTYPE html><html><body class="mf-theme-default mf-platform-wechat"><div class="mf-canvas"><h1 class="mf-title">发布中心测试文章</h1>${wxHtml}</div></body></html>`,
      text: "公众号转换正文",
      theme: "default",
      degradations: ["公众号会剥离 class 与自定义 CSS，主题统一降级为内联样式（字体回退为系统字体）"],
      char_count: 400,
      max_length: 20000,
      title_max_length: 64,
      warnings: ["存在本地图片：发布时将依次上传到微信素材接口并替换链接"],
      publishable: false,
    };
  }
  if (platform === "twitter") {
    return {
      ...base,
      format: "plain_text",
      content: "X 发布测试 纯文本",
      char_count: 24,
      max_length: 280,
      length_unit: "weighted",
      warnings: ["X 发布当前仅发送文本，图片请在客户端补充或使用媒体上传"],
      publishable: true,
    };
  }
  if (platform === "wordpress") {
    const wpHtml = '<div class="mf-wp mf-theme-default"><figure class="wp-block-image"><img src="https://blog.example.com/x.png" alt="配图"></figure></div>';
    return {
      ...base,
      format: "wordpress_html",
      html: wpHtml,
      platform_html: wpHtml,
      preview_html: `<!DOCTYPE html><html><body class="mf-theme-default mf-platform-wordpress"><div class="mf-canvas">${wpHtml}</div></body></html>`,
      content: wpHtml,
      text: "WordPress 正文",
      theme: "default",
      degradations: ["发布只发送语义化 class，主题样式由站点主题决定"],
      publishable: false,
    };
  }
  return {
    ...base,
    format: "manual_text",
    content: "知乎手动导出文本",
    text: "知乎手动导出文本",
    preview_html:
      '<!DOCTYPE html><html><body class="mf-theme-default mf-platform-zhihu"><div class="mf-canvas">知乎手动导出文本</div></body></html>',
    theme: "default",
    warnings: ["当前平台未开放直接发布 API，仅支持导出后手动发布"],
  };
}

function installPublishFetch(calls: Call[]) {
  const fetchMock = vi.fn(async (input: unknown, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const method = init?.method ?? "GET";
    const body =
      init?.body && typeof init.body === "string" ? JSON.parse(init.body) : null;
    calls.push({ method, path: url.pathname + url.search, body });

    if (url.pathname === "/api/v1/articles" && method === "GET") {
      return jsonResponse({
        items: [
          {
            id: "art-1",
            title: "发布中心测试文章",
            status: "draft",
            tags: [],
            current_version_no: 2,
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
        title: "发布中心测试文章",
        status: "draft",
        tags: [],
        current_version_no: 2,
        content: "## 标题\n\n正文内容",
        created_at: "2026-12-15T07:00:00Z",
        updated_at: "2026-12-15T08:00:00Z",
        last_version_at: "2026-12-15T08:00:00Z",
      });
    }
    if (url.pathname === "/api/v1/articles/art-1" && method === "PATCH") {
      return jsonResponse({
        id: "art-1",
        title: "发布中心测试文章",
        status: String(body?.status ?? "draft"),
        tags: [],
        current_version_no: 2,
        content: "## 标题\n\n正文内容",
      });
    }
    if (url.pathname === "/api/v1/publish/providers") {
      return jsonResponse(PROVIDERS);
    }
    if (url.pathname === "/api/v1/publish/records") {
      return jsonResponse(RECORDS);
    }
    if (url.pathname === "/api/v1/publish/preview" && method === "POST") {
      return jsonResponse(
        buildPreview(String(body?.platform ?? "local_markdown"), String(body?.format ?? "")),
      );
    }
    if (url.pathname === "/api/v1/publish/export" && method === "POST") {
      const fmt = String(body?.format ?? "markdown");
      return jsonResponse({
        id: "rec-new",
        article_id: "art-1",
        version_no: 2,
        title: "发布中心测试文章",
        provider: "local_markdown",
        platform: fmt,
        format: fmt,
        status: "SUCCESS",
        location: `exports/2026-12-15/test/article.${fmt === "markdown" ? "md" : fmt}`,
        url: `/files/exports/2026-12-15/test/article.${fmt === "markdown" ? "md" : fmt}`,
        target_url: "",
        error_message: null,
        images_copied: 1,
        word_count: 120,
        created_at: "2026-12-15T09:00:00Z",
        size_bytes: 2048,
        format_label: fmt,
      });
    }
    if (url.pathname === "/api/v1/publish/platform/twitter" && method === "POST") {
      return jsonResponse({
        id: "rec-tw",
        article_id: "art-1",
        version_no: 2,
        title: "发布中心测试文章",
        provider: "twitter",
        platform: "twitter",
        format: "plain_text",
        status: "SUCCESS",
        location: "",
        url: "https://x.com/i/web/status/123",
        target_url: "https://x.com/i/web/status/123",
        error_message: null,
        images_copied: 0,
        word_count: 120,
        created_at: "2026-12-15T09:10:00Z",
        message: "推文已发布",
        meta: { tweet_id: "123", weighted_length: 24 },
      });
    }
    return jsonResponse({ code: "not_found", message: `未模拟的请求: ${method} ${url.pathname}` }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderPage(ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("PublishPage（Prompt 07 发布中心）", () => {
  it("展示六种导出格式、四种平台能力状态与发布历史记录", async () => {
    const calls: Call[] = [];
    installPublishFetch(calls);
    renderPage(<PublishPage />);

    expect(await screen.findByText("发布与导出历史（2）")).toBeInTheDocument();

    const formatSelect = screen.getByLabelText("选择导出格式");
    const optionTexts = Array.from(formatSelect.querySelectorAll("option")).map(
      (opt) => opt.textContent,
    );
    expect(optionTexts).toEqual([
      "Markdown",
      "Markdown + 图片 ZIP",
      "HTML",
      "TXT",
      "PDF",
      "DOCX",
    ]);

    // 平台能力区分
    expect(screen.getAllByText("仅支持手动导出").length).toBeGreaterThan(0);
    expect(screen.getByText("已实现真实发布")).toBeInTheDocument();
    expect(screen.getAllByText("需要用户授权").length).toBeGreaterThan(0);
    expect(screen.getAllByText("当前平台 API 不支持").length).toBeGreaterThan(0);
    expect(screen.getByText(/本地导出已实现，文件保存到 exports 目录/)).toBeInTheDocument();

    // 历史记录：成功记录可下载、失败记录展示脱敏后的错误
    expect(screen.getByText("下载 .md")).toBeInTheDocument();
    expect(screen.getByText("微信公众号发布失败：invalid credential ***")).toBeInTheDocument();
    expect(screen.getByText("失败")).toBeInTheDocument();

    // 默认本地导出平台预览（Markdown）
    await waitFor(() => {
      expect(screen.getByText(/# 发布中心测试文章/)).toBeInTheDocument();
    });
    expect(calls.some((c) => c.path === "/api/v1/publish/preview")).toBe(true);
  });

  it("切换平台展示能力与预览，真实发布调用平台接口并刷新历史", async () => {
    const calls: Call[] = [];
    installPublishFetch(calls);
    renderPage(<PublishPage />);
    await screen.findByText("发布与导出历史（2）");

    // 切换到已授权的 X / Twitter
    fireEvent.click(screen.getByRole("button", { name: /X \/ Twitter/ }));
    await waitFor(() => {
      expect(screen.getByText("X 发布测试 纯文本")).toBeInTheDocument();
    });
    const publishButton = screen.getByRole("button", { name: /发布到 X \/ Twitter/ });
    expect(publishButton).toBeEnabled();
    expect(screen.getByText(/加权长度 24\/280/)).toBeInTheDocument();
    expect(screen.getByText(/X 发布当前仅发送文本/)).toBeInTheDocument();

    const recordsCallsBefore = calls.filter((c) => c.path.startsWith("/api/v1/publish/records")).length;
    fireEvent.click(publishButton);
    await waitFor(() => {
      expect(
        calls.some(
          (c) => c.method === "POST" && c.path === "/api/v1/publish/platform/twitter",
        ),
      ).toBe(true);
    });
    const publishCall = calls.find(
      (c) => c.method === "POST" && c.path === "/api/v1/publish/platform/twitter",
    );
    expect(publishCall?.body).toMatchObject({
      article_id: "art-1",
      mark_published: true,
    });
    await waitFor(() => {
      const toasts = useUiStore.getState().toasts;
      expect(toasts.some((t) => t.title.includes("X / Twitter 发布成功"))).toBe(true);
    });
    await waitFor(() => {
      const after = calls.filter((c) => c.path.startsWith("/api/v1/publish/records")).length;
      expect(after).toBeGreaterThan(recordsCallsBefore);
    });

    // 微信公众号未授权：展示缺少凭证且发布按钮禁用，预览为统一 Renderer 的预览文档（iframe）
    fireEvent.click(screen.getByRole("button", { name: /微信公众号/ }));
    await waitFor(() => {
      const frame = screen.getByTestId("publish-preview-iframe");
      expect(frame.getAttribute("srcdoc")).toContain("公众号小标题");
      expect(frame.getAttribute("srcdoc")).toContain("公众号转换正文");
    });
    expect(screen.getByTestId("publish-degradations")).toHaveTextContent("公众号会剥离 class");
    expect(screen.getByText(/存在本地图片/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "需要用户授权" })).toBeDisabled();
    expect(screen.getByRole("link", { name: "前往设置授权" })).toHaveAttribute("href", "/settings");
    const wxPreview = calls.filter(
      (c) => c.path === "/api/v1/publish/preview" && c.body?.platform === "wechat",
    );
    expect(wxPreview.length).toBeGreaterThan(0);

    // 知乎：API 不支持直接发布
    fireEvent.click(screen.getByRole("button", { name: /知乎/ }));
    await waitFor(() => {
      const frame = screen.getByTestId("publish-preview-iframe");
      expect(frame.getAttribute("srcdoc")).toContain("知乎手动导出文本");
    });
    expect(
      screen.getByRole("button", { name: "当前平台 API 不支持" }),
    ).toBeDisabled();
    expect(screen.getByText(/请使用本地导出后手动发布/)).toBeInTheDocument();
  });

  it("按所选格式导出并携带 mark_published，提示导出结果", async () => {
    const calls: Call[] = [];
    installPublishFetch(calls);
    renderPage(<PublishPage />);
    await screen.findByText("发布与导出历史（2）");

    const formatSelect = screen.getByLabelText("选择导出格式");
    fireEvent.change(formatSelect, { target: { value: "pdf" } });
    await waitFor(() => {
      expect(
        calls.some((c) => c.body?.platform === "local_markdown" && c.body?.format === "pdf"),
      ).toBe(true);
    });

    const exportButtons = screen.getAllByRole("button", { name: /导出 PDF/ });
    fireEvent.click(exportButtons[0]);
    await waitFor(() => {
      expect(
        calls.some(
          (c) => c.method === "POST" && c.path === "/api/v1/publish/export",
        ),
      ).toBe(true);
    });
    const exportCall = calls.find(
      (c) => c.method === "POST" && c.path === "/api/v1/publish/export",
    );
    expect(exportCall?.body).toEqual({
      article_id: "art-1",
      format: "pdf",
      mark_published: true,
    });
    await waitFor(() => {
      const toasts = useUiStore.getState().toasts;
      expect(toasts.some((t) => t.title.includes("已导出 pdf 文件"))).toBe(true);
    });
    // PDF 预览请求带 format=pdf
    expect(
      calls.some(
        (c) =>
          c.path === "/api/v1/publish/preview" &&
          c.body?.platform === "local_markdown" &&
          c.body?.format === "pdf",
      ),
    ).toBe(true);
  });
});

describe("SettingsPage 发布平台凭证", () => {
  it("展示三个平台凭证配置并保存到 /settings/publish", async () => {
    const calls: Call[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: unknown, init?: RequestInit) => {
        const url = new URL(String(input), "http://localhost");
        const method = init?.method ?? "GET";
        const body =
          init?.body && typeof init.body === "string" ? JSON.parse(init.body) : null;
        calls.push({ method, path: url.pathname + url.search, body });

        if (url.pathname === "/api/v1/settings") {
          return jsonResponse({
            ai: {
              provider: "mock",
              timeout_seconds: 60,
              openai: { api_key: "", model: "", base_url: "" },
              anthropic: { api_key: "", model: "", base_url: "" },
              openai_compatible: { api_key: "", model: "", base_url: "" },
            },
            trending: {
              enabled: false,
              sources: [],
              max_per_source: 10,
              schedule_interval_minutes: 0,
              rss_feeds: [],
              custom_rss_feeds: [],
            },
            backup: { interval_hours: 24, retention: 10 },
            github: {},
            reader: { enabled: true, base_url: "https://r.jina.ai", api_key: "" },
            twitter: { bearer_token: "", extract_base_url: "" },
            publish: {
              wechat: {
                app_id: "wx-app-1",
                app_secret: "****abcd",
                thumb_media_id: "",
                author: "作者",
                publish_mode: "publish",
              },
              twitter: {
                consumer_key: "",
                consumer_secret: "",
                access_token: "",
                access_token_secret: "",
              },
              wordpress: {
                base_url: "https://blog.example.com",
                username: "editor",
                application_password: "****wp",
                default_status: "draft",
              },
            },
          });
        }
        if (url.pathname === "/api/v1/ai/providers") {
          return jsonResponse({
            providers: [
              {
                name: "mock",
                label: "Mock",
                requires_key: false,
                requires_base_url: false,
                default_model: "mock",
              },
            ],
            modes: ["mock"],
          });
        }
        if (url.pathname === "/api/v1/trending/sources") {
          return jsonResponse([]);
        }
        if (url.pathname === "/api/v1/system/info") {
          return jsonResponse({
            version: "1.0.0",
            data_home: "/tmp/mediaflow",
            dirs: {},
            database_size_bytes: 1024,
            storage: { files: 0, bytes: 0 },
            counts: { articles: 0, assets: 0, topics: 0 },
            tasks_by_status: {},
            worker: { running: 0, concurrency: 2 },
            host: "127.0.0.1",
            port: 8200,
          });
        }
        if (url.pathname === "/api/v1/system/backups") {
          return jsonResponse([]);
        }
        if (url.pathname === "/api/v1/settings/publish" && method === "PUT") {
          return jsonResponse({ ok: true });
        }
        return jsonResponse({ code: "not_found", message: `未模拟: ${url.pathname}` }, 404);
      }),
    );

    renderPage(<SettingsPage />);
    fireEvent.click(await screen.findByRole("button", { name: "发布平台凭证" }));
    expect(await screen.findByText("发布平台凭证（发布中心）")).toBeInTheDocument();
    expect(screen.getByText(/凭证保存在本地数据库 settings 表/)).toBeInTheDocument();

    const appSecret = screen.getByLabelText("AppSecret") as HTMLInputElement;
    expect(appSecret.value).toBe("****abcd");
    fireEvent.change(appSecret, { target: { value: "new-wechat-secret" } });

    fireEvent.click(screen.getByRole("tab", { name: /WordPress/ }));
    const wpPassword = screen.getByLabelText("Application Password") as HTMLInputElement;
    expect(wpPassword.value).toBe("****wp");

    fireEvent.click(screen.getByRole("button", { name: "保存发布平台凭证" }));
    await waitFor(() => {
      expect(
        calls.some((c) => c.method === "PUT" && c.path === "/api/v1/settings/publish"),
      ).toBe(true);
    });
    const saveCall = calls.find(
      (c) => c.method === "PUT" && c.path === "/api/v1/settings/publish",
    );
    expect(saveCall?.body).toMatchObject({
      wechat: { app_id: "wx-app-1", app_secret: "new-wechat-secret", author: "作者" },
      wordpress: {
        base_url: "https://blog.example.com",
        username: "editor",
        application_password: "****wp",
        default_status: "draft",
      },
    });
  });
});
