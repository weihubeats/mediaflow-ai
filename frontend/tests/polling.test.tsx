import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AssetsPage } from "@/pages/AssetsPage";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("Prompt 07 前端轮询", () => {
  it("资产页按 refetchInterval 自动轮询刷新列表", async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      let body: unknown = {};
      if (url.includes("/api/v1/assets")) {
        body = { items: [], total: 0, limit: 200, offset: 0 };
      }
      return new Response(JSON.stringify(body), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <AssetsPage />
      </QueryClientProvider>,
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    expect(screen.getByText(/0 张/)).toBeInTheDocument();
    expect(fetchMock.mock.calls[0][0]).toContain("category=manual");
    expect(screen.getByRole("button", { name: "主动下载" })).toHaveClass("bg-primary");
    const initialCalls = fetchMock.mock.calls.length;
    expect(initialCalls).toBe(1);

    // 3s 轮询间隔到达后应自动再次请求，无需用户操作
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3100);
    });
    expect(fetchMock.mock.calls.length).toBeGreaterThanOrEqual(initialCalls + 1);

    // 卸载后停止轮询（避免离开页面继续打接口）
    client.clear();
  });

  it("输入图片 URL 下载成功后清空输入框", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      const json = (body: unknown) =>
        new Response(JSON.stringify(body), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      if (url.includes("/api/v1/assets/download") && method === "POST") {
        return json({ id: "task-1", status: "PENDING" });
      }
      if (url.includes("/api/v1/tasks/task-1")) {
        return json({
          id: "task-1",
          status: "SUCCESS",
          result: { relative_path: "images/manual/2026/12/abc.png" },
        });
      }
      if (url.includes("/api/v1/assets")) {
        return json({ items: [], total: 0, limit: 500, offset: 0 });
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <AssetsPage />
      </QueryClientProvider>,
    );

    const input = screen.getByPlaceholderText(/图片 URL/);
    fireEvent.change(input, { target: { value: "https://example.com/a.png" } });
    fireEvent.click(screen.getByRole("button", { name: "下载" }));

    await waitFor(() => expect(input).toHaveValue(""));
    expect(await screen.findByText(/下载完成：images\/manual/)).toBeInTheDocument();
    client.clear();
  });
});
