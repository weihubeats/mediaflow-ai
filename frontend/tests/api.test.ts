import { afterEach, describe, expect, it, vi } from "vitest";

import { api, ApiError } from "@/lib/api";

function mockFetch(status: number, body: unknown, contentType = "application/json") {
  return vi.fn().mockResolvedValue(
    new Response(JSON.stringify(body), {
      status,
      headers: { "content-type": contentType },
    }),
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("api client", () => {
  it("parses JSON responses", async () => {
    vi.stubGlobal("fetch", mockFetch(200, { status: "ok" }));
    const result = await api.health();
    expect(result.status).toBe("ok");
  });

  it("throws ApiError with backend error shape", async () => {
    vi.stubGlobal("fetch", mockFetch(404, { code: "not_found", message: "文章不存在: x" }));
    await expect(api.getArticle("x")).rejects.toMatchObject({
      name: "ApiError",
      status: 404,
      code: "not_found",
      message: "文章不存在: x",
    } satisfies Partial<ApiError>);
  });

  it("maps FastAPI detail errors", async () => {
    vi.stubGlobal("fetch", mockFetch(422, { detail: "validation failed" }));
    await expect(api.health()).rejects.toMatchObject({ code: "http_error", status: 422 });
  });

  it("renderPreview 透传 AbortSignal，取消时中止请求", async () => {
    const controller = new AbortController();
    const fetchMock = vi.fn((_input: unknown, init?: RequestInit) => {
      expect(init?.signal).toBe(controller.signal);
      return new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () =>
          reject(new DOMException("The operation was aborted.", "AbortError")),
        );
      });
    });
    vi.stubGlobal("fetch", fetchMock);
    const pending = api.renderPreview({ markdown: "正文", platform: "generic" }, { signal: controller.signal });
    controller.abort();
    await expect(pending).rejects.toMatchObject({ name: "AbortError" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("waitTask resolves when task reaches terminal state", async () => {
    const states = [
      { status: "RUNNING", progress: 10 },
      { status: "RUNNING", progress: 60 },
      { status: "SUCCESS", progress: 100 },
    ];
    let call = 0;
    const fetchMock = vi.fn().mockImplementation(async () => {
      const state = states[Math.min(call, states.length - 1)];
      call += 1;
      return new Response(JSON.stringify({ id: "t1", ...state }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const ticks: string[] = [];
    const task = await api.waitTask("t1", { intervalMs: 1, onTick: (t) => ticks.push(t.status) });
    expect(task.status).toBe("SUCCESS");
    expect(ticks).toEqual(["RUNNING", "RUNNING", "SUCCESS"]);
  });
});
