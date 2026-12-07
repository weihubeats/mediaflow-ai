import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, Download, Trash2 } from "lucide-react";
import { useState } from "react";

import { Card, CardContent, EmptyState, Spinner } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/Dialog";
import { Input } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import { formatBytes, formatTime } from "@/lib/utils";

export function AssetsPage() {
  const queryClient = useQueryClient();
  const [url, setUrl] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [deleteId, setDeleteId] = useState<string | null>(null);

  const assets = useQuery({
    queryKey: ["assets"],
    queryFn: () => api.listAssets({ limit: 200 }),
    refetchInterval: 3000,
  });

  const downloadMutation = useMutation({
    mutationFn: (target: string) => api.downloadAsset(target),
    onSuccess: async (task) => {
      setMessage(`已提交下载任务 ${task.id.slice(0, 8)}…`);
      const finished = await api.waitTask(task.id, { timeoutMs: 120_000, intervalMs: 1000 });
      if (finished.status === "SUCCESS") {
        setMessage(`下载完成：${String(finished.result?.relative_path ?? "")}`);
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
            {assets.data?.total ?? 0} 张 · 本地存储相对路径，不含机器绝对路径，编辑器可随时插入
          </p>
        </div>
      </div>

      <div className="mb-4 flex gap-1.5">
        <Input
          placeholder="图片 URL（http/https），下载后进入素材库"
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

      {assets.isPending ? (
        <div className="flex justify-center py-16">
          <Spinner />
        </div>
      ) : assets.data?.items.length ? (
        <div className="grid grid-cols-4 gap-3">
          {assets.data.items.map((asset) => (
            <Card key={asset.id} className="overflow-hidden">
              <div className="flex h-36 items-center justify-center bg-muted-bg">
                <img src={asset.file_url} alt={asset.filename} className="max-h-full max-w-full object-contain" />
              </div>
              <CardContent className="px-3 py-2">
                <div className="truncate text-[12px]" title={asset.relative_path}>
                  {asset.relative_path}
                </div>
                <div className="mt-0.5 flex items-center justify-between text-[11px] text-muted">
                  <span>
                    {asset.format ?? "?"} · {asset.width}x{asset.height} ·{" "}
                    {formatBytes(asset.size_bytes)}
                  </span>
                  <span className="flex gap-1">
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
        <EmptyState title="素材库为空" hint="粘贴图片 URL 下载，或在文章编辑器里插入" />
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
