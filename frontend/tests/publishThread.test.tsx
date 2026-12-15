import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PublishRequestsPanel } from "@/components/publish/PublishRequestsPanel";
import { ThreadComposer } from "@/components/publish/ThreadComposer";
import { PublishPage } from "@/pages/PublishPage";
import { StudioPage } from "@/pages/StudioPage";
import type {
  PublishProviderCapability,
  PublishProvidersResponse,
  PublishRequestItem,
} from "@/lib/types";
import { twitterWeightedLength } from "@/lib/twitter";
import { useUiStore } from "@/stores/ui";

afterEach(() => {
  vi.unstubAllGlobals();
  useUiStore.setState({ toasts: [] });
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function makeTwitterCapability(): PublishProviderCapability {
  return {
    platform: "twitter",
    name: "twitter",
    label: "X / Twitter",
    description:
      "经 X API v2 以 OAuth 1.0a 用户上下文发布单条推文或推文串（仅文本，单条 280 加权长度限制；当前 API 不支持 X 长文发布）",
    implementation: "real_publish",
    mode: "real_publish",
    status: "real_publish",
    status_label: "已实现真实发布",
    reason: "授权配置完整，可调用平台官方 API 发布",
    configured: true,
    missing: [],
    required_fields: ["consumer_key", "consumer_secret", "access_token", "access_token_secret"],
    can_publish: true,
    supports_manual_export: true,
    manual_export_formats: ["markdown", "zip", "html", "txt", "pdf", "docx"],
    formats: ["plain_text"],
    limits: { max_length: 280, length_unit: "weighted", thread_max_tweets: 100 },
    content_modes: [
      { key: "single", label: "单条推文", supported: true, available: true, max_length: 280 },
      { key: "thread", label: "推文串", supported: true, available: true, max_length: 280 },
      {
        key: "long_form",
        label: "X 长文",
        supported: false,
        available: false,
        reason:
          "当前 X API v2 /2/tweets 不支持长文（Article）发布，普通账户权限也无对应接口；请使用单条推文或推文串，推文串不会被伪装成长文",
      },
    ],
    supports_thread: true,
    warnings: ["X 发布当前仅发送文本，图片请在客户端补充或使用媒体上传"],
  };
}

function makeCap(
  platform: string,
  label: string,
  mode: PublishProviderCapability["mode"],
): PublishProviderCapability {
  return {
    platform,
    name: platform,
    label,
    description: `${label} 描述`,
    implementation:
      mode === "manual_export_only"
        ? "manual_export"
        : mode === "unsupported"
          ? "unsupported"
          : "real_publish",
    mode,
    status: mode,
    status_label:
      mode === "real_publish"
        ? "已实现真实发布"
        : mode === "requires_authorization"
          ? "需要用户授权"
          : mode === "unsupported"
            ? "当前平台 API 不支持"
            : "仅支持手动导出",
    reason: "能力说明",
    configured: mode !== "requires_authorization",
    missing: mode === "requires_authorization" ? ["app_id"] : [],
    required_fields: [],
    can_publish: mode === "real_publish",
    supports_manual_export: true,
    manual_export_formats: ["markdown"],
    formats: ["plain_text"],
    limits: {},
    content_modes: [],
    supports_thread: platform === "twitter",
    warnings: [],
  };
}

const PROVIDERS: PublishProvidersResponse = {
  providers: [
    makeCap("local_markdown", "本地导出", "manual_export_only"),
    makeCap("wechat", "微信公众号", "requires_authorization"),
    makeTwitterCapability(),
    makeCap("wordpress", "WordPress", "requires_authorization"),
    makeCap("zhihu", "知乎", "unsupported"),
    makeCap("xiaohongshu", "小红书", "unsupported"),
  ],
  export_formats: [
    { key: "markdown", label: "Markdown" },
    { key: "zip", label: "Markdown + 图片 ZIP" },
    { key: "html", label: "HTML" },
    { key: "txt", label: "TXT" },
    { key: "pdf", label: "PDF" },
    { key: "docx", label: "DOCX" },
  ],
};

const ARTICLE = {
  id: "art-1",
  title: "发布中心测试文章",
  status: "draft",
  tags: [],
  current_version_no: 2,
  content: "## 标题\n\n第一段第一句。第一段第二句。\n\n第二段内容。",
  created_at: "2026-12-15T07:00:00Z",
  updated_at: "2026-12-15T08:00:00Z",
  last_version_at: "2026-12-15T08:00:00Z",
};

interface Call {
  method: string;
  path: string;
  body: Record<string, unknown> | null;
}

function buildThreadPreview(body: Record<string, unknown> | null) {
  const options = (body?.options ?? {}) as { first_tweet?: string; ending?: string };
  const tweets = [
    {
      text: "发布中心测试文章",
      weighted_length: twitterWeightedLength("发布中心测试文章"),
      max_length: 280,
      source: {
        article_id: "art-1",
        article_version_no: 2,
        paragraph_indices: [],
        origins: ["title"],
        block_kinds: ["title"],
        split_levels: ["sentence"],
      },
    },
    {
      text: "第一段第一句。第一段第二句。",
      weighted_length: twitterWeightedLength("第一段第一句。第一段第二句。"),
      max_length: 280,
      source: {
        article_id: "art-1",
        article_version_no: 2,
        paragraph_indices: [0],
        origins: ["article"],
        block_kinds: ["paragraph"],
        split_levels: ["sentence"],
      },
    },
    {
      text: "第二段内容。",
      weighted_length: twitterWeightedLength("第二段内容。"),
      max_length: 280,
      source: {
        article_id: "art-1",
        article_version_no: 2,
        paragraph_indices: [1],
        origins: ["article"],
        block_kinds: ["paragraph"],
        split_levels: ["sentence"],
      },
    },
  ];
  if (options.first_tweet) {
    tweets.unshift({
      text: options.first_tweet,
      weighted_length: twitterWeightedLength(options.first_tweet),
      max_length: 280,
      source: {
        article_id: "art-1",
        article_version_no: 2,
        paragraph_indices: [],
        origins: ["custom_first"],
        block_kinds: [],
        split_levels: ["manual"],
      },
    });
  }
  if (options.ending) {
    tweets.push({
      text: options.ending,
      weighted_length: twitterWeightedLength(options.ending),
      max_length: 280,
      source: {
        article_id: "art-1",
        article_version_no: 2,
        paragraph_indices: [],
        origins: ["ending"],
        block_kinds: [],
        split_levels: ["manual"],
      },
    });
  }
  return {
    article_id: "art-1",
    article_title: ARTICLE.title,
    article_version_no: 2,
    platform: "twitter",
    provider: "X / Twitter",
    capability: makeTwitterCapability(),
    mode: tweets.length > 1 ? "thread" : "single",
    max_length: 280,
    length_unit: "weighted",
    tweets: tweets.map((tweet, index) => ({ ...tweet, index, position: index, exceeds: false })),
    tweet_count: tweets.length,
    total_weighted_length: tweets.reduce((sum, tweet) => sum + tweet.weighted_length, 0),
    paragraph_count: 2,
    truncated: false,
    long_form_supported: false,
    warnings: ["已按语义拆分为 3 条推文，将以回复链（Thread）形式逐条发布"],
    errors: [],
    options: { first_tweet: options.first_tweet ?? "", ending: options.ending ?? "" },
    publishable: true,
  };
}

function makePublishedRequest(body: Record<string, unknown>): PublishRequestItem {
  const rawTweets = (body.tweets ?? []) as Array<{ text: string; source?: unknown }>;
  const tweets = rawTweets.map((tweet, index) => ({
    id: `tweet-row-${index}`,
    position: index,
    text: tweet.text,
    weighted_length: twitterWeightedLength(tweet.text),
    max_length: 280,
    status: "SUCCESS" as const,
    status_label: "已发布",
    source: (tweet.source ?? {
      article_id: "art-1",
      paragraph_indices: [0],
      origins: ["article"],
    }) as PublishRequestItem["tweets"][number]["source"],
    platform_tweet_id: `tw-${index + 1}`,
    platform_url: `https://x.com/i/web/status/tw-${index + 1}`,
    in_reply_to_tweet_id: index > 0 ? `tw-${index}` : "",
    error_message: null,
    attempt_count: 1,
    published_at: "2026-12-15T10:00:00Z",
  }));
  return {
    id: "req-pk-1",
    publish_request_id: "req-pk-1",
    request_id: String(body.request_id ?? "req-1"),
    article_id: "art-1",
    article_title: ARTICLE.title,
    article_version_no: 2,
    platform: "twitter",
    mode: tweets.length > 1 ? "thread" : "single",
    status: "SUCCESS",
    status_label: "发布成功",
    total_tweets: tweets.length,
    tweet_count: tweets.length,
    published_count: tweets.length,
    failed_count: 0,
    unknown_count: 0,
    pending_count: 0,
    error_message: null,
    root_tweet_id: "tw-1",
    root_url: "https://x.com/i/web/status/tw-1",
    article_snapshot: {
      title: ARTICLE.title,
      content: ARTICLE.content,
      version_no: 2,
      snapshot_at: "2026-12-15T10:00:00Z",
    },
    options: (body.options as Record<string, unknown>) ?? {},
    tweets,
    created_at: "2026-12-15T10:00:00Z",
    updated_at: "2026-12-15T10:00:00Z",
    completed_at: "2026-12-15T10:00:00Z",
  };
}

function renderWithProviders(ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

function installPublishThreadFetch(calls: Call[], state: { requests: PublishRequestItem[] }) {
  const fetchMock = vi.fn(async (input: unknown, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const method = init?.method ?? "GET";
    const body =
      init?.body && typeof init.body === "string"
        ? (JSON.parse(init.body) as Record<string, unknown>)
        : null;
    calls.push({ method, path: url.pathname + url.search, body });

    if (url.pathname === "/api/v1/articles" && method === "GET") {
      return jsonResponse({ items: [ARTICLE], total: 1, limit: 100, offset: 0 });
    }
    if (url.pathname === "/api/v1/articles/art-1" && method === "GET") {
      return jsonResponse(ARTICLE);
    }
    if (url.pathname === "/api/v1/publish/providers") {
      return jsonResponse(PROVIDERS);
    }
    if (url.pathname === "/api/v1/publish/records") {
      return jsonResponse([]);
    }
    if (url.pathname === "/api/v1/publish/requests" && method === "GET") {
      return jsonResponse(state.requests);
    }
    if (url.pathname === "/api/v1/publish/preview" && method === "POST") {
      return jsonResponse({
        article_id: "art-1",
        article_title: ARTICLE.title,
        platform: "twitter",
        provider: "X / Twitter",
        format: "plain_text",
        title: "",
        content: "X 单条预览文本",
        char_count: 24,
        max_length: 280,
        length_unit: "weighted",
        suggested_mode: "single",
        long_form_supported: false,
        warnings: ["X 发布当前仅发送文本，图片请在客户端补充或使用媒体上传"],
        errors: [],
        images: [],
        links: [],
        capability: makeTwitterCapability(),
        publishable: true,
      });
    }
    if (url.pathname === "/api/v1/publish/thread/preview" && method === "POST") {
      return jsonResponse(buildThreadPreview(body));
    }
    if (url.pathname === "/api/v1/publish/thread" && method === "POST") {
      const request = makePublishedRequest(body ?? {});
      state.requests = [request, ...state.requests];
      return jsonResponse(request);
    }
    return jsonResponse({ code: "not_found", message: `未模拟: ${method} ${url.pathname}` }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("Prompt 05 X/Twitter 产品语义与 ThreadComposer", () => {
  it("区分单条推文/推文串/不支持的 X 长文，并完成编辑、排序、预览与发布", async () => {
    const calls: Call[] = [];
    const state: { requests: PublishRequestItem[] } = { requests: [] };
    installPublishThreadFetch(calls, state);
    renderWithProviders(<PublishPage />);
    await screen.findByText("发布任务记录（0）");

    fireEvent.click(await screen.findByRole("button", { name: /X \/ Twitter/ }));
    await screen.findByText("X 单条预览文本");

    // 产品语义：三种方式明确区分，长文明确禁用并说明原因
    expect(screen.getByRole("tab", { name: "单条推文" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "推文串" })).toBeInTheDocument();
    const longFormButton = screen.getByRole("button", { name: /X 长文（当前 API 不支持）/ });
    expect(longFormButton).toBeDisabled();
    expect(
      screen.getByText(/当前 X API v2 \/2\/tweets 不支持长文（Article）发布/),
    ).toBeInTheDocument();
    expect(screen.getByText(/推文串不会被伪装成长文/)).toBeInTheDocument();

    // 切换到推文串 → ThreadComposer 加载语义拆分结果
    fireEvent.click(screen.getByRole("tab", { name: "推文串" }));
    const firstTweet = (await screen.findByLabelText("推文 1")) as HTMLTextAreaElement;
    expect(firstTweet.value).toBe("发布中心测试文章");
    expect(screen.getByText("来源：文章标题")).toBeInTheDocument();
    expect(screen.getByText("来源：段落 1")).toBeInTheDocument();
    expect(screen.getByText("来源：段落 2")).toBeInTheDocument();
    expect(screen.getAllByText(/加权 28\/280/).length).toBeGreaterThan(0);

    // 逐条编辑：加权长度实时更新
    const secondTweet = screen.getByLabelText("推文 2") as HTMLTextAreaElement;
    fireEvent.change(secondTweet, { target: { value: "修改后的推文内容" } });
    const expectedWeight = twitterWeightedLength("修改后的推文内容");
    expect(screen.getAllByText(`加权 ${expectedWeight}/280`).length).toBeGreaterThan(0);

    // 拖动/按钮调整顺序：把第 1 条移到第 2 位
    fireEvent.click(screen.getByRole("button", { name: "下移推文 1" }));
    await waitFor(() => {
      expect((screen.getByLabelText("推文 1") as HTMLTextAreaElement).value).toBe(
        "修改后的推文内容",
      );
      expect((screen.getByLabelText("推文 2") as HTMLTextAreaElement).value).toBe(
        "发布中心测试文章",
      );
    });

    // 拖动排序：把当前第 1 条拖到第 2 位（再换回来）
    const tweet0 = screen.getByTestId("thread-tweet-0");
    const tweet1 = screen.getByTestId("thread-tweet-1");
    fireEvent.dragStart(tweet0);
    fireEvent.dragOver(tweet1);
    fireEvent.drop(tweet1);
    await waitFor(() => {
      expect((screen.getByLabelText("推文 1") as HTMLTextAreaElement).value).toBe(
        "发布中心测试文章",
      );
    });

    // 自定义第一条 + 结尾引导 → 重新拆分并保留来源标记
    fireEvent.change(screen.getByLabelText("自定义第一条推文"), {
      target: { value: "自定义开头：先说结论。" },
    });
    fireEvent.change(screen.getByLabelText("结尾引导"), {
      target: { value: "欢迎关注，获取更多工程实践。" },
    });
    fireEvent.click(screen.getByRole("button", { name: /重新拆分/ }));
    await waitFor(() => {
      expect((screen.getByLabelText("推文 1") as HTMLTextAreaElement).value).toBe(
        "自定义开头：先说结论。",
      );
    });
    const recomposeCall = calls
      .filter((call) => call.path === "/api/v1/publish/thread/preview")
      .at(-1);
    expect(recomposeCall?.body?.options).toMatchObject({
      first_tweet: "自定义开头：先说结论。",
      ending: "欢迎关注，获取更多工程实践。",
    });
    expect(screen.getByText("自定义第一条")).toBeInTheDocument();
    expect(screen.getByText("结尾引导")).toBeInTheDocument();
    const lastTweet = screen.getByLabelText("推文 5") as HTMLTextAreaElement;
    expect(lastTweet.value).toBe("欢迎关注，获取更多工程实践。");

    // 发布前预览
    fireEvent.click(screen.getByRole("button", { name: /发布前预览/ }));
    expect(await screen.findByTestId("thread-preview")).toBeInTheDocument();
    expect(screen.getAllByText("自定义开头：先说结论。").length).toBeGreaterThan(0);
    fireEvent.click(screen.getAllByRole("button", { name: /返回编辑/ })[0]);

    // 发布推文串：携带 request_id、编辑后的推文顺序与来源关联
    const publishButton = screen.getByRole("button", { name: /发布推文串（5 条）/ });
    fireEvent.click(publishButton);
    await waitFor(() => {
      expect(calls.some((call) => call.method === "POST" && call.path === "/api/v1/publish/thread")).toBe(
        true,
      );
    });
    const publishCall = calls.find(
      (call) => call.method === "POST" && call.path === "/api/v1/publish/thread",
    );
    expect(typeof publishCall?.body?.request_id).toBe("string");
    expect(String(publishCall?.body?.request_id).length).toBeGreaterThan(8);
    const sentTweets = publishCall?.body?.tweets as Array<{
      text: string;
      source: { paragraph_indices: number[]; origins: string[] };
    }>;
    expect(sentTweets.map((tweet) => tweet.text)).toEqual([
      "自定义开头：先说结论。",
      "发布中心测试文章",
      "第一段第一句。第一段第二句。",
      "第二段内容。",
      "欢迎关注，获取更多工程实践。",
    ]);
    expect(sentTweets[1].source.origins).toContain("title");
    expect(sentTweets[2].source.paragraph_indices).toEqual([0]);
    expect(publishCall?.body?.mark_published).toBe(true);
    await waitFor(() => {
      const toasts = useUiStore.getState().toasts;
      expect(toasts.some((toast) => toast.title === "推文串发布成功")).toBe(true);
    });
    await waitFor(() => {
      expect(screen.getByText("发布任务记录（1）")).toBeInTheDocument();
    });
  });

  it("重复点击发布时只提交一次请求", async () => {
    const calls: Call[] = [];
    const deferred: { resolve: ((response: Response) => void) | null } = { resolve: null };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: unknown, init?: RequestInit) => {
        const url = new URL(String(input), "http://localhost");
        const method = init?.method ?? "GET";
        const body =
          init?.body && typeof init.body === "string"
            ? (JSON.parse(init.body) as Record<string, unknown>)
            : null;
        calls.push({ method, path: url.pathname, body });
        if (url.pathname === "/api/v1/publish/thread/preview") {
          return jsonResponse(buildThreadPreview(body));
        }
        if (url.pathname === "/api/v1/publish/thread" && method === "POST") {
          return new Promise<Response>((resolve) => {
            deferred.resolve = () => resolve(jsonResponse(makePublishedRequest(body ?? {})));
          });
        }
        return jsonResponse({ code: "not_found", message: "未模拟" }, 404);
      }),
    );

    renderWithProviders(
      <ThreadComposer articleId="art-1" articleTitle={ARTICLE.title} markPublished />,
    );
    const publishButton = await screen.findByRole("button", { name: /发布推文串（3 条）/ });
    fireEvent.click(publishButton);
    fireEvent.click(publishButton);
    fireEvent.click(publishButton);
    await waitFor(() => {
      expect(calls.filter((call) => call.path === "/api/v1/publish/thread").length).toBe(1);
    });
    expect(screen.getByRole("button", { name: /发布推文串（3 条）/ })).toBeDisabled();
    deferred.resolve?.(jsonResponse({}));
    await waitFor(() => {
      const toasts = useUiStore.getState().toasts;
      expect(toasts.some((toast) => toast.title === "推文串发布成功")).toBe(true);
    });
  });
});

describe("Prompt 05 发布任务记录与失败重试/未知确认", () => {
  it("展示逐条状态、平台 ID/URL、失败原因，并支持重试失败部分与人工确认", async () => {
    const calls: Call[] = [];
    const requests: PublishRequestItem[] = [
      {
        id: "req-a",
        publish_request_id: "req-a",
        request_id: "req-a",
        article_id: "art-1",
        article_title: "部分失败文章",
        article_version_no: 2,
        platform: "twitter",
        mode: "thread",
        status: "PARTIAL_SUCCESS",
        status_label: "部分成功",
        total_tweets: 3,
        published_count: 1,
        failed_count: 1,
        unknown_count: 0,
        pending_count: 1,
        error_message: "X/Twitter 发布失败（HTTP 401）：Unauthorized",
        root_tweet_id: "t1",
        root_url: "https://x.com/i/web/status/t1",
        article_snapshot: { title: "部分失败文章", version_no: 2, snapshot_at: "2026-12-15T10:00:00Z" },
        tweets: [
          {
            id: "a-0",
            position: 0,
            text: "第一条已发布",
            weighted_length: 14,
            max_length: 280,
            status: "SUCCESS",
            status_label: "已发布",
            source: { paragraph_indices: [0], origins: ["article"] },
            platform_tweet_id: "t1",
            platform_url: "https://x.com/i/web/status/t1",
            in_reply_to_tweet_id: "",
            error_message: null,
            attempt_count: 1,
            published_at: "2026-12-15T10:00:00Z",
          },
          {
            id: "a-1",
            position: 1,
            text: "第二条失败内容",
            weighted_length: 16,
            max_length: 280,
            status: "FAILED",
            status_label: "发布失败",
            source: { paragraph_indices: [1], origins: ["article"] },
            platform_tweet_id: "",
            platform_url: "",
            in_reply_to_tweet_id: "t1",
            error_message: "X/Twitter 发布失败（HTTP 401）：Unauthorized",
            attempt_count: 1,
            published_at: null,
          },
          {
            id: "a-2",
            position: 2,
            text: "第三条待发布",
            weighted_length: 14,
            max_length: 280,
            status: "PENDING",
            status_label: "待发布",
            source: { paragraph_indices: [2], origins: ["article"] },
            platform_tweet_id: "",
            platform_url: "",
            in_reply_to_tweet_id: "",
            error_message: null,
            attempt_count: 0,
            published_at: null,
          },
        ],
        created_at: "2026-12-15T10:00:00Z",
        updated_at: "2026-12-15T10:00:00Z",
        completed_at: "2026-12-15T10:00:00Z",
      },
      {
        id: "req-b",
        publish_request_id: "req-b",
        request_id: "req-b",
        article_id: "art-1",
        article_title: "状态未知文章",
        article_version_no: 3,
        platform: "twitter",
        mode: "thread",
        status: "UNKNOWN",
        status_label: "状态未知",
        total_tweets: 2,
        published_count: 0,
        failed_count: 0,
        unknown_count: 2,
        pending_count: 0,
        error_message: "X/Twitter 发布请求超时，平台可能已接收，状态未知",
        root_tweet_id: "",
        root_url: "",
        article_snapshot: { title: "状态未知文章", version_no: 3, snapshot_at: "2026-12-15T10:05:00Z" },
        tweets: [
          {
            id: "b-0",
            position: 0,
            text: "可能已接收的第一条",
            weighted_length: 20,
            max_length: 280,
            status: "UNKNOWN",
            status_label: "状态未知",
            source: { paragraph_indices: [0], origins: ["article"] },
            platform_tweet_id: "",
            platform_url: "",
            in_reply_to_tweet_id: "",
            error_message: "X/Twitter 发布请求超时，平台可能已接收，状态未知",
            attempt_count: 1,
            published_at: null,
          },
          {
            id: "b-1",
            position: 1,
            text: "可能已接收的第二条",
            weighted_length: 20,
            max_length: 280,
            status: "UNKNOWN",
            status_label: "状态未知",
            source: { paragraph_indices: [1], origins: ["article"] },
            platform_tweet_id: "",
            platform_url: "",
            in_reply_to_tweet_id: "",
            error_message: "X/Twitter 发布请求超时，平台可能已接收，状态未知",
            attempt_count: 1,
            published_at: null,
          },
        ],
        created_at: "2026-12-15T10:05:00Z",
        updated_at: "2026-12-15T10:05:00Z",
        completed_at: "2026-12-15T10:05:00Z",
      },
    ];

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: unknown, init?: RequestInit) => {
        const url = new URL(String(input), "http://localhost");
        const method = init?.method ?? "GET";
        const body =
          init?.body && typeof init.body === "string"
            ? (JSON.parse(init.body) as Record<string, unknown>)
            : null;
        calls.push({ method, path: url.pathname, body });
        if (url.pathname === "/api/v1/publish/requests" && method === "GET") {
          return jsonResponse(requests);
        }
        if (url.pathname === "/api/v1/publish/requests/req-a/retry" && method === "POST") {
          return jsonResponse({
            ...requests[0],
            status: "SUCCESS",
            status_label: "发布成功",
            published_count: 3,
            failed_count: 0,
            pending_count: 0,
            error_message: null,
            tweets: requests[0].tweets.map((tweet) => ({
              ...tweet,
              status: "SUCCESS",
              platform_tweet_id: tweet.platform_tweet_id || "t2",
              platform_url: tweet.platform_url || "https://x.com/i/web/status/t2",
            })),
          });
        }
        if (url.pathname.endsWith("/confirm") && method === "POST") {
          return jsonResponse({
            ...requests[1],
            status: "PARTIAL_SUCCESS",
            status_label: "部分成功",
            error_message: null,
          });
        }
        return jsonResponse({ code: "not_found", message: "未模拟" }, 404);
      }),
    );

    renderWithProviders(<PublishRequestsPanel />);
    expect(await screen.findByText("发布任务记录（2）")).toBeInTheDocument();
    const requestA = screen.getByTestId("publish-request-req-a");
    const requestB = screen.getByTestId("publish-request-req-b");

    // 发布文章、版本、平台、推文数量、逐条状态、平台 ID/URL、失败原因
    expect(within(requestA).getByText("部分失败文章")).toBeInTheDocument();
    expect(within(requestA).getByText(/v2 · X \/ Twitter · 推文串 · 3 条/)).toBeInTheDocument();
    expect(within(requestA).getByText("部分成功")).toBeInTheDocument();
    expect(within(requestA).getByText(/成功 1\/3/)).toBeInTheDocument();
    expect(within(requestA).getByText("第一条已发布")).toBeInTheDocument();
    expect(within(requestA).getByText("来源：段落 1")).toBeInTheDocument();
    expect(within(requestA).getByRole("link", { name: /推文 t1/ })).toHaveAttribute(
      "href",
      "https://x.com/i/web/status/t1",
    );
    expect(
      within(requestA).getAllByText("X/Twitter 发布失败（HTTP 401）：Unauthorized").length,
    ).toBeGreaterThan(0);
    expect(within(requestA).getByText("第二条失败内容")).toBeInTheDocument();

    // 重试失败部分
    fireEvent.click(within(requestA).getByRole("button", { name: /重试失败部分/ }));
    await waitFor(() => {
      expect(
        calls.some(
          (call) => call.method === "POST" && call.path === "/api/v1/publish/requests/req-a/retry",
        ),
      ).toBe(true);
    });
    await waitFor(() => {
      expect(useUiStore.getState().toasts.some((toast) => toast.title === "重试完成：成功")).toBe(
        true,
      );
    });

    // 状态未知：填写平台 URL 确认已发布
    expect(within(requestB).getByText("状态未知文章")).toBeInTheDocument();
    const urlInput = within(requestB).getByLabelText("推文 1 平台 ID 或 URL");
    fireEvent.change(urlInput, { target: { value: "https://x.com/user/status/999" } });
    fireEvent.click(within(requestB).getAllByRole("button", { name: "确认已发布" })[0]);
    await waitFor(() => {
      expect(
        calls.some(
          (call) =>
            call.method === "POST" &&
            call.path === "/api/v1/publish/requests/req-b/tweets/0/confirm",
        ),
      ).toBe(true);
    });
    const confirmPublished = calls.find(
      (call) =>
        call.method === "POST" && call.path === "/api/v1/publish/requests/req-b/tweets/0/confirm",
    );
    expect(confirmPublished?.body).toEqual({
      action: "published",
      url: "https://x.com/user/status/999",
    });

    // 确认未发布（第二条）
    const notPublishedButtons = within(requestB).getAllByRole("button", { name: "确认未发布" });
    fireEvent.click(notPublishedButtons[1]);
    await waitFor(() => {
      expect(
        calls.some(
          (call) =>
            call.method === "POST" &&
            call.path === "/api/v1/publish/requests/req-b/tweets/1/confirm",
        ),
      ).toBe(true);
    });
    const confirmNotPublished = calls.find(
      (call) =>
        call.method === "POST" && call.path === "/api/v1/publish/requests/req-b/tweets/1/confirm",
    );
    expect(confirmNotPublished?.body).toEqual({ action: "not_published" });
  });
});

describe("Prompt 05 创作工作台 X 平台语义", () => {
  it("目标平台选项使用推文串文案并说明不支持 X 长文发布", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: unknown) => {
        const url = new URL(String(input), "http://localhost");
        if (url.pathname === "/api/v1/style/profile") {
          return jsonResponse({ enabled_rules: 0 });
        }
        if (url.pathname === "/api/v1/pipeline/runs") {
          return jsonResponse({ items: [], total: 0, limit: 15, offset: 0 });
        }
        if (url.pathname === "/api/v1/sources") {
          return jsonResponse({ items: [], total: 0, limit: 60, offset: 0 });
        }
        if (url.pathname === "/api/v1/trending") {
          return jsonResponse({ items: [], total: 0, limit: 30, offset: 0 });
        }
        return jsonResponse({ items: [], total: 0, limit: 20, offset: 0 });
      }),
    );
    renderWithProviders(<StudioPage />);
    const platformSelect = await screen.findByLabelText("目标平台");
    const labels = Array.from(platformSelect.querySelectorAll("option")).map(
      (option) => option.textContent,
    );
    expect(labels).toContain("X / Twitter（推文串）");
    expect(labels).not.toContain("X / Twitter 长文");

    fireEvent.change(platformSelect, { target: { value: "x" } });
    expect(
      await screen.findByText(/X API 当前不支持长文发布/),
    ).toBeInTheDocument();
  });
});
