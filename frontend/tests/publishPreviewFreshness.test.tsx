import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PublishPage } from "@/pages/PublishPage";
import type { PublishProviderCapability } from "@/lib/types";
import { useRenderStore } from "@/stores/render";
import { useUiStore } from "@/stores/ui";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function makeCap(platform: string, label: string, mode: PublishProviderCapability["mode"]): PublishProviderCapability {
  return {
    platform,
    name: platform,
    label,
    description: `${label} 描述`,
    implementation:
      mode === "manual_export_only" ? "manual_export" : mode === "unsupported" ? "unsupported" : "real_publish",
    mode,
    status: mode,
    status_label: mode,
    reason: "测试",
    configured: mode !== "requires_authorization",
    missing: mode === "requires_authorization" ? ["app_id"] : [],
    required_fields: [],
    can_publish: mode === "real_publish",
    supports_manual_export: true,
    manual_export_formats: ["markdown"],
    formats: ["wechat_html"],
    limits: {},
    warnings: [],
  };
}

const CAPS: PublishProviderCapability[] = [
  makeCap("local_markdown", "本地导出", "manual_export_only"),
  makeCap("wechat", "微信公众号", "requires_authorization"),
  makeCap("wordpress", "WordPress", "requires_authorization"),
  makeCap("zhihu", "知乎", "unsupported"),
];

const BASE_CONTENT = "## 性能优化测试\n\n发布中心正文内容。";

interface FakeServer {
  version: number;
  updatedAt: string;
  content: string;
  previewVersionOverride: number | null;
  previewRequests: Array<{ body: Record<string, unknown>; signal: AbortSignal | null }>;
  previewCompleted: number;
  previewAborted: number;
  clipboardHtml: string[];
  clipboardText: string[];
}

function createServer(): FakeServer {
  return {
    version: 1,
    updatedAt: "2026-12-15T08:00:00Z",
    content: BASE_CONTENT,
    previewVersionOverride: null,
    previewRequests: [],
    previewCompleted: 0,
    previewAborted: 0,
    clipboardHtml: [],
    clipboardText: [],
  };
}

