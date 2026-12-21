import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TitleCandidatesPanel } from "@/components/editor/TitleCandidatesPanel";
import { AppLayout, NAV_ITEMS } from "@/components/layout/AppLayout";
import { DiffViewer } from "@/components/ui/DiffViewer";
import type { DiffSegment } from "@/lib/types";
import { useUiStore } from "@/stores/ui";

afterEach(() => {
  vi.unstubAllGlobals();
});

function renderWithProviders(ui: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Prompt 05 workbench UI", () => {
  it("defines the 10 primary navigation items in exact order", () => {
    expect(NAV_ITEMS.map((i) => i.label)).toEqual([
      "工作台",
      "文章管理",
      "创作中心",
      "素材中心",
      "热点探索",
      "图片资产",
      "个人风格",
      "发布中心",
      "Prompt 管理",
      "设置",
    ]);

    renderWithProviders(<AppLayout />);
    for (const item of NAV_ITEMS) {
      expect(screen.getByRole("link", { name: item.label })).toBeInTheDocument();
    }
  });

  it("renders DiffViewer in both split and inline modes", () => {
    const segments: DiffSegment[] = [
      {
        op: "equal",
        before: ["保持不变的首段。"],
        after: ["保持不变的首段。"],
      },
      {
        op: "replace",
        before: ["值得注意的是，旧表达偏空洞。"],
        after: ["直接给出实测结论。"],
      },
    ];

    render(<DiffViewer segments={segments} defaultMode="split" />);

    expect(screen.getByText("1 处变更")).toBeInTheDocument();
    expect(screen.getByText("直接给出实测结论。")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "行内 Diff" }));
    expect(screen.getByText(/值得注意的是，旧表达偏空洞。/)).toBeInTheDocument();
    expect(screen.getByText(/\+ 直接给出实测结论。/)).toBeInTheDocument();
  });

  it("renders TitleCandidatesPanel with type, AI score, reason, selection, and inline editing", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ id: "art-1", title: "updated" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      ),
    );

    const onSelect = vi.fn();
    renderWithProviders(
      <TitleCandidatesPanel
        articleId="art-1"
        currentTitle="旧标题"
        initialCandidates={[
          {
            title: "为什么 SQLite WAL 能撑起本地优先 AI 工作台？",
            type: "tech_value",
            formula: "痛点提问 + 核心技术锚点",
            score: 88,
            explanation: "直击独立开发者对 SQLite 并发能力的常见误区",
          },
        ]}
        onSelectTitle={onSelect}
      />,
    );

    expect(screen.getByText("技术价值型")).toBeInTheDocument();
    expect(screen.getByText("88.0")).toBeInTheDocument();
    expect(screen.getByText(/直击独立开发者/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "选择" }));
    await waitFor(() =>
      expect(onSelect).toHaveBeenCalledWith("为什么 SQLite WAL 能撑起本地优先 AI 工作台？"),
    );

    fireEvent.click(screen.getByRole("button", { name: "编辑" }));
    const editInput = screen.getByDisplayValue("为什么 SQLite WAL 能撑起本地优先 AI 工作台？");
    fireEvent.change(editInput, { target: { value: "SQLite WAL 实战：撑起本地优先工作台" } });
    fireEvent.click(screen.getByRole("button", { name: /保存并选用/ }));
    await waitFor(() =>
      expect(onSelect).toHaveBeenCalledWith("SQLite WAL 实战：撑起本地优先工作台"),
    );
  });

  it("manages toast lifecycle and 3-column collapse state in useUiStore", () => {
    const store = useUiStore.getState();
    const id = store.pushToast({ tone: "success", title: "终稿已确认" }, 0);
    expect(useUiStore.getState().toasts.some((t) => t.id === id)).toBe(true);
    store.dismissToast(id);
    expect(useUiStore.getState().toasts.some((t) => t.id === id)).toBe(false);

    const prevLeft = useUiStore.getState().runLeftOpen;
    store.toggleRunLeft();
    expect(useUiStore.getState().runLeftOpen).toBe(!prevLeft);
    store.toggleRunLeft();
  });
});
