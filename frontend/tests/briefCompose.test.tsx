import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ToastViewport } from "@/components/ui/ToastViewport";
import { BriefComposePage } from "@/pages/BriefComposePage";
import { useUiStore } from "@/stores/ui";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const PARSED = {
  intent: {
    platform: "wechat",
    article_type: "news_commentary",
    title_count: 5,
    deliverables: ["article", "titles", "copyable_html"],
    goal_text: "发布一篇微信公众号文章",
  },
  materials: [
    { kind: "text", role: "primary", content: "Sam McCandlish 推文与马斯克评论", url: "", label: "推文", context_hint: "" },
    { kind: "url", role: "fact", content: "", url: "https://github.com/the-shop/mitnc", label: "GitHub 仓库", context_hint: "MITNC 1.0" },
  ],
  style_reference: { url: "https://mp.weixin.qq.com/s/abc", title: "公众号参考范文", content: "" },
  warnings: [],
};

const RESULT = {
  article_id: "article-1",
  job_id: "job-1",
  title: "自己蒸馏全世界，却不让别人研究 AI？",
  titles: [
    { id: "t1", title: "自己蒸馏全世界，却不让别人研究 AI？", recommended: true, explanation: "反差强" },
    { id: "t2", title: "从 No Claude 到 No Capture", recommended: false, explanation: "聚焦演进" },
  ],
  title_count: 5,
  markdown: "# 正文",
  preview_html: "<section>公众号预览</section>",
  wechat_html: '<section id="mediaflow-wechat-content">公众号正文</section>',
  plain_text: "公众号正文",
  copy_guard: {
    article_version_no: 1,
    article_updated_at: "2026-12-26T08:00:00Z",
    reference_status: "passed",
    publishable: true,
  },
  quality: {},
  warnings: ["时效核验：指令描述提到 1.0，实时页面为 1.1"],
};

const EMPTY_DEFAULTS = {
  style_reference_id: "",
  style_reference_url: "",
  style_title: "",
  style_features: {},
  title_count: 5,
  platform: "wechat",
  has_style_anchor: false,
};

const ANCHOR_DEFAULTS = {
  ...EMPTY_DEFAULTS,
  style_reference_id: "ref-1",
  style_reference_url: "https://mp.weixin.qq.com/s/abc",
  style_title: "小奏技术",
  has_style_anchor: true,
};

const PARSED_NO_REF = {
  ...PARSED,
  style_reference: null,
  materials: PARSED.materials.slice(0, 1),
};

function briefResponse(status: string, error_message: string | null = null) {
  return {
    id: "brief-1",
    status,
    raw_instruction: "测试指令",
    parsed: PARSED,
    source_ids: ["src-1"],
    style_reference_id: "ref-1",
    style_features: {},
    warnings: ["时效核验：指令描述提到 1.0，实时页面为 1.1"],
    result: status === "succeeded" ? RESULT : {},
    task_id: "task-1",
    job_id: "job-1",
    article_id: "article-1",
    error_message,
    created_at: null,
    updated_at: null,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  useUiStore.setState({ toasts: [] });
});

