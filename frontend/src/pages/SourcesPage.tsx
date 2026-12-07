import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  CloudDownload,
  FileText,
  Github,
  Loader2,
  RefreshCw,
  Sparkles,
  Trash2,
  XCircle,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";

import { MarkdownPreview } from "@/components/markdown/MarkdownPreview";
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
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/Dialog";
import { Input, Textarea } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import { detectLabel, detectSourceType, isPlausibleUrl } from "@/lib/sourceDetect";
import { formatTime, truncate } from "@/lib/utils";
import type {
  RepositoryAnalysis,
  SourceInspectResult,
  SourceItem,
  SourceStatus,
} from "@/lib/types";

const STATUS_TONES: Record<SourceStatus, "muted" | "warning" | "success" | "danger" | "info"> = {
  PENDING: "muted",
  FETCHED: "success",
  FAILED: "danger",
  MANUAL_REQUIRED: "warning",
};

const TYPE_ICONS: Record<string, typeof Github> = {
  github: Github,
  blog: FileText,
  twitter: FileText,
  web: FileText,
  manual: FileText,
};

const ANALYSIS_TITLES: Record<string, string> = {
  project_overview: "项目概览",
  core_features: "核心功能",
  architecture: "架构说明",
  technology_stack: "技术栈",
  directory_structure: "目录结构",
  important_files: "重要文件（采样）",
  key_implementation_details: "关键实现摘录",
  project_highlights: "项目亮点",
  limitations: "报告局限",
  references: "参考链接",
};

function DetectBadge({ url }: { url: string }) {
  const type = detectSourceType(url);
  if (type === "empty") return null;
  const Icon = TYPE_ICONS[type];
  return (
    <span className="inline-flex items-center gap-1 rounded-full bg-info-bg px-2.5 py-0.5 text-[11px] text-info">
      <Icon size={12} /> 识别为{detectLabel(type)}
    </span>
  );
}

