import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Copy,
  Download,
  ExternalLink,
  FileCheck2,
  Send,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { RenderDocumentFrame } from "@/components/markdown/ArticleRendererPreview";
import { absolutizeAssetHtml } from "@/lib/render";
import { MarkdownQualityPanel } from "@/components/markdown/MarkdownQualityPanel";
import { Button } from "@/components/ui/Button";
import { PublishRequestsPanel } from "@/components/publish/PublishRequestsPanel";
import { ThreadComposer } from "@/components/publish/ThreadComposer";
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
import { useRenderCatalog } from "@/lib/render";
import { makeRequestId } from "@/lib/twitter";
import type {
  ArticleDetail,
  ExportFormat,
  PublishCapabilityMode,
  PublishPreviewResponse,
  PublishProviderCapability,
} from "@/lib/types";
import { formatTime, cn, truncate } from "@/lib/utils";
import { useRenderStore } from "@/stores/render";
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
  requires_authorization: "需要用户授权",
  unsupported: "当前平台 API 不支持",
  manual_export_only: "仅支持本地手动导出",
};

const MODE_DOT: Record<PublishCapabilityMode, string> = {
  real_publish: "bg-emerald-500",
  requires_authorization: "bg-amber-500",
  unsupported: "bg-rose-400",
  manual_export_only: "bg-sky-500",
};

const SHORT_MODE_LABEL: Record<PublishCapabilityMode, string> = {
  real_publish: "已授权",
  requires_authorization: "需授权",
  manual_export_only: "本地",
  unsupported: "不支持",
};

const ARTICLE_STATUS_LABEL: Record<string, string> = {
  draft: "草稿",
  published: "已发布",
  archived: "归档",
};

const MODE_ORDER: PublishCapabilityMode[] = [
  "real_publish",
  "requires_authorization",
  "manual_export_only",
  "unsupported",
];

const PLATFORM_GROUPS: Array<{ key: string; label: string; match: (cap: PublishProviderCapability) => boolean }> = [
  { key: "local", label: "本地工具", match: (cap) => cap.implementation === "manual_export" },
  { key: "direct", label: "平台直发", match: (cap) => cap.implementation === "real_publish" },
  { key: "manual", label: "手动发布", match: (cap) => cap.implementation === "unsupported" },
];

const COPY_TARGETS: Record<string, { label: string; hint: string }> = {
  wechat: {
    label: "复制到微信公众号",
    hint: "已按公众号内联样式排版，直接在公众号编辑器正文里粘贴即可",
  },
  zhihu: {
    label: "复制知乎富文本",
    hint: "已按知乎排版转换，粘贴到知乎文章编辑器保留标题层级与样式",
  },
  wordpress: {
    label: "复制 WordPress 富文本",
    hint: "已生成语义化 HTML，可粘贴到 WordPress 编辑器",
  },
  twitter: {
    label: "复制推文文本",
    hint: "已复制单条推文纯文本；整篇长文请切换到推文串拆分发布（X 长文发布当前 API 不支持）",
  },
  xiaohongshu: { label: "复制小红书正文", hint: "纯文本已复制，可直接粘贴到小红书笔记编辑器" },
  local_markdown: { label: "复制 Markdown", hint: "Markdown 全文已复制到剪贴板" },
};

async function writeRichClipboard(html: string, plain: string): Promise<boolean> {
  try {
    if (navigator.clipboard && typeof ClipboardItem !== "undefined") {
      await navigator.clipboard.write([
        new ClipboardItem({
          "text/html": new Blob([html], { type: "text/html" }),
          "text/plain": new Blob([plain], { type: "text/plain" }),
        }),
      ]);
      return true;
    }
  } catch {
    // 继续走 execCommand 兜底
  }
  try {
    const holder = document.createElement("div");
    holder.setAttribute("contenteditable", "true");
    holder.style.position = "fixed";
    holder.style.left = "-9999px";
    holder.style.top = "0";
    holder.innerHTML = html;
    document.body.appendChild(holder);
    const range = document.createRange();
    range.selectNodeContents(holder);
    const selection = window.getSelection();
    selection?.removeAllRanges();
    selection?.addRange(range);
    const ok = document.execCommand("copy");
    selection?.removeAllRanges();
    document.body.removeChild(holder);
    return ok;
  } catch {
    return false;
  }
}

