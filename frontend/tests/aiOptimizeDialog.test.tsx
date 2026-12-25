import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AiOptimizeDialog } from "@/components/editor/AiOptimizeDialog";
import { api } from "@/lib/api";

afterEach(() => vi.restoreAllMocks());

function renderDialog(props: Partial<Parameters<typeof AiOptimizeDialog>[0]> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <AiOptimizeDialog
        open
        onClose={() => {}}
        articleId="art-1"
        title="Rust 重写 VS Code"
        contentLength={1500}
        {...props}
      />
    </QueryClientProvider>,
  );
}

describe("AiOptimizeDialog", () => {
  it("按所选优化重点把整篇文章交给 AI（mode=optimize）并保存新版本", async () => {
    vi.spyOn(api, "getSettings").mockResolvedValue({ ai: { active_provider_id: "mock", providers: [] } } as never);
    const generate = vi.spyOn(api, "aiGenerate").mockResolvedValue({ id: "task-1" } as never);
    const wait = vi.spyOn(api, "waitTask").mockResolvedValue({
      id: "task-1",
      status: "SUCCESS",
      progress: 100,
      result: { version_no: 3, restored_images: 1, dropped_fact_tokens: [] },
    } as never);
    const onCompleted = vi.fn();

    renderDialog({ onCompleted });
    fireEvent.click(screen.getByRole("button", { name: /更像真实体验/ }));
    fireEvent.change(screen.getByLabelText("AI 优化补充要求"), {
      target: { value: "压缩第二节" },
    });

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "开始 AI 优化" }));
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(generate).toHaveBeenCalledWith({
      article_id: "art-1",
      mode: "optimize",
      instruction: expect.stringContaining("压缩第二节"),
    });
    expect(generate.mock.calls[0][0].instruction).toContain("真实使用场景");
    expect(wait).toHaveBeenCalledWith("task-1", expect.objectContaining({ intervalMs: 1000 }));
    expect(onCompleted).toHaveBeenCalledWith(
      expect.objectContaining({ version_no: 3, restored_images: 1 }),
    );
  });

  it("提交前先落盘未保存编辑", async () => {
    vi.spyOn(api, "getSettings").mockResolvedValue({ ai: { active_provider_id: "mock", providers: [] } } as never);
    vi.spyOn(api, "aiGenerate").mockResolvedValue({ id: "task-2" } as never);
    vi.spyOn(api, "waitTask").mockResolvedValue({
      id: "task-2", status: "SUCCESS", progress: 100, result: { version_no: 4 },
    } as never);
    const ensure = vi.fn().mockResolvedValue(undefined);

    renderDialog({ onEnsureSaved: ensure });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "开始 AI 优化" }));
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(ensure).toHaveBeenCalledTimes(1);
  });
});
