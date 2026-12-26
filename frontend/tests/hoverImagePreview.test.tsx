import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { HoverImagePreview, ImageDownloadButton } from "@/components/ui/HoverImagePreview";
import { downloadImageFile } from "@/lib/download";

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("HoverImagePreview", () => {
  it("悬停后按原图比例居中放大，支持 1:1 切换与移出关闭", () => {
    vi.useFakeTimers();
    Object.defineProperty(window, "innerWidth", { value: 1280, configurable: true });
    Object.defineProperty(window, "innerHeight", { value: 800, configurable: true });
    render(
      <HoverImagePreview
        src="/files/images/auto/proj/demo.png"
        filename="demo.png"
        width={374}
        height={680}
      >
        <img src="/files/images/auto/proj/demo.png" alt="缩略图" />
      </HoverImagePreview>,
    );

    const trigger = screen.getByTestId("hover-image-trigger");
    fireEvent.mouseEnter(trigger);
    act(() => vi.advanceTimersByTime(120));

    const preview = screen.getByRole("dialog", { name: "原图预览" });
    const original = screen.getByTestId("hover-image-preview-img");
    expect(preview).toBeInTheDocument();
    expect(original).toHaveAttribute("src", "/files/images/auto/proj/demo.png");
    expect(screen.getByText("demo.png · 374×680")).toBeInTheDocument();

    // 竖图应保持原比例并完整落在视口内，不再出现大片空白或被裁切
    const style = preview.style;
    const stage = original.parentElement;
    expect(stage).not.toBeNull();
    const stageHeight = Number.parseInt(stage!.style.height, 10);
    const width = Number.parseInt(style.width, 10);
    const top = Number.parseInt(style.top, 10);
    expect(Math.abs(width / stageHeight - 374 / 680)).toBeLessThan(0.02);
    expect(top).toBeGreaterThanOrEqual(20);
    expect(top + stageHeight + 44 + 28).toBeLessThanOrEqual(780);

    fireEvent.click(screen.getByRole("button", { name: /1:1/ }));
    expect(original.style.maxWidth).toBe("none");

    fireEvent.mouseLeave(trigger);
    act(() => vi.advanceTimersByTime(400));
    expect(screen.queryByRole("dialog", { name: "原图预览" })).not.toBeInTheDocument();
  });

  it("点击缩略图可固定预览，Esc 与关闭按钮可退出", () => {
    vi.useFakeTimers();
    render(
      <HoverImagePreview src="/files/images/manual/2026/12/fixed.png" filename="fixed.png">
        <img src="/files/images/manual/2026/12/fixed.png" alt="缩略图" />
      </HoverImagePreview>,
    );

    const trigger = screen.getByTestId("hover-image-trigger");
    fireEvent.click(trigger);
    expect(screen.getByRole("dialog", { name: "原图预览" })).toBeInTheDocument();
    expect(screen.getByText(/已固定/)).toBeInTheDocument();

    fireEvent.mouseLeave(trigger);
    act(() => vi.advanceTimersByTime(500));
    expect(screen.getByRole("dialog", { name: "原图预览" })).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "原图预览" })).not.toBeInTheDocument();
  });

  it("下载原图时触发带原文件名的下载链接", async () => {
    const blob = new Blob(["png-bytes"], { type: "image/png" });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, blob: async () => blob }));
    vi.stubGlobal("URL", {
      ...URL,
      createObjectURL: vi.fn(() => "blob:original"),
      revokeObjectURL: vi.fn(),
    });
    let downloadedAs = "";
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      downloadedAs = this.download;
    });

    render(
      <ImageDownloadButton src="/files/images/manual/2026/12/abc.png" filename="abc.png" />,
    );
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "下载原图" }));
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(click).toHaveBeenCalledTimes(1);
    expect(downloadedAs).toBe("abc.png");
    expect(URL.createObjectURL).toHaveBeenCalledWith(blob);
  });

  it("下载失败时回退到直接链接下载", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("network")));
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});

    await downloadImageFile("/files/images/manual/2026/12/fallback.png");

    expect(click).toHaveBeenCalledTimes(1);
  });
});
