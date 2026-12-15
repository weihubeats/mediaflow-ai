import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ExternalLink, RefreshCw } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { Badge, Card, CardContent, CardHeader, CardTitle, Spinner } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import type { PublishRequestItem } from "@/lib/types";
import { formatTime, truncate } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

const STATUS_LABEL: Record<string, string> = {
  PENDING: "等待发布",
  PUBLISHING: "发布中",
  SUCCESS: "成功",
  PARTIAL_SUCCESS: "部分成功",
  FAILED: "失败",
  UNKNOWN: "状态未知",
};

const STATUS_TONE: Record<string, "success" | "warning" | "danger" | "info" | "muted"> = {
  SUCCESS: "success",
  PARTIAL_SUCCESS: "warning",
  FAILED: "danger",
  UNKNOWN: "warning",
  PENDING: "info",
  PUBLISHING: "info",
};

const TWEET_STATUS_LABEL: Record<string, string> = {
  PENDING: "待发布",
  PUBLISHING: "发布中",
  SUCCESS: "已发布",
  FAILED: "发布失败",
  UNKNOWN: "状态未知",
};

export function PublishRequestsPanel({ onChanged }: { onChanged?: () => void }) {
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);
  const [confirmValues, setConfirmValues] = useState<Record<string, string>>({});

  const requests = useQuery({
    queryKey: ["publish", "requests"],
    queryFn: () => api.listPublishRequests({ limit: 50 }),
  });

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["publish", "requests"] });
    queryClient.invalidateQueries({ queryKey: ["publish", "records"] });
    queryClient.invalidateQueries({ queryKey: ["articles"] });
    queryClient.invalidateQueries({ queryKey: ["article"] });
    onChanged?.();
  };

  const retryMutation = useMutation({
    mutationFn: (requestPk: string) => api.retryPublishRequest(requestPk),
    onSuccess: (result) => {
      pushToast({
        tone: result.status === "SUCCESS" ? "success" : result.status === "FAILED" ? "danger" : "warning",
        title: `重试完成：${STATUS_LABEL[result.status] ?? result.status}`,
        description: `成功 ${result.published_count}/${result.total_tweets} 条${
          result.unknown_count ? `，状态未知 ${result.unknown_count} 条` : ""
        }${result.failed_count ? `，失败 ${result.failed_count} 条` : ""}`,
      });
      refresh();
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "重试失败", description: (err as ApiError).message }),
  });

  const confirmMutation = useMutation({
    mutationFn: (payload: {
      requestPk: string;
      position: number;
      action: "published" | "not_published";
      value?: string;
    }) => {
      const value = (payload.value ?? "").trim();
      const body =
        payload.action === "published"
          ? value.startsWith("http")
            ? { action: "published" as const, url: value }
            : { action: "published" as const, tweet_id: value }
          : { action: "not_published" as const };
      return api.confirmPublishTweet(payload.requestPk, payload.position, body);
    },
    onSuccess: (result) => {
      pushToast({
        tone: "success",
        title: "推文状态已人工确认",
        description: `当前请求状态：${STATUS_LABEL[result.status] ?? result.status}`,
      });
      refresh();
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "确认失败", description: (err as ApiError).message }),
  });

  const items = requests.data ?? [];

  return (
    <Card>
      <CardHeader className="px-4 py-3">
        <CardTitle>发布任务记录（{items.length}）</CardTitle>
      </CardHeader>
      <CardContent className="max-h-[28rem] space-y-3 overflow-y-auto p-3">
        {requests.isLoading ? (
          <div className="flex justify-center py-4">
            <Spinner />
          </div>
        ) : requests.isError ? (
          <div className="text-xs text-danger">
            发布任务加载失败：{(requests.error as ApiError).message}
          </div>
        ) : items.length === 0 ? (
          <div className="py-6 text-center text-xs text-slate-400">
            暂无发布任务记录；发布推文或推文串后会在这里显示逐条状态与平台返回 ID/URL
          </div>
        ) : (
          items.map((request: PublishRequestItem) => {
            const hasUnknown = request.unknown_count > 0;
            const hasRetryable = request.failed_count > 0 || request.pending_count > 0;
            const isRetrying =
              retryMutation.isPending && retryMutation.variables === request.id;
            return (
              <div
                key={request.id}
                data-testid={`publish-request-${request.id}`}
                className="rounded-md border border-border bg-white p-2.5 text-xs"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="truncate font-medium text-foreground">
                      {truncate(request.article_title || request.title || "未命名文章", 36)}
                    </div>
                    <div className="mt-0.5 text-[10.5px] text-muted">
                      v{request.article_version_no} · {request.platform === "twitter" ? "X / Twitter" : request.platform} ·{" "}
                      {request.mode === "thread" ? "推文串" : "单条推文"} · {request.total_tweets} 条 ·{" "}
                      {formatTime(request.created_at)}
                    </div>
                    <div
                      className="mt-0.5 truncate font-mono text-[10px] text-slate-400"
                      title={`请求 ID：${request.request_id}`}
                    >
                      请求 {request.request_id} · 快照{" "}
                      {request.article_snapshot?.version_no ?? request.article_version_no} 版
                    </div>
                  </div>
                  <div className="flex shrink-0 flex-col items-end gap-1">
                    <Badge tone={STATUS_TONE[request.status] ?? "muted"}>
                      {request.status_label ?? STATUS_LABEL[request.status] ?? request.status}
                    </Badge>
                    <span className="text-[10px] text-muted">
                      成功 {request.published_count}/{request.total_tweets}
                      {request.failed_count ? ` · 失败 ${request.failed_count}` : ""}
                      {request.unknown_count ? ` · 未知 ${request.unknown_count}` : ""}
                    </span>
                  </div>
                </div>

                {request.error_message ? (
                  <div className="mt-1 flex items-start gap-1 rounded bg-danger-bg/60 px-2 py-1 text-[10.5px] text-danger">
                    <AlertTriangle size={11} className="mt-0.5 shrink-0" />
                    <span className="break-all">{request.error_message}</span>
                  </div>
                ) : null}

                {request.root_url ? (
                  <a
                    href={request.root_url}
                    target="_blank"
                    rel="noreferrer"
                    className="mt-1 inline-flex items-center gap-1 text-[10.5px] font-medium text-primary hover:underline"
                  >
                    <ExternalLink size={11} /> 查看推文串首条
                  </a>
                ) : null}

                <div className="mt-2 space-y-1.5">
                  {request.tweets.map((tweet) => {
                    const confirmKey = `${request.id}-${tweet.position}`;
                    return (
                      <div
                        key={tweet.id}
                        data-testid={`publish-tweet-${tweet.position}`}
                        className="rounded border border-border/80 bg-slate-50/70 p-2"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-1.5 text-[10.5px]">
                            <span className="font-semibold text-foreground">#{tweet.position + 1}</span>
                            <Badge tone={STATUS_TONE[tweet.status] ?? "muted"}>
                              {tweet.status_label ?? TWEET_STATUS_LABEL[tweet.status] ?? tweet.status}
                            </Badge>
                            <span className="text-muted">加权 {tweet.weighted_length}/{tweet.max_length}</span>
                            {tweet.attempt_count > 1 ? (
                              <span className="text-muted">尝试 {tweet.attempt_count} 次</span>
                            ) : null}
                          </div>
                          {tweet.platform_url ? (
                            <a
                              href={tweet.platform_url}
                              target="_blank"
                              rel="noreferrer"
                              className="inline-flex shrink-0 items-center gap-1 text-[10.5px] font-medium text-primary hover:underline"
                            >
                              <ExternalLink size={10} />
                              {tweet.platform_tweet_id ? `推文 ${tweet.platform_tweet_id}` : "查看推文"}
                            </a>
                          ) : null}
                        </div>
                        <div className="mt-1 whitespace-pre-wrap break-words text-[11px] leading-relaxed text-slate-700">
                          {tweet.text}
                        </div>
                        <div className="mt-0.5 text-[10px] text-slate-400">
                          {tweet.source?.origins?.includes("custom_first")
                            ? "来源：自定义第一条"
                            : tweet.source?.origins?.includes("ending")
                              ? "来源：结尾引导"
                              : tweet.source?.paragraph_indices?.length
                                ? `来源：段落 ${tweet.source.paragraph_indices
                                    .map((idx) => idx + 1)
                                    .join("、")}`
                                : "来源：手动编辑"}
                          {tweet.in_reply_to_tweet_id ? ` · 回复 ${tweet.in_reply_to_tweet_id}` : ""}
                        </div>
                        {tweet.error_message ? (
                          <div className="mt-1 flex items-start gap-1 rounded bg-danger-bg/60 px-2 py-1 text-[10.5px] text-danger">
                            <AlertTriangle size={10} className="mt-0.5 shrink-0" />
                            <span className="break-all">{tweet.error_message}</span>
                          </div>
                        ) : null}
                        {tweet.status === "UNKNOWN" ? (
                          <div className="mt-1.5 space-y-1.5 rounded border border-warning/40 bg-warning-bg/30 p-1.5">
                            <div className="text-[10.5px] text-warning">
                              状态未知：X API 不提供请求幂等查询，请到 X 客户端确认后人工处理。
                            </div>
                            <div className="flex flex-wrap items-center gap-1.5">
                              <Input
                                aria-label={`推文 ${tweet.position + 1} 平台 ID 或 URL`}
                                className="h-7 min-w-0 flex-1 text-[11px]"
                                placeholder="平台推文 ID 或 URL（可选）"
                                value={confirmValues[confirmKey] ?? ""}
                                onChange={(e) =>
                                  setConfirmValues((prev) => ({
                                    ...prev,
                                    [confirmKey]: e.target.value,
                                  }))
                                }
                              />
                              <Button
                                size="sm"
                                variant="outline"
                                disabled={confirmMutation.isPending}
                                onClick={() =>
                                  confirmMutation.mutate({
                                    requestPk: request.id,
                                    position: tweet.position,
                                    action: "published",
                                    value: confirmValues[confirmKey] ?? "",
                                  })
                                }
                              >
                                确认已发布
                              </Button>
                              <Button
                                size="sm"
                                variant="outline"
                                disabled={confirmMutation.isPending}
                                onClick={() =>
                                  confirmMutation.mutate({
                                    requestPk: request.id,
                                    position: tweet.position,
                                    action: "not_published",
                                  })
                                }
                              >
                                确认未发布
                              </Button>
                            </div>
                          </div>
                        ) : null}
                      </div>
                    );
                  })}
                </div>

                {hasRetryable && !hasUnknown ? (
                  <div className="mt-2 flex items-center justify-end">
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={isRetrying}
                      onClick={() => retryMutation.mutate(request.id)}
                    >
                      {isRetrying ? (
                        <Spinner className="h-3 w-3" />
                      ) : (
                        <RefreshCw size={11} />
                      )}
                      重试失败部分
                    </Button>
                  </div>
                ) : hasUnknown ? (
                  <div className="mt-1 text-[10.5px] text-warning">
                    请先确认状态未知的推文，再重试失败部分（已成功推文不会重复发布）
                  </div>
                ) : null}
              </div>
            );
          })
        )}
      </CardContent>
    </Card>
  );
}
