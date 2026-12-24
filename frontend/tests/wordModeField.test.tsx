import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  WordModeField,
  describeWordBudget,
  wordModePayload,
  type WordModeValue,
} from "@/components/generation/WordModeField";

const FREE: WordModeValue = { mode: "free", target: 1500, min: 1000, max: 2000 };

function renderField(value: WordModeValue, platform = "wechat") {
  const onChange = vi.fn();
  render(<WordModeField value={value} platform={platform} onChange={onChange} />);
  return onChange;
}

describe("WordModeField", () => {
  it("默认自由写作不显示目标字数输入", () => {
    renderField(FREE);
    expect(screen.queryByLabelText("目标字数")).toBeNull();
    expect(screen.getByText(/不限字数/)).toBeTruthy();
    expect((screen.getByLabelText("字数模式") as HTMLSelectElement).value).toBe("free");
  });

  it("切换到目标字数后显示输入框并可修改", () => {
    const onChange = renderField(FREE);
    fireEvent.change(screen.getByLabelText("字数模式"), {
      target: { value: "target" },
    });
    expect(onChange).toHaveBeenCalledWith({ ...FREE, mode: "target" });

    renderField({ ...FREE, mode: "target" });
    const input = screen.getByLabelText("目标字数") as HTMLInputElement;
    expect(input.value).toBe("1500");
  });

  it("字数范围显示上下限输入", () => {
    renderField({ ...FREE, mode: "range" });
    expect((screen.getByLabelText("字数下限") as HTMLInputElement).value).toBe("1000");
    expect((screen.getByLabelText("字数上限") as HTMLInputElement).value).toBe("2000");
  });

  it("平台上限模式显示平台硬性上限", () => {
    renderField({ ...FREE, mode: "platform_limit" }, "x");
    expect(screen.getByTestId("platform-word-limit").textContent).toContain("280");
  });

  it("平台没有字数上限时提示按自由写作处理", () => {
    renderField({ ...FREE, mode: "platform_limit" }, "wechat");
    expect(screen.getByTestId("platform-word-limit").textContent).toContain("没有内置字数上限");
  });

  it("请求字段映射：free 不带约束范围，range 带上下限", () => {
    expect(wordModePayload(FREE)).toEqual({ word_mode: "free" });
    expect(wordModePayload({ ...FREE, mode: "target" })).toEqual({
      target_words: 1500,
      word_mode: "target",
    });
    expect(wordModePayload({ ...FREE, mode: "range" })).toEqual({
      target_words: 1500,
      word_mode: "range",
      word_min: 1000,
      word_max: 2000,
    });
    expect(wordModePayload({ ...FREE, mode: "platform_limit" })).toEqual({
      target_words: 1500,
      word_mode: "platform_limit",
    });
  });
});

describe("describeWordBudget", () => {
  it("自由写作不宣称目标字数", () => {
    expect(describeWordBudget({ word_mode: "free" }, 1500)).toBe("自由篇幅（不限字数）");
    expect(describeWordBudget(undefined, 1500)).toBe("自由篇幅（不限字数）");
    expect(describeWordBudget({}, 3000)).toBe("自由篇幅（不限字数）");
  });

  it("目标/范围/平台上限按模式描述", () => {
    expect(describeWordBudget({ word_mode: "target" }, 3000)).toBe("目标 3000 字");
    expect(
      describeWordBudget({ word_mode: "range", word_min: 1500, word_max: 2600 }, 2000),
    ).toBe("1500～2600 字");
    expect(
      describeWordBudget({ word_mode: "range", word_min: 0, word_max: 0 }, 2000),
    ).toBe("字数范围");
    expect(describeWordBudget({ word_mode: "platform_limit" }, 800, "x")).toBe("平台上限 280 字");
    expect(describeWordBudget({ word_mode: "platform_limit" }, 800, "wechat")).toBe(
      "平台字数上限",
    );
  });
});
