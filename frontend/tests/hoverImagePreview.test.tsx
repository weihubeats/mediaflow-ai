import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { HoverImagePreview, ImageDownloadButton } from "@/components/ui/HoverImagePreview";
import { downloadImageFile } from "@/lib/download";

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("HoverImagePreview", () => {
  it("悬停后自动放大显示原图，并支持 1:1 切换与移出关闭", () => {
    vi.useFakeTimers();
    render(
      <HoverImagePreview
        src="/files/images/auto/proj/demo.png"
        filename="demo.png"
        width={1600}
        height={900}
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
    expect(screen.getByText("demo.png · 1600×900")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /1:1/ }));
    expect(original.style.maxWidth).toBe("none");

    fireEvent.mouseLeave(trigger);
    act(() => vi.advanceTimersByTime(200));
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
