import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Pencil, RefreshCw, Sparkles, Star } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { Badge, Spinner } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import type { TitleCandidate, TitleSet } from "@/lib/types";
import { cn } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

export const TITLE_CATEGORY_LABELS: Record<string, string> = {
  number_contrast: "数字对比",
  pain_point: "痛点场景",
  strong_opinion: "明确观点",
  curiosity: "问题和悬念",
  project_value: "项目价值",
  experience: "体验推荐",
  comparison: "方案对比",
};

const SCORE_DIMENSIONS: Array<{ key: string; label: string }> = [
  { key: "attractiveness", label: "吸引力" },
  { key: "specificity", label: "信息具体程度" },
  { key: "pain_point_match", label: "读者痛点匹配" },
  { key: "core_point_match", label: "核心观点匹配" },
  { key: "factual_accuracy", label: "事实准确性" },
  { key: "length_fit", label: "标题长度" },
  { key: "differentiation", label: "标题差异度" },
];

const RISK_LABELS: Record<string, string> = {
  marketing_hype: "营销词",
  overclaim: "可能夸大",
  too_long: "标题偏长",
  invalid_evidence: "证据 ID 无效",
  unsupported_number: "数字无证据",
  body_mismatch: "与正文不符",
  unverified_claim: "未验证声明",
  internal_id: "内部 ID 泄漏",
};

const EMPTY_CANDIDATES: TitleCandidate[] = [];

function fallbackTitleSet(candidates: TitleCandidate[]): TitleSet {
  return {
    candidates,
    recommended_candidate_id: candidates[0]?.id ?? "",
    selected_candidate_id: "",
    generation_model: "",
    prompt_version: "",
    generation_status: "SUCCESS",
    instruction: "",
  };
}

