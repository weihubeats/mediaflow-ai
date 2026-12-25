import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Sparkles } from "lucide-react";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Textarea } from "@/components/ui/Input";
import { activeProviderEntry, normalizeAiSettings } from "@/lib/aiConfig";
import { api, ApiError } from "@/lib/api";
import { useUiStore } from "@/stores/ui";

export const OPTIMIZE_PRESETS = [
  {
    key: "overall",
    label: "整体可读性",
    hint: "开篇点题、去技术分析味与重复、结尾有记忆点",
    instruction: "重点关注开头可读性、减少跨章节重复与技术分析味、技术细节轻重分明、结尾给出明确记忆点。",
  },
  {
    key: "experience",
    label: "更像真实体验",
    hint: "少堆参数，突出使用场景与取舍判断",
    instruction: "减少参数与版本罗列，多用真实使用场景与取舍判断，让普通读者看懂值不值得用。",
  },
  {
    key: "concise",
    label: "更简洁有力",
    hint: "压缩冗余，保留决策信息、数字与图片",
    instruction: "在不丢失关键事实、数字、图片和结论的前提下压缩篇幅，删掉重复铺垫与空泛过渡。",
  },
  {
    key: "custom",
    label: "自定义重点",
    hint: "只按补充要求优化；事实与图片保全仍生效",
    instruction: "",
  },
] as const;

type PresetKey = (typeof OPTIMIZE_PRESETS)[number]["key"];

interface OptimizeResult {
  version_no?: number;
  restored_images?: number;
  dropped_fact_tokens?: string[];
}

/** 把整篇文章（标题+正文+图片）交给 AI 整体优化，自动保存为新版本，可随时对比回退。 */
export function AiOptimizeDialog({
  open,
  onClose,
  articleId,
  title,
  contentLength,
  onEnsureSaved,
  onCompleted,
}: {
  open: boolean;
  onClose: () => void;
  articleId: string;
  title?: string;
  contentLength?: number;
  onEnsureSaved?: () => Promise<void>;
  onCompleted?: (result: OptimizeResult) => void | Promise<void>;
}) {
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);
  const [preset, setPreset] = useState<PresetKey>("overall");
  const [extra, setExtra] = useState("");
  const [error, setError] = useState("");
  const [progress, setProgress] = useState<{ value: number; message: string } | null>(null);

  useEffect(() => {
    if (open) {
      setPreset("overall");
      setExtra("");
      setError("");
      setProgress(null);
    }
  }, [open]);

  const settingsQuery = useQuery({
    queryKey: ["settings"],
    queryFn: api.getSettings,
    enabled: open,
  });
  const active = activeProviderEntry(normalizeAiSettings(settingsQuery.data?.ai));
  const currentModel = active ? `${active.name} / ${active.model}` : "Mock";

  const mutation = useMutation({
    mutationFn: async () => {
      setError("");
      setProgress({ value: 5, message: "任务排队中…" });
      if (onEnsureSaved) await onEnsureSaved();
      const presetInstruction = OPTIMIZE_PRESETS.find((item) => item.key === preset)?.instruction ?? "";
      const instruction = [presetInstruction, extra.trim()].filter(Boolean).join("\n");
      const task = await api.aiGenerate({
        article_id: articleId,
        instruction,
        mode: "optimize",
      });
      return api.waitTask(task.id, {
        intervalMs: 1000,
        onTick: (t) => setProgress({ value: t.progress, message: t.progress_message ?? t.status }),
      });
    },
    onSuccess: async (task) => {
      if (task.status !== "SUCCESS") {
        setProgress(null);
        setError(task.last_error || `优化失败：${task.status}`);
        return;
      }
      const result = (task.result ?? {}) as OptimizeResult;
      await queryClient.invalidateQueries({ queryKey: ["article", articleId] });
      await queryClient.invalidateQueries({ queryKey: ["versions", articleId] });
      setProgress(null);
      await onCompleted?.(result);
      const dropped = result.dropped_fact_tokens ?? [];
      const restored = result.restored_images ?? 0;
      pushToast({
        tone: dropped.length ? "warning" : "success",
        title: `AI 优化完成，已保存 v${result.version_no ?? "?"}`,
        description: dropped.length
          ? `请核对可能遗漏的事实：${dropped.slice(0, 6).join("、")}${dropped.length > 6 ? "…" : ""}`
          : restored
            ? `已自动补回 ${restored} 张图片，可在版本历史中对比或回退`
            : "可在版本历史中对比或回退",
      });
      onClose();
    },
    onError: (err) => {
      setProgress(null);
      setError((err as ApiError).message || (err as Error).message);
    },
  });

  return (
    <Dialog open={open} onClose={mutation.isPending ? () => {} : onClose} title="AI 优化全文" width="34rem">
      <div className="space-y-3 text-xs">
        <div className="rounded-md border border-border bg-muted-bg/30 p-2.5 text-muted">
          <div className="truncate font-medium text-foreground" title={title}>
            文章：{title || "未命名"}
          </div>
          <div className="mt-1">
            把整篇正文（含标题与 {contentLength ? `约 ${contentLength} 字` : "全部内容"}、本地图片）交给 AI 整体优化；
            自动保全数字、路径、代码块与图片，结果保存为新版本，可在版本历史中对比或回退。
          </div>
          <div className="mt-1">当前模型：{currentModel}（可在设置页更换）</div>
        </div>

        <div>
          <div className="mb-1.5 font-medium">优化重点</div>
          <div className="grid grid-cols-2 gap-1.5">
            {OPTIMIZE_PRESETS.map((item) => (
              <button
                key={item.key}
                type="button"
                disabled={mutation.isPending}
                aria-pressed={preset === item.key}
                onClick={() => setPreset(item.key)}
                className={`rounded-md border p-2 text-left transition-colors cursor-pointer ${
                  preset === item.key
                    ? "border-primary bg-primary/5"
                    : "border-border bg-white hover:bg-muted-bg/40"
                }`}
              >
                <div className="font-medium text-foreground">{item.label}</div>
                <div className="mt-0.5 text-[11px] text-muted">{item.hint}</div>
              </button>
            ))}
          </div>
        </div>

        <div>
          <div className="mb-1 font-medium">补充要求（可选）</div>
          <Textarea
            className="min-h-16 bg-white"
            placeholder="例如：把开头改得更有冲突感、压缩第二节、结尾给出更明确的建议…"
            value={extra}
            onChange={(e) => setExtra(e.target.value)}
            disabled={mutation.isPending}
            aria-label="AI 优化补充要求"
          />
        </div>

        {progress && (
          <div>
            <div className="mb-1 flex items-center justify-between text-muted">
              <span>{progress.message}</span>
              <span>{Math.round(progress.value)}%</span>
            </div>
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted-bg">
              <div
                className="h-full bg-primary transition-all"
                style={{ width: `${progress.value}%` }}
              />
            </div>
          </div>
        )}
        {error && <div className="text-danger">{error}</div>}

        <div className="flex justify-end gap-2 pt-1">
          <Button
            variant="outline"
            size="sm"
            disabled={mutation.isPending}
            onClick={onClose}
          >
            取消
          </Button>
          <Button
            size="sm"
            disabled={mutation.isPending}
            onClick={() => mutation.mutate()}
          >
            {mutation.isPending ? (
              "优化中…"
            ) : (
              <>
                <Sparkles size={13} /> 开始 AI 优化
              </>
            )}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
