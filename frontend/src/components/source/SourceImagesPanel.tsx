import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, CloudDownload, XCircle } from "lucide-react";
import { useState } from "react";

import { Badge, Card, CardContent, CardHeader, CardTitle } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { HoverImagePreview } from "@/components/ui/HoverImagePreview";
import { api, ApiError } from "@/lib/api";
import type { ImagePreference, ImageRole, SourceImageMeta } from "@/lib/types";

const ROLE_LABELS: Record<ImageRole, string> = {
  HERO: "项目主视觉",
  SCREENSHOT: "软件截图",
  ARCHITECTURE: "架构图",
  PERFORMANCE: "性能图",
  DEMO: "演示图片",
  DIAGRAM: "技术流程图",
  LOGO: "项目 Logo",
  BADGE: "状态徽章",
  SPONSOR: "赞助商图片",
  PROMOTION: "推广图片",
  AVATAR: "头像",
  UNKNOWN: "未知图片",
};

const POSITION_LABELS: Record<string, string> = {
  "": "自动匹配",
  section_start: "章节开头",
  after_point: "对应观点之后",
  after_feature: "功能介绍之后",
  after_performance: "性能数据之后",
  after_architecture: "架构分析之后",
};

const ROLE_TONES: Partial<Record<ImageRole, "danger" | "warning" | "success" | "info" | "muted">> = {
  SPONSOR: "danger",
  PROMOTION: "danger",
  BADGE: "muted",
  AVATAR: "muted",
  ARCHITECTURE: "success",
  PERFORMANCE: "success",
};

export function SourceImagesPanel({ sourceId }: { sourceId: string }) {
  const queryClient = useQueryClient();
  const [error, setError] = useState("");
  const sections = useQuery({
    queryKey: ["source-sections", sourceId],
    queryFn: () => api.getSourceSections(sourceId),
    retry: false,
  });
  const assets = useQuery({
    queryKey: ["assets", { source_id: sourceId }],
    queryFn: () => api.listAssets({ source_id: sourceId }),
    refetchInterval: 3000,
  });
  const save = useMutation({
    mutationFn: (body: { image_id: string; pref: ImagePreference }) =>
      api.updateSourceSections(sourceId, {
        image_preferences: { images: { [body.image_id]: body.pref } },
      }),
    onSuccess: () => {
      setError("");
      void queryClient.invalidateQueries({ queryKey: ["source-sections", sourceId] });
      void queryClient.invalidateQueries({ queryKey: ["source", sourceId] });
    },
    onError: (err) => setError((err as ApiError).message || "保存图片偏好失败"),
  });

  const items: SourceImageMeta[] = sections.data?.image_metadata ?? [];
  if (!items.length) return null;
  const assetByUrl = new Map(
    (assets.data?.items ?? []).map((asset) => [asset.url, asset.file_url]),
  );
  const prefs = sections.data?.material_filter.image_preferences?.images ?? {};

  const update = (image: SourceImageMeta, patch: ImagePreference) => {
    save.mutate({ image_id: image.image_id, pref: { ...(prefs[image.image_id] ?? {}), ...patch } });
  };

  const renderItem = (image: SourceImageMeta) => {
    const preview = assetByUrl.get(image.source_url) || image.local_asset_url || "";
    const pref = prefs[image.image_id] ?? {};
    const enabled = pref.enabled ?? image.allowed;
    return (
      <div key={image.image_id} className="overflow-hidden rounded-md border border-border">
        <div className="flex h-28 items-center justify-center bg-muted-bg">
          {preview ? (
            <HoverImagePreview
              src={preview}
              alt={image.alt || "来源图片"}
              filename={preview.startsWith("/files/") ? preview.split("/").pop() : undefined}
              width={image.width}
              height={image.height}
              downloadable={preview.startsWith("/files/")}
              className="flex h-full w-full cursor-zoom-in items-center justify-center"
            >
              <img src={preview} alt={image.alt || "来源图片"} className="max-h-full max-w-full object-contain" />
            </HoverImagePreview>
          ) : (
            <CloudDownload size={20} className="text-muted" />
          )}
        </div>
        <div className="space-y-1.5 p-2 text-[11px]">
          <div className="flex flex-wrap items-center gap-1">
            <Badge tone={ROLE_TONES[image.image_role] ?? "info"}>
              {ROLE_LABELS[image.image_role] ?? image.image_role}
            </Badge>
            <Badge tone={enabled ? "success" : "danger"}>
              {enabled ? "允许进入文章" : "已排除"}
            </Badge>
          </div>
          <div className="truncate text-muted" title={image.alt}>
            {image.alt || "无 alt 描述"}
            {image.width && image.height ? ` · ${image.width}×${image.height}` : ""}
          </div>
          <div className="truncate text-muted" title={image.source_section}>
            来源章节：{image.source_section || "未标注"}
          </div>
          {!enabled && image.exclusion_reason && (
            <div className="text-danger">排除原因：{image.exclusion_reason}</div>
          )}
          {image.suggested_section_title && (
            <div className="text-muted">推荐章节：{image.suggested_section_title}</div>
          )}
          <div className="flex flex-wrap items-center gap-1">
            <Button
              size="sm"
              variant={enabled ? "outline" : "default"}
              disabled={save.isPending}
              onClick={() => update(image, { enabled: !enabled })}
            >
              {enabled ? <XCircle size={12} className="mr-1" /> : <CheckCircle2 size={12} className="mr-1" />}
              {enabled ? "禁用" : "恢复"}
            </Button>
            <select
              aria-label="插入位置"
              className="h-7 rounded border border-border bg-white px-1 text-[11px]"
              value={pref.position ?? ""}
              onChange={(event) =>
                update(image, {
                  position: (event.target.value || undefined) as ImagePreference["position"],
                })
              }
            >
              {Object.entries(POSITION_LABELS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </div>
          <input
            aria-label="插入章节 ID"
            className="h-7 w-full rounded border border-border px-1.5 text-[11px]"
            placeholder="插入章节 ID（如 section-3，留空自动匹配）"
            value={pref.target_section_id ?? ""}
            onChange={(event) => update(image, { target_section_id: event.target.value || undefined })}
          />
        </div>
      </div>
    );
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          提取图片（{items.length}，准入 {items.filter((item) => item.allowed).length}）
        </CardTitle>
      </CardHeader>
      <CardContent>
        {error && <div className="mb-2 text-xs text-danger">{error}</div>}
        <div className="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-3">
          {items.map(renderItem)}
        </div>
      </CardContent>
    </Card>
  );
}