function installFetch(server: FakeServer, latencyMs = 40) {
  const fetchMock = vi.fn((input: unknown, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const method = init?.method ?? "GET";
    if (url.pathname === "/api/v1/render/catalog") {
      return Promise.resolve(
        jsonResponse({
          default_theme: "default",
          themes: ["default", "clean", "serif"].map((key) => ({ key, label: key, description: "" })),
          platforms: [],
        }),
      );
    }
    if (url.pathname === "/api/v1/articles" && method === "GET") {
      return Promise.resolve(
        jsonResponse({
          items: [
            {
              id: "art-1",
              title: "性能优化测试",
              status: "draft",
              tags: [],
              current_version_no: server.version,
              updated_at: server.updatedAt,
              created_at: "2026-12-15T07:00:00Z",
              last_version_at: server.updatedAt,
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        }),
      );
    }
    if (url.pathname === "/api/v1/articles/art-1" && method === "GET") {
      return Promise.resolve(
        jsonResponse({
          id: "art-1",
          title: "性能优化测试",
          status: "draft",
          tags: [],
          current_version_no: server.version,
          content: server.content,
          updated_at: server.updatedAt,
          created_at: "2026-12-15T07:00:00Z",
          last_version_at: server.updatedAt,
        }),
      );
    }
    if (url.pathname === "/api/v1/publish/providers") {
      return Promise.resolve(
        jsonResponse({
          providers: CAPS,
          export_formats: [
            { key: "markdown", label: "Markdown" },
            { key: "html", label: "HTML" },
          ],
        }),
      );
    }
    if (url.pathname === "/api/v1/publish/records") return Promise.resolve(jsonResponse([]));
    if (url.pathname === "/api/v1/publish/requests") return Promise.resolve(jsonResponse([]));
    if (url.pathname === "/api/v1/publish/preview" && method === "POST") {
      const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
      const signal = init?.signal ?? null;
      server.previewRequests.push({ body, signal });
      const platform = String(body.platform ?? "local_markdown");
      const options = (body.options ?? {}) as Record<string, unknown>;
      const theme = String(options.theme ?? "default");
      const version = server.previewVersionOverride ?? server.version;
      const cap = CAPS.find((item) => item.platform === platform) ?? CAPS[0];
      const html = `<section data-version="${version}" data-platform="${platform}" data-theme="${theme}">HTML_V${version}</section>`;
      const payload = {
        article_id: "art-1",
        article_title: "性能优化测试",
        article_version_no: version,
        article_updated_at: server.previewVersionOverride === null ? server.updatedAt : "2026-12-15T08:00:00Z",
        platform,
        provider: cap.label,
        format: `${platform}_html`,
        title: "性能优化测试",
        content: html,
        html,
        platform_html: html,
        preview_html: `<html><body>${html}</body></html>`,
        text: `TEXT_V${version}`,
        markdown: server.content,
        theme,
        degradations: [],
        char_count: server.content.length,
        max_length: null,
        length_unit: "chars",
        warnings: [],
        errors: [],
        images: [],
        links: [],
        capability: cap,
        publishable: false,
      };
      return new Promise<Response>((resolve, reject) => {
        let done = false;
        const timer = setTimeout(() => {
          if (done) return;
          done = true;
          server.previewCompleted += 1;
          resolve(jsonResponse(payload));
        }, latencyMs);
        const onAbort = () => {
          if (done) return;
          done = true;
          clearTimeout(timer);
          server.previewAborted += 1;
          reject(new DOMException("The operation was aborted.", "AbortError"));
        };
        if (signal) {
          if (signal.aborted) onAbort();
          else signal.addEventListener("abort", onAbort, { once: true });
        }
      });
    }
    return Promise.resolve(
      jsonResponse({ code: "not_found", message: `未模拟: ${method} ${url.pathname}` }, 404),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
}

function installClipboard(server: FakeServer) {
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
        for (const item of items) {
          const html = item.items["text/html"];
          if (html) {
            const text = await new Promise<string>((resolve) => {
              const reader = new FileReader();
              reader.onload = () => resolve(String(reader.result ?? ""));
              reader.readAsText(html);
            });
            server.clipboardHtml.push(text);
          }
        }
      }),
      writeText: vi.fn(async (text: string) => {
        server.clipboardText.push(text);
      }),
    },
  });
}

function renderPublish() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <PublishPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return client;
}

async function sleep(ms: number) {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, ms));
  });
}

async function waitInFlightSettled(server: FakeServer) {
  await sleep(15);
  await waitFor(() => {
    const inFlight =
      server.previewRequests.length - server.previewCompleted - server.previewAborted;
    expect(inFlight).toBe(0);
  });
}

