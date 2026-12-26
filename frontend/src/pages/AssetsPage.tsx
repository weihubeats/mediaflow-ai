import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, Download, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";

import { Card, CardContent, Badge, EmptyState, Spinner } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { HoverImagePreview, ImageDownloadButton } from "@/components/ui/HoverImagePreview";
import { ConfirmDialog } from "@/components/ui/Dialog";
import { Input } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import type { AssetItem } from "@/lib/types";
import { formatBytes, formatTime } from "@/lib/utils";

type CategoryFilter = "" | "auto" | "manual";

function projectOf(asset: AssetItem): string {
  if (asset.category !== "auto") return "manual";
  if (asset.source_id) return asset.source_id;
  const parts = asset.relative_path.split("/");
  return parts[2] || "unknown";
}

export function AssetsPage() {
  const queryClient = useQueryClient();
  const [url, setUrl] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [deleteId, setDeleteId] = useState<string | null>(null);
  const [categoryFilter, setCategoryFilter] = useState<CategoryFilter>("manual");
  const [projectFilter, setProjectFilter] = useState("");

  const assets = useQuery({
    queryKey: ["assets", categoryFilter],
    queryFn: () =>
      api.listAssets({ category: categoryFilter || undefined, limit: 500 }),
    refetchInterval: 3000,
  });

  const projects = useMemo(() => {
    const names = new Set<string>();
    for (const asset of assets.data?.items ?? []) {
      if (asset.category === "auto") names.add(projectOf(asset));
    }
    return [...names].sort();
  }, [assets.data?.items]);

  const visible = useMemo(() => {
    const items = assets.data?.items ?? [];
    if (categoryFilter !== "auto" || !projectFilter) return items;
    return items.filter((item) => projectOf(item) === projectFilter);
  }, [assets.data?.items, categoryFilter, projectFilter]);

  const downloadMutation = useMutation({
    mutationFn: (target: string) => api.downloadAsset(target),
    onSuccess: async (task) => {
      setMessage(`已提交下载任务 ${task.id.slice(0, 8)}…`);
      const finished = await api.waitTask(task.id, { timeoutMs: 120_000, intervalMs: 1000 });
      if (finished.status === "SUCCESS") {
        const path = String(finished.result?.relative_path ?? "");
        setMessage(
          finished.result?.deduplicated
            ? `已去重复用：${path}`
            : `下载完成：${path}`,
        );
        setUrl("");
      } else {
        setMessage(`下载失败：${finished.last_error ?? finished.status}`);
      }
      queryClient.invalidateQueries({ queryKey: ["assets"] });
    },
    onError: (error) => setMessage(`提交失败：${(error as ApiError).message}`),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => api.deleteAsset(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["assets"] }),
  });

  return (
    <div className="mx-auto max-w-5xl p-6">
      <div className="mb-4 flex items-center justify-between">
        <div>
          <h1 className="text-xl font-bold">图片资产</h1>
          <p className="mt-0.5 text-xs text-muted">
            当前分类 {visible.length} 张 / 共 {assets.data?.total ?? 0} 张 · 悬停放大查看原图，点击固定 · 自动采集按项目分目录，主动下载独立存放，同图自动去重复用
          </p>
        </div>
      </div>

      <div className="mb-4 flex gap-1.5">
        <Input
          placeholder="图片 URL（http/https），下载后进入主动下载分类"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && url.trim()) downloadMutation.mutate(url.trim());
          }}
        />
        <Button
          disabled={!url.trim() || downloadMutation.isPending}
          onClick={() => downloadMutation.mutate(url.trim())}
        >
          <Download size={14} /> 下载
        </Button>
      </div>
      {message && <div className="mb-4 text-xs text-muted">{message}</div>}

      <div className="mb-4 flex flex-wrap items-center gap-2">
        {(
          [
            ["", "全部"],
            ["auto", "自动采集"],
            ["manual", "主动下载"],
          ] as const
        ).map(([value, label]) => (
          <Button
            key={value || "all"}
            size="sm"
            variant={categoryFilter === value ? "default" : "outline"}
            onClick={() => {
              setCategoryFilter(value);
              setProjectFilter("");
            }}
          >
            {label}
          </Button>
        ))}
        {categoryFilter === "auto" && projects.length > 0 && (
          <select
            className="h-7 rounded-md border border-border bg-white px-2 text-[12px]"
            value={projectFilter}
            onChange={(e) => setProjectFilter(e.target.value)}
            aria-label="按项目筛选"
          >
            <option value="">全部项目</option>
            {projects.map((project) => (
              <option key={project} value={project}>
                {project}
              </option>
            ))}
          </select>
        )}
      </div>

      {assets.isPending ? (
        <div className="flex justify-center py-16">
          <Spinner />
        </div>
      ) : visible.length ? (
        <div className="grid grid-cols-4 gap-3">
          {visible.map((asset) => (
            <Card key={asset.id} className="overflow-hidden">
              <HoverImagePreview
                src={asset.file_url}
                alt={asset.filename}
                filename={asset.filename}
                width={asset.width}
                height={asset.height}
                onDownloadError={(msg) => setMessage(`下载失败：${msg}`)}
                className="flex h-36 cursor-zoom-in items-center justify-center bg-muted-bg"
              >
                <img src={asset.file_url} alt={asset.filename} className="max-h-full max-w-full object-contain" />
              </HoverImagePreview>
              <CardContent className="px-3 py-2">
                <div className="mb-1 flex items-center gap-1.5">
                  <Badge tone={asset.category === "auto" ? "info" : "muted"}>
                    {asset.category === "auto" ? "自动采集" : "主动下载"}
                  </Badge>
                  {asset.category === "auto" && (
                    <span className="truncate text-[10px] text-muted" title={projectOf(asset)}>
                      {projectOf(asset)}
                    </span>
                  )}
                </div>
                <div className="truncate text-[12px]" title={asset.relative_path}>
                  {asset.relative_path}
                </div>
                <div className="mt-0.5 flex items-center justify-between text-[11px] text-muted">
                  <span>
                    {asset.format ?? "?"} · {asset.width}x{asset.height} ·{" "}
                    {formatBytes(asset.size_bytes)}
                  </span>
                  <span className="flex gap-1">
                    <ImageDownloadButton
                      src={asset.file_url}
                      filename={asset.filename}
                      onError={(msg) => setMessage(`下载失败：${msg}`)}
                    />
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label="复制相对路径"
                      onClick={() => navigator.clipboard?.writeText(asset.relative_path)}
                    >
                      <Copy size={13} />
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label="删除素材"
                      onClick={() => setDeleteId(asset.id)}
                    >
                      <Trash2 size={13} className="text-danger" />
                    </Button>
                  </span>
                </div>
                <div className="text-[10px] text-muted/70">{formatTime(asset.created_at)}</div>
              </CardContent>
            </Card>
          ))}
        </div>
      ) : (
        <EmptyState
          title={categoryFilter === "auto" ? "暂无自动采集图片" : "暂无主动下载图片"}
          hint={
            categoryFilter === "auto"
              ? "生成文章时自动采集的图片会按项目归档在这里"
              : "粘贴图片 URL 下载，或在文章编辑器里插入"
          }
        />
      )}

      <ConfirmDialog
        open={deleteId !== null}
        onClose={() => setDeleteId(null)}
        onConfirm={() => deleteId && deleteMutation.mutate(deleteId)}
        title="删除素材"
        message="将同时删除数据库记录与存储文件。确定删除？"
        confirmLabel="删除"
      />
    </div>
  );
}
