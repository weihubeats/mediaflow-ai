import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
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
});
