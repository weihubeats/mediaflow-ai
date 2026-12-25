import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { GitCompareArrows, History, RotateCcw, Save } from "lucide-react";
import { useState } from "react";

import { Badge, Spinner } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { DiffViewer } from "@/components/ui/DiffViewer";
import { Input, Select } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import { computeLineDiff } from "@/lib/diffUtils";
import { formatTime } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

const SOURCE_LABELS: Record<string, { label: string; tone: "muted" | "primary" | "warning" | "success" | "info" }> = {
  manual: { label: "手动保存", tone: "muted" },
  ai: { label: "AI 初稿", tone: "primary" },
  deai: { label: "历史处理", tone: "info" },
  quality: { label: "修订版本", tone: "primary" },
  final_draft: { label: "已确认终稿", tone: "success" },
  restore: { label: "历史恢复", tone: "warning" },
};

export function VersionHistoryPanel({
  articleId,
  currentContent,
  hasUnsavedEdits,
  onEnsureSaved,
  onRestored,
}: {
  articleId: string;
  currentContent: string;
  hasUnsavedEdits: boolean;
  onEnsureSaved: () => Promise<void>;
  onRestored: (restored: { title: string; content: string; updated_at: string | null; current_version_no: number }) => void;
}) {
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);
  const [note, setNote] = useState("");
  const [selectedVerNo, setSelectedVerNo] = useState<number | null>(null);
  const [compareTarget, setCompareTarget] = useState<"current" | number>("current");

  const versions = useQuery({
    queryKey: ["versions", articleId],
    queryFn: () => api.listVersions(articleId),
    enabled: Boolean(articleId),
  });

  const activeVerNo = selectedVerNo ?? versions.data?.[0]?.version_no ?? null;

  const selectedVersionDetail = useQuery({
    queryKey: ["version-detail", articleId, activeVerNo],
    queryFn: () => api.getVersion(articleId, activeVerNo!),
    enabled: Boolean(articleId && activeVerNo !== null),
  });

  const targetVersionDetail = useQuery({
    queryKey: ["version-detail", articleId, compareTarget],
    queryFn: () => api.getVersion(articleId, compareTarget as number),
    enabled: Boolean(articleId && typeof compareTarget === "number"),
  });

  const saveSnapshot = useMutation({
    mutationFn: async () => {
      if (hasUnsavedEdits) await onEnsureSaved();
      return api.saveVersion(articleId, note.trim() || undefined);
    },
    onSuccess: (ver) => {
      setNote("");
      setSelectedVerNo(ver.version_no);
      queryClient.invalidateQueries({ queryKey: ["versions", articleId] });
      queryClient.invalidateQueries({ queryKey: ["article", articleId] });
      pushToast({
        tone: "success",
        title: `已保存历史版本 v${ver.version_no}`,
        description: ver.note ?? "可随时进行版本 Diff 与一键回滚",
      });
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "存版本失败", description: (err as ApiError).message }),
  });

  const saveFinalDraft = useMutation({
    mutationFn: async () => {
      if (hasUnsavedEdits) await onEnsureSaved();
      return api.saveVersion(articleId, note.trim() || "确认终稿", "final_draft", true);
    },
    onSuccess: (ver) => {
      setNote("");
      setSelectedVerNo(ver.version_no);
      queryClient.invalidateQueries({ queryKey: ["versions", articleId] });
      queryClient.invalidateQueries({ queryKey: ["article", articleId] });
      queryClient.invalidateQueries({ queryKey: ["style-learning-samples"] });
      queryClient.invalidateQueries({ queryKey: ["learned-style-rules"] });
      pushToast({
        tone: "success",
        title: `已确认终稿 v${ver.version_no}`,
        description: "已记录 AI 原稿与人工终稿差异，并作为作者风格学习样本",
      });
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "确认终稿失败", description: (err as ApiError).message }),
  });

  const restore = useMutation({
    mutationFn: (versionNo: number) => api.restoreVersion(articleId, versionNo),
    onSuccess: (restored, versionNo) => {
      queryClient.invalidateQueries({ queryKey: ["versions", articleId] });
      queryClient.invalidateQueries({ queryKey: ["article", articleId] });
      onRestored(restored);
      pushToast({
        tone: "success",
        title: `已恢复到版本 v${versionNo}`,
        description: "编辑器内容已同步更新",
      });
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "恢复版本失败", description: (err as ApiError).message }),
  });

  const leftContent = selectedVersionDetail.data?.content ?? "";
  const rightContent =
    compareTarget === "current" ? currentContent : (targetVersionDetail.data?.content ?? "");
  const leftLabel = activeVerNo ? `版本 v${activeVerNo}` : "历史版本";
  const rightLabel =
    compareTarget === "current" ? "当前编辑器内容" : `版本 v${compareTarget}`;

  return (
    <div className="space-y-3">
      {/* 新建快照栏 */}
      <div className="flex gap-1.5 rounded-lg border border-border bg-muted-bg/40 p-2.5">
        <Input
          className="bg-white"
          placeholder="版本备注（如：补充压测数据前快照）"
          value={note}
          onChange={(e) => setNote(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && saveSnapshot.mutate()}
        />
        <Button size="sm" onClick={() => saveSnapshot.mutate()} disabled={saveSnapshot.isPending}>
          <Save size={13} /> 存为新版本
        </Button>
        <Button
          size="sm"
          variant="outline"
          onClick={() => saveFinalDraft.mutate()}
          disabled={saveFinalDraft.isPending}
          title="保存为人工确认终稿，并记录为作者风格学习样本"
        >
          <Save size={13} /> 确认终稿
        </Button>
      </div>

      {versions.isPending ? (
        <div className="flex justify-center py-8">
          <Spinner />
        </div>
      ) : !versions.data?.length ? (
        <div className="rounded-lg border border-dashed border-border p-6 text-center text-xs text-muted">
          <History size={20} className="mx-auto mb-1.5 text-muted/60" />
          暂无历史版本，点击上方「存为新版本」建立快照锚点。
        </div>
      ) : (
        <>
          {/* 版本列表 */}
          <div className="max-h-52 divide-y divide-border overflow-y-auto rounded-lg border border-border bg-white">
            {versions.data.map((ver) => {
              const meta = SOURCE_LABELS[ver.source] ?? { label: ver.source, tone: "muted" as const };
              const active = ver.version_no === activeVerNo;
              return (
                <div
                  key={ver.version_no}
                  onClick={() => setSelectedVerNo(ver.version_no)}
                  className={`flex cursor-pointer items-center justify-between gap-2 px-3 py-2 text-xs transition-colors hover:bg-muted-bg/60 ${
                    active ? "bg-primary/[0.05]" : ""
                  }`}
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      <span className="font-semibold text-foreground">v{ver.version_no}</span>
                      <Badge tone={meta.tone}>{meta.label}</Badge>
                      <span className="truncate text-muted">{ver.title}</span>
                    </div>
                    <div className="mt-0.5 text-[11px] text-muted">
                      {formatTime(ver.created_at)}
                      {ver.note ? ` · ${ver.note}` : ""}
                    </div>
                  </div>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={restore.isPending}
                    onClick={(e) => {
                      e.stopPropagation();
                      restore.mutate(ver.version_no);
                    }}
                  >
                    <RotateCcw size={11} /> 恢复
                  </Button>
                </div>
              );
            })}
          </div>

          {/* 版本 Diff 对比区 */}
          {activeVerNo !== null && (
            <div className="space-y-2 rounded-lg border border-border bg-white p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 text-xs font-semibold">
                  <GitCompareArrows size={14} className="text-primary" />
                  版本 Diff 对比：v{activeVerNo} vs
                </div>
                <Select
                  className="w-48"
                  value={String(compareTarget)}
                  onChange={(e) => {
                    const v = e.target.value;
                    setCompareTarget(v === "current" ? "current" : Number(v));
                  }}
                  aria-label="选择对比目标版本"
                >
                  <option value="current">当前编辑器内容</option>
                  {versions.data
                    .filter((v) => v.version_no !== activeVerNo)
                    .map((v) => (
                      <option key={v.version_no} value={v.version_no}>
                        v{v.version_no}（{SOURCE_LABELS[v.source]?.label ?? v.source}）
                      </option>
                    ))}
                </Select>
              </div>

              {selectedVersionDetail.isPending || targetVersionDetail.isPending ? (
                <div className="flex justify-center py-6">
                  <Spinner />
                </div>
              ) : (
                <DiffViewer
                  segments={computeLineDiff(leftContent, rightContent)}
                  leftLabel={leftLabel}
                  rightLabel={rightLabel}
                  defaultMode="split"
                  maxHeight="22rem"
                />
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}
