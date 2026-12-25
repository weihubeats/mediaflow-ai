import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";

import { MarkdownPreview } from "@/components/markdown/MarkdownPreview";

const CONTENT = `> 大家好，这里是**小奏技术**，觉得文章不错可以点个赞和关注

## 截图之后还要切三个工具：MSnip 想收拢的 Mac 截图工作流

正文内容。

### 一句话定位

小节内容。

## 它是不是你的候选

结尾判断。`;

describe("公众号品牌版式预览", () => {
  it("branded 模式添加章节编号、作者栏、分隔线与结尾关注卡", () => {
    const { container } = render(<MarkdownPreview content={CONTENT} branded />);

    expect(container.querySelector(".mf-branded")).not.toBeNull();
    const headings = container.querySelectorAll("h2.mf-brand-section");
    expect(headings).toHaveLength(2);
    expect(headings[0].getAttribute("data-brand-index")).toBe("01");
    expect(headings[1].getAttribute("data-brand-index")).toBe("02");
    expect(container.querySelectorAll("h3.mf-brand-sub")).toHaveLength(1);
    expect(container.querySelector("blockquote.mf-brand-author")).not.toBeNull();
    expect(container.querySelector(".mf-brand-divider")?.textContent).toBe("◆ ◆ ◆");
    expect(container.querySelector(".mf-brand-ending-title")?.textContent).toBe("小奏技术");
    expect(screen.getByText(/欢迎点赞、在看与关注/)).toBeTruthy();
    expect(screen.getByText(/截图之后还要切三个工具/)).toBeTruthy();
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
