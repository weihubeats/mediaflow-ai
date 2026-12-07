import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  Copy,
  Download,
  ExternalLink,
  FileCheck2,
  Send,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { MarkdownPreview } from "@/components/markdown/MarkdownPreview";
import { Button } from "@/components/ui/Button";
import {
  Badge,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  Spinner,
} from "@/components/ui/Card";
import { SegmentedTabs } from "@/components/ui/Drawer";
import { Checkbox, Select } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import { computeTextMetrics } from "@/lib/diffUtils";
import { formatTime, truncate } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

type PreviewChannel = "wechat" | "blog" | "markdown";

export function PublishPage() {
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);
  const [searchParams, setSearchParams] = useSearchParams();
  const [selectedId, setSelectedId] = useState(searchParams.get("article_id") ?? "");
  const [channel, setChannel] = useState<PreviewChannel>("wechat");
  const [markPublished, setMarkPublished] = useState(true);
  const previewContainerRef = useRef<HTMLDivElement | null>(null);

  const articles = useQuery({
    queryKey: ["articles", { publishPicker: true }],
    queryFn: () => api.listArticles({ limit: 100 }),
  });

  useEffect(() => {
    if (!selectedId && articles.data?.items.length) {
      const firstId = articles.data.items[0].id;
      setSelectedId(firstId);
      setSearchParams({ article_id: firstId }, { replace: true });
    }
  }, [articles.data, selectedId, setSearchParams]);

  const articleDetail = useQuery({
    queryKey: ["article", selectedId],
    queryFn: () => api.getArticle(selectedId),
    enabled: Boolean(selectedId),
  });

  const exportsHistory = useQuery({
    queryKey: ["exports"],
    queryFn: () => api.listExports({ limit: 50 }),
  });

  const publishMutation = useMutation({
    mutationFn: () =>
      api.publish(selectedId, { platform: channel, mark_published: markPublished }),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ["exports"] });
      queryClient.invalidateQueries({ queryKey: ["articles"] });
      queryClient.invalidateQueries({ queryKey: ["article", selectedId] });
      pushToast({
        tone: "success",
        title: "发布包导出成功",
        description: `${res.location}（已打包 ${res.images_copied} 张本地图片）`,
      });
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "导出失败", description: (err as ApiError).message }),
  });

  const statusMutation = useMutation({
    mutationFn: (status: string) => api.updateArticle(selectedId, { status }),
    onSuccess: (updated) => {
      queryClient.invalidateQueries({ queryKey: ["articles"] });
      queryClient.invalidateQueries({ queryKey: ["article", selectedId] });
      pushToast({ tone: "success", title: `文章状态已更新为 ${updated.status}` });
    },
  });

  const copyMarkdown = async () => {
    if (!articleDetail.data) return;
    await navigator.clipboard?.writeText(
      `# ${articleDetail.data.title}\n\n${articleDetail.data.content}`,
    );
    pushToast({ tone: "success", title: "Markdown 全文已复制到剪贴板" });
  };

  const copyRichHtml = async () => {
    if (!previewContainerRef.current) return;
    const html = previewContainerRef.current.innerHTML;
    const plain = previewContainerRef.current.innerText;
    if (navigator.clipboard && "ClipboardItem" in window) {
      const item = new ClipboardItem({
        "text/html": new Blob([html], { type: "text/html" }),
        "text/plain": new Blob([plain], { type: "text/plain" }),
      });
      await navigator.clipboard.write([item]);
      pushToast({
        tone: "success",
        title: "富文本排版已复制",
        description: "可直接粘贴至微信公众号后台或富文本编辑器",
      });
    } else {
      await navigator.clipboard?.writeText(plain);
      pushToast({ tone: "info", title: "已复制文本内容" });
    }
  };

  const metrics = computeTextMetrics(articleDetail.data?.content ?? "");

  return (
    <div className="mx-auto max-w-6xl space-y-5 p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-xl font-bold text-foreground">发布中心</h1>
          <p className="mt-0.5 text-xs text-muted">
            多渠道排版预览、富文本复制、离线完整图片包（Markdown Bundle）导出与发布归档
          </p>
        </div>
        {selectedId && (
          <div className="flex items-center gap-2">
            <Link to={`/articles/${selectedId}?panel=final`}>
              <Button size="sm" variant="outline">
                <FileCheck2 size={13} /> 确认终稿检查单
              </Button>
            </Link>
            <Link to={`/articles/${selectedId}`}>
              <Button size="sm" variant="outline">
                <ExternalLink size={13} /> 返回编辑器
              </Button>
            </Link>
          </div>
        )}
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[340px_minmax(0,1fr)]">
        {/* 左：文章选择、状态管理、导出操作与导出历史 */}
        <div className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle>选择待发布文章</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <Select
                value={selectedId}
                onChange={(e) => {
                  setSelectedId(e.target.value);
                  setSearchParams({ article_id: e.target.value });
                }}
                aria-label="选择待发布文章"
              >
                <option value="">请选择文章…</option>
                {articles.data?.items.map((a) => (
                  <option key={a.id} value={a.id}>
                    [{a.status}] {truncate(a.title, 32)}
                  </option>
                ))}
              </Select>

              {articleDetail.data && (
                <>
                  <div className="flex flex-wrap items-center justify-between rounded-md bg-muted-bg/50 px-3 py-2 text-xs">
                    <span>
                      当前版本 <b>v{articleDetail.data.current_version_no}</b> · {metrics.wordCount}{" "}
                      字
                    </span>
                    <Badge
                      tone={articleDetail.data.status === "published" ? "success" : "muted"}
                    >
                      {articleDetail.data.status}
                    </Badge>
                  </div>

                  <div className="flex items-center gap-1.5 text-xs">
                    <span className="text-muted">标记状态：</span>
                    {(["draft", "published", "archived"] as const).map((st) => (
                      <Button
                        key={st}
                        size="sm"
                        variant={articleDetail.data?.status === st ? "default" : "outline"}
                        onClick={() => statusMutation.mutate(st)}
                        disabled={statusMutation.isPending}
                      >
                        {st === "draft" ? "草稿" : st === "published" ? "已发布" : "归档"}
                      </Button>
                    ))}
                  </div>

                  <label className="flex cursor-pointer items-center gap-2 text-xs text-muted">
                    <Checkbox
                      checked={markPublished}
                      onChange={(e) => setMarkPublished(e.target.checked)}
                    />
                    导出发布包后自动将文章状态标记为「已发布」
                  </label>

                  <Button
                    className="w-full"
                    disabled={!selectedId || publishMutation.isPending}
                    onClick={() => publishMutation.mutate()}
                  >
                    {publishMutation.isPending ? (
                      <Spinner className="h-3.5 w-3.5 border-white border-t-transparent" />
                    ) : (
                      <Send size={14} />
                    )}
                    导出本地 Markdown 发布包（含配图）
                  </Button>
                </>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>导出与发布历史（{exportsHistory.data?.length ?? 0}）</CardTitle>
            </CardHeader>
            <CardContent className="max-h-80 divide-y divide-border overflow-y-auto p-0">
              {exportsHistory.data?.length ? (
                exportsHistory.data.map((rec) => (
                  <div key={rec.id} className="px-4 py-2.5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-medium text-foreground">{rec.title}</span>
                      <Badge tone="info">{rec.platform}</Badge>
                    </div>
                    <div className="mt-0.5 text-[11px] text-muted">
                      v{rec.version_no} · {rec.word_count} 字 · {rec.images_copied} 张图 ·{" "}
                      {formatTime(rec.created_at)}
                    </div>
                    <div className="mt-1 flex items-center justify-between">
                      <span className="truncate font-mono text-[10.5px] text-muted">
                        {rec.location}
                      </span>
                      <a
                        href={rec.url}
                        download
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex shrink-0 items-center gap-1 text-[11px] font-medium text-primary hover:underline"
                      >
                        <Download size={11} /> 下载 .md
                      </a>
                    </div>
                  </div>
                ))
              ) : (
                <EmptyState title="暂无导出记录" />
              )}
            </CardContent>
          </Card>
        </div>

        {/* 右：多平台排版预览与一键复制 */}
        <Card className="flex min-h-[32rem] flex-col">
          <CardHeader className="flex flex-wrap items-center justify-between gap-2">
            <SegmentedTabs
              value={channel}
              onChange={setChannel}
              options={[
                { value: "wechat", label: "公众号阅读排版" },
                { value: "blog", label: "技术博客宽屏" },
                { value: "markdown", label: "Markdown 源码" },
              ]}
            />
            <div className="flex gap-1.5">
              <Button size="sm" variant="outline" onClick={copyMarkdown} disabled={!articleDetail.data}>
                <Copy size={12} /> 复制 Markdown
              </Button>
              {channel !== "markdown" && (
                <Button size="sm" onClick={copyRichHtml} disabled={!articleDetail.data}>
                  <CheckCircle2 size={12} /> 复制富文本排版
                </Button>
              )}
            </div>
          </CardHeader>

          <CardContent className="min-h-0 flex-1 overflow-y-auto bg-muted-bg/25 p-6">
            {!articleDetail.data ? (
              <EmptyState title="请在左侧选择一篇文章预览发布效果" />
            ) : channel === "markdown" ? (
              <pre className="whitespace-pre-wrap rounded-lg border border-border bg-white p-4 font-mono text-xs leading-relaxed text-foreground">
                {`# ${articleDetail.data.title}\n\n${articleDetail.data.content}`}
              </pre>
            ) : (
              <div
                ref={previewContainerRef}
                className={`mx-auto rounded-xl border border-border bg-white shadow-xs ${
                  channel === "wechat" ? "max-w-[440px] p-6" : "max-w-3xl p-8"
                }`}
              >
                <h1 className="mb-4 text-xl leading-snug font-bold text-foreground">
                  {articleDetail.data.title}
                </h1>
                <MarkdownPreview content={articleDetail.data.content} />
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
