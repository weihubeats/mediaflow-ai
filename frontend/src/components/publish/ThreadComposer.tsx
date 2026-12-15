import { useMutation, useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Eye,
  GripVertical,
  Pencil,
  RefreshCw,
  Send,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

import { Badge, Card, CardContent, CardHeader, CardTitle, ErrorState, Spinner } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Textarea } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import { makeRequestId, twitterWeightedLength } from "@/lib/twitter";
import type { PublishRequestItem, ThreadTweetSource } from "@/lib/types";
import { cn } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

const MAX_TWEET_LENGTH = 280;

interface EditableTweet {
  key: string;
  text: string;
  source: ThreadTweetSource;
}

function sourceLabel(source: ThreadTweetSource): string {
  const origins = source.origins ?? [];
  if (origins.includes("custom_first")) return "自定义第一条";
  if (origins.includes("ending")) return "结尾引导";
  const paragraphs = source.paragraph_indices ?? [];
  if (paragraphs.length > 0) {
    return `来源：段落 ${paragraphs.map((idx) => idx + 1).join("、")}`;
  }
  if (origins.includes("title")) return "来源：文章标题";
  return "来源：手动编辑";
}

function statusToastTitle(status: string): string {
  if (status === "SUCCESS") return "推文串发布成功";
  if (status === "PARTIAL_SUCCESS") return "部分推文发布成功";
  if (status === "UNKNOWN") return "发布状态未知";
  return "推文串发布失败";
}

