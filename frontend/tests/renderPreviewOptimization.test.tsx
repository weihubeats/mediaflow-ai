import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  DEFAULT_RENDER_PREVIEW_DEBOUNCE_MS,
  RENDER_PREVIEW_GC_TIME_MS,
  RENDER_PREVIEW_MAX_CACHE_ENTRIES,
  hashRenderText,
  pruneRenderPreviewCache,
  renderPreviewQueryKey,
  useRenderPreview,
  type UseRenderPreviewOptions,
} from "@/lib/render";

interface TransportStats {
  started: number;
  completed: number;
  aborted: number;
  signalUsed: number;
  lastBody: Record<string, unknown> | null;
  lastCompleted: Record<string, unknown> | null;
}

function makeText(n: number): string {
  const unit = "## 性能测试标题\n\n用于性能与防抖测试的正文，包含 **加粗** 与 `代码`。\n\n";
  let out = "";
  while (out.length < n) out += unit;
  return out.slice(0, n);
}

function installTransport(latencyMs: number): TransportStats {
  const stats: TransportStats = {
    started: 0,
    completed: 0,
    aborted: 0,
    signalUsed: 0,
    lastBody: null,
    lastCompleted: null,
  };
  const fetchMock = vi.fn((_input: unknown, init?: RequestInit) => {
    const body =
      init?.body && typeof init.body === "string"
        ? (JSON.parse(init.body) as Record<string, unknown>)
        : {};
    stats.started += 1;
    const signal = init?.signal ?? null;
    if (signal) stats.signalUsed += 1;
    return new Promise<Response>((resolve, reject) => {
      let done = false;
      const timer = setTimeout(() => {
        if (done) return;
        done = true;
        stats.completed += 1;
        stats.lastBody = body;
        const payload = {
          platform: String(body.platform ?? "generic"),
          theme: String(body.theme ?? "default"),
          title: String(body.title ?? ""),
          format: "generic_html",
          preview_html: `<html><body><p data-len="${String(body.markdown ?? "").length}" data-platform="${String(body.platform ?? "generic")}" data-theme="${String(body.theme ?? "default")}">ok</p></body></html>`,
          platform_html: "<p>ok</p>",
          text: "ok",
          markdown: String(body.markdown ?? ""),
          capabilities: {
            platform: String(body.platform ?? "generic"),
            label: "通用",
            html_mode: "document",
            supports: {},
            degradations: [],
          },
          degradations: [],
          warnings: [],
          errors: [],
          images: [],
          links: [],
          char_count: String(body.markdown ?? "").length,
          max_length: null,
          length_unit: "chars",
        };
        stats.lastCompleted = payload;
        resolve(
          new Response(JSON.stringify(payload), {
            status: 200,
            headers: { "content-type": "application/json" },
          }),
        );
      }, latencyMs);
      const onAbort = () => {
        if (done) return;
        done = true;
        clearTimeout(timer);
        stats.aborted += 1;
        reject(new DOMException("The operation was aborted.", "AbortError"));
      };
      if (signal) {
        if (signal.aborted) onAbort();
        else signal.addEventListener("abort", onAbort, { once: true });
      }
    });
  });
  vi.stubGlobal("fetch", fetchMock);
  return stats;
}

async function tick(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

function mountHook(initialProps: UseRenderPreviewOptions) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const utils = renderHook((props: UseRenderPreviewOptions) => useRenderPreview(props), {
    initialProps,
    wrapper,
  });
  return { ...utils, client };
}

function baseOptions(markdown: string): UseRenderPreviewOptions {
  return {
    markdown,
    title: "优化测试文章",
    platform: "generic",
    theme: null,
    authorBrand: null,
    imageMap: null,
  };
}

