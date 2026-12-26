import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";

import { MarkdownPreview } from "@/components/markdown/MarkdownPreview";

const CONTENT = `> 大家好，这里是**小奏技术**，觉得文章不错可以点个赞和关注

## 截图之后还要切三个工具：MSnip 想收拢的 Mac 截图工作流

正文内容。

### 一句话定位

小节内容。

## 它是不是你的候选

结尾判断。

## 参考来源

- [项目仓库](https://github.com/example/repo)`;

describe("公众号品牌版式预览", () => {
  it("branded 模式按 Token 渲染克制标题，不识别正文自然语言、不插入菱形分隔", () => {
    const { container } = render(<MarkdownPreview content={CONTENT} branded />);

    expect(container.querySelector(".mf-branded")).not.toBeNull();
    const headings = container.querySelectorAll("h2.mf-brand-section");
    expect(headings).toHaveLength(2);
    expect(headings[0].getAttribute("data-brand-style")).toBe("plain");
    expect(headings[0].getAttribute("data-brand-index")).toBeNull();
    expect(container.querySelectorAll("h3.mf-brand-sub")).toHaveLength(1);
    expect(container.querySelector("blockquote.mf-brand-author")).toBeNull();
    expect(container.querySelector(".mf-brand-divider")).toBeNull();
    expect(container.querySelector(".mf-brand-ending")).toBeNull();
    expect(container.textContent).not.toContain("◆ ◆ ◆");
    expect(container.querySelector(".mf-brand-references")).not.toBeNull();
  });

  it("开启关注引导时使用自定义文案并置于参考来源之前，且消毒仍生效", () => {
    const { container } = render(
      <MarkdownPreview
        content={`${CONTENT}\n\n<script>alert(1)</script>`}
        branded
        brandTokens={{ endingStyle: "follow", endingText: "感谢阅读，欢迎交流" }}
      />,
    );
    const ending = container.querySelector(".mf-brand-ending");
    const references = container.querySelector(".mf-brand-references");
    expect(ending).not.toBeNull();
    expect(references).not.toBeNull();
    expect(ending && references).toBeTruthy();
    if (ending && references) {
      expect(ending.compareDocumentPosition(references) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
    expect(screen.getByText("感谢阅读，欢迎交流")).toBeTruthy();
    expect(container.querySelector("script")).toBeNull();
  });

  it("默认模式不添加品牌装饰，且消毒仍生效", () => {
    const { container } = render(
      <MarkdownPreview content={`${CONTENT}\n\n<script>alert(1)</script>`} />,
    );
    expect(container.querySelector(".mf-branded")).toBeNull();
    expect(container.querySelector(".mf-brand-section")).toBeNull();
    expect(container.querySelector(".mf-brand-ending")).toBeNull();
    expect(container.querySelector("script")).toBeNull();
  });
});
