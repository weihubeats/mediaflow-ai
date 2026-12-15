import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AtSign,
  Bookmark,
  CheckCircle2,
  CloudDownload,
  FileText,
  Flame,
  Github,
  Globe,
  Loader2,
  Plus,
  RefreshCw,
  Sparkles,
  Trash2,
  XCircle,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { Button } from "@/components/ui/Button";
import { Badge, Card, CardContent, CardHeader, CardTitle, Spinner } from "@/components/ui/Card";
import { SegmentedTabs } from "@/components/ui/Drawer";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import { parseMultipleUrls } from "@/lib/diffUtils";
import { detectLabel, detectSourceType, type DetectedType } from "@/lib/sourceDetect";
import type { SourceItem, TopicItem } from "@/lib/types";
import { truncate } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

export interface QueuedSourceEntry {
  key: string;
  url: string;
  detectedType: string;
  sourceId: string | null;
  taskId: string | null;
  title: string;
  status: "QUEUING" | "PENDING" | "RUNNING" | "FETCHED" | "MANUAL_REQUIRED" | "FAILED";
  progress: number;
  message: string | null;
}

type InputTab = "url" | "manual" | "trending";

const URL_PLACEHOLDER =
  "粘贴一个或多个链接（每行一个，自动识别 GitHub 仓库 / X 推文 / 技术博客 / 普通网页）：\n" +
  "https://github.com/owner/repo\n" +
  "https://x.com/user/status/...\n" +
  "https://juejin.cn/post/...";

const TYPE_ICON: Record<DetectedType, typeof Globe> = {
  github: Github,
  twitter: AtSign,
  blog: FileText,
  web: Globe,
  empty: Globe,
};

const TYPE_TONE: Record<DetectedType, "muted" | "info" | "success" | "warning" | "danger"> = {
  github: "muted",
  twitter: "info",
  blog: "success",
  web: "muted",
  empty: "muted",
};