describe("指令出稿页面", () => {
  it("解析素材、按解析结果出稿并展示标题组与公众号预览", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const body = init?.body ? JSON.parse(String(init.body)) : {};
      if (path === "/api/v1/briefs/defaults") return jsonResponse(EMPTY_DEFAULTS);
      if (path === "/api/v1/briefs/parse") return jsonResponse(PARSED);
      if (path === "/api/v1/briefs" && init?.method === "POST") {
        expect(body.auto_start).toBe(false);
        return jsonResponse(briefResponse("draft"));
      }
      if (path === "/api/v1/briefs/brief-1/start") {
        expect(body.parsed).toEqual(PARSED);
        return jsonResponse(briefResponse("queued"));
      }
      if (path === "/api/v1/briefs/brief-1") return jsonResponse(briefResponse("succeeded"));
      throw new Error(`unexpected ${path}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <MemoryRouter>
        <BriefComposePage />
        <ToastViewport />
      </MemoryRouter>,
    );
    fireEvent.change(screen.getByPlaceholderText(/例如：/), {
      target: { value: "@long-text:\"发布一篇公众号文章\" https://github.com/the-shop/mitnc" },
    });
    fireEvent.click(screen.getByText("解析素材"));
    await waitFor(() => expect(screen.getByText("解析结果（可核对后再出稿）")).toBeTruthy());
    expect(screen.getByText(/GitHub 仓库/)).toBeTruthy();

    fireEvent.click(screen.getByText("按解析结果出稿"));
    await waitFor(() => expect(screen.getByText("公众号阅读效果")).toBeTruthy(), { timeout: 3000 });
    expect(screen.getByText("从 No Claude 到 No Capture")).toBeTruthy();
    expect(screen.getByText(/时效核验：指令描述提到 1.0/)).toBeTruthy();
  });

  it("复制公众号 HTML 前核对文章版本，版本不一致时阻止复制", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === "/api/v1/briefs/defaults") return jsonResponse(EMPTY_DEFAULTS);
      if (path === "/api/v1/briefs" && init?.method === "POST") {
        return jsonResponse(briefResponse("queued"));
      }
      if (path === "/api/v1/briefs/brief-1") return jsonResponse(briefResponse("succeeded"));
      if (path === "/api/v1/articles/article-1") {
        return jsonResponse({
          id: "article-1",
          current_version_no: 2,
          updated_at: "2026-12-26T09:00:00Z",
        });
      }
      if (path === "/api/v1/publish/preview") {
        return jsonResponse({
          article_version_no: 1,
          article_updated_at: "2026-12-26T08:00:00Z",
          html: "",
        });
      }
      throw new Error(`unexpected ${path}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    const exec = vi.fn().mockReturnValue(true);
    Object.defineProperty(document, "execCommand", { value: exec, configurable: true });

    render(
      <MemoryRouter>
        <BriefComposePage />
        <ToastViewport />
      </MemoryRouter>,
    );
    fireEvent.change(screen.getByPlaceholderText(/例如：/), { target: { value: "测试指令" } });
    fireEvent.click(screen.getByText("一键出稿"));
    await waitFor(() => expect(screen.getByText("复制公众号 HTML")).toBeTruthy(), { timeout: 3000 });

    fireEvent.click(screen.getByText("复制公众号 HTML"));
    await waitFor(() => expect(screen.getByText("版本核对未通过")).toBeTruthy());
    expect(exec).not.toHaveBeenCalled();
  });
});

describe("默认风格锚复用", () => {
  it("把解析出的范文设为默认风格锚，并在无范文指令中提示套用", async () => {
    let defaults = EMPTY_DEFAULTS;
    const saveMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      const body = init?.body ? JSON.parse(String(init.body)) : {};
      expect(body.style_reference_url).toBe("https://mp.weixin.qq.com/s/abc");
      defaults = ANCHOR_DEFAULTS;
      return jsonResponse(defaults);
    });
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path === "/api/v1/briefs/defaults" && init?.method === "PUT") return saveMock(input, init);
      if (path === "/api/v1/briefs/defaults") return jsonResponse(defaults);
      if (path === "/api/v1/briefs/parse") {
        return jsonResponse(String(init?.body ?? "").includes("mp.weixin.qq.com") ? PARSED : PARSED_NO_REF);
      }
      throw new Error(`unexpected ${path}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <MemoryRouter>
        <BriefComposePage />
        <ToastViewport />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText(/未设置，可在解析出参考范文后点/)).toBeTruthy());

    fireEvent.change(screen.getByPlaceholderText(/例如：/), {
      target: { value: "参考 https://mp.weixin.qq.com/s/abc 写一篇" },
    });
    fireEvent.click(screen.getByText("解析素材"));
    await waitFor(() => expect(screen.getByText("设为默认风格锚")).toBeTruthy());
    fireEvent.click(screen.getByText("设为默认风格锚"));
    await waitFor(() => expect(saveMock).toHaveBeenCalledTimes(1));
    expect(screen.getByText(/已设为默认风格锚/)).toBeTruthy();

    fireEvent.change(screen.getByPlaceholderText(/例如：/), {
      target: { value: "写一篇关于 MITNC 1.1 的公众号文章" },
    });
    fireEvent.click(screen.getByText("解析素材"));
    await waitFor(() => expect(screen.getByText(/本次未附范文，将自动套用默认风格锚/)).toBeTruthy());
    expect(screen.getAllByText(/小奏技术/).length).toBeGreaterThanOrEqual(2);
  });
});
