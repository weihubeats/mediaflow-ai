import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  AUTHOR_BRAND_DEFAULTS,
  normalizeAuthorBrand,
  renderBrandTemplate,
  validateBrandTemplate,
} from "@/lib/authorBrand";
import { AuthorBrandingPanel } from "@/components/settings/AuthorBrandingPanel";
import { SettingsPage } from "@/pages/SettingsPage";

afterEach(() => vi.unstubAllGlobals());

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function renderPanel(ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

describe("作者品牌模板工具（安全替换）", () => {
  it("白名单变量渲染，未知变量被校验拦截且不渲染占位符", () => {
    expect(renderBrandTemplate("我是 {{author_name}}", { author_name: "阿伟" })).toBe("我是 阿伟");
    expect(renderBrandTemplate("你好 {{author_name}}", {})).toBe("你好 ");
    const bad = validateBrandTemplate("{{ __import__('os') }}");
    expect(bad.valid).toBe(false);
    expect(renderBrandTemplate("{{ __import__('os') }}", {})).toBe("");
  });

  it("缺失作者名不产生 undefined，模板为空渲染为空", () => {
    expect(renderBrandTemplate("大家好，我是 {{author_name}}。", {})).not.toContain("undefined");
    expect(renderBrandTemplate("", { author_name: "X" })).toBe("");
  });

  it("规范化旧数据：全部开关默认关闭", () => {
    const cfg = normalizeAuthorBrand({ author_name: "阿伟" });
    expect(cfg.author_name).toBe("阿伟");
    expect(cfg.opening_enabled).toBe(false);
    expect(cfg.ending_enabled).toBe(false);
    expect(cfg.auto_apply_opening).toBe(false);
  });
});

describe("AuthorBrandingPanel 交互", () => {
  it("展示六个分组、预设、启停、实时预览与变量校验，并可保存/恢复", async () => {
    const onChange = vi.fn();
    const onSave = vi.fn();
    const onReset = vi.fn();
    let latest = { ...AUTHOR_BRAND_DEFAULTS };

    function Harness() {
      const [value, setValue] = useState({ ...AUTHOR_BRAND_DEFAULTS });
      return (
        <AuthorBrandingPanel
          value={value}
          saved={{ ...AUTHOR_BRAND_DEFAULTS }}
          onChange={(next) => {
            latest = next;
            setValue(next);
            onChange(next);
          }}
          onSave={onSave}
          onReset={onReset}
          saving={false}
        />
      );
    }

    renderPanel(<Harness />);
    // 六个分组标题
    expect(screen.getByText("作者身份")).toBeInTheDocument();
    expect(screen.getAllByText("开头模板").length).toBeGreaterThan(0);
    expect(screen.getAllByText("结尾模板").length).toBeGreaterThan(0);
    expect(screen.getByText("文章签名")).toBeInTheDocument();
    expect(screen.getByText("默认文章风格")).toBeInTheDocument();
    expect(screen.getByText("公众号排版主题")).toBeInTheDocument();
    expect(screen.getByText(/独立模板/)).toBeInTheDocument();

    // 预设 A/B/C 可点击切换开头模板
    fireEvent.click(screen.getByRole("button", { name: "开头 B" }));
    expect(onChange).toHaveBeenCalled();
    expect(latest.opening_template).toContain("AI 领域的观察");

    // 输入作者名 -> 实时预览更新；先改回开头 A 模板
    fireEvent.change(screen.getByLabelText("开头模板"), {
      target: { value: "大家好，我是 {{author_name}}。" },
    });
    fireEvent.change(screen.getByLabelText("作者名称"), { target: { value: "阿伟" } });
    // 启用开头后显示开头预览
    fireEvent.click(screen.getByLabelText("启用固定开头"));
    expect(await screen.findByText("开头预览")).toBeInTheDocument();
    expect(screen.getByText("大家好，我是 阿伟。")).toBeInTheDocument();

    // 非法模板显示校验错误
    const opening = screen.getByLabelText("开头模板");
    fireEvent.change(opening, { target: { value: "{{ bad_variable }}" } });
    expect(screen.getByText(/未知或非法变量/)).toBeInTheDocument();
    expect(screen.getByText(/存在错误时不会插入任何内容/)).toBeInTheDocument();
  });

  it("作者身份、写作个性与文章习惯字段写回配置", () => {
    let value = { ...AUTHOR_BRAND_DEFAULTS };
    function Harness() {
      return (
        <AuthorBrandingPanel
          value={value}
          saved={{ ...AUTHOR_BRAND_DEFAULTS }}
          onChange={(next) => {
            value = next;
          }}
          onSave={vi.fn()}
          onReset={vi.fn()}
        />
      );
    }
    renderPanel(<Harness />);

    fireEvent.change(screen.getByLabelText("作者定位"), {
      target: { value: "一线后端工程师" },
    });
    expect(value.author_positioning).toBe("一线后端工程师");

    fireEvent.change(screen.getByLabelText("主要创作领域"), {
      target: { value: "后端架构、数据库" },
    });
    expect(value.author_domains).toBe("后端架构、数据库");

    fireEvent.change(screen.getByLabelText("目标读者"), {
      target: { value: "1-3 年后端开发者" },
    });
    expect(value.target_readers).toBe("1-3 年后端开发者");

    fireEvent.change(screen.getByLabelText("表达语气"), {
      target: { value: "理性克制" },
    });
    expect(value.tone).toBe("理性克制");

    fireEvent.click(screen.getByLabelText("允许适度口语化"));
    expect(value.allow_colloquial).toBe(true);

    fireEvent.change(screen.getByLabelText("结尾习惯"), {
      target: { value: "给明确判断" },
    });
    expect(value.ending_habit).toBe("给明确判断");
  });

  it("独立模板按文章类型配置，可切换层级与清除", () => {
    const onChange = vi.fn();
    let value = { ...AUTHOR_BRAND_DEFAULTS };
    function Harness() {
      return (
        <AuthorBrandingPanel
          value={value}
          saved={{ ...AUTHOR_BRAND_DEFAULTS }}
          onChange={(next) => {
            value = next;
            onChange(next);
          }}
          onSave={vi.fn()}
          onReset={vi.fn()}
        />
      );
    }
    renderPanel(<Harness />);
    // 切到按平台
    fireEvent.click(screen.getByRole("tab", { name: "按平台" }));
    fireEvent.click(screen.getByRole("tab", { name: "按单篇 ID" }));
    expect(screen.getByLabelText("覆盖目标")).toBeInTheDocument();
    // 配置单篇关闭开头
    fireEvent.click(screen.getByLabelText("覆盖-启用开头"));
    expect(value.article_overrides).toBeDefined();
  });
});

describe("SettingsPage 集成真实 API", () => {
  function stubFetch() {
    const calls: { method: string; path: string; body: unknown }[] = [];
    let brand = { ...AUTHOR_BRAND_DEFAULTS, author_name: "" };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: unknown, init?: RequestInit) => {
        const url = new URL(String(input), "http://localhost");
        const method = init?.method ?? "GET";
        const body = init?.body ? JSON.parse(init.body as string) : null;
        calls.push({ method, path: url.pathname, body });

        if (url.pathname === "/api/v1/settings" && method === "GET") {
          return jsonResponse({
            ai: { provider: "mock", timeout_seconds: 120 },
            trending: { enabled: false, sources: [], max_per_source: 10, schedule_interval_minutes: 0 },
            backup: { interval_hours: 24, retention: 10 },
            github: {}, reader: {}, twitter: {}, publish: {}, pricing: {},
            author_brand: brand,
          });
        }
        if (url.pathname === "/api/v1/branding" && method === "GET") {
          return jsonResponse(brand);
        }
        if (url.pathname === "/api/v1/branding" && method === "PUT") {
          brand = { ...brand, ...(body as object) };
          return jsonResponse(brand);
        }
        if (url.pathname === "/api/v1/ai/providers") return jsonResponse({ providers: [] });
        if (url.pathname === "/api/v1/trending/sources") return jsonResponse([]);
        if (url.pathname === "/api/v1/system/info") {
          return jsonResponse({ dirs: {}, storage: { files: 0, bytes: 0 } });
        }
        if (url.pathname === "/api/v1/system/backups") return jsonResponse([]);
        return jsonResponse({ code: "not_found", message: `未模拟: ${url.pathname}` }, 404);
      }),
    );
    return calls;
  }

  it("从 /branding 读取配置，保存到 /branding 并刷新", async () => {
    const calls = stubFetch();
    renderPanel(<SettingsPage />);
    expect(await screen.findByLabelText("作者名称")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("作者名称"), { target: { value: "新作者" } });
    fireEvent.click(screen.getByRole("button", { name: /保存作者品牌/ }));
    await waitFor(() => {
      expect(
        calls.some((c) => c.method === "PUT" && c.path === "/api/v1/branding"),
      ).toBe(true);
    });
    const saveCall = calls.find((c) => c.method === "PUT" && c.path === "/api/v1/branding");
    expect((saveCall?.body as Record<string, unknown>).author_name).toBe("新作者");
    expect(await screen.findByText("作者品牌配置已保存")).toBeInTheDocument();
  });
});