export function MultiSourceInput({
  entries,
  setEntries,
  manualTitle,
  setManualTitle,
  manualText,
  setManualText,
}: {
  entries: QueuedSourceEntry[];
  setEntries: React.Dispatch<React.SetStateAction<QueuedSourceEntry[]>>;
  manualTitle: string;
  setManualTitle: (v: string) => void;
  manualText: string;
  setManualText: (v: string) => void;
}) {
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);
  const [tab, setTab] = useState<InputTab>("url");
  const [urlBatchText, setUrlBatchText] = useState("");
  const [manualFallbackForKey, setManualFallbackForKey] = useState<string | null>(null);
  const [fallbackBody, setFallbackBody] = useState("");
  const [existingPickId, setExistingPickId] = useState("");

  const urlPreview = useMemo(() => {
    const { valid } = parseMultipleUrls(urlBatchText);
    const items = valid.map((url) => ({ url, type: detectSourceType(url) }));
    const counts: Partial<Record<DetectedType, number>> = {};
    for (const item of items) {
      counts[item.type] = (counts[item.type] ?? 0) + 1;
    }
    return { items, counts };
  }, [urlBatchText]);

  const fetchedSources = useQuery({
    queryKey: ["sources", "fetched-picker"],
    queryFn: () => api.listSources({ status: "FETCHED", limit: 60 }),
  });

  const bookmarkedTopics = useQuery({
    queryKey: ["trending", "bookmarked-studio"],
    queryFn: () => api.listTrending({ bookmarked: true, limit: 50 }),
    enabled: tab === "trending",
  });

  const allTopics = useQuery({
    queryKey: ["trending", "all-studio"],
    queryFn: () => api.listTrending({ limit: 30 }),
    enabled: tab === "trending",
  });

  // 轮询队列中正在抓取的来源任务，实时更新每个来源的处理状态
  useEffect(() => {
    const activeEntries = entries.filter(
      (e) => (e.status === "PENDING" || e.status === "RUNNING") && (e.taskId || e.sourceId),
    );
    if (activeEntries.length === 0) return;

    const timer = window.setInterval(async () => {
      for (const item of activeEntries) {
        try {
          if (item.taskId) {
            const task = await api.getTask(item.taskId);
            if (task.status === "RUNNING" || task.status === "PENDING") {
              setEntries((prev) =>
                prev.map((p) =>
                  p.key === item.key
                    ? {
                        ...p,
                        status: task.status === "RUNNING" ? "RUNNING" : "PENDING",
                        progress: task.progress,
                        message: task.progress_message,
                      }
                    : p,
                ),
              );
              continue;
            }
          }
          if (item.sourceId) {
            const freshSource = await api.getSource(item.sourceId);
            syncEntryWithSource(item.key, freshSource, setEntries);
            queryClient.invalidateQueries({ queryKey: ["sources"] });
          }
        } catch {
          // 单次轮询网络抖动忽略
        }
      }
    }, 1400);

    return () => window.clearInterval(timer);
  }, [entries, queryClient, setEntries]);

  const enqueueUrls = async (urls: string[]) => {
    for (const url of urls) {
      if (entries.some((e) => e.url === url)) continue;
      const entryKey = `src-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
      const detected = detectSourceType(url);
      setEntries((prev) => [
        ...prev,
        {
          key: entryKey,
          url,
          detectedType: detected,
          sourceId: null,
          taskId: null,
          title: url,
          status: "QUEUING",
          progress: 5,
          message: "提交抓取中…",
        },
      ]);

      try {
        const res = await api.fetchSource(url);
        if (res.reused || !res.task) {
          syncEntryWithSource(entryKey, res.source, setEntries);
        } else {
          setEntries((prev) =>
            prev.map((p) =>
              p.key === entryKey
                ? {
                    ...p,
                    sourceId: res.source.id,
                    taskId: res.task?.id ?? null,
                    detectedType: res.source.source_type || detected,
                    title: res.source.title || url,
                    status: "RUNNING",
                    progress: Math.max(10, res.task?.progress ?? 10),
                    message: res.task?.progress_message ?? "抓取解析中…",
                  }
                : p,
            ),
          );
        }
      } catch (err) {
        setEntries((prev) =>
          prev.map((p) =>
            p.key === entryKey
              ? {
                  ...p,
                  status: "FAILED",
                  progress: 0,
                  message: (err as ApiError).message,
                }
              : p,
          ),
        );
      }
    }
  };

  const handleBatchSubmit = () => {
    const { valid, invalid } = parseMultipleUrls(urlBatchText);
    if (invalid.length > 0) {
      pushToast({
        tone: "warning",
        title: `已忽略 ${invalid.length} 条无效链接`,
        description: truncate(invalid.join("、"), 60),
      });
    }
    if (valid.length === 0) {
      pushToast({ tone: "warning", title: "请输入至少一个有效 URL" });
      return;
    }
    setUrlBatchText("");
    enqueueUrls(valid);
  };

  const retryEntry = async (entry: QueuedSourceEntry) => {
    if (!entry.url) return;
    setEntries((prev) =>
      prev.map((p) =>
        p.key === entry.key
          ? { ...p, status: "RUNNING", progress: 10, message: "重新抓取中…" }
          : p,
      ),
    );
    try {
      const res = entry.sourceId
        ? await api.refetchSource(entry.sourceId)
        : await api.fetchSource(entry.url, true);
      setEntries((prev) =>
        prev.map((p) =>
          p.key === entry.key
            ? {
                ...p,
                sourceId: res.source.id,
                taskId: res.task?.id ?? null,
                status: res.task ? "RUNNING" : (res.source.fetch_status as QueuedSourceEntry["status"]),
                message: "已重新入队…",
              }
            : p,
        ),
      );
    } catch (err) {
      setEntries((prev) =>
        prev.map((p) =>
          p.key === entry.key
            ? { ...p, status: "FAILED", message: (err as ApiError).message }
            : p,
        ),
      );
    }
  };

  const submitManualFallback = useMutation({
    mutationFn: async (entry: QueuedSourceEntry) => {
      return api.submitManualSource({
        url: entry.url || undefined,
        title: entry.title || entry.url,
        content: fallbackBody,
      });
    },
    onSuccess: (saved, entry) => {
      syncEntryWithSource(entry.key, saved, setEntries);
      setManualFallbackForKey(null);
      setFallbackBody("");
      queryClient.invalidateQueries({ queryKey: ["sources"] });
      pushToast({ tone: "success", title: "手动正文已入库并就绪" });
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "保存失败", description: (err as ApiError).message }),
  });

  const toggleBookmark = useMutation({
    mutationFn: (topic: TopicItem) => api.toggleTrendingBookmark(topic.id, !topic.bookmarked),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["trending"] });
    },
  });

  const addExistingSource = (sourceId: string) => {
    const found = fetchedSources.data?.items.find((s) => s.id === sourceId);
    if (!found) return;
    if (entries.some((e) => e.sourceId === found.id)) {
      pushToast({ tone: "info", title: "该来源已在当前创作队列中" });
      return;
    }
    setEntries((prev) => [
      ...prev,
      {
        key: `existing-${found.id}`,
        url: found.url,
        detectedType: found.source_type,
        sourceId: found.id,
        taskId: null,
        title: found.title || found.url || "已采集素材",
        status: "FETCHED",
        progress: 100,
        message: "复用已入库素材",
      },
    ]);
    setExistingPickId("");
  };

  const addTopicToStudio = (topic: TopicItem) => {
    if (topic.url && !topic.url.includes("demo.local")) {
      enqueueUrls([topic.url]);
      pushToast({ tone: "info", title: "热点链接已加入抓取队列", description: topic.title });
    } else {
      // 离线/内部演示热点无公网页面时，自动填入手动素材直接可用
      const nextBlock = `### 热点选题：${topic.title}\n来源：${topic.source}（热度 ${topic.metric ?? "-"}）\n链接：${topic.url}\n${topic.summary ? `摘要：${topic.summary}\n` : ""}`;
      setManualTitle(manualTitle || topic.title);
      setManualText(manualText ? `${manualText}\n\n${nextBlock}` : nextBlock);
      setTab("manual");
      pushToast({
        tone: "success",
        title: "已将热点导入创作素材",
        description: "可继续补充背景说明或直接开始生成",
      });
    }
  };

  const topicsList =
    (bookmarkedTopics.data?.items.length ?? 0) > 0
      ? bookmarkedTopics.data!.items
      : (allTopics.data?.items ?? []);
  const showingFallbackAllTopics =
    (bookmarkedTopics.data?.items.length ?? 0) === 0 && (allTopics.data?.items.length ?? 0) > 0;

  return (
    <Card>
      <CardHeader className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <CardTitle>一、输入创作素材（支持多 URL 并行抓取与组合创作）</CardTitle>
          <p className="mt-0.5 text-xs text-muted">
            粘贴任意链接即可自动识别 GitHub 仓库、X 推文、技术博客或普通网页，也可添加已收藏热点或手动文本
          </p>
        </div>
        <SegmentedTabs
          value={tab}
          onChange={setTab}
          options={[
            { value: "url", label: "URL 自动识别" },
            { value: "manual", label: "手动文本", badge: manualText.trim() ? "已填" : undefined },
            {
              value: "trending",
              label: "已收藏热点",
              badge: bookmarkedTopics.data?.total || undefined,
            },
          ]}
        />
      </CardHeader>

      <CardContent className="space-y-4">
        {/* 统一 URL 输入区：粘贴后自动识别 GitHub / X / 博客 / 普通网页，无需手动切换 */}
        {tab === "url" && (
          <div className="space-y-2">
            <Textarea
              className="min-h-24 font-mono text-xs"
              placeholder={URL_PLACEHOLDER}
              value={urlBatchText}
              onChange={(e) => setUrlBatchText(e.target.value)}
            />
            {urlPreview.items.length > 0 && (
              <div className="space-y-1.5 rounded-lg border border-border bg-muted-bg/30 p-2.5">
                <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted">
                  <Sparkles size={12} className="text-primary" />
                  <span className="font-medium text-foreground">
                    自动识别到 {urlPreview.items.length} 条链接
                  </span>
                  {(Object.keys(urlPreview.counts) as DetectedType[]).map((type) => (
                    <Badge key={type} tone={TYPE_TONE[type]}>
                      {detectLabel(type)} × {urlPreview.counts[type]}
                    </Badge>
                  ))}
                </div>
                <div className="max-h-24 space-y-1 overflow-y-auto">
                  {urlPreview.items.map(({ url, type }) => {
                    const Icon = TYPE_ICON[type];
                    return (
                      <div
                        key={url}
                        className="flex items-center gap-1.5 text-[11px] text-muted"
                        data-testid="url-preview-item"
                      >
                        <Icon size={12} className="shrink-0" />
                        <Badge tone={TYPE_TONE[type]}>{detectLabel(type)}</Badge>
                        <span className="truncate font-mono" title={url}>
                          {url}
                        </span>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-1 items-center gap-1.5">
                <Select
                  className="max-w-80"
                  value={existingPickId}
                  onChange={(e) => {
                    setExistingPickId(e.target.value);
                    if (e.target.value) addExistingSource(e.target.value);
                  }}
                  aria-label="从素材中心选择已抓取来源"
                >
                  <option value="">+ 或从素材中心直接选用已抓取来源…</option>
                  {fetchedSources.data?.items.map((item) => (
                    <option key={item.id} value={item.id}>
                      [{item.source_type}] {truncate(item.title || item.url, 46)}
                    </option>
                  ))}
                </Select>
              </div>
              <Button disabled={!urlBatchText.trim()} onClick={handleBatchSubmit}>
                <CloudDownload size={14} /> 解析并抓取全部 URL
              </Button>
            </div>
          </div>
        )}

        {/* 手动文本输入区 */}
        {tab === "manual" && (
          <div className="space-y-2">
            <Input
              placeholder="素材标题（可选，如：SQLite WAL 并发实测笔记）"
              value={manualTitle}
              onChange={(e) => setManualTitle(e.target.value)}
            />
            <Textarea
              className="min-h-36"
              placeholder="直接粘贴原始素材、会议纪要、论文摘录或推文串内容（支持与已抓取 URL 素材合并生成）…"
              value={manualText}
              onChange={(e) => setManualText(e.target.value)}
            />
            <div className="text-[11px] text-muted">
              当前手动素材：{manualText.trim().length} 字符（建议 ≥ 20 字）
            </div>
          </div>
        )}

        {/* 已收藏热点选择区 */}
        {tab === "trending" && (
          <div className="space-y-2">
            <div className="flex items-center justify-between text-xs text-muted">
              <span>
                {showingFallbackAllTopics
                  ? "尚未收藏热点，以下展示最新采集热点（点击书签可收藏）："
                  : `已收藏 ${bookmarkedTopics.data?.total ?? 0} 条热点话题：`}
              </span>
              <Link to="/trending" className="text-primary hover:underline">
                前往热点探索采集更多 →
              </Link>
            </div>
            {bookmarkedTopics.isPending ? (
              <div className="flex justify-center py-6">
                <Spinner />
              </div>
            ) : topicsList.length === 0 ? (
              <div className="rounded-md border border-dashed border-border p-6 text-center text-xs text-muted">
                暂无热点数据，请先前往「热点探索」采集最新话题并收藏。
              </div>
            ) : (
              <div className="max-h-56 divide-y divide-border overflow-y-auto rounded-lg border border-border bg-white">
                {topicsList.map((topic) => (
                  <div
                    key={topic.id}
                    className="flex items-center justify-between gap-2 px-3 py-2 text-xs hover:bg-muted-bg/50"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <Badge tone="info">{topic.source}</Badge>
                        {topic.metric !== null && (
                          <span className="inline-flex items-center gap-0.5 text-[11px] text-warning">
                            <Flame size={11} /> {topic.metric}
                          </span>
                        )}
                        <span className="truncate font-medium text-foreground">{topic.title}</span>
                      </div>
                      <div className="mt-0.5 truncate text-[11px] text-muted">{topic.url}</div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
                      <Button
                        size="sm"
                        variant="ghost"
                        title={topic.bookmarked ? "取消收藏" : "收藏热点"}
                        onClick={() => toggleBookmark.mutate(topic)}
                      >
                        <Bookmark
                          size={13}
                          className={topic.bookmarked ? "fill-primary text-primary" : "text-muted"}
                        />
                      </Button>
                      <Button size="sm" variant="outline" onClick={() => addTopicToStudio(topic)}>
                        <Plus size={12} /> 选为素材
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* 多来源处理状态清单 */}
        {entries.length > 0 && (
          <div className="space-y-2 rounded-lg border border-border bg-muted-bg/30 p-3">
            <div className="flex items-center justify-between text-xs">
              <span className="font-semibold text-foreground">
                已添加来源队列（{entries.filter((e) => e.status === "FETCHED").length}/{entries.length} 已就绪）
              </span>
              <button
                type="button"
                onClick={() => setEntries([])}
                className="cursor-pointer text-[11px] text-muted hover:text-danger"
              >
                清空队列
              </button>
            </div>

            <div className="space-y-2">
              {entries.map((entry) => {
                const entryType = entry.detectedType as DetectedType;
                const Icon = TYPE_ICON[entryType] ?? Globe;
                return (
                  <div
                    key={entry.key}
                    className="rounded-md border border-border bg-white px-3 py-2 text-xs"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex min-w-0 flex-1 items-center gap-2">
                        {entry.status === "FETCHED" && (
                          <CheckCircle2 size={15} className="shrink-0 text-success" />
                        )}
                        {(entry.status === "QUEUING" ||
                          entry.status === "PENDING" ||
                          entry.status === "RUNNING") && (
                          <Loader2 size={15} className="shrink-0 animate-spin text-primary" />
                        )}
                        {(entry.status === "FAILED" || entry.status === "MANUAL_REQUIRED") && (
                          <XCircle
                            size={15}
                            className={
                              entry.status === "MANUAL_REQUIRED"
                                ? "shrink-0 text-warning"
                                : "shrink-0 text-danger"
                            }
                          />
                        )}
                        <Icon size={13} className="shrink-0 text-muted" />
                        <Badge tone="muted">
                          {detectLabel(entry.detectedType as Parameters<typeof detectLabel>[0]) ||
                            entry.detectedType}
                        </Badge>
                        <span className="truncate font-medium text-foreground">
                          {entry.title || entry.url}
                        </span>
                      </div>

                      <div className="flex shrink-0 items-center gap-1.5">
                        <SourceStatusChip status={entry.status} />
                        {(entry.status === "FAILED" || entry.status === "MANUAL_REQUIRED") && (
                          <>
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => retryEntry(entry)}
                            >
                              <RefreshCw size={11} /> 重试
                            </Button>
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() =>
                                setManualFallbackForKey((k) =>
                                  k === entry.key ? null : entry.key,
                                )
                              }
                            >
                              手动粘贴正文
                            </Button>
                          </>
                        )}
                        <button
                          type="button"
                          aria-label="移除该来源"
                          onClick={() =>
                            setEntries((prev) => prev.filter((p) => p.key !== entry.key))
                          }
                          className="cursor-pointer rounded p-1 text-muted hover:bg-muted-bg hover:text-danger"
                        >
                          <Trash2 size={13} />
                        </button>
                      </div>
                    </div>

                    {entry.message && (
                      <div
                        className={`mt-1 text-[11px] ${
                          entry.status === "FAILED" ? "text-danger" : "text-muted"
                        }`}
                      >
                        {entry.message}
                      </div>
                    )}

                    {(entry.status === "RUNNING" || entry.status === "PENDING") && (
                      <div className="mt-1.5 h-1 w-full overflow-hidden rounded-full bg-muted-bg">
                        <div
                          className="h-full bg-primary transition-all"
                          style={{ width: `${Math.max(8, entry.progress)}%` }}
                        />
                      </div>
                    )}

                    {manualFallbackForKey === entry.key && (
                      <div className="mt-2 space-y-1.5 border-t border-border pt-2">
                        <Textarea
                          className="min-h-24 text-xs"
                          placeholder="该链接需登录或受反爬限制，请在此粘贴正文后保存入库…"
                          value={fallbackBody}
                          onChange={(e) => setFallbackBody(e.target.value)}
                        />
                        <div className="flex justify-end gap-1.5">
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => setManualFallbackForKey(null)}
                          >
                            取消
                          </Button>
                          <Button
                            size="sm"
                            disabled={!fallbackBody.trim() || submitManualFallback.isPending}
                            onClick={() => submitManualFallback.mutate(entry)}
                          >
                            保存为就绪素材
                          </Button>
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function SourceStatusChip({ status }: { status: QueuedSourceEntry["status"] }) {
  const map: Record<
    QueuedSourceEntry["status"],
    { label: string; tone: "muted" | "warning" | "success" | "danger" | "info" }
  > = {
    QUEUING: { label: "入队中", tone: "info" },
    PENDING: { label: "排队等待", tone: "muted" },
    RUNNING: { label: "抓取解析中", tone: "warning" },
    FETCHED: { label: "已就绪", tone: "success" },
    MANUAL_REQUIRED: { label: "需手动粘贴", tone: "warning" },
    FAILED: { label: "抓取失败", tone: "danger" },
  };
  const cfg = map[status];
  return <Badge tone={cfg.tone}>{cfg.label}</Badge>;
}

function syncEntryWithSource(
  entryKey: string,
  source: SourceItem,
  setEntries: React.Dispatch<React.SetStateAction<QueuedSourceEntry[]>>,
) {
  setEntries((prev) =>
    prev.map((p) =>
      p.key === entryKey
        ? {
            ...p,
            sourceId: source.id,
            detectedType: source.source_type || p.detectedType,
            taskId: source.fetch_status === "PENDING" ? source.task_id : null,
            title: source.title || source.url,
            status: source.fetch_status as QueuedSourceEntry["status"],
            progress: source.fetch_status === "FETCHED" ? 100 : p.progress,
            message:
              source.fetch_status === "FETCHED"
                ? `${source.content.length} 字符${source.has_analysis ? " · 含仓库分析报告" : ""}`
                : source.error_message ||
                  (source.fetch_status === "MANUAL_REQUIRED"
                    ? "目标站点需要手动粘贴正文"
                    : p.message),
          }
        : p,
    ),
  );
}
