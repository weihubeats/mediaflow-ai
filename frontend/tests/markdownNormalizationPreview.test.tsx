import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { ArticleRendererPreview } from "@/components/markdown/ArticleRendererPreview";
import { MarkdownQualityPanel } from "@/components/markdown/MarkdownQualityPanel";
import { findUnclosedBlocks } from "@/lib/blocks";
import type { RenderPreviewResult } from "@/lib/types";

const ORIGINAL = "## 排版验收\n\n\\### 错误标题\n\n\\![缺失图片](/files/images/missing.png)\n";
const NORMALIZED = "## 排版验收\n\n### 错误标题\n\n![缺失图片](/files/images/missing.png)\n";

function buildResult(): RenderPreviewResult {
  return {
    platform: "wechat",
    theme: "default",
    title: "排版验收",
    format: "wechat_html",
    preview_html: "<!DOCTYPE html><html><body>WECHAT_FINAL_MARKER</body></html>",
    platform_html: "<section id=\"mediaflow-wechat-content\">WECHAT_FINAL_MARKER</section>",
    text: "排版验收 错误标题",
    markdown: NORMALIZED,
    markdown_original: ORIGINAL,
    normalization: {
      original: ORIGINAL,
      normalized: NORMALIZED,
      changed: true,
      changes: [
        {
          kind: "heading_escape",
          line: 3,
          before: "\\### 错误标题",
          after: "### 错误标题",
          message: "修复被错误转义的标题标记",
        },
      ],
      issues: [],
      diff: [],
    },
    structure: {
      ok: true,
      issues: [],
      headings: [
        { level: 2, text: "排版验收", line: 1 },
        { level: 3, text: "错误标题", line: 3 },
      ],
      counts: { headings: 2, images: 1 },
    },
    image_report: {
      ok: false,
      total: 1,
      valid: 0,
      invalid: 1,
      blocked_urls: ["/files/images/missing.png"],
      findings: [
        {
          url: "/files/images/missing.png",
          src: "/files/images/missing.png",
          alt: "缺失图片",
          line: 5,
          start: 0,
          end: 37,
          severity: "error",
          code: "local_image_missing",
          message: "本地图片不存在：/files/images/missing.png",
          blocked: true,
        },
      ],
    },
    capabilities: {
      platform: "wechat",
      label: "微信公众号",
      html_mode: "inline_html",
      supports: {},
      degradations: [],
    },
    degradations: [],
    warnings: ["图片：图片 alt「配图」过于简单"],
    errors: ["排版：第 3 行是空标题", "图片：本地图片不存在：/files/images/missing.png"],
    images: [],
    links: [],
    char_count: 12,
    max_length: 20000,
    length_unit: "chars",
  };
}

function renderWithClient(ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Markdown 规范化预览面板", () => {
  it("展示排版错误、图片异常与标题结构提示", () => {
    const result = buildResult();
    renderWithClient(
      <MarkdownQualityPanel
        markdown={ORIGINAL}
        renderMarkdown={NORMALIZED}
        platform="wechat"
        normalization={result.normalization}
        structure={result.structure}
        imageReport={result.image_report}
        errors={result.errors}
        warnings={result.warnings}
        previewHtml={result.preview_html}
      />,
    );

    const panel = screen.getByTestId("markdown-quality-panel");
    expect(panel).toHaveAttribute("data-open", "true");
    expect(screen.getByTestId("markdown-layout-errors")).toHaveTextContent("第 3 行是空标题");
    expect(screen.getByTestId("markdown-image-issues")).toHaveTextContent(
      "本地图片不存在：/files/images/missing.png",
    );
    expect(screen.getByTestId("markdown-heading-outline")).toHaveTextContent("H2排版验收");
    expect(screen.getByTestId("markdown-heading-outline")).toHaveTextContent("第 3 行");
  });

  it("切换源码、公众号最终效果与规范化前后 Diff", () => {
    const result = buildResult();
    renderWithClient(
      <MarkdownQualityPanel
        markdown={ORIGINAL}
        renderMarkdown={NORMALIZED}
        platform="wechat"
        normalization={result.normalization}
        structure={result.structure}
        imageReport={result.image_report}
        errors={result.errors}
        warnings={result.warnings}
        previewHtml={result.preview_html}
      />,
    );

    fireEvent.click(screen.getByRole("tab", { name: "Markdown 源码" }));
    expect(screen.getByTestId("markdown-source-preview")).toHaveTextContent("\\### 错误标题");

    fireEvent.click(screen.getByRole("tab", { name: "公众号最终效果" }));
    expect(screen.getByTestId("quality-wechat-preview-iframe").getAttribute("srcdoc")).toContain(
      "WECHAT_FINAL_MARKER",
    );
    expect(screen.getByTestId("quality-wechat-preview")).toHaveAttribute("data-viewport", "mobile");

    fireEvent.click(screen.getByRole("tab", { name: "规范化 Diff" }));
    expect(screen.getByTestId("markdown-normalization-diff")).toHaveTextContent("规范化前");
    expect(screen.getByTestId("markdown-normalization-diff")).toHaveTextContent("规范化后");
    expect(screen.getByTestId("markdown-normalization-diff")).toHaveTextContent("### 错误标题");
  });

  it("前端块结构检测与后端一致：代码围栏内的 ::: 不算未闭合", () => {
    expect(findUnclosedBlocks(":::warning\n未闭合\n")).toEqual(["warning"]);
    expect(
      findUnclosedBlocks(':::important\n```python\nprint(":::")\n```\n:::\n'),
    ).toEqual([]);
  });

  it("未闭合的 ::: 块在质量面板中给出提示", () => {
    renderWithClient(
      <MarkdownQualityPanel
        markdown={"## 标题\n\n:::warning\n未闭合的风险内容\n"}
        platform="wechat"
        previewHtml="<section>preview</section>"
      />,
    );
    expect(screen.getByTestId("markdown-layout-errors")).toHaveTextContent(
      "未闭合的结构化块 :::warning",
    );
  });

  it("编辑器渲染预览复用同一份报告，不重复请求渲染", () => {
    const result = buildResult();
    renderWithClient(
      <ArticleRendererPreview
        markdown={ORIGINAL}
        title="排版验收"
        platform="wechat"
        result={result}
        testId="editor-quality-preview"
      />,
    );

    expect(screen.getByTestId("markdown-quality-panel")).toBeTruthy();
    expect(screen.getByTestId("editor-quality-preview-iframe").getAttribute("srcdoc")).toContain(
      "WECHAT_FINAL_MARKER",
    );
    expect(screen.getByTestId("markdown-heading-outline")).toHaveTextContent("H3错误标题");
  });

  it("编辑器内质量检查默认收起，展开后才显示明细", () => {
    const result = buildResult();
    renderWithClient(
      <ArticleRendererPreview
        markdown={ORIGINAL}
        title="排版验收"
        platform="wechat"
        result={result}
        testId="editor-quality-preview"
        qualityDefaultOpen={false}
      />,
    );

    expect(screen.getByTestId("editor-quality-preview-iframe")).toBeTruthy();
    const panel = screen.getByTestId("markdown-quality-panel");
    expect(panel).toHaveAttribute("data-open", "false");
    expect(screen.queryByTestId("markdown-heading-outline")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /质量检查/ }));
    expect(panel).toHaveAttribute("data-open", "true");
    expect(screen.getByTestId("markdown-heading-outline")).toHaveTextContent("H3错误标题");
  });
});