describe("发布中心预览与复制版本一致性", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    localStorage.clear();
    useRenderStore.setState({ theme: null, editorPlatform: "generic", previewViewport: "desktop" });
    useUiStore.setState({ toasts: [] });
  });

  it("平台/主题切换立即请求并中止旧请求，复制 HTML 前核对当前正文版本", async () => {
    const server = createServer();
    installFetch(server);
    installClipboard(server);
    renderPublish();

    await waitFor(() => expect(server.previewCompleted).toBe(1));
    // 打开预览立即请求（不等待防抖），所有预览请求都携带 AbortSignal
    expect(server.previewRequests.length).toBe(1);
    expect(server.previewRequests[0].signal).not.toBeNull();

    // 切到公众号后立即切换 WordPress：旧请求被中止，只保留 WordPress 结果
    fireEvent.click(screen.getByRole("button", { name: /微信公众号/ }));
    await waitFor(() => {
      const last = server.previewRequests.at(-1);
      expect(last?.body.platform).toBe("wechat");
    });
    await sleep(5);
    fireEvent.click(screen.getByRole("button", { name: /WordPress/ }));
    await waitInFlightSettled(server);
    await waitFor(() => {
      expect(screen.getByTestId("publish-preview-iframe").getAttribute("srcdoc")).toContain(
        'data-platform="wordpress"',
      );
    });
    expect(server.previewAborted).toBeGreaterThanOrEqual(1);
    expect(server.previewCompleted).toBe(2);

    // 切换主题立即请求新主题，并中止上一条请求
    fireEvent.change(screen.getByLabelText("排版主题"), { target: { value: "clean" } });
    await waitFor(() => {
      const last = server.previewRequests.at(-1);
      expect((last?.body.options as Record<string, unknown> | undefined)?.theme).toBe("clean");
    });
    await sleep(5);
    fireEvent.change(screen.getByLabelText("排版主题"), { target: { value: "serif" } });
    await waitInFlightSettled(server);
    await waitFor(() => {
      expect(screen.getByTestId("publish-preview-iframe").getAttribute("srcdoc")).toContain(
        'data-theme="serif"',
      );
    });
    expect(server.previewAborted).toBeGreaterThanOrEqual(2);

    // 当前预览与正文版本一致：直接复制，不需要额外请求预览
    fireEvent.click(screen.getByRole("button", { name: /微信公众号/ }));
    await waitInFlightSettled(server);
    await waitFor(() => {
      expect(screen.getByTestId("publish-preview-iframe").getAttribute("srcdoc")).toContain(
        'data-platform="wechat"',
      );
    });
    const requestsBeforeCopy = server.previewRequests.length;
    const copyButton = screen.getByRole("button", { name: /复制到微信公众号/ });
    await waitFor(() => expect(copyButton).not.toBeDisabled());
    fireEvent.click(copyButton);
    await waitFor(() => expect(server.clipboardHtml.length).toBe(1));
    expect(server.clipboardHtml[0]).toContain('data-version="1"');
    expect(server.previewRequests.length).toBe(requestsBeforeCopy);

    // 文章在服务端更新为 v2 后复制：必须重新拉取预览并复制 v2，而不是旧缓存 HTML
    server.version = 2;
    server.updatedAt = "2026-12-15T09:00:00Z";
    server.content = `${BASE_CONTENT}\n\n新增 v2 内容`;
    const staleCopyButton = screen.getByRole("button", { name: /复制到微信公众号/ });
    await waitFor(() => expect(staleCopyButton).not.toBeDisabled());
    fireEvent.click(staleCopyButton);
    await waitFor(() => expect(server.clipboardHtml.length).toBe(2), { timeout: 3000 });
    expect(server.clipboardHtml[1]).toContain('data-version="2"');
    expect(server.previewRequests.length).toBe(requestsBeforeCopy + 1);
  });

  it("刷新后预览仍与当前正文版本不一致时阻止复制，不把旧 HTML 写入剪贴板", async () => {
    const server = createServer();
    installFetch(server);
    installClipboard(server);
    renderPublish();

    await waitFor(() => expect(server.previewCompleted).toBe(1));
    fireEvent.click(screen.getByRole("button", { name: /微信公众号/ }));
    await waitInFlightSettled(server);
    await waitFor(() => {
      expect(screen.getByTestId("publish-preview-iframe").getAttribute("srcdoc")).toContain(
        'data-platform="wechat"',
      );
    });
    const copyButton = screen.getByRole("button", { name: /复制到微信公众号/ });
    await waitFor(() => expect(copyButton).not.toBeDisabled());

    // 服务端文章更新为 v2，但预览接口异常仍返回旧 v1 → 必须拦截复制
    server.version = 2;
    server.updatedAt = "2026-12-15T09:00:00Z";
    server.content = `${BASE_CONTENT}\n\n新增 v2 内容`;
    server.previewVersionOverride = 1;
    fireEvent.click(copyButton);

    await waitFor(() => {
      const toasts = useUiStore.getState().toasts;
      expect(toasts.some((toast) => toast.title.includes("已阻止复制"))).toBe(true);
    });
    expect(server.clipboardHtml.length).toBe(0);
    expect(server.clipboardText.length).toBe(0);
  });
});
