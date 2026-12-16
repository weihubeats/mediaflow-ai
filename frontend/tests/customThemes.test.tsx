import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ThemeStudioPanel } from "@/components/settings/ThemeStudioPanel";
import { renderPreviewQueryKey } from "@/lib/render";

afterEach(() => vi.unstubAllGlobals());

const SPEC = {
  groups: [
    { key: "base", label: "基础排版" },
    { key: "colors", label: "颜色" },
  ],
  tokens: [
    {
      key: "font_family",
      label: "正文字体",
      group: "base",
      type: "font",
      default: "system",
      presets: [
        { key: "system", label: "系统默认", value: "-apple-system,sans-serif" },
        { key: "serif", label: "衬线", value: "Georgia,serif" },
      ],
    },
    {
      key: "body_font_size",
      label: "正文字号",
      group: "base",
      type: "size",
      min: 12,
      max: 24,
      step: 1,
      default: "16px",
    },
    {
      key: "text_color",
      label: "正文颜色",
      group: "colors",
      type: "color",
      default: "#3f3f3f",
    },
  ],
};

const BUILTIN_TOKENS = {
  font_family: "-apple-system,sans-serif",
  body_font_size: "16px",
  text_color: "#3f3f3f",
};
const CUSTOM_TOKENS = {
  font_family: "Georgia,serif",
  body_font_size: "17px",
  text_color: "#123456",
};

interface ApiCall {
  method: string;
  url: string;
  body: Record<string, unknown> | null;
}

function makeTheme(key: string, label: string, builtin: boolean, tokens: Record<string, string>) {
  return {
    key,
    label,
    description: "",
    builtin,
    base_theme: builtin ? key : "default",
    tokens,
    updated_at: "2026-12-16T00:00:00Z",
    created_at: "",
  };
}

function installApi() {
  const calls: ApiCall[] = [];
  let custom: ReturnType<typeof makeTheme>[] = [
    makeTheme("custom_1", "我的主题", false, { ...CUSTOM_TOKENS }),
  ];
  const fetchMock = vi.fn(async (input: unknown, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const body =
      typeof init?.body === "string" ? (JSON.parse(init.body) as Record<string, unknown>) : null;
    calls.push({ method, url, body });
    const json = (payload: unknown, status = 200) =>
      new Response(JSON.stringify(payload), {
        status,
        headers: { "content-type": "application/json" },
      });

    if (url === "/api/v1/themes" && method === "GET") {
      return json({
        themes: [
          makeTheme("default", "默认", true, { ...BUILTIN_TOKENS }),
          ...custom,
        ],
        builtin_keys: ["default"],
        custom_keys: custom.map((item) => item.key),
        spec: SPEC,
        default_theme: "default",
        assignments: {
          default_theme: "default",
          platform_overrides: {},
          article_type_overrides: {},
          article_overrides: {},
        },
      });
    }
    if (url === "/api/v1/themes/preview" && method === "POST") {
      const tokens = (body?.tokens as Record<string, string> | undefined) ?? {};
      const color = tokens.text_color ?? "#3f3f3f";
      const size = tokens.body_font_size ?? "16px";
      return json({
        platform: "wechat",
        theme: "custom_preview",
        title: "预览",
        format: "wechat_html",
        preview_html: `<html><body data-preview-color="${color}" data-preview-size="${size}"><p>ok</p></body></html>`,
        platform_html: `<section style="color:${color};font-size:${size}">ok</section>`,
        text: "ok",
        markdown: "",
        capabilities: {
          platform: "wechat",
          label: "微信公众号",
          html_mode: "inline_html",
          supports: {},
          degradations: [],
        },
        degradations: [],
        warnings: [],
        errors: [],
        images: [],
        links: [],
        char_count: 2,
        max_length: null,
        length_unit: "chars",
        theme_source: "draft",
      });
    }
    if (url === "/api/v1/themes/default/duplicate" && method === "POST") {
      const created = makeTheme("custom_2", "默认 副本", false, { ...BUILTIN_TOKENS });
      custom = [...custom, created];
      return json(created);
    }
    if (url === "/api/v1/themes/custom_2" && method === "PUT") {
      const updated = makeTheme(
        "custom_2",
        String(body?.label ?? "默认 副本"),
        false,
        (body?.tokens as Record<string, string>) ?? CUSTOM_TOKENS,
      );
      custom = custom.map((item) => (item.key === "custom_2" ? updated : item));
      return json(updated);
    }
    if (url === "/api/v1/themes/custom_2" && method === "DELETE") {
      custom = custom.filter((item) => item.key !== "custom_2");
      return json({
        deleted: "custom_2",
        fallback_theme: "default",
        reset_scopes: ["global"],
        assignments: {
          default_theme: "default",
          platform_overrides: {},
          article_type_overrides: {},
          article_overrides: {},
        },
      });
    }
    if (url === "/api/v1/themes/custom_2/default" && method === "POST") {
      return json({
        default_theme: "custom_2",
        theme: custom.find((item) => item.key === "custom_2"),
        assignments: {
          default_theme: "custom_2",
          platform_overrides: {},
          article_type_overrides: {},
          article_overrides: {},
        },
      });
    }
    if (url === "/api/v1/themes/scope" && method === "POST") {
      return json({
        scope: String(body?.scope ?? ""),
        target: String(body?.target ?? ""),
        theme: body?.theme ?? null,
        assignments: {
          default_theme: "default",
          platform_overrides: { wechat: String(body?.theme ?? "default") },
          article_type_overrides: {},
          article_overrides: {},
        },
      });
    }
    return json({ message: `unexpected ${method} ${url}` }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls, fetchMock };
}

function renderStudio() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <ThemeStudioPanel />
    </QueryClientProvider>,
  );
}

