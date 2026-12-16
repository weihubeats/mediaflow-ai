import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { EditorToolbar } from "@/components/editor/EditorToolbar";
import { MarkdownPreview } from "@/components/markdown/MarkdownPreview";
import type { EditorCommands } from "@/editor/codemirror";
import {
  BLOCK_TYPES,
  BLOCK_VARIANTS,
  buildBlockMarkdown,
  parseBlockFenceLine,
  splitMarkdownBlocks,
} from "@/lib/blocks";

const SAMPLE = `## 排版块示例

:::callout type="important"
第一行**重点**内容
第二行

- 列表项
:::

:::opinion
这是作者自己的判断。
:::

:::info
背景信息
:::

:::warning
风险提示
:::

:::takeaway
数据结论 42%
:::

结尾段落。
`;

describe("结构化排版块语法与解析", () => {
  it("生成五种块合法语法，重点提示使用 callout type=important", () => {
    expect(buildBlockMarkdown("important", "重点内容")).toBe(
      ':::callout type="important"\n重点内容\n:::',
    );
    expect(buildBlockMarkdown("opinion", "观点")).toBe(":::opinion\n观点\n:::");
    expect(buildBlockMarkdown("info", "信息")).toBe(":::info\n信息\n:::");
    expect(buildBlockMarkdown("warning", "风险")).toBe(":::warning\n风险\n:::");
    expect(buildBlockMarkdown("takeaway", "结论")).toBe(":::takeaway\n结论\n:::");

    // 块起始行识别：合法块返回变体，不支持的返回 null
    expect(parseBlockFenceLine(':::callout type="important"')).toBe("important");
    expect(parseBlockFenceLine(":::opinion")).toBe("opinion");
    expect(parseBlockFenceLine(":::")).toBeNull();
    expect(parseBlockFenceLine(':::callout type="danger"')).toBeNull();
    expect(parseBlockFenceLine(":::mystery")).toBeNull();
  });

  it("解析多行内容、块内 Markdown 与代码围栏内的 ::: 不提前闭合", () => {
    const segments = splitMarkdownBlocks(SAMPLE);
    const blocks = segments.filter((item) => item.type === "block");
    expect(blocks.map((item) => item.variant)).toEqual([...BLOCK_VARIANTS]);
    expect(blocks[0].content).toContain("第一行**重点**内容");
    expect(blocks[0].content).toContain("- 列表项");

    const withCode = `:::warning
说明

\`\`\`python
# :::info 代码中的字符不结束块
print(":::")
\`\`\`

> 引用
:::

后续段落`;
    const parsed = splitMarkdownBlocks(withCode);
    const block = parsed.find((item) => item.type === "block");
    expect(block?.variant).toBe("warning");
    expect(block?.content).toContain(":::info");
    expect(parsed.at(-1)?.type).toBe("markdown");
    expect(parsed.at(-1)?.content).toContain("后续段落");
  });

  it("未闭合块安全降级为普通 Markdown，不吞掉后续内容", () => {
    const broken = ":::warning\n未闭合内容\n\n## 后面的标题\n\n后续正文";
    const segments = splitMarkdownBlocks(broken);
    expect(segments.every((item) => item.type === "markdown")).toBe(true);
    const merged = segments.map((item) => item.content).join("\n");
    expect(merged).toContain(":::warning");
    expect(merged).toContain("## 后面的标题");
    expect(merged).toContain("后续正文");
  });
});

describe("MarkdownPreview 结构化块渲染与 XSS 防护", () => {
  it("渲染五种块及块内普通 Markdown", () => {
    const { container } = render(<MarkdownPreview content={SAMPLE} />);
    for (const def of BLOCK_TYPES) {
      const node = container.querySelector(`.mf-block-${def.variant}`);
      expect(node).toBeTruthy();
      expect(node?.getAttribute("role")).toBe("note");
      expect(node?.querySelector(".mf-block-title")?.textContent).toBe(def.label);
    }
    const important = container.querySelector(".mf-block-important");
    expect(important?.querySelector("strong")?.textContent).toBe("重点");
    expect(important?.querySelector("ul li")?.textContent).toBe("列表项");
    expect(container.textContent).toContain("数据结论 42%");
    expect(container.textContent).not.toContain(":::");
  });

  it("块内脚本与事件属性被消毒，不执行任意 HTML", () => {
    const malicious = `:::callout type="important"
<script>window.__xss = 1</script>
<img src="x" onerror="window.__xss = 2" />
[危险链接](javascript:alert(1))
:::

:::opinion
<iframe src="https://evil.example"></iframe>
:::`;
    const { container } = render(<MarkdownPreview content={malicious} />);
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("iframe")).toBeNull();
    expect(container.querySelector("img")?.getAttribute("onerror")).toBeNull();
    expect(container.querySelector('a[href^="javascript"]')).toBeNull();
    expect(container.querySelector(".mf-block-important")).toBeTruthy();
  });
});

describe("编辑器结构化块插入", () => {
  it("工具栏五个按钮把合法 Markdown 语法交给编辑器命令插入原文", () => {
    const insertBlock = vi.fn();
    const commands = { insertBlock } as unknown as EditorCommands;
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <EditorToolbar articleId="art-1" getCommands={() => commands} />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    for (const def of BLOCK_TYPES) {
      const button = screen.getByTestId(`insert-block-${def.variant}`);
      expect(button).toHaveAttribute("title", def.label);
      fireEvent.click(button);
    }
    expect(insertBlock.mock.calls.map((call) => call[0])).toEqual([...BLOCK_VARIANTS]);
    // 插入走编辑器命令（修改 Markdown 原文），不是编辑 iframe HTML
    expect(document.querySelector("iframe")).toBeNull();
  });
});
