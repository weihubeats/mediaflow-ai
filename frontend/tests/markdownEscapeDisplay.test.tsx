import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { MarkdownPreview } from "@/components/markdown/MarkdownPreview";

const CONTENT = [
  "## **启动数字**怎么读",
  "",
  "**需要核对的是**写入模式与测量口径，不能只看单次演示结果。",
  "",
  "| 指标 | 数值 |",
  "| --- | --- |",
  "| 顺序写提升 | 42% |",
  "| 默认模式 | WAL |",
  "",
  "- 顺序写场景",
  "- 随机写场景",
  "",
  "1. 核对写入模式",
  "2. 评估维护成本",
  "",
  "[文档](https://example.com/openidea?x=1) 与行内代码 `openidea serve`。",
  "",
  "```python",
  "print(\"hello\")",
  "```",
].join("\n");

describe("Markdown 最终展示", () => {
  it("标题、加粗、表格、列表、链接与代码块均按 Markdown 渲染且不出现额外反斜杠", () => {
    const { container } = render(<MarkdownPreview content={CONTENT} />);

    const heading = container.querySelector("h2");
    expect(heading?.textContent).toBe("启动数字怎么读");
    expect(heading?.querySelector("strong")?.textContent).toBe("启动数字");
    expect(container.querySelector("p strong")?.textContent).toBe("需要核对的是");
    expect(container.querySelectorAll("table th").length).toBe(2);
    expect(container.textContent).toContain("42%");
    expect(container.querySelectorAll("ul li").length).toBe(2);
    expect(container.querySelectorAll("ol li").length).toBe(2);
    const link = container.querySelector("a");
    expect(link?.getAttribute("href")).toBe("https://example.com/openidea?x=1");
    expect(container.querySelector("pre code")?.textContent).toContain("print(\"hello\")");
    expect(container.textContent).not.toContain("\\");
  });
});