export function TitleCandidatesPanel({
  articleId,
  jobId,
  titleSet,
  initialCandidates = EMPTY_CANDIDATES,
  currentTitle,
  onSelectTitle,
  onTitleSetChange,
}: {
  articleId?: string | null;
  jobId?: string | null;
  titleSet?: TitleSet | null;
  /** 兼容旧调用方；新代码统一使用 titleSet。 */
  initialCandidates?: TitleCandidate[];
  currentTitle: string;
  onSelectTitle: (title: string, candidateId?: string) => void;
  onTitleSetChange?: (titleSet: TitleSet) => void;
}) {
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);
  const [localSet, setLocalSet] = useState<TitleSet | null>(
    titleSet ?? (initialCandidates.length ? fallbackTitleSet(initialCandidates) : null),
  );
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState("");
  const [customInstruction, setCustomInstruction] = useState("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (titleSet) {
      setLocalSet(titleSet);
    } else if (initialCandidates.length > 0) {
      setLocalSet((prev) => prev ?? fallbackTitleSet(initialCandidates));
    }
  }, [titleSet, initialCandidates]);

  const candidates = localSet?.candidates ?? initialCandidates;
  const selectedId = localSet?.selected_candidate_id ?? "";
  const recommendedId = localSet?.recommended_candidate_id ?? "";
  const canRegenerate = Boolean(jobId || articleId);
  const canSelect = Boolean(jobId || articleId);

  const regenerate = useMutation({
    mutationFn: async () => {
      const instruction = customInstruction.trim() || undefined;
      if (jobId) {
        const res = await api.regenerateGenerationJobTitles(jobId, { instruction });
        return res.title_set;
      }
      if (!articleId) throw new Error("缺少关联文章或 Run ID");
      return api.generateArticleTitles(articleId, instruction);
    },
    onSuccess: (nextSet) => {
      setError(null);
      setLocalSet(nextSet);
      onTitleSetChange?.(nextSet);
      if (jobId) {
        queryClient.invalidateQueries({ queryKey: ["generation-job", jobId] });
        queryClient.invalidateQueries({ queryKey: ["generation-jobs"] });
      }
      if (articleId) {
        queryClient.invalidateQueries({ queryKey: ["article", articleId] });
      }
      pushToast({
        tone: "success",
        title: "已重新生成标题候选",
        description: `共生成 ${nextSet.candidates.length} 个候选标题（未覆盖文章正文）`,
      });
    },
    onError: (err) => setError((err as ApiError).message),
  });

  const applyChoice = useMutation({
    mutationFn: async ({
      item,
      editedTitle,
    }: {
      item: TitleCandidate;
      editedTitle?: string;
    }) => {
      const chosenTitle = (editedTitle ?? item.title).trim();
      if (!chosenTitle) throw new Error("标题不能为空");
      if (jobId) {
        const res = await api.selectGenerationJobTitle(jobId, {
          candidate_id: item.id,
          title: editedTitle ? chosenTitle : undefined,
        });
        return { titleSet: res.title_set, title: chosenTitle, candidateId: item.id };
      }
      if (!articleId) throw new Error("缺少关联文章或 Run ID");
      await api.updateArticle(articleId, { title: chosenTitle });
      const nextSet = localSet
        ? {
            ...localSet,
            candidates: localSet.candidates.map((candidate) =>
              candidate.id === item.id ? { ...candidate, title: chosenTitle } : candidate,
            ),
            selected_candidate_id: item.id,
          }
        : null;
      return { titleSet: nextSet, title: chosenTitle, candidateId: item.id };
    },
    onSuccess: ({ titleSet: nextSet, title, candidateId }) => {
      setError(null);
      setEditingId(null);
      if (nextSet) {
        setLocalSet(nextSet);
        onTitleSetChange?.(nextSet);
      }
      onSelectTitle(title, candidateId);
      if (jobId) {
        queryClient.invalidateQueries({ queryKey: ["generation-job", jobId] });
        queryClient.invalidateQueries({ queryKey: ["generation-jobs"] });
      }
      if (articleId) {
        queryClient.invalidateQueries({ queryKey: ["article", articleId] });
      }
      pushToast({ tone: "success", title: "已选用标题", description: title });
    },
    onError: (err) => setError((err as ApiError).message),
  });

  const recommended = useMemo(
    () => candidates.find((item) => item.id === recommendedId),
    [candidates, recommendedId],
  );

  return (
    <div className="space-y-3">
      <div className="rounded-lg border border-border bg-muted-bg/30 p-3">
        <div className="text-[10.5px] font-medium uppercase tracking-wide text-muted">当前标题</div>
        <div className="mt-1 text-[13.5px] font-semibold leading-snug text-foreground">
          {currentTitle || "（尚未设置标题）"}
        </div>
        {recommended && recommended.title !== currentTitle ? (
          <div className="mt-1 text-[11px] text-muted">
            推荐候选：{recommended.title}
          </div>
        ) : null}
      </div>

      <div className="flex flex-wrap items-center gap-1.5">
        <Input
          className="flex-1"
          placeholder="输入标题偏好（可选，如：突出性能对比 / 控制在 20 字内）"
          value={customInstruction}
          onChange={(e) => setCustomInstruction(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && regenerate.mutate()}
        />
        <Button
          size="sm"
          variant={candidates.length > 0 ? "outline" : "default"}
          onClick={() => regenerate.mutate()}
          disabled={regenerate.isPending || !canRegenerate}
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
          暂无标题候选。生成完成后 Run 会自动展示 6-8 个候选标题。
        </div>
      ) : (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted">
            <span>共 {candidates.length} 个候选</span>
            {localSet?.generation_status ? (
              <Badge tone={localSet.generation_status === "SUCCESS" ? "success" : "warning"}>
                {localSet.generation_status}
              </Badge>
            ) : null}
            {localSet?.generation_model ? <span>模型 {localSet.generation_model}</span> : null}
            {localSet?.prompt_version ? (
              <span className="font-mono">{localSet.prompt_version}</span>
            ) : null}
          </div>
          {candidates.map((item) => {
            const isSelected =
              selectedId === item.id ||
              (!selectedId && currentTitle.trim() === item.title.trim());
            const isCurrent = currentTitle.trim() === item.title.trim();
            const isRecommended = recommendedId === item.id;
            const isEditing = editingId === item.id;
            const breakdown = item.score_breakdown ?? {};
            return (
              <div
                key={item.id || item.title}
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
                      <Button size="sm" variant="ghost" onClick={() => setEditingId(null)}>
                        取消
                      </Button>
                      <Button
                        size="sm"
                        disabled={!editDraft.trim() || applyChoice.isPending}
                        onClick={() => applyChoice.mutate({ item, editedTitle: editDraft.trim() })}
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
                            {TITLE_CATEGORY_LABELS[item.category] ?? item.category}
                          </Badge>
                          {isRecommended && <Badge tone="success">推荐</Badge>}
                          {isCurrent && <Badge tone="success">当前标题</Badge>}
                          {item.formula ? <Badge tone="muted">{item.formula}</Badge> : null}
                          <span className="inline-flex items-center gap-0.5 rounded-full bg-warning-bg px-2 py-0.5 text-[11px] font-semibold text-warning">
                            <Star size={10} className="fill-current" /> {item.score.toFixed(1)}
                          </span>
                        </div>
                        <div className="mt-1.5 text-[13.5px] font-semibold leading-snug text-foreground">
                          {item.title}
                        </div>
                        {item.explanation ? (
                          <div className="mt-1 text-[11.5px] leading-relaxed text-muted">
                            推荐理由：{item.explanation}
                          </div>
                        ) : null}
                        {item.target_audience ? (
                          <div className="mt-0.5 text-[10.5px] text-muted">
                            目标读者：{item.target_audience}
                          </div>
                        ) : null}
                        <div className="mt-2 text-[10px] font-medium text-muted">评分明细</div>
                        <div className="mt-1 grid grid-cols-2 gap-x-3 gap-y-1 text-[10.5px] text-muted sm:grid-cols-4">
                          {SCORE_DIMENSIONS.map((dim) => (
                            <div key={dim.key} className="flex items-center justify-between gap-1">
                              <span>{dim.label}</span>
                              <span className="font-mono text-foreground/80">
                                {(breakdown[dim.key] ?? 0).toFixed(1)}
                              </span>
                            </div>
                          ))}
                        </div>
                        <div className="mt-2 text-[10px] font-medium text-muted">风险标记</div>
                        <div className="mt-1 flex flex-wrap gap-1">
                          {(item.evidence_ids ?? []).map((id) => (
                            <Badge key={id} tone="info">
                              {id}
                            </Badge>
                          ))}
                          {item.risk_flags?.length ? (
                            item.risk_flags.map((flag) => (
                              <Badge key={flag} tone="warning">
                                {RISK_LABELS[flag] ?? flag}
                              </Badge>
                            ))
                          ) : (
                            <span className="text-[10.5px] text-muted">未发现风险标记</span>
                          )}
                        </div>
                      </div>
                      <div className="flex shrink-0 items-center gap-1">
                        <Button
                          size="sm"
                          variant="ghost"
                          title="编辑微调此标题"
                          onClick={() => {
                            setEditingId(item.id);
                            setEditDraft(item.title);
                          }}
                        >
                          <Pencil size={12} /> 编辑
                        </Button>
                        <Button
                          size="sm"
                          variant={isSelected ? "subtle" : "default"}
                          disabled={applyChoice.isPending || !canSelect}
                          onClick={() => applyChoice.mutate({ item })}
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
          <div className="text-[10.5px] leading-relaxed text-muted/80">
            注：评分由模型按吸引力、具体程度、读者匹配、核心观点、事实准确性、标题长度与差异度给出辅助判断，
            不是真实点击率预测；选择标题后会同步终稿与文章版本。
          </div>
        </div>
      )}
    </div>
  );
}