function InspectPreview({ inspect }: { inspect: SourceInspectResult }) {
  if (inspect.error) {
    return <div className="text-xs text-danger">探测失败：{inspect.error}</div>;
  }
  return (
    <Card>
      <CardContent className="py-3">
        <div className="flex items-center gap-2">
          <Badge tone="info">{inspect.source_type}</Badge>
          <Badge tone="muted">{inspect.target_kind || "?"}</Badge>
          {inspect.title && <span className="text-[13px] font-medium">{inspect.title}</span>}
        </div>
        {inspect.description && (
          <div className="mt-1 text-xs text-muted">{inspect.description}</div>
        )}
        {inspect.preview && (
          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
            <span>⭐ {inspect.preview.stars}</span>
            <span>⑂ {inspect.preview.forks}</span>
            <span>{inspect.preview.language ?? "-"}</span>
            <span>{inspect.preview.license ?? "无 License"}</span>
            <span>分支 {inspect.preview.default_branch}</span>
            <span>更新 {inspect.preview.updated_at}</span>
          </div>
        )}
        {inspect.preview_error && (
          <div className="mt-1 text-[11px] text-warning">预览失败（不影响抓取）：{inspect.preview_error}</div>
        )}
        {inspect.capabilities && (
          <div className="mt-2 text-[11px] text-muted">
            可用能力：
            {Object.entries(inspect.capabilities)
              .filter(([, ok]) => ok)
              .map(([name]) => name)
              .join("、") || "均不可用（将走手动粘贴）"}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function TaskProgress({
  taskId,
  onDone,
}: {
  taskId: string | null;
  onDone: (sourceId: string) => void;
}) {
  const enabled = taskId !== null;
  const task = useQuery({
    queryKey: ["task", taskId ?? "none"],
    queryFn: () => api.getTask(taskId ?? ""),
    enabled,
    refetchInterval: (query) =>
      query.state.data && ["SUCCESS", "FAILED", "CANCELLED"].includes(query.state.data.status)
        ? false
        : 1500,
  });
  const logs = useQuery({
    queryKey: ["task-logs", taskId ?? "none"],
    queryFn: () => api.getTaskLogs(taskId ?? ""),
    enabled,
    refetchInterval: 2000,
  });

  const done = useRef(false);
  const data = task.data;
  useEffect(() => {
    if (data && !done.current) {
      if (["SUCCESS", "FAILED", "CANCELLED"].includes(data.status)) {
        done.current = true;
        const sourceId = String((data.result as { source_id?: string })?.source_id ?? "");
        if (sourceId && data.status === "SUCCESS") onDone(sourceId);
      }
    }
  }, [data, onDone]);

  if (!taskId) return null;
  if (!data) return <Spinner />;
  const running = !["SUCCESS", "FAILED", "CANCELLED"].includes(data.status);

  return (
    <Card>
      <CardContent className="py-3">
        <div className="mb-2 flex items-center gap-2 text-[13px]">
          {running && <Loader2 size={14} className="animate-spin text-primary" />}
          {data.status === "SUCCESS" && <CheckCircle2 size={14} className="text-success" />}
          {(data.status === "FAILED" || data.status === "CANCELLED") && (
            <XCircle size={14} className="text-danger" />
          )}
          <span className="font-medium">
            {running ? "抓取中" : data.status === "SUCCESS" ? "抓取完成" : `任务${data.status}`}
          </span>
          <span className="text-xs text-muted">{data.progress_message ?? ""}</span>
        </div>
        <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted-bg">
          <div className="h-full rounded-full bg-primary transition-all" style={{ width: `${data.progress}%` }} />
        </div>
        {logs.data && logs.data.length > 0 && (
          <pre className="mt-2 max-h-28 overflow-y-auto rounded-md bg-muted-bg p-2 text-[11px] leading-relaxed">
            {logs.data.map((log) => `[${log.level}] ${log.message}`).join("\n")}
          </pre>
        )}
        {data.last_error && running === false && (
          <div className="mt-2 text-xs text-danger">{data.last_error}</div>
        )}
      </CardContent>
    </Card>
  );
}

function AnalysisReport({ analysis }: { analysis: RepositoryAnalysis }) {
  return (
    <Card>
      <CardHeader className="flex items-center justify-between">
        <CardTitle>仓库分析报告（事实可追溯）</CardTitle>
        <span className="text-[11px] text-muted">{analysis.generated_at}</span>
      </CardHeader>
      <CardContent>
        <div className="grid gap-3 md:grid-cols-2">
          {analysis.sections.map((section) => (
            <div key={section.key} className="rounded-md border border-border p-3">
              <div className="mb-1.5 flex items-center justify-between">
                <span className="text-[13px] font-semibold">
                  {ANALYSIS_TITLES[section.key] ?? section.title}
                </span>
                <Badge tone="muted">
                  {section.evidence.map((e) => e.kind).join(" / ")}
                </Badge>
              </div>
              <div className="max-h-40 overflow-y-auto whitespace-pre-wrap text-[12px] leading-relaxed text-muted">
                {section.content}
              </div>
              <div className="mt-1.5 text-[10px] text-muted/70">
                依据：{section.evidence.map((e) => e.ref).join("、")}
              </div>
            </div>
          ))}
        </div>
        <p className="mt-3 text-[11px] text-muted/80">{analysis.note}</p>
      </CardContent>
    </Card>
  );
}

function SampledFiles({ analysis }: { analysis: RepositoryAnalysis }) {
  const files = analysis.sampling.files;
  if (!files.length) return null;
  const categoryTones: Record<string, "primary" | "info" | "muted" | "success"> = {
    readme: "primary",
    doc: "info",
    dependency: "success",
    config: "muted",
    source: "muted",
  };
  return (
    <Card>
      <CardHeader>
        <CardTitle>源码采样（{files.length} 个文件）</CardTitle>
      </CardHeader>
      <CardContent className="max-h-64 overflow-y-auto">
        <ul className="space-y-1">
          {files.map((file) => (
            <li key={file.path} className="flex items-center justify-between text-[12px]">
              <span className="flex items-center gap-2">
                <Badge tone={categoryTones[file.category] ?? "muted"}>{file.category}</Badge>
                <span className="text-foreground">{file.path}</span>
                {file.truncated && <Badge tone="warning">截断</Badge>}
              </span>
              <span className="text-muted">{file.chars} 字符</span>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

function SourceImages({ sourceId }: { sourceId: string }) {
  const analysis = useQuery({
    queryKey: ["source-analysis", sourceId],
    queryFn: () => api.getSourceAnalysis(sourceId),
    retry: false,
  });
  const assets = useQuery({
    queryKey: ["assets", { source_id: sourceId }],
    queryFn: () => api.listAssets({ source_id: sourceId }),
    refetchInterval: 3000,
  });

  if (analysis.isError || !analysis.data?.extracted_images.length) return null;
  const assetByUrl = new Map(
    (assets.data?.items ?? []).map((asset) => [asset.url, asset.file_url]),
  );

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          提取图片（{analysis.data.extracted_images.length}，已下载 {assets.data?.items.length ?? 0}）
        </CardTitle>
      </CardHeader>
      <CardContent>
        <div className="grid grid-cols-4 gap-2">
          {analysis.data.extracted_images.map((image) => {
            const assetUrl = assetByUrl.get(image.url);
            return (
              <div key={image.url} className="overflow-hidden rounded-md border border-border">
                <div className="flex h-24 items-center justify-center bg-muted-bg">
                  {assetUrl ? (
                    <img src={assetUrl} alt={image.alt || "source image"} className="max-h-full max-w-full object-contain" />
                  ) : (
                    <CloudDownload size={20} className="text-muted" />
                  )}
                </div>
                <div className="truncate px-1.5 py-1 text-[10px] text-muted" title={image.url}>
                  {truncate(image.source_path, 24)}
                  {assetUrl ? " · 已入库" : " · 下载中"}
                </div>
              </div>
            );
          })}
        </div>
      </CardContent>
    </Card>
  );
}

function ManualPastePanel({
  sourceUrl,
  onSubmitted,
}: {
  sourceUrl: string;
  onSubmitted: (source: SourceItem) => void;
}) {
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const submit = useMutation({
    mutationFn: () =>
      api.submitManualSource({ url: sourceUrl || undefined, title, content }),
    onSuccess: onSubmitted,
  });

  return (
    <Card>
      <CardHeader>
        <CardTitle>手动粘贴正文</CardTitle>
      </CardHeader>
      <CardContent>
        <p className="mb-2 text-xs text-muted">
          自动抓取不可行（登录墙 / 反爬 / X 需登录态）。粘贴正文后保存，线程请按时间顺序整段粘贴。
        </p>
        <Input
          className="mb-2"
          placeholder="标题（可选）"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
        />
        <Textarea
          className="mb-3 min-h-40"
          placeholder="在此粘贴正文…"
          value={content}
          onChange={(e) => setContent(e.target.value)}
        />
        <Button disabled={!content.trim() || submit.isPending} onClick={() => submit.mutate()}>
          保存为素材
        </Button>
        {submit.isError && <div className="mt-2 text-xs text-danger">{(submit.error as ApiError).message}</div>}
      </CardContent>
    </Card>
  );
}

function SourceDetail({ sourceId }: { sourceId: string }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const source = useQuery({
    queryKey: ["source", sourceId],
    queryFn: () => api.getSource(sourceId),
    refetchInterval: (query) =>
      query.state.data?.fetch_status === "PENDING" ? 2000 : false,
  });

  const createArticle = useMutation({
    mutationFn: async () => {
      const data = source.data;
      if (!data) throw new Error("no source");
      const title = data.title || data.url || "新文章";
      const body = [
        `> 素材来源：${data.url || "手动粘贴"}`,
        data.author ? `> 作者：${data.author}` : "",
        "",
        data.markdown_content || data.content,
      ]
        .filter(Boolean)
        .join("\n");
      const article = await api.createArticle({ title, content: body, tags: ["素材"] });
      return article;
    },
    onSuccess: (article) => {
      queryClient.invalidateQueries({ queryKey: ["articles"] });
      navigate(`/articles/${article.id}`);
    },
  });

  if (source.isPending) return <Spinner />;
  if (source.isError) return <ErrorState message={(source.error as ApiError).message} />;
  const data = source.data;

  return (
    <div className="space-y-3">
      <Card>
        <CardContent className="py-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Badge tone={STATUS_TONES[data.fetch_status] ?? "muted"}>{data.fetch_status}</Badge>
              <span className="text-sm font-semibold">{data.title || data.url}</span>
              {data.author && <span className="text-xs text-muted">by {data.author}</span>}
            </div>
            <div className="flex gap-2">
              {data.url && (
                <Button variant="outline" size="sm" onClick={() => api.refetchSource(data.id).then(() => queryClient.invalidateQueries({ queryKey: ["source", data.id] }))}>
                  <RefreshCw size={12} /> 重新抓取
                </Button>
              )}
              {data.fetch_status === "FETCHED" && (
                <>
                  <Button
                    size="sm"
                    onClick={() => navigate(`/studio?source_id=${data.id}`)}
                  >
                    <Sparkles size={12} /> 送入创作中心生成
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => createArticle.mutate()}
                    disabled={createArticle.isPending}
                  >
                    转为草稿文章
                  </Button>
                </>
              )}
            </div>
          </div>
          {data.description && <div className="mt-1 text-xs text-muted">{data.description}</div>}
          {data.fetch_status === "FAILED" && (
            <div className="mt-1 text-xs text-danger">{data.error_message}</div>
          )}
          {data.warnings.length > 0 && (
            <ul className="mt-1.5 list-disc pl-4 text-[11px] text-warning">
              {data.warnings.map((warning, index) => (
                <li key={index}>{warning}</li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>

      {data.fetch_status === "MANUAL_REQUIRED" && (
        <ManualPastePanel
          sourceUrl={data.url}
          onSubmitted={(fresh) => {
            queryClient.invalidateQueries({ queryKey: ["source", fresh.id] });
            queryClient.invalidateQueries({ queryKey: ["sources"] });
          }}
        />
      )}

      {data.has_analysis && data.source_type === "github" && (
        <>
          <SourceImages sourceId={data.id} />
          <AnalysisView sourceId={data.id} />
        </>
      )}

      {data.fetch_status === "FETCHED" && (data.markdown_content || data.content) && (
        <Card>
          <CardHeader>
            <CardTitle>正文预览</CardTitle>
          </CardHeader>
          <CardContent className="max-h-96 overflow-y-auto">
            <MarkdownPreview content={data.markdown_content || data.content} />
          </CardContent>
        </Card>
      )}
    </div>
  );
}

function AnalysisView({ sourceId }: { sourceId: string }) {
  const analysis = useQuery({
    queryKey: ["source-analysis", sourceId],
    queryFn: () => api.getSourceAnalysis(sourceId),
    retry: false,
  });
  if (analysis.isPending || analysis.isError || !analysis.data) return null;
  return (
    <>
      <AnalysisReport analysis={analysis.data} />
      <SampledFiles analysis={analysis.data} />
    </>
  );
}

function SourceList({ onSelect, selectedId }: { onSelect: (id: string) => void; selectedId: string | null }) {
  const queryClient = useQueryClient();
  const [deleteId, setDeleteId] = useState<string | null>(null);
  const sources = useQuery({ queryKey: ["sources"], queryFn: () => api.listSources({ limit: 50 }) });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => api.deleteSource(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["sources"] }),
  });

  return (
    <Card>
      <CardHeader>
        <CardTitle>素材来源（{sources.data?.total ?? 0}）</CardTitle>
      </CardHeader>
      <CardContent className="p-0">
        {sources.data?.items.length ? (
          <ul>
            {sources.data.items.map((item) => (
              <li
                key={item.id}
                className={`flex cursor-pointer items-center justify-between border-b border-border px-3 py-2 text-[12px] last:border-0 hover:bg-muted-bg ${
                  selectedId === item.id ? "bg-muted-bg" : ""
                }`}
                onClick={() => onSelect(item.id)}
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5">
                    <Badge tone={STATUS_TONES[item.fetch_status] ?? "muted"}>{item.source_type}</Badge>
                    <span className="truncate">{truncate(item.title || item.url, 36)}</span>
                  </div>
                  <div className="text-[10px] text-muted">{formatTime(item.updated_at)}</div>
                </div>
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label="删除来源"
                  onClick={(e) => {
                    e.stopPropagation();
                    setDeleteId(item.id);
                  }}
                >
                  <Trash2 size={13} className="text-danger" />
                </Button>
              </li>
            ))}
          </ul>
        ) : (
          <EmptyState title="还没有采集记录" />
        )}
      </CardContent>
      <ConfirmDialog
        open={deleteId !== null}
        onClose={() => setDeleteId(null)}
        onConfirm={() => deleteId && deleteMutation.mutate(deleteId)}
        title="删除来源"
        message="仅删除来源记录与解析内容，已下载的图片素材保留。"
        confirmLabel="删除"
      />
    </Card>
  );
}

export function SourcesPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [url, setUrl] = useState("");
  const [inspect, setInspect] = useState<SourceInspectResult | null>(null);
  const [taskId, setTaskId] = useState<string | null>(null);
  const [selectedId, setSelectedIdState] = useState<string | null>(
    searchParams.get("source_id"),
  );
  const setSelectedId = (id: string | null) => {
    setSelectedIdState(id);
    if (id) setSearchParams({ source_id: id }, { replace: true });
    else setSearchParams({}, { replace: true });
  };
  const queryClient = useQueryClient();

  const inspectMutation = useMutation({
    mutationFn: () => api.inspectSource(url.trim()),
    onSuccess: (result) => setInspect(result),
  });

  const fetchMutation = useMutation({
    mutationFn: () => api.fetchSource(url.trim()),
    onSuccess: (result) => {
      queryClient.invalidateQueries({ queryKey: ["sources"] });
      if (result.reused && result.source) {
        setSelectedId(result.source.id);
        setTaskId(null);
      } else if (result.task) {
        setTaskId(result.task.id);
      }
    },
  });

  const canSubmit = isPlausibleUrl(url);

  return (
    <div className="mx-auto max-w-5xl p-6">
      <div className="mb-4">
        <h1 className="text-xl font-bold">素材中心</h1>
        <p className="mt-0.5 text-xs text-muted">
          粘贴 GitHub 仓库 / 博客 / X 链接，自动识别来源并抓取；支持仓库分析、源码采样与图片提取，一键送入创作中心
        </p>
      </div>

      <div className="mb-2 flex gap-1.5">
        <Input
          className="flex-1"
          placeholder="https://github.com/owner/repo ｜ 博客文章链接 ｜ x.com/.../status/..."
          value={url}
          onChange={(e) => {
            setUrl(e.target.value);
            setInspect(null);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && canSubmit) inspectMutation.mutate();
          }}
        />
        <Button variant="outline" disabled={!canSubmit || inspectMutation.isPending} onClick={() => inspectMutation.mutate()}>
          {inspectMutation.isPending ? <Spinner className="h-3.5 w-3.5" /> : "识别"}
        </Button>
        <Button disabled={!canSubmit || fetchMutation.isPending} onClick={() => fetchMutation.mutate()}>
          <CloudDownload size={14} /> 抓取
        </Button>
      </div>
      <div className="mb-4 flex items-center gap-2">
        <DetectBadge url={url} />
        {fetchMutation.isError && (
          <span className="text-xs text-danger">{(fetchMutation.error as ApiError).message}</span>
        )}
      </div>

      {inspect && (
        <div className="mb-4">
          <InspectPreview inspect={inspect} />
        </div>
      )}

      {taskId && (
        <div className="mb-4">
          <TaskProgress taskId={taskId} onDone={(sourceId) => setSelectedId(sourceId)} />
        </div>
      )}

      {selectedId && <SourceDetail sourceId={selectedId} />}
      <div className="mt-4">
        <SourceList onSelect={setSelectedId} selectedId={selectedId} />
      </div>
    </div>
  );
}