describe("自定义排版主题（Prompt 04）", () => {
  it("内置主题只读，可基于内置创建副本、实时预览、保存、删除并清理回退", async () => {
    const { calls, fetchMock } = installApi();
    renderStudio();

    expect(await screen.findByText("内置主题 · 只读")).toBeInTheDocument();
    expect(screen.getByTestId("theme-save-button")).toBeDisabled();
    expect(screen.getByTestId("theme-rename-button")).toBeDisabled();
    expect(screen.queryByTestId("theme-delete-button")).toBeNull();
    // 内置主题也能得到实时预览
    await waitFor(() =>
      expect(
        calls.some(
          (call) => call.url === "/api/v1/themes/preview" && call.body?.theme === "default",
        ),
      ).toBe(true),
    );

    // 基于默认内置主题创建副本
    fireEvent.click(screen.getByTestId("theme-duplicate-default"));
    await waitFor(() =>
      expect(
        calls.some(
          (call) => call.method === "POST" && call.url === "/api/v1/themes/default/duplicate",
        ),
      ).toBe(true),
    );
    expect((await screen.findAllByText("默认 副本")).length).toBeGreaterThan(0);
    await waitFor(() => expect(screen.getByTestId("theme-save-button")).not.toBeDisabled());

    // 修改颜色后实时预览请求携带草稿 token（未保存也生效）
    fireEvent.change(screen.getByRole("textbox", { name: "正文颜色" }), {
      target: { value: "#ff0000" },
    });
    await waitFor(() =>
      expect(
        calls.some(
          (call) =>
            call.url === "/api/v1/themes/preview" &&
            (call.body?.tokens as Record<string, string> | undefined)?.text_color === "#ff0000",
        ),
      ).toBe(true),
    );

    // 保存自定义主题
    fireEvent.click(screen.getByTestId("theme-save-button"));
    await waitFor(() =>
      expect(
        calls.some((call) => call.method === "PUT" && call.url === "/api/v1/themes/custom_2"),
      ).toBe(true),
    );
    const saveCall = calls.find(
      (call) => call.method === "PUT" && call.url === "/api/v1/themes/custom_2",
    );
    expect((saveCall?.body?.tokens as Record<string, string>)?.text_color).toBe("#ff0000");

    // 设为默认主题
    fireEvent.click(screen.getByTestId("theme-default-button"));
    await waitFor(() =>
      expect(
        calls.some((call) => call.url === "/api/v1/themes/custom_2/default"),
      ).toBe(true),
    );

    // 删除自定义主题 -> 后端清理引用并回退默认
    fireEvent.click(screen.getByTestId("theme-delete-button"));
    await waitFor(() =>
      expect(
        calls.some((call) => call.method === "DELETE" && call.url === "/api/v1/themes/custom_2"),
      ).toBe(true),
    );
    expect(await screen.findByTestId("theme-studio-message")).toHaveTextContent(
      /回退为：default/,
    );

    // 作用域设置（平台专属）
    fireEvent.click(screen.getByTestId("theme-scope-save"));
    await waitFor(() =>
      expect(
        calls.some(
          (call) =>
            call.method === "POST" &&
            call.url === "/api/v1/themes/scope" &&
            call.body?.scope === "platform",
        ),
      ).toBe(true),
    );
    expect(fetchMock).toHaveBeenCalled();
  });

  it("预览缓存 Key 隔离主题版本指纹、文章类型与单篇 ID", () => {
    const base = {
      markdown: "正文",
      platform: "wechat",
      theme: "custom_1",
      themeFingerprint: "v1",
      articleType: "technical",
      articleId: "a1",
    };
    const key = renderPreviewQueryKey(base);
    expect(renderPreviewQueryKey({ ...base, themeFingerprint: "v2" })).not.toEqual(key);
    expect(renderPreviewQueryKey({ ...base, articleType: "opinion" })).not.toEqual(key);
    expect(renderPreviewQueryKey({ ...base, articleId: "a2" })).not.toEqual(key);
    expect(renderPreviewQueryKey({ ...base })).toEqual(key);
  });
});