describe("编辑器实时预览性能优化", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("默认防抖 400ms；连续输入 100 次只渲染最后一次且可配置防抖时间", async () => {
    vi.useFakeTimers();
    expect(DEFAULT_RENDER_PREVIEW_DEBOUNCE_MS).toBe(400);
    const stats = installTransport(8);
    const base = baseOptions(makeText(30000));
    const { result, rerender, unmount } = mountHook(base);
    await tick(20); // 首屏预览立即请求
    expect(stats.started).toBe(1);

    let latestMarkdown = base.markdown;
    for (let i = 1; i <= 100; i += 1) {
      latestMarkdown = `${base.markdown}\n第 ${i} 次输入`;
      rerender({ ...base, markdown: latestMarkdown });
      await tick(50);
    }
    // 输入期间没有新请求
    expect(stats.started).toBe(1);

    // 停止输入 400ms 后只发一次请求，并展示最后一次内容
    await tick(420);
    await tick(30);
    expect(stats.started).toBe(2);
    expect(stats.completed).toBe(2);
    expect(stats.signalUsed).toBe(2);
    expect(result.current.data?.markdown).toBe(latestMarkdown);
    expect(result.current.data?.preview_html).toContain(`data-len="${latestMarkdown.length}"`);

    // 防抖时间可配置（100ms）
    const statsShort = installTransport(8);
    const shortHook = mountHook({ ...base, debounceMs: 100 });
    await tick(20);
    expect(statsShort.started).toBe(1);
    shortHook.rerender({ ...base, markdown: `${base.markdown}\n短防抖`, debounceMs: 100 });
    await tick(60);
    expect(statsShort.started).toBe(1);
    await tick(60);
    await tick(30);
    expect(statsShort.started).toBe(2);
    shortHook.unmount();
    unmount();
  });

  it("快速切换主题/平台合并为最后一次请求，最新一次请求拥有最终展示权", async () => {
    vi.useFakeTimers();
    const stats = installTransport(8);
    const base = baseOptions(makeText(3000));
    const { result, rerender, unmount } = mountHook(base);
    await tick(20);
    expect(stats.started).toBe(1);

    const themes = ["default", "clean", "serif", "dark", "minimal"];
    for (let i = 0; i < 20; i += 1) {
      rerender({ ...base, theme: themes[i % themes.length] });
      await tick(50);
    }
    expect(stats.started).toBe(1);

    await tick(420);
    await tick(30);
    expect(stats.started).toBe(2);
    expect(result.current.data?.theme).toBe("minimal");
    expect(stats.lastCompleted?.theme).toBe("minimal");

    const platforms = ["generic", "wechat", "zhihu", "wordpress", "x"];
    for (let i = 0; i < 10; i += 1) {
      rerender({ ...base, theme: "minimal", platform: platforms[i % platforms.length] });
      await tick(50);
    }
    expect(stats.started).toBe(2);
    await tick(420);
    await tick(30);
    expect(stats.started).toBe(3);
    expect(result.current.data?.platform).toBe("x");
    expect(result.current.data?.theme).toBe("minimal");
    expect(stats.lastCompleted?.platform).toBe("x");
    unmount();
  });

  it("请求进行中切换输入会通过 AbortSignal 取消旧请求，只保留最新结果", async () => {
    vi.useFakeTimers();
    const stats = installTransport(120);
    const base = baseOptions(makeText(3000));
    // debounceMs=0 用于快速触发两次真实并发请求，验证取消链路
    const { result, rerender, unmount } = mountHook({ ...base, debounceMs: 0 });
    await tick(5);
    await tick(140);
    expect(stats.completed).toBe(1);
    const completedBefore = stats.completed;

    rerender({ ...base, theme: "clean", debounceMs: 0 });
    await tick(10);
    expect(stats.started).toBe(2);
    rerender({ ...base, theme: "serif", debounceMs: 0 });
    await tick(10);
    expect(stats.started).toBe(3);
    expect(stats.aborted).toBeGreaterThanOrEqual(1);

    await tick(150);
    expect(stats.completed).toBe(completedBefore + 1);
    expect(stats.aborted).toBeGreaterThanOrEqual(1);
    expect(stats.signalUsed).toBe(stats.started);
    expect(result.current.data?.theme).toBe("serif");
    unmount();
  });

  it("离开页面时清理防抖计时器并中止在途请求", async () => {
    vi.useFakeTimers();
    const stats = installTransport(100);
    const base = baseOptions(makeText(3000));
    const first = mountHook({ ...base, debounceMs: 0 });
    await tick(5);
    await tick(140);
    expect(stats.completed).toBe(1);

    // 请求在途时卸载 → AbortSignal 中止
    first.rerender({ ...base, markdown: `${base.markdown}\n离开前输入`, debounceMs: 0 });
    await tick(5);
    expect(stats.started).toBe(2);
    first.unmount();
    await tick(150);
    expect(stats.aborted).toBe(1);
    expect(stats.completed).toBe(1);

    // 仍在防抖等待中卸载 → 计时器被清理，不会再发请求
    const stats2 = installTransport(20);
    const second = mountHook(base);
    await tick(30);
    const startedBeforeUnmount = stats2.started;
    second.rerender({ ...base, markdown: `${base.markdown}\n防抖中离开` });
    await tick(100);
    second.unmount();
    await tick(800);
    expect(stats2.started).toBe(startedBeforeUnmount);
  });

  it("缓存策略：正文用定长指纹做 Key，平台/主题/作者品牌隔离，gcTime 与条目上限受控", async () => {
    const longA = "甲".repeat(30000);
    const longB = `${longA.slice(0, -1)}乙`;
    const baseKey = renderPreviewQueryKey({
      markdown: longA,
      title: "标题",
      platform: "generic",
      theme: null,
      authorBrand: null,
    });
    const keyDifferentContent = renderPreviewQueryKey({
      markdown: longB,
      title: "标题",
      platform: "generic",
      theme: null,
      authorBrand: null,
    });
    const keyDifferentPlatform = renderPreviewQueryKey({
      markdown: longA,
      title: "标题",
      platform: "wechat",
      theme: null,
      authorBrand: null,
    });
    const keyDifferentTheme = renderPreviewQueryKey({
      markdown: longA,
      title: "标题",
      platform: "generic",
      theme: "clean",
      authorBrand: null,
    });
    const keyBrandA = renderPreviewQueryKey({
      markdown: longA,
      title: "标题",
      platform: "generic",
      theme: null,
      authorBrand: { author_name: "阿伟", default_theme: "clean" },
    });
    const keyBrandB = renderPreviewQueryKey({
      markdown: longA,
      title: "标题",
      platform: "generic",
      theme: null,
      authorBrand: { author_name: "小明", default_theme: "clean" },
    });
    const keyBrandSameDifferentOrder = renderPreviewQueryKey({
      markdown: longA,
      title: "标题",
      platform: "generic",
      theme: null,
      authorBrand: { default_theme: "clean", author_name: "阿伟" },
    });

    expect(keyDifferentContent).not.toEqual(baseKey);
    expect(keyDifferentPlatform).not.toEqual(baseKey);
    expect(keyDifferentTheme).not.toEqual(baseKey);
    expect(keyBrandA).not.toEqual(baseKey);
    expect(keyBrandA).not.toEqual(keyBrandB);
    expect(keyBrandSameDifferentOrder).toEqual(keyBrandA);

    // 完整正文不进入缓存键：30k 字正文的 Query Key 仍是定长指纹
    expect(JSON.stringify(baseKey).length).toBeLessThan(400);
    expect(JSON.stringify(baseKey)).not.toContain("甲甲甲");
    expect(hashRenderText(longA).length).toBeLessThan(32);
    expect(hashRenderText(longA)).not.toBe(hashRenderText(longB));

    expect(RENDER_PREVIEW_GC_TIME_MS).toBeLessThanOrEqual(60_000);
    expect(RENDER_PREVIEW_MAX_CACHE_ENTRIES).toBeLessThanOrEqual(12);

    // 超出上限时回收最旧且无订阅的条目
    const client = new QueryClient();
    for (let i = 0; i < 20; i += 1) {
      client.setQueryData(
        renderPreviewQueryKey({
          markdown: `内容 ${i}`,
          title: "标题",
          platform: "generic",
          theme: null,
        }),
        { markdown: `内容 ${i}` },
      );
    }
    expect(client.getQueryCache().findAll({ queryKey: ["render", "preview"] }).length).toBe(20);
    const removed = pruneRenderPreviewCache(client, RENDER_PREVIEW_MAX_CACHE_ENTRIES);
    expect(removed).toBe(8);
    const remaining = client.getQueryCache().findAll({ queryKey: ["render", "preview"] });
    expect(remaining.length).toBe(RENDER_PREVIEW_MAX_CACHE_ENTRIES);
    expect(JSON.stringify(remaining.map((q) => q.queryKey)).length).toBeLessThan(6000);
  });
});