async function writeTextClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // 继续走 execCommand 兜底
  }
  try {
    const textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.style.position = "fixed";
    textarea.style.left = "-9999px";
    document.body.appendChild(textarea);
    textarea.focus();
    textarea.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(textarea);
    return ok;
  } catch {
    return false;
  }
}

function statusTone(rec: { status: string }): "success" | "danger" | "warning" {
  if (rec.status === "SUCCESS") return "success";
  if (rec.status === "PARTIAL_SUCCESS" || rec.status === "UNKNOWN" || rec.status === "PENDING" || rec.status === "PUBLISHING") {
    return "warning";
  }
  return "danger";
}

function exportStatusLabel(status: string): string {
  return (
    {
      SUCCESS: "成功",
      FAILED: "失败",
      PARTIAL_SUCCESS: "部分成功",
      UNKNOWN: "状态未知",
      PENDING: "等待发布",
      PUBLISHING: "发布中",
    }[status] ?? status
  );
}

export function PublishPage() {
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);
  const [searchParams, setSearchParams] = useSearchParams();
  const [selectedId, setSelectedId] = useState(searchParams.get("article_id") ?? "");
  const [platform, setPlatform] = useState("local_markdown");
  const [exportFormat, setExportFormat] = useState<ExportFormat>("markdown");
  const [markPublished, setMarkPublished] = useState(true);
  const [twitterMode, setTwitterMode] = useState<"single" | "thread">("single");
  const themePref = useRenderStore((s) => s.theme);
  const setThemePref = useRenderStore((s) => s.setTheme);
  const publishRequestRef = useRef<{ key: string; id: string } | null>(null);
  const publishLockRef = useRef(false);
  const catalog = useRenderCatalog();
  const themeOptions = catalog.data?.themes?.length
    ? catalog.data.themes
    : [{ key: "default", label: "默认", description: "", builtin: true }];
  const selectedThemeFingerprint =
    themeOptions.find((item) => item.key === themePref)?.updated_at ?? "";

  // 自定义主题被删除后，发布页的本地主题偏好回退为“跟随默认”
  useEffect(() => {
    if (!themePref || !catalog.data?.themes?.length) return;
    if (!catalog.data.themes.some((item) => item.key === themePref)) {
      setThemePref(null);
    }
  }, [themePref, catalog.data, setThemePref]);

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

  const previewQueryKey = useMemo(
    () =>
      [
        "publish",
        "preview",
        selectedId,
        platform,
        exportFormat,
        themePref ? `${themePref}@${selectedThemeFingerprint}` : "__default__",
      ] as const,
    [selectedId, platform, exportFormat, themePref, selectedThemeFingerprint],
  );

  // 发布预览不做防抖：打开、切换平台/主题立即请求；切换后旧请求通过 AbortSignal 取消。
  const preview = useQuery({
    queryKey: previewQueryKey,
    queryFn: ({ signal }) =>
      api.previewPublish(
        {
          article_id: selectedId,
          platform,
          format: platform === "local_markdown" ? exportFormat : undefined,
          ...(themePref ? { options: { theme: themePref } } : {}),
        },
        { signal },
      ),
    enabled: Boolean(selectedId),
    retry: false,
    staleTime: 30_000,
    gcTime: 60_000,
    refetchOnWindowFocus: false,
  });

  const isPreviewForArticle = (
    data: PublishPreviewResponse | null | undefined,
    article: ArticleDetail | null | undefined,
    expectedPlatform: string,
  ): data is PublishPreviewResponse => {
    if (!data || !article) return false;
    if (data.article_id !== article.id) return false;
    if (data.platform && data.platform !== expectedPlatform) return false;
    if (
      typeof data.article_version_no === "number" &&
      data.article_version_no !== article.current_version_no
    ) {
      return false;
    }
    if (
      typeof data.article_updated_at === "string" &&
      data.article_updated_at !== article.updated_at
    ) {
      return false;
    }
    return true;
  };

  /**
   * 复制前确认渲染结果对应当前正文版本：
   * 先拉取服务端最新文章版本，再核对当前 Query Key 下的预览是否同版本；
   * 不一致/仍在请求时强制刷新预览，刷新后仍不一致则阻止复制，绝不复制旧版本 HTML。
   */
  const ensureCurrentPreview = async (): Promise<{
    article: ArticleDetail;
    data: PublishPreviewResponse;
  } | null> => {
    if (!selectedId) return null;
    let article = articleDetail.data;
    try {
      const fresh = await articleDetail.refetch();
      if (fresh.data) article = fresh.data;
    } catch {
      // 网络失败时保留现有文章数据，后续版本校验仍会拦截过期预览
    }
    if (!article) return null;
    const cached = queryClient.getQueryData<PublishPreviewResponse>(previewQueryKey);
    if (isPreviewForArticle(cached, article, platform) && !preview.isFetching) {
      return { article, data: cached };
    }
    let refreshedData: PublishPreviewResponse | undefined;
    try {
      const refreshed = await preview.refetch();
      refreshedData = refreshed.data;
    } catch {
      refreshedData = undefined;
    }
    if (!isPreviewForArticle(refreshedData, article, platform)) {
      pushToast({
        tone: "danger",
        title: "预览尚未对应当前正文，已阻止复制",
        description: "正文刚刚发生变化，请等待预览刷新完成后重试。",
      });
      return null;
    }
    return { article, data: refreshedData };
  };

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
  const twitterContentModes = selectedCapability?.content_modes ?? [];
  const longFormMode = twitterContentModes.find((item) => item.key === "long_form");
  const longFormReason =
    longFormMode?.reason ??
    "当前 X API v2 /2/tweets 不支持长文（Article）发布，普通账户权限也无对应接口；请使用单条推文或推文串，推文串不会被伪装成长文";

  useEffect(() => {
    if (platform !== "twitter") setTwitterMode("single");
  }, [platform]);

  const requestIdFor = (key: string) => {
    if (publishRequestRef.current?.key === key) return publishRequestRef.current.id;
    const id = makeRequestId();
    publishRequestRef.current = { key, id };
    return id;
  };

  const afterPublishSuccess = (title: string, description: string) => {
    queryClient.invalidateQueries({ queryKey: ["publish", "records"] });
    queryClient.invalidateQueries({ queryKey: ["publish", "requests"] });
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
      api.publishToPlatform(platform, selectedId, {
        mark_published: markPublished,
        request_id: requestIdFor(`${selectedId}:${platform}`),
      }),
    onSuccess: (res) => {
      publishRequestRef.current = null;
      afterPublishSuccess(
        `${selectedCapability?.label ?? platform} 发布成功`,
        res.target_url || res.message || "已提交到平台",
      );
    },
    onError: (err) => {
      publishRequestRef.current = null;
      pushToast({
        tone: "danger",
        title: `${selectedCapability?.label ?? platform} 发布失败`,
        description: (err as ApiError).message,
      });
      queryClient.invalidateQueries({ queryKey: ["publish", "requests"] });
      queryClient.invalidateQueries({ queryKey: ["publish", "records"] });
    },
    onSettled: () => {
      publishLockRef.current = false;
    },
  });

  const handlePublishClick = () => {
    if (publishMutation.isPending || publishLockRef.current) return;
    publishLockRef.current = true;
    publishMutation.mutate();
  };

  const statusMutation = useMutation({
    mutationFn: (status: string) => api.updateArticle(selectedId, { status }),
    onSuccess: (updated) => {
      queryClient.invalidateQueries({ queryKey: ["articles"] });
      queryClient.invalidateQueries({ queryKey: ["article", selectedId] });
      pushToast({ tone: "success", title: `文章状态已更新为 ${updated.status}` });
    },
  });

  const copyMarkdown = async () => {
    let article = articleDetail.data;
    try {
      const fresh = await articleDetail.refetch();
      if (fresh.data) article = fresh.data;
    } catch {
      // 保留已加载的文章内容
    }
    if (!article) return;
    const ok = await writeTextClipboard(`# ${article.title}\n\n${article.content}`);
    pushToast(
      ok
        ? { tone: "success", title: "Markdown 全文已复制到剪贴板" }
        : { tone: "danger", title: "复制失败", description: "浏览器拒绝了剪贴板访问，请手动选中内容复制" },
    );
  };

  const copyForPlatform = async () => {
    if (!selectedId) return;
    if (platform === "local_markdown") {
      await copyMarkdown();
      return;
    }
    const target = COPY_TARGETS[platform] ?? { label: "复制内容", hint: "内容已复制到剪贴板" };
    const current = await ensureCurrentPreview();
    if (!current) return;
    const detailData = current.data;

    if (platform === "twitter" || platform === "xiaohongshu") {
      const text = detailData.content ?? detailData.text ?? "";
      const ok = await writeTextClipboard(text);
      pushToast(
        ok
          ? { tone: "success", title: `${target.label}成功`, description: target.hint }
          : { tone: "danger", title: "复制失败", description: "浏览器拒绝了剪贴板访问，请手动选中预览内容复制" },
      );
      return;
    }

    // 复制内容直接取统一 Renderer 产出的平台 HTML / 纯文本，不从展示 DOM 反序列化
    const html = detailData.html || detailData.platform_html || "";
    const plain = detailData.text || detailData.content || "";
    if (!html) {
      const ok = await writeTextClipboard(plain);
      pushToast(
        ok
          ? { tone: "success", title: `${target.label}成功`, description: target.hint }
          : { tone: "danger", title: "复制失败", description: "当前没有可复制的内容" },
      );
      return;
    }
    const ok = await writeRichClipboard(html, plain);
    if (!ok) {
      pushToast({
        tone: "danger",
        title: "复制失败",
        description: "浏览器拒绝了剪贴板访问，请手动选中预览内容复制",
      });
      return;
    }
    const localImages = (detailData.images ?? []).filter((url) => url.startsWith("/files/")).length;
    pushToast({
      tone: "success",
      title: `${target.label}成功`,
      description:
        localImages > 0
          ? `已复制富文本；其中 ${localImages} 张本地图片无法随剪贴板带入，请在平台编辑器中重新上传`
          : target.hint,
    });
  };

  const metrics = computeTextMetrics(articleDetail.data?.content ?? "");
  const detail = preview.data;
  const previewMatchesArticle = isPreviewForArticle(
    detail,
    articleDetail.data,
    platform,
  );
  const htmlPreviewMode =
    Boolean(detail?.preview_html || detail?.html) &&
    platform !== "local_markdown" &&
    platform !== "twitter" &&
    platform !== "xiaohongshu";
  const previewTitle = detail?.title || articleDetail.data?.title || "";

  const renderPreviewBody = () => {
    if (!detail) return null;
    if (platform === "local_markdown") {
      if (exportFormat === "html" && detail.html) {
        return (
          <iframe
            title="HTML 导出预览"
            srcDoc={absolutizeAssetHtml(detail.html)}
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
    if (htmlPreviewMode && detail) {
      const frameHtml = detail.preview_html || detail.html || "";
      return (
        <RenderDocumentFrame
          html={frameHtml}
          platform={platform}
          viewport="desktop"
          title={`${detail.provider} · ${detail.theme ?? "default"} 预览`}
          testId="publish-preview"
        />
      );
    }
    if (platform === "twitter") {
      return (
        <div className="mx-auto w-full max-w-lg rounded-2xl border border-border bg-white p-4 shadow-sm">
          <div className="flex items-start gap-3">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-slate-900 text-sm font-bold text-white">
              X
            </div>
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-1.5 text-xs">
                <span className="font-semibold text-foreground">MediaFlow</span>
                <span className="text-muted">@mediaflow · 现在</span>
              </div>
              <pre className="mt-2 whitespace-pre-wrap break-words font-sans text-[15px] leading-relaxed text-foreground">
                {detail.content}
              </pre>
            </div>
          </div>
        </div>
      );
    }
    if (platform === "xiaohongshu") {
      return (
        <div className="mx-auto w-full max-w-[380px] overflow-hidden rounded-2xl border border-border bg-white shadow-sm">
          <div className="flex items-center justify-between gap-2 border-b border-border bg-slate-50 px-4 py-2 text-[11px] text-slate-500">
            <span className="font-medium text-slate-600">小红书笔记预览</span>
            <span>纯文本</span>
          </div>
          <div className="px-5 py-5">
            <div className="mb-3 text-base font-semibold leading-snug text-slate-900">{previewTitle}</div>
            <pre className="whitespace-pre-wrap break-words font-sans text-sm leading-7 text-slate-700">
              {detail.content}
            </pre>
          </div>
        </div>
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
    if (platform === "twitter" && twitterMode === "thread") {
      return (
        <span className="text-[11px] text-muted">
          推文串将在编辑器中按回复链逐条发布；发布后可在左侧「发布任务记录」查看逐条状态与重试
        </span>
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
          onClick={handlePublishClick}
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
    <div className="mx-auto max-w-7xl space-y-4 p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-xl font-bold text-foreground">发布中心</h1>
          <p className="mt-0.5 text-xs text-muted">
            选择文章与平台，预览该平台排版效果，一键复制富文本粘贴到公众号 / 知乎 / WordPress，或导出本地文件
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

      {/* 当前文章栏 */}
      <Card>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
          <div className="flex min-w-0 flex-1 items-center gap-2">
            <span className="shrink-0 text-xs font-medium text-slate-500">当前文章</span>
            <Select
              className="min-w-0 max-w-xl flex-1"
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
                  [{ARTICLE_STATUS_LABEL[a.status] ?? a.status}] {truncate(a.title, 32)}
                </option>
              ))}
            </Select>
          </div>

          {articleDetail.data && (
            <>
              <div className="flex items-center gap-2 text-xs text-slate-600">
                <Badge tone={articleDetail.data.status === "published" ? "success" : "muted"}>
                  {ARTICLE_STATUS_LABEL[articleDetail.data.status] ?? articleDetail.data.status}
                </Badge>
                <span>
                  v{articleDetail.data.current_version_no} · {metrics.wordCount} 字
                </span>
              </div>
              <div className="flex items-center gap-1">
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
              <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-slate-500">
                <Checkbox
                  checked={markPublished}
                  onChange={(e) => setMarkPublished(e.target.checked)}
                />
                成功后自动标记为「已发布」
              </label>
            </>
          )}
        </div>
      </Card>

      <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-[280px_minmax(0,1fr)]">
        {/* 左栏：平台列表、本地导出与历史记录 */}
        <div className="space-y-4">
          <Card>
            <CardHeader className="px-4 py-3">
              <CardTitle>发布平台</CardTitle>
            </CardHeader>
            <CardContent className="p-2">
              {providers.isLoading ? (
                <div className="flex justify-center py-4">
                  <Spinner />
                </div>
              ) : providers.isError ? (
                <ErrorState message={`平台能力加载失败：${(providers.error as ApiError).message}`} />
              ) : (
                <div className="space-y-3">
                  {PLATFORM_GROUPS.map((group) => {
                    const items = providerList.filter(group.match);
                    if (!items.length) return null;
                    return (
                      <div key={group.key}>
                        <div className="px-2 pb-1 text-[11px] font-medium text-slate-400">
                          {group.label}
                        </div>
                        <div className="space-y-0.5">
                          {items.map((item) => {
                            const active = item.platform === platform;
                            return (
                              <button
                                key={item.platform}
                                type="button"
                                aria-pressed={active}
                                onClick={() => setPlatform(item.platform)}
                                className={cn(
                                  "flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-2 text-left text-[13px] transition-colors",
                                  active
                                    ? "bg-primary/10 font-semibold text-primary"
                                    : "text-slate-600 hover:bg-slate-50 hover:text-foreground",
                                )}
                              >
                                <span className={cn("h-1.5 w-1.5 shrink-0 rounded-full", MODE_DOT[item.mode])} />
                                <span className="min-w-0 flex-1 truncate">{item.label}</span>
                                <span
                                  className={cn(
                                    "shrink-0 text-[10px] font-normal",
                                    active ? "text-primary/70" : "text-slate-400",
                                  )}
                                >
                                  {SHORT_MODE_LABEL[item.mode]}
                                </span>
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    );
                  })}
                  <div className="flex flex-wrap gap-x-2 gap-y-1 border-t border-border px-2 pt-2 text-[10px] text-slate-400">
                    {MODE_ORDER.map((mode) => {
                      const count = providerList.filter((item) => item.mode === mode).length;
                      if (!count) return null;
                      return (
                        <span key={mode} className="inline-flex items-center gap-1">
                          <span className={cn("h-1.5 w-1.5 rounded-full", MODE_DOT[mode])} />
                          <span>{MODE_HINT[mode]}</span>
                          <span className="tabular-nums">{count}</span>
                        </span>
                      );
                    })}
                  </div>
                </div>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="px-4 py-3">
              <CardTitle>本地导出（exports 目录）</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2.5">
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
              <p className="text-[11px] leading-relaxed text-muted/80">
                保存到本地 exports 目录，图片自动打包或内嵌；不发起任何平台请求。
              </p>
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
                        <Badge tone={statusTone(rec)}>{exportStatusLabel(rec.status)}</Badge>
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
                <div className="px-4 py-8 text-center text-xs text-slate-400">
                  暂无导出或发布记录
                </div>
              )}
            </CardContent>
          </Card>

          <PublishRequestsPanel
            onChanged={() => {
              queryClient.invalidateQueries({ queryKey: ["article", selectedId] });
            }}
          />
        </div>

        {/* 右：选中平台详情 + 平台化预览 + 发布/导出操作 */}
        <Card className="flex min-w-0 flex-col overflow-hidden">
          <CardHeader className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <CardTitle className="text-base">
                  {selectedCapability ? selectedCapability.label : "发布预览"}
                </CardTitle>
                {selectedCapability && (
                  <Badge tone={MODE_TONE[selectedCapability.mode]}>
                    {selectedCapability.status_label}
                  </Badge>
                )}
              </div>
              {selectedCapability && (
                <>
                  <p className="mt-1 text-xs leading-relaxed text-slate-600">
                    {selectedCapability.description}
                  </p>
                  <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-500">
                    {selectedCapability.missing.length > 0 ? (
                      <span>
                        缺少凭证：{selectedCapability.missing.join("、")}（
                        <Link to="/settings" className="font-medium text-primary hover:underline">
                          前往设置配置
                        </Link>
                        ）
                      </span>
                    ) : (
                      <span>{selectedCapability.reason}</span>
                    )}
                    {typeof selectedCapability.limits?.title_max === "number" && (
                      <span className="rounded bg-slate-100 px-1.5 py-0.5">
                        标题 ≤ {selectedCapability.limits.title_max} 字
                      </span>
                    )}
                    {typeof selectedCapability.limits?.content_max === "number" && (
                      <span className="rounded bg-slate-100 px-1.5 py-0.5">
                        正文 ≤ {selectedCapability.limits.content_max} 字
                      </span>
                    )}
                    {typeof selectedCapability.limits?.max_length === "number" && (
                      <span className="rounded bg-slate-100 px-1.5 py-0.5">
                        上限 {selectedCapability.limits.max_length}
                        {selectedCapability.limits.length_unit === "weighted" ? " 加权" : " 字"}
                      </span>
                    )}
                  </div>
                  {selectedCapability.warnings.length > 0 && (
                    <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-amber-700">
                      {selectedCapability.warnings.map((w) => (
                        <span key={w}>提示：{w}</span>
                      ))}
                    </div>
                  )}
                </>
              )}
            </div>
            <div className="flex shrink-0 flex-wrap items-center justify-end gap-1.5">
              <label className="inline-flex items-center gap-1 text-[11px] text-slate-500">
                排版主题
                <Select
                  aria-label="排版主题"
                  className="!h-7 !w-auto !text-xs"
                  value={themePref ?? ""}
                  onChange={(e) => setThemePref(e.target.value || null)}
                >
                  <option value="">跟随默认主题</option>
                  <optgroup label="内置主题">
                    {themeOptions
                      .filter((item) => item.builtin !== false)
                      .map((item) => (
                        <option key={item.key} value={item.key}>
                          {item.label}
                        </option>
                      ))}
                  </optgroup>
                  {themeOptions.some((item) => item.builtin === false) && (
                    <optgroup label="自定义主题">
                      {themeOptions
                        .filter((item) => item.builtin === false)
                        .map((item) => (
                          <option key={item.key} value={item.key}>
                            {item.label}
                          </option>
                        ))}
                    </optgroup>
                  )}
                </Select>
              </label>
              {platform !== "local_markdown" && (
                <Button size="sm" variant="outline" onClick={copyMarkdown} disabled={!articleDetail.data}>
                  <Copy size={12} /> 复制 Markdown
                </Button>
              )}
              <Button
                size="sm"
                onClick={copyForPlatform}
                disabled={
                  !articleDetail.data ||
                  (platform !== "local_markdown" &&
                    (!preview.data || preview.isFetching || !previewMatchesArticle))
                }
              >
                <Copy size={12} /> {(COPY_TARGETS[platform] ?? COPY_TARGETS.local_markdown).label}
              </Button>
            </div>
          </CardHeader>

          <div className="max-h-[calc(100vh-13rem)] min-h-[28rem] flex-1 overflow-y-auto bg-slate-100/70 p-5">
            {platform === "twitter" && selectedCapability ? (
              <div className="mb-3 rounded-lg border border-border bg-white p-3">
                <div
                  className="flex flex-wrap items-center gap-1.5"
                  role="tablist"
                  aria-label="X 发布方式"
                >
                  <button
                    type="button"
                    role="tab"
                    aria-selected={twitterMode === "single"}
                    onClick={() => setTwitterMode("single")}
                    className={cn(
                      "cursor-pointer rounded-md border px-2.5 py-1 text-xs transition-colors",
                      twitterMode === "single"
                        ? "border-primary bg-primary/10 font-semibold text-primary"
                        : "border-border text-slate-600 hover:bg-slate-50",
                    )}
                  >
                    单条推文
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={twitterMode === "thread"}
                    onClick={() => setTwitterMode("thread")}
                    className={cn(
                      "cursor-pointer rounded-md border px-2.5 py-1 text-xs transition-colors",
                      twitterMode === "thread"
                        ? "border-primary bg-primary/10 font-semibold text-primary"
                        : "border-border text-slate-600 hover:bg-slate-50",
                    )}
                  >
                    推文串
                  </button>
                  <button
                    type="button"
                    disabled
                    title={longFormReason}
                    aria-label="X 长文（当前 API 不支持）"
                    className="cursor-not-allowed rounded-md border border-border px-2.5 py-1 text-xs text-slate-400 line-through"
                  >
                    X 长文（当前 API 不支持）
                  </button>
                </div>
                <p className="mt-2 text-[11px] leading-relaxed text-slate-500">
                  {twitterMode === "single"
                    ? "单条推文：仅适用于符合 280 加权长度限制的短内容；整篇文章请使用「推文串」拆分发布。"
                    : "推文串：按语义段落拆分为多条相互回复的推文，每条独立受 280 加权限制；推文串不会被伪装成 X 长文。"}
                </p>
                <p className="mt-1 text-[11px] leading-relaxed text-amber-700">
                  X 长文说明：{longFormReason}
                </p>
              </div>
            ) : null}
            {!selectedId ? (
              <EmptyState title="请在上方选择一篇文章预览发布效果" />
            ) : platform === "twitter" && twitterMode === "thread" ? (
              <ThreadComposer
                articleId={selectedId}
                articleTitle={articleDetail.data?.title ?? ""}
                markPublished={markPublished}
                onPublished={() => {
                  queryClient.invalidateQueries({ queryKey: ["publish", "requests"] });
                  queryClient.invalidateQueries({ queryKey: ["publish", "records"] });
                  queryClient.invalidateQueries({ queryKey: ["articles"] });
                  queryClient.invalidateQueries({ queryKey: ["article", selectedId] });
                }}
              />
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
                  <span className="text-slate-500">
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
                {platform === "twitter" && twitterMode === "single" && detail.suggested_mode === "thread" ? (
                  <div>
                    <Button size="sm" variant="outline" onClick={() => setTwitterMode("thread")}>
                      切换到推文串拆分发布
                    </Button>
                  </div>
                ) : null}
                {detail.warnings.length > 0 && (
                  <ul className="space-y-1 rounded-md border border-warning/30 bg-warning-bg/40 px-3 py-2 text-[11px] text-warning">
                    {detail.warnings.map((warn) => (
                      <li key={warn}>提示：{warn}</li>
                    ))}
                  </ul>
                )}

                {detail.degradations && detail.degradations.length > 0 && (
                  <div
                    data-testid="publish-degradations"
                    className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] leading-relaxed text-amber-800"
                  >
                    降级说明：{detail.degradations.join("；")}
                  </div>
                )}

                {renderPreviewBody()}
                <MarkdownQualityPanel
                  markdown={detail.markdown_original ?? articleDetail.data?.content ?? ""}
                  renderMarkdown={detail.markdown}
                  title={previewTitle}
                  platform={platform}
                  articleId={selectedId}
                  articleType={articleDetail.data?.article_type ?? null}
                  errors={detail.errors}
                  warnings={detail.warnings}
                  normalization={detail.normalization}
                  structure={detail.structure}
                  imageReport={detail.image_report}
                  previewHtml={
                    platform === "wechat" ? detail.preview_html ?? detail.html : undefined
                  }
                />
              </div>
            ) : null}
          </div>

          <CardContent className="flex flex-wrap items-center justify-between gap-2 border-t border-border bg-white">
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
