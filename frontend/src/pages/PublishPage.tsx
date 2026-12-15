import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import DOMPurify from "dompurify";
import {
  AlertTriangle,
  CheckCircle2,
  Copy,
  Download,
  ExternalLink,
  FileCheck2,
  Send,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { Button } from "@/components/ui/Button";
import {
  Badge,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  ErrorState,
  Spinner,
} from "@/components/ui/Card";
import { Checkbox, Select } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import { computeTextMetrics } from "@/lib/diffUtils";
import type {
  ExportFormat,
  PublishCapabilityMode,
  PublishProviderCapability,
} from "@/lib/types";
import { formatTime, truncate } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

const FALLBACK_FORMATS: Array<{ key: ExportFormat; label: string }> = [
  { key: "markdown", label: "Markdown" },
  { key: "zip", label: "Markdown + 图片 ZIP" },
  { key: "html", label: "HTML" },
  { key: "txt", label: "TXT" },
  { key: "pdf", label: "PDF" },
  { key: "docx", label: "DOCX" },
];

const EXT_BY_FORMAT: Record<string, string> = {
  markdown: "md",
  zip: "zip",
  html: "html",
  txt: "txt",
  pdf: "pdf",
  docx: "docx",
};

const MODE_TONE: Record<PublishCapabilityMode, "success" | "warning" | "danger" | "info"> = {
  real_publish: "success",
  requires_authorization: "warning",
  unsupported: "danger",
  manual_export_only: "info",
};

const MODE_HINT: Record<PublishCapabilityMode, string> = {
  real_publish: "已实现真实发布",
  requires_authorization: "需要用户授权配置",
  unsupported: "当前平台 API 不支持直接发布",
  manual_export_only: "仅支持本地手动导出",
};

function statusTone(rec: { status: string }): "success" | "danger" {
  return rec.status === "SUCCESS" ? "success" : "danger";
}

export function PublishPage() {
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);
  const [searchParams, setSearchParams] = useSearchParams();
  const [selectedId, setSelectedId] = useState(searchParams.get("article_id") ?? "");
  const [platform, setPlatform] = useState("local_markdown");
  const [exportFormat, setExportFormat] = useState<ExportFormat>("markdown");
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

  const providers = useQuery({
    queryKey: ["publish", "providers"],
    queryFn: api.listPublishProviders,
  });

  const records = useQuery({
    queryKey: ["publish", "records"],
    queryFn: () => api.listPublishRecords({ limit: 50 }),
  });

  const preview = useQuery({
    queryKey: ["publish", "preview", selectedId, platform, exportFormat],
    queryFn: () =>
      api.previewPublish({
        article_id: selectedId,
        platform,
        format: platform === "local_markdown" ? exportFormat : undefined,
      }),
    enabled: Boolean(selectedId),
    retry: false,
  });

  const formatOptions = providers.data?.export_formats?.length
    ? providers.data.export_formats
    : FALLBACK_FORMATS;

  const PLATFORM_FORMAT_LABELS: Record<string, string> = {
    wechat_html: "公众号内联 HTML",
    wordpress_html: "WordPress HTML",
    plain_text: "纯文本",
    manual_text: "手动导出文本",
  };
  const formatLabel = (fmt: string) =>
    formatOptions.find((item) => item.key === fmt)?.label ??
    PLATFORM_FORMAT_LABELS[fmt] ??
    fmt;

  const providerList = providers.data?.providers ?? [];
  const selectedCapability: PublishProviderCapability | undefined = providerList.find(
    (item) => item.platform === platform,
  );

  const sanitizedPreviewHtml = useMemo(() => {
    const raw = preview.data?.html;
    if (!raw) return "";
    return DOMPurify.sanitize(raw, { ADD_ATTR: ["target"] });
  }, [preview.data]);

  const afterPublishSuccess = (title: string, description: string) => {
    queryClient.invalidateQueries({ queryKey: ["publish", "records"] });
    queryClient.invalidateQueries({ queryKey: ["exports"] });
    queryClient.invalidateQueries({ queryKey: ["articles"] });
    queryClient.invalidateQueries({ queryKey: ["article", selectedId] });
    pushToast({ tone: "success", title, description });
  };

  const exportMutation = useMutation({
    mutationFn: () =>
      api.exportArticle(selectedId, exportFormat, { mark_published: markPublished }),
    onSuccess: (res) => {
      afterPublishSuccess(
        `已导出 ${res.format_label ?? exportFormat} 文件`,
        `${res.location}（拷贝 ${res.images_copied} 张图片，${res.size_bytes ?? 0} 字节）`,
      );
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "导出失败", description: (err as ApiError).message }),
  });

  const publishMutation = useMutation({
    mutationFn: () =>
      api.publishToPlatform(platform, selectedId, { mark_published: markPublished }),
    onSuccess: (res) => {
      afterPublishSuccess(
        `${selectedCapability?.label ?? platform} 发布成功`,
        res.target_url || res.message || "已提交到平台",
      );
    },
    onError: (err) =>
      pushToast({
        tone: "danger",
        title: `${selectedCapability?.label ?? platform} 发布失败`,
        description: (err as ApiError).message,
      }),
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
    const html = previewContainerRef.current?.innerHTML;
    if (!html) {
      const fallback = preview.data?.html ?? preview.data?.content;
      if (fallback) {
        await navigator.clipboard?.writeText(fallback);
        pushToast({ tone: "info", title: "已复制平台转换后的内容" });
      }
      return;
    }
    const plain = previewContainerRef.current?.innerText ?? "";
    if (navigator.clipboard && "ClipboardItem" in window) {
      const item = new ClipboardItem({
        "text/html": new Blob([html], { type: "text/html" }),
        "text/plain": new Blob([plain], { type: "text/plain" }),
      });
      await navigator.clipboard.write([item]);
      pushToast({
        tone: "success",
        title: "平台排版富文本已复制",
        description: "已按当前平台格式转换，可直接粘贴到编辑器",
      });
    } else {
      await navigator.clipboard?.writeText(preview.data?.content ?? plain);
      pushToast({ tone: "info", title: "已复制文本内容" });
    }
  };

  const metrics = computeTextMetrics(articleDetail.data?.content ?? "");
  const detail = preview.data;
  const htmlPreviewMode = Boolean(
    detail && platform !== "local_markdown" && platform !== "twitter" && platform !== "zhihu"
      && platform !== "xiaohongshu",
  );

  const renderPreviewBody = () => {
    if (!detail) return null;
    if (platform === "local_markdown") {
      if (exportFormat === "html" && detail.html) {
        return (
          <iframe
            title="HTML 导出预览"
            srcDoc={detail.html}
            sandbox=""
            className="h-[30rem] w-full rounded-lg border border-border bg-white"
          />
        );
      }
      return (
        <pre className="whitespace-pre-wrap rounded-lg border border-border bg-white p-4 font-mono text-xs leading-relaxed text-foreground">
          {detail.text ?? detail.content}
        </pre>
      );
    }
    if (htmlPreviewMode) {
      return (
        <div
          ref={previewContainerRef}
          className={`mx-auto rounded-xl border border-border bg-white shadow-xs ${
            platform === "wechat" ? "max-w-[440px] p-6" : "max-w-3xl p-8"
          }`}
          // 内容来自后端平台转换结果，并经 DOMPurify 消毒
          dangerouslySetInnerHTML={{ __html: sanitizedPreviewHtml }}
        />
      );
    }
    return (
      <pre className="whitespace-pre-wrap rounded-lg border border-border bg-white p-4 text-xs leading-relaxed text-foreground">
        {detail.content}
      </pre>
    );
  };

  const actionBar = () => {
    if (!selectedId) return null;
    if (!selectedCapability) {
      return (
        <Button disabled>
          <Send size={14} /> 选择平台
        </Button>
      );
    }
    if (selectedCapability.mode === "manual_export_only") {
      return (
        <Button
          disabled={!selectedId || exportMutation.isPending}
          onClick={() => exportMutation.mutate()}
        >
          {exportMutation.isPending ? (
            <Spinner className="h-3.5 w-3.5 border-white border-t-transparent" />
          ) : (
            <Download size={14} />
          )}
          导出 {formatLabel(exportFormat)}
        </Button>
      );
    }
    if (selectedCapability.mode === "unsupported") {
      return (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[11px] text-danger">{MODE_HINT.unsupported}，请使用本地导出后手动发布</span>
          <Button disabled>
            <Send size={14} /> 当前平台 API 不支持
          </Button>
        </div>
      );
    }
    if (selectedCapability.mode === "requires_authorization") {
      return (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[11px] text-warning">
            缺少：{selectedCapability.missing.join("、")}
          </span>
          <Link to="/settings">
            <Button size="sm" variant="outline">
              前往设置授权
            </Button>
          </Link>
          <Button disabled>
            <Send size={14} /> 需要用户授权
          </Button>
        </div>
      );
    }
    const blocked = !detail?.publishable;
    return (
      <div className="flex flex-wrap items-center gap-2">
        {blocked && detail?.errors.length ? (
          <span className="text-[11px] text-danger">存在阻断项，修正后才能发布</span>
        ) : null}
        <Button
          disabled={blocked || publishMutation.isPending}
          onClick={() => publishMutation.mutate()}
        >
          {publishMutation.isPending ? (
            <Spinner className="h-3.5 w-3.5 border-white border-t-transparent" />
          ) : (
            <Send size={14} />
          )}
          发布到 {selectedCapability.label}
        </Button>
      </div>
    );
  };

  return (
    <div className="mx-auto max-w-6xl space-y-5 p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-xl font-bold text-foreground">发布中心</h1>
          <p className="mt-0.5 text-xs text-muted">
            六种本地导出（Markdown / ZIP / HTML / TXT / PDF / DOCX）、平台能力区分、发布前预览与发布记录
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
        {/* 左：文章选择、状态管理、本地导出与历史记录 */}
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
                    导出或发布成功后自动将文章状态标记为「已发布」
                  </label>
                </>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>本地导出（exports 目录）</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <label className="block space-y-1 text-xs text-muted">
                <span>导出格式</span>
                <Select
                  aria-label="选择导出格式"
                  value={exportFormat}
                  onChange={(e) => setExportFormat(e.target.value as ExportFormat)}
                >
                  {formatOptions.map((fmt) => (
                    <option key={fmt.key} value={fmt.key}>
                      {fmt.label}
                    </option>
                  ))}
                </Select>
              </label>
              <Button
                className="w-full"
                disabled={!selectedId || exportMutation.isPending}
                onClick={() => exportMutation.mutate()}
              >
                {exportMutation.isPending ? (
                  <Spinner className="h-3.5 w-3.5 border-white border-t-transparent" />
                ) : (
                  <Download size={14} />
                )}
                导出 {formatLabel(exportFormat)}
              </Button>
              <p className="text-[11px] text-muted/80">
                所有导出文件保存在本地 exports 目录，图片自动打包或内嵌；不发起任何平台请求。
              </p>
              {selectedCapability && (
                <div className="rounded-md bg-muted-bg/50 px-3 py-2 text-[11px] text-muted">
                  当前平台：<b className="text-foreground">{selectedCapability.label}</b> ·{" "}
                  {selectedCapability.status_label}
                  <button
                    type="button"
                    className="ml-2 cursor-pointer text-primary hover:underline"
                    onClick={() => setPlatform("local_markdown")}
                  >
                    切到本地导出
                  </button>
                </div>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>发布与导出历史（{records.data?.length ?? 0}）</CardTitle>
            </CardHeader>
            <CardContent className="max-h-96 divide-y divide-border overflow-y-auto p-0">
              {records.data?.length ? (
                records.data.map((rec) => (
                  <div key={rec.id} className="px-4 py-2.5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-medium text-foreground">{rec.title}</span>
                      <div className="flex shrink-0 items-center gap-1">
                        <Badge tone="info">{formatLabel(rec.format)}</Badge>
                        <Badge tone={statusTone(rec)}>{rec.status === "SUCCESS" ? "成功" : "失败"}</Badge>
                      </div>
                    </div>
                    <div className="mt-0.5 text-[11px] text-muted">
                      v{rec.version_no} · {rec.word_count} 字 · {rec.images_copied} 张图 ·{" "}
                      {rec.platform} · {formatTime(rec.created_at)}
                    </div>
                    {rec.error_message ? (
                      <div className="mt-1 flex items-start gap-1 rounded bg-danger-bg/60 px-2 py-1 text-[11px] text-danger">
                        <AlertTriangle size={11} className="mt-0.5 shrink-0" />
                        <span className="break-all">{rec.error_message}</span>
                      </div>
                    ) : null}
                    <div className="mt-1 flex items-center justify-between gap-2">
                      <span className="truncate font-mono text-[10.5px] text-muted">
                        {rec.location || rec.target_url}
                      </span>
                      {rec.target_url ? (
                        <a
                          href={rec.target_url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex shrink-0 items-center gap-1 text-[11px] font-medium text-primary hover:underline"
                        >
                          <ExternalLink size={11} /> 查看发布
                        </a>
                      ) : rec.url ? (
                        <a
                          href={rec.url}
                          download
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex shrink-0 items-center gap-1 text-[11px] font-medium text-primary hover:underline"
                        >
                          <Download size={11} /> 下载 .{EXT_BY_FORMAT[rec.format] ?? "file"}
                        </a>
                      ) : null}
                    </div>
                  </div>
                ))
              ) : (
                <EmptyState title="暂无导出或发布记录" />
              )}
            </CardContent>
          </Card>
        </div>

        {/* 右：平台能力矩阵 + 平台预览 + 发布/导出操作 */}
        <Card className="flex min-h-[36rem] flex-col">
          <CardHeader className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle>平台能力与发布预览</CardTitle>
              <p className="mt-0.5 text-[11px] text-muted">
                真实发布 / 需要授权 / API 不支持 / 仅手动导出 四种状态明确区分；发布前先预览格式转换与限制检查
              </p>
            </div>
            <div className="flex gap-1.5">
              <Button size="sm" variant="outline" onClick={copyMarkdown} disabled={!articleDetail.data}>
                <Copy size={12} /> 复制 Markdown
              </Button>
              <Button size="sm" onClick={copyRichHtml} disabled={!preview.data}>
                <CheckCircle2 size={12} /> 复制平台富文本
              </Button>
            </div>
          </CardHeader>

          <CardContent className="space-y-2 border-b border-border">
            {providers.isLoading ? (
              <Spinner />
            ) : providers.isError ? (
              <ErrorState message={`平台能力加载失败：${(providers.error as ApiError).message}`} />
            ) : (
              <div className="grid grid-cols-2 gap-2 md:grid-cols-3">
                {providerList.map((item) => {
                  const active = item.platform === platform;
                  return (
                    <button
                      key={item.platform}
                      type="button"
                      aria-pressed={active}
                      onClick={() => setPlatform(item.platform)}
                      className={`flex cursor-pointer flex-col items-start gap-1 rounded-md border px-2.5 py-2 text-left transition-colors ${
                        active
                          ? "border-primary bg-primary/5"
                          : "border-border bg-white hover:bg-muted-bg/60"
                      }`}
                    >
                      <span className="text-xs font-semibold text-foreground">{item.label}</span>
                      <Badge tone={MODE_TONE[item.mode]}>{item.status_label}</Badge>
                    </button>
                  );
                })}
              </div>
            )}
            {selectedCapability && (
              <div className="rounded-md bg-muted-bg/50 px-3 py-2 text-[11px] leading-relaxed text-muted">
                <div className="text-foreground">{selectedCapability.description}</div>
                <div>
                  状态：<b>{selectedCapability.status_label}</b> · {selectedCapability.reason}
                </div>
                {selectedCapability.missing.length > 0 && (
                  <div>
                    缺少凭证：{selectedCapability.missing.join("、")}（
                    <Link to="/settings" className="text-primary hover:underline">
                      前往设置配置
                    </Link>
                    ）
                  </div>
                )}
                {selectedCapability.warnings.map((w) => (
                  <div key={w}>提示：{w}</div>
                ))}
              </div>
            )}
          </CardContent>

          <CardContent className="min-h-0 flex-1 overflow-y-auto bg-muted-bg/25 p-6">
            {!selectedId ? (
              <EmptyState title="请在左侧选择一篇文章预览发布效果" />
            ) : preview.isPending ? (
              <div className="flex h-full items-center justify-center py-16">
                <Spinner />
              </div>
            ) : preview.isError ? (
              <ErrorState message={`预览失败：${(preview.error as ApiError).message}`} />
            ) : detail ? (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center gap-2 text-[11px]">
                  <Badge tone={detail.publishable ? "success" : "warning"}>
                    {detail.publishable ? "校验通过，可直接发布" : "当前不可直接发布"}
                  </Badge>
                  <Badge tone="info">{detail.provider}</Badge>
                  <Badge tone="muted">{formatLabel(detail.format)}</Badge>
                  <span className="text-muted">
                    {detail.length_unit === "weighted"
                      ? `加权长度 ${detail.char_count}/${detail.max_length ?? "-"}`
                      : `字符数 ${detail.char_count}${
                          detail.max_length ? `/${detail.max_length}` : ""
                        }`}
                    {detail.title_max_length ? ` · 标题上限 ${detail.title_max_length}` : ""}
                  </span>
                </div>

                {detail.errors.length > 0 && (
                  <ul className="space-y-1 rounded-md border border-danger/30 bg-danger-bg/40 px-3 py-2 text-[11px] text-danger">
                    {detail.errors.map((err) => (
                      <li key={err}>阻断：{err}</li>
                    ))}
                  </ul>
                )}
                {detail.warnings.length > 0 && (
                  <ul className="space-y-1 rounded-md border border-warning/30 bg-warning-bg/40 px-3 py-2 text-[11px] text-warning">
                    {detail.warnings.map((warn) => (
                      <li key={warn}>提示：{warn}</li>
                    ))}
                  </ul>
                )}

                {renderPreviewBody()}
              </div>
            ) : null}
          </CardContent>

          <CardContent className="flex flex-wrap items-center justify-between gap-2 border-t border-border">
            <div className="text-[11px] text-muted">
              {selectedCapability ? MODE_HINT[selectedCapability.mode] : "请选择发布平台"}
            </div>
            {actionBar()}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
