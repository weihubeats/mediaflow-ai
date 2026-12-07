import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Pencil, RefreshCw, Sparkles, Star } from "lucide-react";
import { useEffect, useState } from "react";

import { Badge, Spinner } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import type { TitleCandidate } from "@/lib/types";
import { cn } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

const TITLE_TYPE_LABELS: Record<string, string> = {
  tech_value: "技术价值型",
  experience: "实战经验型",
  opinion: "观点洞察型",
  question: "悬念提问型",
  news: "前沿解读型",
};

export function TitleCandidatesPanel({
  runId,
  articleId,
  initialCandidates = [],
  currentTitle,
  onSelectTitle,
}: {
  runId?: string | null;
  articleId?: string | null;
  initialCandidates?: TitleCandidate[];
  currentTitle: string;
  onSelectTitle: (title: string) => void;
}) {
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);
  const [candidates, setCandidates] = useState<TitleCandidate[]>(initialCandidates);
  const [editingIdx, setEditingIdx] = useState<number | null>(null);
  const [editDraft, setEditDraft] = useState("");
  const [customInstruction, setCustomInstruction] = useState("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (initialCandidates.length > 0) {
      setCandidates(initialCandidates);
    }
  }, [initialCandidates]);

  const regenerate = useMutation({
    mutationFn: async () => {
      if (runId) {
        const updatedRun = await api.regenerateRunTitles(runId, customInstruction || undefined);
        const fresh =
          (updatedRun.stage_outputs?.title_generation?.titles as TitleCandidate[] | undefined) ?? [];
        return { titles: fresh, updatedRun };
      }
      if (articleId) {
        const res = await api.generateArticleTitles(articleId, customInstruction || undefined);
        return { titles: res.titles, updatedRun: null };
      }
      throw new Error("缺少关联运行或文章 ID");
    },
    onSuccess: ({ titles }) => {
      setError(null);
      setCandidates(titles);
      if (runId) queryClient.invalidateQueries({ queryKey: ["pipeline-run", runId] });
      pushToast({
        tone: "success",
        title: "已重新生成标题候选",
        description: `共生成 ${titles.length} 个候选标题（未覆盖文章正文）`,
      });
    },
    onError: (err) => setError((err as ApiError).message),
  });

  const applyChoice = useMutation({
    mutationFn: async (chosenTitle: string) => {
      const trimmed = chosenTitle.trim();
      if (!trimmed) throw new Error("标题不能为空");
      if (runId) {
        await api.selectTitle(runId, trimmed);
      } else if (articleId) {
        await api.updateArticle(articleId, { title: trimmed });
      }
      return trimmed;
    },
    onSuccess: (chosenTitle) => {
      setError(null);
      setEditingIdx(null);
      onSelectTitle(chosenTitle);
      if (runId) queryClient.invalidateQueries({ queryKey: ["pipeline-run", runId] });
      if (articleId) {
        queryClient.invalidateQueries({ queryKey: ["article", articleId] });
        queryClient.invalidateQueries({ queryKey: ["final-preview", articleId] });
      }
      pushToast({ tone: "success", title: "已选用标题", description: chosenTitle });
    },
    onError: (err) => setError((err as ApiError).message),
  });

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-1.5">
        <Input
          className="flex-1"
          placeholder="补充标题偏好（可选，如：突出性能对比 / 控制在 20 字内）"
          value={customInstruction}
          onChange={(e) => setCustomInstruction(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && regenerate.mutate()}
        />
        <Button
          size="sm"
          variant={candidates.length > 0 ? "outline" : "default"}
          onClick={() => regenerate.mutate()}
          disabled={regenerate.isPending || (!runId && !articleId)}
        >
          {regenerate.isPending ? (
            <Spinner className="h-3.5 w-3.5" />
          ) : candidates.length > 0 ? (
            <RefreshCw size={13} />
          ) : (
            <Sparkles size={13} />
          )}
          {candidates.length > 0 ? "重新生成" : "AI 生成标题候选"}
        </Button>
      </div>

      {error && <div className="rounded bg-danger-bg px-2.5 py-1.5 text-xs text-danger">{error}</div>}

      {candidates.length === 0 ? (
        <div className="rounded-md border border-dashed border-border p-4 text-center text-xs text-muted">
          暂无标题候选，点击右上角「AI 生成标题候选」获取多维度评分方案。
        </div>
      ) : (
        <div className="space-y-2">
          {candidates.map((item, idx) => {
            const isSelected = currentTitle.trim() === item.title.trim();
            const isEditing = editingIdx === idx;
            return (
              <div
                key={`${item.title}-${idx}`}
                className={cn(
                  "rounded-lg border p-2.5 transition-all",
                  isSelected
                    ? "border-primary bg-primary/[0.04]"
                    : "border-border bg-white hover:border-primary/40",
                )}
              >
                {isEditing ? (
                  <div className="space-y-2">
                    <Input
                      value={editDraft}
                      onChange={(e) => setEditDraft(e.target.value)}
                      aria-label="微调候选标题"
                    />
                    <div className="flex justify-end gap-1.5">
                      <Button size="sm" variant="ghost" onClick={() => setEditingIdx(null)}>
                        取消
                      </Button>
                      <Button
                        size="sm"
                        disabled={!editDraft.trim() || applyChoice.isPending}
                        onClick={() => {
                          const updated = candidates.map((c, i) =>
                            i === idx ? { ...c, title: editDraft.trim() } : c,
                          );
                          setCandidates(updated);
                          applyChoice.mutate(editDraft.trim());
                        }}
                      >
                        <Check size={12} /> 保存并选用
                      </Button>
                    </div>
                  </div>
                ) : (
                  <>
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Badge tone="info">
                            {TITLE_TYPE_LABELS[item.type] ?? item.type}
                          </Badge>
                          {item.formula && <Badge tone="muted">{item.formula}</Badge>}
                          <span className="inline-flex items-center gap-0.5 rounded-full bg-warning-bg px-2 py-0.5 text-[11px] font-semibold text-warning">
                            <Star size={10} className="fill-current" /> {item.score.toFixed(1)}
                          </span>
                          {isSelected && <Badge tone="success">当前标题</Badge>}
                        </div>
                        <div className="mt-1.5 text-[13.5px] font-semibold leading-snug text-foreground">
                          {item.title}
                        </div>
                        {(item.explanation || (item as { reason?: string }).reason) && (
                          <div className="mt-1 text-[11.5px] leading-relaxed text-muted">
                            推荐理由：{item.explanation || (item as { reason?: string }).reason}
                          </div>
                        )}
                      </div>
                      <div className="flex shrink-0 items-center gap-1">
                        <Button
                          size="sm"
                          variant="ghost"
                          title="编辑微调此标题"
                          onClick={() => {
                            setEditingIdx(idx);
                            setEditDraft(item.title);
                          }}
                        >
                          <Pencil size={12} /> 编辑
                        </Button>
                        <Button
                          size="sm"
                          variant={isSelected ? "subtle" : "default"}
                          disabled={applyChoice.isPending}
                          onClick={() => applyChoice.mutate(item.title)}
                        >
                          <Check size={12} /> {isSelected ? "已选用" : "选择"}
                        </Button>
                      </div>
                    </div>
                  </>
                )}
              </div>
            );
          })}
          <div className="text-[10.5px] text-muted/70">
            注：评分为模型根据具体性、信息缺口与人群匹配度给出的辅助建议分，非真实点击率预测。
          </div>
        </div>
      )}
    </div>
  );
}