export function ThreadComposer({
  articleId,
  articleTitle,
  markPublished = true,
  onPublished,
}: {
  articleId: string;
  articleTitle: string;
  markPublished?: boolean;
  onPublished?: (request: PublishRequestItem) => void;
}) {
  const pushToast = useUiStore((s) => s.pushToast);
  const [firstTweet, setFirstTweet] = useState("");
  const [ending, setEnding] = useState("");
  const [appliedOptions, setAppliedOptions] = useState<{ first_tweet: string; ending: string }>({
    first_tweet: "",
    ending: "",
  });
  const [drafts, setDrafts] = useState<EditableTweet[]>([]);
  const [previewMode, setPreviewMode] = useState(false);
  const [dragIndex, setDragIndex] = useState<number | null>(null);
  const [lastResult, setLastResult] = useState<PublishRequestItem | null>(null);
  const publishLockRef = useRef(false);
  const keySeedRef = useRef(0);

  useEffect(() => {
    setFirstTweet("");
    setEnding("");
    setAppliedOptions({ first_tweet: "", ending: "" });
    setPreviewMode(false);
    setLastResult(null);
  }, [articleId]);

  const composeQuery = useQuery({
    queryKey: ["publish", "thread-preview", articleId, appliedOptions.first_tweet, appliedOptions.ending],
    queryFn: () => api.composeThread(articleId, appliedOptions),
    enabled: Boolean(articleId),
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });

  useEffect(() => {
    if (!composeQuery.data) return;
    const seed = keySeedRef.current + 1;
    keySeedRef.current = seed;
    setDrafts(
      composeQuery.data.tweets.map((tweet, index) => ({
        key: `tweet-${seed}-${index}`,
        text: tweet.text,
        source: tweet.source,
      })),
    );
  }, [composeQuery.dataUpdatedAt]); // eslint-disable-line react-hooks/exhaustive-deps

  const composed = composeQuery.data;
  const overLimit = drafts.some(
    (tweet) => !tweet.text.trim() || twitterWeightedLength(tweet.text) > MAX_TWEET_LENGTH,
  );
  const totalWeighted = useMemo(
    () => drafts.reduce((sum, tweet) => sum + twitterWeightedLength(tweet.text), 0),
    [drafts],
  );
  const publishable = Boolean(composed?.capability?.can_publish) && !composed?.errors?.length;
  const blockingErrors = useMemo(() => {
    const errors = [...(composed?.errors ?? [])];
    drafts.forEach((tweet, index) => {
      if (!tweet.text.trim()) errors.push(`第 ${index + 1} 条推文内容为空`);
      else if (twitterWeightedLength(tweet.text) > MAX_TWEET_LENGTH) {
        errors.push(
          `第 ${index + 1} 条推文超过 X 长度限制（加权 ${twitterWeightedLength(tweet.text)}/${MAX_TWEET_LENGTH}）`,
        );
      }
    });
    return errors;
  }, [composed?.errors, drafts]);

  const publishMutation = useMutation({
    mutationFn: () => {
      const requestId = makeRequestId();
      return api.publishThread({
        article_id: articleId,
        request_id: requestId,
        platform: "twitter",
        tweets: drafts.map((tweet) => ({ text: tweet.text, source: tweet.source })),
        options: {
          first_tweet: appliedOptions.first_tweet,
          ending: appliedOptions.ending,
        },
        mark_published: markPublished,
      });
    },
    onSuccess: (request) => {
      setLastResult(request);
      pushToast({
        tone:
          request.status === "SUCCESS"
            ? "success"
            : request.status === "FAILED"
              ? "danger"
              : "warning",
        title: statusToastTitle(request.status),
        description: `成功 ${request.published_count}/${request.total_tweets} 条${
          request.unknown_count ? `，状态未知 ${request.unknown_count} 条` : ""
        }${request.failed_count ? `，失败 ${request.failed_count} 条` : ""}${
          request.error_message ? ` · ${request.error_message}` : ""
        }`,
      });
      onPublished?.(request);
    },
    onError: (err) => {
      pushToast({
        tone: "danger",
        title: "推文串发布失败",
        description: (err as ApiError).message,
      });
    },
    onSettled: () => {
      publishLockRef.current = false;
    },
  });

  const handlePublish = () => {
    if (publishMutation.isPending || publishLockRef.current) return;
    if (overLimit || !publishable) return;
    publishLockRef.current = true;
    publishMutation.mutate();
  };

  const handleRecompose = () => {
    setAppliedOptions({ first_tweet: firstTweet.trim(), ending: ending.trim() });
  };

  const updateTweet = (index: number, text: string) => {
    setDrafts((prev) => prev.map((tweet, idx) => (idx === index ? { ...tweet, text } : tweet)));
  };

  const moveTweet = (from: number, to: number) => {
    if (from === to || from < 0 || to < 0) return;
    setDrafts((prev) => {
      if (from >= prev.length || to >= prev.length) return prev;
      const next = [...prev];
      const [moved] = next.splice(from, 1);
      next.splice(to, 0, moved);
      return next;
    });
  };

  if (!articleId) {
    return (
      <div className="rounded-lg border border-border bg-white p-6 text-sm text-muted">
        请先选择文章，再拆分推文串
      </div>
    );
  }

  return (
    <div className="space-y-3" data-testid="thread-composer">
      <Card>
        <CardHeader className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <CardTitle>推文串编辑器（ThreadComposer）</CardTitle>
            <div className="mt-0.5 text-[11px] text-slate-500">文章：{articleTitle || "未命名文章"}</div>
            <p className="mt-1 text-[11px] leading-relaxed text-muted">
              按语义段落与完整句子拆分，不截断正文；每条推文独立校验 X 280 加权长度；可自定义第一条、添加结尾引导、拖动排序并逐条编辑。
              推文串以回复链逐条发布，不会被伪装成 X 长文。
            </p>
          </div>
          <Badge tone="info">{composed?.mode === "single" ? "单条推文" : "推文串"}</Badge>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            <div>
              <label className="mb-1 block text-[11px] font-medium text-muted" htmlFor="thread-first-tweet">
                自定义第一条推文（可选）
              </label>
              <Textarea
                id="thread-first-tweet"
                aria-label="自定义第一条推文"
                rows={2}
                value={firstTweet}
                onChange={(e) => setFirstTweet(e.target.value)}
                placeholder="例如：先说结论：……（留空则自动以标题开头）"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-medium text-muted" htmlFor="thread-ending">
                结尾引导（可选）
              </label>
              <Textarea
                id="thread-ending"
                aria-label="结尾引导"
                rows={2}
                value={ending}
                onChange={(e) => setEnding(e.target.value)}
                placeholder="例如：欢迎关注我，获取更多工程实践。"
              />
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              variant="outline"
              onClick={handleRecompose}
              disabled={composeQuery.isFetching}
            >
              {composeQuery.isFetching ? (
                <Spinner className="h-3 w-3" />
              ) : (
                <RefreshCw size={12} />
              )}
              重新拆分
            </Button>
            <Button
              size="sm"
              variant="outline"
              onClick={() => setPreviewMode((prev) => !prev)}
              disabled={!drafts.length}
            >
              {previewMode ? <Pencil size={12} /> : <Eye size={12} />}
              {previewMode ? "返回编辑" : "发布前预览"}
            </Button>
            <span className="text-[11px] text-muted">
              共 {drafts.length} 条 · 总加权 {totalWeighted} · 上限 {MAX_TWEET_LENGTH}/条
            </span>
          </div>
          {composed?.warnings?.length ? (
            <ul className="space-y-1 rounded-md border border-warning/30 bg-warning-bg/40 px-3 py-2 text-[11px] text-warning">
              {composed.warnings.map((warning) => (
                <li key={warning}>提示：{warning}</li>
              ))}
            </ul>
          ) : null}
          {blockingErrors.length ? (
            <ul className="space-y-1 rounded-md border border-danger/30 bg-danger-bg/40 px-3 py-2 text-[11px] text-danger">
              {blockingErrors.map((error) => (
                <li key={error}>
                  <AlertTriangle size={11} className="mr-1 inline" />
                  阻断：{error}
                </li>
              ))}
            </ul>
          ) : null}
          {!publishable && composed && !blockingErrors.length ? (
            <div className="rounded-md border border-warning/30 bg-warning-bg/40 px-3 py-2 text-[11px] text-warning">
              当前 X / Twitter 未完成授权，可在发布前预览与编辑，但需在设置页配置凭证后才能真实发布。
            </div>
          ) : null}
        </CardContent>
      </Card>

      {composeQuery.isPending ? (
        <div className="flex justify-center py-10">
          <Spinner />
        </div>
      ) : composeQuery.isError ? (
        <ErrorState message={`推文串拆分失败：${(composeQuery.error as ApiError).message}`} />
      ) : previewMode ? (
        <div className="space-y-3" data-testid="thread-preview">
          <div className="text-xs font-medium text-slate-500">发布前预览（{drafts.length} 条回复链）</div>
          {drafts.map((tweet, index) => {
            const weighted = twitterWeightedLength(tweet.text);
            return (
              <div
                key={tweet.key}
                className="relative mx-auto w-full max-w-lg rounded-2xl border border-border bg-white p-4 shadow-sm"
              >
                <div className="flex items-start gap-3">
                  <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-slate-900 text-sm font-bold text-white">
                    X
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <div className="flex items-center gap-1.5">
                        <span className="font-semibold text-foreground">MediaFlow</span>
                        <span className="text-muted">@mediaflow · {index + 1}/{drafts.length}</span>
                      </div>
                      <span
                        className={cn(
                          "tabular-nums text-[10.5px]",
                          weighted > MAX_TWEET_LENGTH ? "text-danger" : "text-muted",
                        )}
                      >
                        {weighted}/{MAX_TWEET_LENGTH}
                      </span>
                    </div>
                    <pre className="mt-2 whitespace-pre-wrap break-words font-sans text-[15px] leading-relaxed text-foreground">
                      {tweet.text}
                    </pre>
                    <div className="mt-2 text-[10.5px] text-muted">{sourceLabel(tweet.source)}</div>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="space-y-2">
          {drafts.map((tweet, index) => {
            const weighted = twitterWeightedLength(tweet.text);
            const exceeds = weighted > MAX_TWEET_LENGTH || !tweet.text.trim();
            return (
              <div
                key={tweet.key}
                data-testid={`thread-tweet-${index}`}
                draggable
                onDragStart={(event) => {
                  setDragIndex(index);
                  event.dataTransfer?.setData("text/plain", String(index));
                  if (event.dataTransfer) event.dataTransfer.effectAllowed = "move";
                }}
                onDragOver={(event) => event.preventDefault()}
                onDrop={(event) => {
                  event.preventDefault();
                  const raw = dragIndex ?? Number(event.dataTransfer?.getData("text/plain"));
                  if (Number.isInteger(raw)) moveTweet(raw, index);
                  setDragIndex(null);
                }}
                onDragEnd={() => setDragIndex(null)}
                className={cn(
                  "rounded-lg border bg-white p-3 shadow-xs transition-colors",
                  dragIndex === index ? "border-primary/60 bg-primary/5" : "border-border",
                  exceeds ? "border-danger/50" : "",
                )}
              >
                <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 text-[11px] text-muted">
                    <GripVertical size={14} className="cursor-grab text-slate-400" aria-hidden />
                    <span className="font-semibold text-foreground">#{index + 1}</span>
                    <Badge tone="muted">{sourceLabel(tweet.source)}</Badge>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <span
                      className={cn(
                        "tabular-nums text-[11px]",
                        exceeds ? "font-semibold text-danger" : "text-muted",
                      )}
                    >
                      加权 {weighted}/{MAX_TWEET_LENGTH}
                    </span>
                    <Button
                      size="sm"
                      variant="outline"
                      aria-label={`上移推文 ${index + 1}`}
                      disabled={index === 0}
                      onClick={() => moveTweet(index, index - 1)}
                    >
                      <ArrowUp size={11} />
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      aria-label={`下移推文 ${index + 1}`}
                      disabled={index === drafts.length - 1}
                      onClick={() => moveTweet(index, index + 1)}
                    >
                      <ArrowDown size={11} />
                    </Button>
                  </div>
                </div>
                <Textarea
                  aria-label={`推文 ${index + 1}`}
                  rows={3}
                  value={tweet.text}
                  onChange={(e) => updateTweet(index, e.target.value)}
                  className={exceeds ? "border-danger/60" : undefined}
                />
              </div>
            );
          })}
        </div>
      )}

      {lastResult ? (
        <div className="rounded-md border border-border bg-slate-50 px-3 py-2 text-[11px] text-slate-600">
          最近一次发布：{lastResult.status_label ?? lastResult.status} · 成功{" "}
          {lastResult.published_count}/{lastResult.total_tweets} 条
          {lastResult.unknown_count ? ` · 状态未知 ${lastResult.unknown_count} 条` : ""}
          {lastResult.failed_count ? ` · 失败 ${lastResult.failed_count} 条` : ""}
          （详情与重试见左侧「发布任务记录」）
        </div>
      ) : null}

      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-white px-4 py-3">
        <div className="text-[11px] text-muted">
          {composed?.mode === "single"
            ? "当前内容可单条发布；也可继续拆分或添加结尾引导"
            : `将按顺序以回复链发布 ${drafts.length} 条推文；已成功推文不会因重试重复发布`}
        </div>
        <Button
          onClick={handlePublish}
          disabled={publishMutation.isPending || overLimit || !publishable || drafts.length === 0}
        >
          {publishMutation.isPending ? (
            <Spinner className="h-3.5 w-3.5 border-white border-t-transparent" />
          ) : (
            <Send size={14} />
          )}
          发布推文串（{drafts.length} 条）
        </Button>
      </div>
    </div>
  );
}
