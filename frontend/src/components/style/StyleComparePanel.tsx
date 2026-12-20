import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, FlaskConical, Plus, RefreshCw, Square, Trash2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { Button } from "@/components/ui/Button";
import {
  Badge,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  Spinner,
} from "@/components/ui/Card";
import { Checkbox, Input, Select, Textarea } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import { formatTime } from "@/lib/utils";
import type {
  StyleCompareEstimate,
  StyleCompareFeedbackPayload,
  StyleCompareInjection,
  StyleCompareLearningResult,
  StyleComparePayload,
  StyleCompareRunItem,
} from "@/lib/types";

const STATUS_LABELS: Record<string, string> = {
  PENDING: "排队中",
  RUNNING: "生成中",
  PARTIAL: "部分成功",
  SUCCESS: "已完成",
  FAILED: "失败",
  CANCELLED: "已取消",
};

function statusTone(status: string): "muted" | "info" | "success" | "danger" | "warning" {
  if (status === "SUCCESS") return "success";
  if (status === "FAILED") return "danger";
  if (status === "CANCELLED") return "muted";
  if (status === "PARTIAL") return "warning";
  if (status === "RUNNING" || status === "PENDING") return "info";
  return "muted";
}

function injectionLabels(inj?: StyleCompareInjection): string[] {
  if (!inj) return [];
  const labels: string[] = [];
  if (inj.brand) labels.push("作者品牌");
  if (inj.rules) labels.push("风格规则");
  if (inj.corpus) labels.push("历史终稿片段");
  if (inj.visual_habits) labels.push("结构化视觉习惯");
  if (inj.facts) labels.push("素材事实");
  if (inj.faithful_guarded) labels.push("faithful 守卫");
  return labels;
}

function formatCost(cost: number | null | undefined, currency: string, priced: boolean): string {
  if (!priced || cost === null || cost === undefined) return "未配置价格（只统计 Token）";
  return `${currency || "USD"} ${Number(cost).toFixed(6)}`;
}

function formatNumber(value: number | undefined | null): string {
  if (value === null || value === undefined) return "-";
  return new Intl.NumberFormat("zh-CN").format(Number(value));
}

function formatDimensionValue(key: string, value: Record<string, unknown> | undefined): string {
  if (!value) return "-";
  const text = (field: string) => {
    const raw = value[field];
    return raw === null || raw === undefined ? "-" : String(raw);
  };
  switch (key) {
    case "title":
      return `${text("text") || "（无标题）"} · ${text("length")} 字${value.is_question ? " · 问句" : ""}`;
    case "opening": {
      const parts = [
        `类型 ${text("type")}`,
        `${text("chars")} 字`,
        `第一人称 ${text("first_person_count")}`,
        value.self_intro ? "自我介绍开头" : "非自我介绍",
      ];
      if (value.contains_configured_opening) parts.push("含固定开头");
      return parts.join(" · ");
    }
    case "first_person":
      return `${text("count")} 次（${text("per_k")}/千字）`;
    case "opinion":
      return `判断 ${text("judgment_count")}（${text("judgment_per_k")}/千字）· 不确定 ${text("uncertainty_count")}`;
    case "structure":
      return `${text("heading_count")} 个章节 · 问句占比 ${text("question_heading_ratio")}`;
    case "paragraph_rhythm":
      return `${text("paragraphs")} 段 · 均段 ${text("avg_paragraph_len")} 字 · 均句 ${text("avg_sentence_len")} 字 · 短句比 ${text("short_sentence_ratio")}`;
    case "visual_structure":
      return `代码块 ${text("code_blocks")} · 列表 ${text("list_items")} · 引用 ${text("blockquotes")} · 加粗 ${text("bold")}`;
    case "ending":
      return `${text("text") || "-"}${value.hollow ? "（套话结尾）" : ""}${value.contains_configured_ending ? " · 含固定结尾" : ""}`;
    case "signature":
      return `配置 ${value.configured ? "有" : "无"} · 命中 ${value.present ? "是" : "否"}${value.signature_like ? ` · ${text("signature_like")}` : ""}`;
    case "facts":
      return `编造数值 ${text("fabricated_count")} · 素材数值覆盖 ${text("coverage_ratio")}（${text("variant_number_count")}/${text("material_number_count")}）`;
    case "rule_hits":
      return `命中 ${text("hit")}/${text("total")}`;
    default:
      return JSON.stringify(value).slice(0, 80);
  }
}

export function StyleComparePanel() {
  const queryClient = useQueryClient();
  const meta = useQuery({
    queryKey: ["style", "compare", "meta"],
    queryFn: api.styleCompareMeta,
    staleTime: 60_000,
    retry: false,
  });
  const drafts = useQuery({
    queryKey: ["style", "final-drafts"],
    queryFn: api.listFinalDrafts,
  });
  const [sourceMode, setSourceMode] = useState<"manual" | "article" | "source">("manual");
  const [materialText, setMaterialText] = useState("");
  const [materialTitle, setMaterialTitle] = useState("");
  const [selectedArticleId, setSelectedArticleId] = useState("");
  const [selectedSourceId, setSelectedSourceId] = useState("");
  const [platform, setPlatform] = useState("wechat");
  const [articleType, setArticleType] = useState("deep_analysis");
  const [mode, setMode] = useState("creative");
  const [instruction, setInstruction] = useState("");
  const [targetWords, setTargetWords] = useState("1000");
  const [referenceMode, setReferenceMode] = useState<"none" | "draft" | "manual">("none");
  const [finalDraftId, setFinalDraftId] = useState("");
  const [referenceText, setReferenceText] = useState("");
  const [referenceTitle, setReferenceTitle] = useState("");
  const [currentId, setCurrentId] = useState("");
  const [estimate, setEstimate] = useState<StyleCompareEstimate | null>(null);
  const [learning, setLearning] = useState<StyleCompareLearningResult | null>(null);
  const [favorite, setFavorite] = useState("");
  const [mostLikeMe, setMostLikeMe] = useState<string[]>([]);
  const [dislikedSentences, setDislikedSentences] = useState<
    Array<{ variant: string; text: string; reason: string }>
  >([]);
  const [dislikedStructures, setDislikedStructures] = useState<
    Array<{ variant: string; aspect: string; note: string }>
  >([]);
  const [notes, setNotes] = useState("");

  const articles = useQuery({
    queryKey: ["style", "compare", "articles"],
    queryFn: () => api.listArticles({ limit: 50 }),
    enabled: sourceMode === "article",
  });
  const sources = useQuery({
    queryKey: ["style", "compare", "sources"],
    queryFn: () => api.listSources({ status: "FETCHED", limit: 50 }),
    enabled: sourceMode === "source",
  });
  const history = useQuery({
    queryKey: ["style", "compare", "runs"],
    queryFn: () => api.styleCompareList(30),
  });
  const current = useQuery({
    queryKey: ["style", "compare", "run", currentId],
    queryFn: () => api.styleCompareGet(currentId),
    enabled: Boolean(currentId),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status && !["PENDING", "RUNNING"].includes(status) ? false : 1500;
    },
  });

  const run: StyleCompareRunItem | undefined = current.data;
  const variants = run?.variants ?? [];
  const comparison = run?.comparison;

  // 回填已保存的人工反馈（按 run 与反馈更新时间同步，不覆盖正在编辑的新反馈）
  useEffect(() => {
    const fb = current.data?.feedback;
    if (!fb) {
      setFavorite("");
      setMostLikeMe([]);
      setDislikedSentences([]);
      setDislikedStructures([]);
      setNotes("");
      return;
    }
    setFavorite(fb.favorite_variant || "");
    setMostLikeMe(fb.most_like_me || []);
    setDislikedSentences(fb.disliked_sentences || []);
    setDislikedStructures(fb.disliked_structures || []);
    setNotes(fb.notes || "");
  }, [current.data?.id, current.data?.feedback?.updated_at]);

  const buildPayload = (): StyleComparePayload => {
    const payload: StyleComparePayload = {
      platform,
      article_type: articleType,
      mode,
      instruction: instruction.trim() || undefined,
      target_words: Number(targetWords) || 1000,
    };
    if (sourceMode === "manual") {
      payload.material_text = materialText.trim();
      payload.material_title = materialTitle.trim() || undefined;
    } else if (sourceMode === "article") {
      payload.article_id = selectedArticleId;
      payload.material_title = materialTitle.trim() || undefined;
    } else {
      payload.source_id = selectedSourceId;
      payload.material_title = materialTitle.trim() || undefined;
    }
    if (referenceMode === "draft" && finalDraftId) {
      payload.final_draft_id = finalDraftId;
    } else if (referenceMode === "manual" && referenceText.trim()) {
      payload.reference_text = referenceText.trim();
      payload.reference_title = referenceTitle.trim() || undefined;
    }
    return payload;
  };

  const payload = useMemo(
    () => buildPayload(),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [
      sourceMode,
      materialText,
      materialTitle,
      selectedArticleId,
      selectedSourceId,
      platform,
      articleType,
      mode,
      instruction,
      targetWords,
      referenceMode,
      finalDraftId,
      referenceText,
      referenceTitle,
    ],
  );
  const materialReady = Boolean(
    (sourceMode === "manual" && materialText.trim()) ||
      (sourceMode === "article" && selectedArticleId) ||
      (sourceMode === "source" && selectedSourceId),
  );

  const estimateMutation = useMutation({
    mutationFn: () => api.styleCompareEstimate(payload),
    onSuccess: (data) => setEstimate(data),
  });
  const createMutation = useMutation({
    mutationFn: () => api.styleCompareCreate(payload),
    onSuccess: (data) => {
      setLearning(null);
      setCurrentId(data.id);
      queryClient.setQueryData(["style", "compare", "run", data.id], data);
      queryClient.invalidateQueries({ queryKey: ["style", "compare", "runs"] });
    },
  });
  const cancelMutation = useMutation({
    mutationFn: () => api.styleCompareCancel(currentId),
    onSuccess: (data) => {
      queryClient.setQueryData(["style", "compare", "run", data.id], data);
      queryClient.invalidateQueries({ queryKey: ["style", "compare", "runs"] });
    },
  });
  const resumeMutation = useMutation({
    mutationFn: () => api.styleCompareResume(currentId),
    onSuccess: (data) => {
      setLearning(null);
      queryClient.setQueryData(["style", "compare", "run", data.id], data);
      queryClient.invalidateQueries({ queryKey: ["style", "compare", "runs"] });
    },
  });
  const feedbackMutation = useMutation({
    mutationFn: (addToLearning: boolean) => {
      const body: StyleCompareFeedbackPayload = {
        favorite_variant: favorite,
        most_like_me: mostLikeMe,
        disliked_sentences: dislikedSentences.filter((item) => item.text.trim()),
        disliked_structures: dislikedStructures.filter(
          (item) => item.note.trim() || item.aspect !== "other",
        ),
        notes: notes.trim(),
        add_to_learning: addToLearning,
      };
      return api.styleCompareFeedback(currentId, body);
    },
    onSuccess: (result) => {
      if (result.learning) setLearning(result.learning);
      queryClient.invalidateQueries({ queryKey: ["style", "compare", "run", currentId] });
      queryClient.invalidateQueries({ queryKey: ["style", "proposals"] });
    },
  });

  const toggleMostLike = (key: string) => {
    setMostLikeMe((prev) => (prev.includes(key) ? prev.filter((item) => item !== key) : [...prev, key]));
  };

  const activeStatus = run && ["PENDING", "RUNNING"].includes(run.status);
  const canResume = run && ["FAILED", "PARTIAL", "CANCELLED"].includes(run.status);
  const estimateWarnings = estimate?.warnings ?? [];
  const context = run?.context_snapshot;

  return (
    <div className="space-y-3">
      <Card>
        <CardHeader>
          <CardTitle>A/B/C 作者风格生成效果对比</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2.5">
          <div className="grid grid-cols-1 gap-2 md:grid-cols-4">
            <label className="space-y-1 text-[11px] text-muted">
              素材来源
              <Select
                aria-label="素材来源"
                value={sourceMode}
                onChange={(e) => setSourceMode(e.target.value as "manual" | "article" | "source")}
              >
                <option value="manual">粘贴素材</option>
                <option value="article">选择已有文章</option>
                <option value="source">选择来源（已抓取）</option>
              </Select>
            </label>
            <label className="space-y-1 text-[11px] text-muted">
              目标平台
              <Select
                aria-label="对比目标平台"
                value={platform}
                onChange={(e) => setPlatform(e.target.value)}
              >
                {(meta.data?.platforms ?? [
                  { key: "wechat", label: "公众号" },
                  { key: "x", label: "X / Twitter" },
                  { key: "blog", label: "博客" },
                  { key: "generic", label: "通用" },
                ]).map((item) => (
                  <option key={item.key} value={item.key}>
                    {item.label}
                  </option>
                ))}
              </Select>
            </label>
            <label className="space-y-1 text-[11px] text-muted">
              文章类型
              <Select
                aria-label="对比文章类型"
                value={articleType}
                onChange={(e) => setArticleType(e.target.value)}
              >
                {(meta.data?.article_types ?? [
                  { key: "technical", label: "技术解析" },
                  { key: "tutorial", label: "教程" },
                  { key: "opinion", label: "观点评论" },
                  { key: "", label: "未指定（通用）" },
                ]).map((item) => (
                  <option key={item.key} value={item.key}>
                    {item.label}
                  </option>
                ))}
              </Select>
            </label>
            <label className="space-y-1 text-[11px] text-muted">
              生成模式
              <Select
                aria-label="对比生成模式"
                value={mode}
                onChange={(e) => setMode(e.target.value)}
              >
                {(meta.data?.modes ?? [
                  { key: "creative", label: "创意创作" },
                  { key: "technical", label: "技术解析" },
                  { key: "summary", label: "摘要解读" },
                  { key: "faithful", label: "忠实改写" },
                ]).map((item) => (
                  <option key={item.key} value={item.key}>
                    {item.label}
                  </option>
                ))}
              </Select>
            </label>
          </div>
          {mode === "faithful" && (
            <div className="rounded bg-info-bg px-2 py-1.5 text-[11px] text-info">
              faithful 模式：只保留表达偏好（及 LANGUAGE 类规则），不注入作者身份、固定开头/结尾/签名、
              历史终稿片段与结构性规则，避免个人风格改写技术含义。
            </div>
          )}

          {sourceMode === "manual" && (
            <div className="space-y-1.5">
              <Input
                aria-label="素材标题"
                placeholder="素材标题（可选，用于素材事实与标题参考）"
                value={materialTitle}
                onChange={(e) => setMaterialTitle(e.target.value)}
              />
              <Textarea
                aria-label="对比素材正文"
                rows={5}
                placeholder="粘贴同一份素材正文（三版本共用；数值/版本号/命令将作为事实核对基准）"
                value={materialText}
                onChange={(e) => setMaterialText(e.target.value)}
              />
            </div>
          )}
          {sourceMode === "article" && (
            <Select
              aria-label="选择素材文章"
              value={selectedArticleId}
              onChange={(e) => setSelectedArticleId(e.target.value)}
            >
              <option value="">选择一篇文章作为素材…</option>
              {(articles.data?.items ?? []).map((article) => (
                <option key={article.id} value={article.id}>
                  {article.title}
                </option>
              ))}
            </Select>
          )}
          {sourceMode === "source" && (
            <Select
              aria-label="选择素材来源"
              value={selectedSourceId}
              onChange={(e) => setSelectedSourceId(e.target.value)}
            >
              <option value="">选择一个已抓取来源作为素材…</option>
              {(sources.data?.items ?? []).map((source) => (
                <option key={source.id} value={source.id}>
                  {source.title || source.url || source.id}
                </option>
              ))}
            </Select>
          )}

          <div className="grid grid-cols-1 gap-2 md:grid-cols-3">
            <label className="space-y-1 text-[11px] text-muted">
              创作要求（可选，三版本相同）
              <Input
                aria-label="对比创作要求"
                placeholder="如：突出性能对比，给出适用边界"
                value={instruction}
                onChange={(e) => setInstruction(e.target.value)}
              />
            </label>
            <label className="space-y-1 text-[11px] text-muted">
              目标字数
              <Input
                aria-label="对比目标字数"
                type="number"
                min={300}
                max={8000}
                value={targetWords}
                onChange={(e) => setTargetWords(e.target.value)}
              />
            </label>
            <label className="space-y-1 text-[11px] text-muted">
              人工终稿参照（用于计算接近度）
              <Select
                aria-label="人工终稿参照方式"
                value={referenceMode}
                onChange={(e) => setReferenceMode(e.target.value as "none" | "draft" | "manual")}
              >
                <option value="none">不提供</option>
                <option value="draft">从历史终稿选择</option>
                <option value="manual">粘贴人工终稿</option>
              </Select>
            </label>
          </div>
          {referenceMode === "draft" && (
            <Select
              aria-label="选择人工终稿"
              value={finalDraftId}
              onChange={(e) => setFinalDraftId(e.target.value)}
            >
              <option value="">选择一篇人工终稿…</option>
              {(drafts.data ?? []).map((draft) => (
                <option key={draft.id} value={draft.id}>
                  {draft.title}（{draft.platform}
                  {draft.article_type ? ` / ${draft.article_type}` : ""}）
                </option>
              ))}
            </Select>
          )}
          {referenceMode === "manual" && (
            <div className="space-y-1.5">
              <Input
                aria-label="人工终稿标题"
                placeholder="人工终稿标题（可选）"
                value={referenceTitle}
                onChange={(e) => setReferenceTitle(e.target.value)}
              />
              <Textarea
                aria-label="人工终稿正文"
                rows={4}
                placeholder="粘贴你本人写的人工终稿，用于计算 A/B/C 与人工终稿的确定性接近度"
                value={referenceText}
                onChange={(e) => setReferenceText(e.target.value)}
              />
            </div>
          )}

          <div className="flex flex-wrap items-center gap-1.5">
            <Button
              variant="outline"
              disabled={!materialReady || estimateMutation.isPending}
              onClick={() => estimateMutation.mutate()}
            >
              <RefreshCw size={13} /> 估算调用与费用
            </Button>
            <Button
              disabled={!materialReady || createMutation.isPending}
              onClick={() => createMutation.mutate()}
            >
              <FlaskConical size={13} /> 开始 A/B/C 对比
            </Button>
            <span className="text-[11px] text-muted">
              三版本共用同一素材、同一模型与相同参数；预计调用 {meta.data?.defaults?.expected_calls ?? 3} 次
              {meta.data?.defaults?.model ? `（${meta.data.defaults.provider_name}/${meta.data.defaults.model}）` : ""}
            </span>
          </div>
          {(estimateMutation.isError || createMutation.isError) && (
            <div className="text-xs text-danger">
              {((estimateMutation.error ?? createMutation.error) as ApiError).message}
            </div>
          )}
          {estimateMutation.isPending && <Spinner />}

          {estimate && (
            <div className="space-y-1.5 rounded-md border border-border p-2.5 text-[11px]">
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge tone="primary">预计调用 {estimate.expected_calls} 次</Badge>
                <span className="text-muted">
                  预计输入 {formatNumber(estimate.total_estimated_input_tokens)} tokens · 预计输出{" "}
                  {formatNumber(estimate.total_estimated_output_tokens)} tokens
                </span>
                <Badge tone={estimate.priced ? "info" : "muted"}>
                  {estimate.priced
                    ? `预计费用 ${formatCost(estimate.estimated_cost, estimate.currency, true)}`
                    : "未配置模型价格"}
                </Badge>
                <span className="text-muted">
                  模型 {estimate.provider_name}/{estimate.model} · 温度 {estimate.temperature}
                </span>
              </div>
              <div className="grid grid-cols-1 gap-1 md:grid-cols-3">
                {estimate.variants.map((item) => (
                  <div key={item.variant} className="rounded border border-border px-2 py-1.5">
                    <div className="font-medium">
                      {item.variant} · {item.label}
                    </div>
                    <div className="text-muted">
                      输入 ≈{formatNumber(item.estimated_input_tokens)} · 输出 ≈
                      {formatNumber(item.estimated_output_tokens)} tokens
                      {item.estimated_cost !== null
                        ? ` · ${formatCost(item.estimated_cost, item.currency, true)}`
                        : ""}
                    </div>
                    <div className="mt-1 flex flex-wrap gap-1">
                      {injectionLabels(item.injections).map((label) => (
                        <Badge key={label} tone="muted">
                          {label}
                        </Badge>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
              <div className="text-muted">
                {estimate.tokens_note}；{estimate.cost_note}
              </div>
              {estimateWarnings.map((warning) => (
                <div key={warning} className="flex items-start gap-1 text-warning">
                  <AlertTriangle size={12} className="mt-0.5 shrink-0" />
                  <span>{warning}</span>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {currentId && (
        <Card>
          <CardHeader className="flex flex-wrap items-center gap-2">
            <CardTitle>本次对比</CardTitle>
            {run && <Badge tone={statusTone(run.status)}>{STATUS_LABELS[run.status] ?? run.status}</Badge>}
            {run?.task_id && <span className="text-[11px] text-muted">任务 {run.task_id.slice(0, 8)}</span>}
            {activeStatus && (
              <Button
                size="sm"
                variant="outline"
                disabled={cancelMutation.isPending}
                onClick={() => cancelMutation.mutate()}
              >
                <Square size={12} /> 取消任务
              </Button>
            )}
            {canResume && (
              <Button
                size="sm"
                variant="outline"
                disabled={resumeMutation.isPending}
                onClick={() => resumeMutation.mutate()}
              >
                <RefreshCw size={12} /> 恢复任务（跳过已成功版本）
              </Button>
            )}
            {current.isFetching && activeStatus && <Spinner />}
          </CardHeader>
          <CardContent className="space-y-3">
            {(cancelMutation.isError || resumeMutation.isError) && (
              <div className="text-xs text-danger">
                {((cancelMutation.error ?? resumeMutation.error) as ApiError).message}
              </div>
            )}
            {run?.error_message && (
              <div className="rounded bg-warning-bg px-2 py-1.5 text-[11px] text-warning">
                {run.error_message}
              </div>
            )}

            {run && (
              <div className="flex flex-wrap items-center gap-1.5 rounded-md border border-border px-2.5 py-2 text-[11px]">
                <Badge tone="muted">
                  {run.platform} / {run.article_type || "通用"}
                </Badge>
                <span className="text-muted">
                  预计调用 {run.estimated_calls} 次 · 实际调用 {run.total_calls} 次 · 成功{" "}
                  {run.successful_calls ?? variants.filter((item) => item.status === "SUCCESS").length} 个版本
                </span>
                <span className="text-muted">
                  Token：输入 {formatNumber(run.total_input_tokens)} / 输出{" "}
                  {formatNumber(run.total_output_tokens)}（合计 {formatNumber(run.total_tokens)}）
                </span>
                <Badge tone={run.priced ? "info" : "muted"}>
                  {run.priced ? `费用 ${formatCost(run.estimated_cost, run.currency, true)}` : "未配置价格（只统计 Token）"}
                </Badge>
                <span className="text-muted">
                  模型 {run.provider_name}/{run.model} · 温度 {run.temperature} · max_tokens{" "}
                  {run.max_tokens}
                </span>
              </div>
            )}

            {context?.warnings?.length ? (
              <div className="space-y-1">
                {context.warnings.map((warning) => (
                  <div key={warning} className="flex items-start gap-1 text-[11px] text-warning">
                    <AlertTriangle size={12} className="mt-0.5 shrink-0" />
                    <span>{warning}</span>
                  </div>
                ))}
              </div>
            ) : null}

            <div className="grid grid-cols-1 gap-2 lg:grid-cols-3">
              {["A", "B", "C"].map((variantKey) => {
                const item = variants.find((v) => v.variant === variantKey);
                const label = item?.label ?? variantKey;
                return (
                  <div key={variantKey} className="rounded-md border border-border p-2.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge tone={variantKey === "C" ? "primary" : "muted"}>
                        {variantKey} · {label}
                      </Badge>
                      <Badge tone={statusTone(item?.status ?? "PENDING")}>
                        {STATUS_LABELS[item?.status ?? "PENDING"] ?? item?.status ?? "PENDING"}
                      </Badge>
                      {item?.model && (
                        <span className="text-[10px] text-muted">
                          {item.provider_name}/{item.model}
                        </span>
                      )}
                    </div>
                    {item && (
                      <div className="mt-1 flex flex-wrap gap-1">
                        {injectionLabels(item.injections).map((tag) => (
                          <Badge key={tag} tone="muted">
                            {tag}
                          </Badge>
                        ))}
                      </div>
                    )}
                    {item && (item.status === "SUCCESS" || item.input_tokens > 0) && (
                      <div className="mt-1 text-[10px] text-muted">
                        {formatNumber(item.input_tokens)} + {formatNumber(item.output_tokens)} tokens ·{" "}
                        {item.duration_ms}ms
                        {item.estimated_cost !== null
                          ? ` · ${formatCost(item.estimated_cost, item.currency, true)}`
                          : ""}
                      </div>
                    )}
                    {item?.error_message && (
                      <div className="mt-1 text-[11px] text-danger">{item.error_message}</div>
                    )}
                    {item?.status === "SUCCESS" ? (
                      <div className="mt-2 max-h-72 overflow-auto rounded bg-muted-bg/40 p-2">
                        {item.title && <div className="mb-1 text-[12px] font-semibold">{item.title}</div>}
                        <pre className="whitespace-pre-wrap break-words text-[11px] leading-relaxed">
                          {item.content}
                        </pre>
                      </div>
                    ) : (
                      <div className="mt-2 text-[11px] text-muted">
                        {item?.status === "RUNNING"
                          ? "生成中…"
                          : item?.status === "FAILED"
                            ? "生成失败，可恢复任务重试（不会重复已成功版本）"
                            : item?.status === "CANCELLED"
                              ? "已取消"
                              : "等待队列执行"}
                      </div>
                    )}
                    {item?.prompt_snapshot && (
                      <details className="mt-1.5 text-[10px] text-muted">
                        <summary className="cursor-pointer">查看 Prompt 快照（{item.prompt_version}）</summary>
                        <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap break-words">
                          {item.prompt_snapshot}
                        </pre>
                      </details>
                    )}
                  </div>
                );
              })}
            </div>

            {comparison?.dimensions?.length ? (
              <div className="space-y-2">
                <div className="text-[12px] font-semibold">确定性对比（标题 / 开头 / 第一人称 / 观点 / 结构 / 节奏 / 视觉 / 结尾 / 签名 / 事实）</div>
                {comparison.highlights?.length ? (
                  <div className="space-y-0.5 rounded-md bg-muted-bg/50 px-2.5 py-2 text-[11px]">
                    {comparison.highlights.map((line) => (
                      <div key={line}>· {line}</div>
                    ))}
                  </div>
                ) : null}
                {comparison.warnings?.length ? (
                  <div className="space-y-1">
                    {comparison.warnings.map((warning) => (
                      <div key={warning} className="flex items-start gap-1 text-[11px] text-warning">
                        <AlertTriangle size={12} className="mt-0.5 shrink-0" />
                        <span>{warning}</span>
                      </div>
                    ))}
                  </div>
                ) : null}
                {comparison.pairwise && Object.keys(comparison.pairwise).length > 0 && (
                  <div className="flex flex-wrap gap-1.5 text-[11px]">
                    {Object.entries(comparison.pairwise).map(([pair, info]) => (
                      <Badge key={pair} tone={info.different ? "success" : "warning"}>
                        {pair} 相似度 {info.text_similarity}
                        {info.different ? "（差异真实）" : "（过于相似）"}
                      </Badge>
                    ))}
                  </div>
                )}
                <div className="overflow-x-auto">
                  <table className="w-full min-w-[720px] text-left text-[11px]">
                    <thead>
                      <tr className="border-b border-border text-muted">
                        <th className="py-1.5 pr-2">维度</th>
                        <th className="py-1.5 pr-2">A · 基础生成</th>
                        <th className="py-1.5 pr-2">B · 作者品牌生成</th>
                        <th className="py-1.5 pr-2">C · 完整个人风格</th>
                      </tr>
                    </thead>
                    <tbody>
                      {comparison.dimensions.map((dimension) => (
                        <tr key={dimension.key} className="border-b border-border/60 align-top">
                          <td className="py-1.5 pr-2 font-medium">{dimension.label}</td>
                          {["A", "B", "C"].map((key) => (
                            <td key={key} className="py-1.5 pr-2">
                              {dimension.values?.[key]
                                ? formatDimensionValue(dimension.key, dimension.values[key])
                                : "-"}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {comparison.reference?.provided && (
                  <div className="space-y-1.5 rounded-md border border-border p-2.5 text-[11px]">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-medium">
                        与人工终稿《{comparison.reference.title || "未命名"}》的确定性接近度
                      </span>
                      <Badge tone="primary">最接近：{comparison.reference.closer}</Badge>
                      {comparison.reference.deltas && Object.entries(comparison.reference.deltas).map(([key, value]) => (
                        <Badge key={key} tone={value >= 0 ? "success" : "warning"}>
                          {key}: {value >= 0 ? "+" : ""}
                          {value}
                        </Badge>
                      ))}
                    </div>
                    <table className="w-full text-left text-[11px]">
                      <thead>
                        <tr className="border-b border-border text-muted">
                          <th className="py-1 pr-2">版本</th>
                          <th className="py-1 pr-2">接近度</th>
                          <th className="py-1 pr-2">风格距离</th>
                          <th className="py-1 pr-2">结构相似</th>
                          <th className="py-1 pr-2">开头相似</th>
                          <th className="py-1 pr-2">结尾相似</th>
                          <th className="py-1 pr-2">标题相似</th>
                        </tr>
                      </thead>
                      <tbody>
                        {comparison.reference.ranking.map((key) => {
                          const info = comparison.reference?.closeness?.[key];
                          if (!info) return null;
                          return (
                            <tr key={key} className="border-b border-border/50">
                              <td className="py-1 pr-2 font-medium">{key}</td>
                              <td className="py-1 pr-2">{info.score}</td>
                              <td className="py-1 pr-2">{info.style_distance}</td>
                              <td className="py-1 pr-2">{info.structure_similarity}</td>
                              <td className="py-1 pr-2">{info.opening_similarity}</td>
                              <td className="py-1 pr-2">{info.ending_similarity}</td>
                              <td className="py-1 pr-2">{info.title_similarity}</td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                    <div className="text-[10px] text-muted">
                      接近度为确定性文本特征距离（0-100），只作辅助参考，不能替代人工判断。
                    </div>
                  </div>
                )}
                <div className="text-[10px] text-muted">{comparison.method_note}</div>
              </div>
            ) : null}

            {run && run.status !== "PENDING" && run.status !== "RUNNING" && (
              <div className="space-y-2 rounded-md border border-border p-2.5">
                <div className="text-[12px] font-semibold">人工反馈（只作为学习证据，不会直接覆盖全局规则）</div>
                <div className="flex flex-wrap items-center gap-3 text-[11px]">
                  <label className="flex items-center gap-1.5">
                    最喜欢的版本
                    <Select
                      aria-label="最喜欢的版本"
                      className="w-32"
                      value={favorite}
                      onChange={(e) => setFavorite(e.target.value)}
                    >
                      <option value="">未选择</option>
                      <option value="A">A</option>
                      <option value="B">B</option>
                      <option value="C">C</option>
                      <option value="EQUAL">一样好</option>
                    </Select>
                  </label>
                  <span>更像我的表达：</span>
                  {["A", "B", "C"].map((key) => (
                    <label key={key} className="flex items-center gap-1">
                      <Checkbox
                        aria-label={`更像我的表达-${key}`}
                        checked={mostLikeMe.includes(key)}
                        onChange={() => toggleMostLike(key)}
                      />
                      {key}
                    </label>
                  ))}
                </div>

                <div className="space-y-1">
                  <div className="flex items-center justify-between text-[11px]">
                    <span>不喜欢的句子</span>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() =>
                        setDislikedSentences((prev) => [
                          ...prev,
                          { variant: "A", text: "", reason: "" },
                        ])
                      }
                    >
                      <Plus size={12} /> 添加句子
                    </Button>
                  </div>
                  {dislikedSentences.map((item, index) => (
                    <div key={index} className="grid grid-cols-1 gap-1 md:grid-cols-[70px_1fr_1fr_auto]">
                      <Select
                        aria-label={`不喜欢句子版本-${index}`}
                        value={item.variant}
                        onChange={(e) =>
                          setDislikedSentences((prev) =>
                            prev.map((row, i) =>
                              i === index ? { ...row, variant: e.target.value } : row,
                            ),
                          )
                        }
                      >
                        <option value="">-</option>
                        <option value="A">A</option>
                        <option value="B">B</option>
                        <option value="C">C</option>
                      </Select>
                      <Input
                        aria-label={`不喜欢句子内容-${index}`}
                        placeholder="原句片段"
                        value={item.text}
                        onChange={(e) =>
                          setDislikedSentences((prev) =>
                            prev.map((row, i) =>
                              i === index ? { ...row, text: e.target.value } : row,
                            ),
                          )
                        }
                      />
                      <Input
                        aria-label={`不喜欢句子原因-${index}`}
                        placeholder="原因（可选）"
                        value={item.reason}
                        onChange={(e) =>
                          setDislikedSentences((prev) =>
                            prev.map((row, i) =>
                              i === index ? { ...row, reason: e.target.value } : row,
                            ),
                          )
                        }
                      />
                      <Button
                        size="icon"
                        variant="ghost"
                        aria-label={`删除不喜欢句子-${index}`}
                        onClick={() =>
                          setDislikedSentences((prev) => prev.filter((_row, i) => i !== index))
                        }
                      >
                        <Trash2 size={13} />
                      </Button>
                    </div>
                  ))}
                </div>

                <div className="space-y-1">
                  <div className="flex items-center justify-between text-[11px]">
                    <span>不喜欢的结构</span>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() =>
                        setDislikedStructures((prev) => [
                          ...prev,
                          { variant: "A", aspect: "paragraph", note: "" },
                        ])
                      }
                    >
                      <Plus size={12} /> 添加结构反馈
                    </Button>
                  </div>
                  {dislikedStructures.map((item, index) => (
                    <div key={index} className="grid grid-cols-1 gap-1 md:grid-cols-[70px_120px_1fr_auto]">
                      <Select
                        aria-label={`不喜欢结构版本-${index}`}
                        value={item.variant}
                        onChange={(e) =>
                          setDislikedStructures((prev) =>
                            prev.map((row, i) =>
                              i === index ? { ...row, variant: e.target.value } : row,
                            ),
                          )
                        }
                      >
                        <option value="">-</option>
                        <option value="A">A</option>
                        <option value="B">B</option>
                        <option value="C">C</option>
                      </Select>
                      <Select
                        aria-label={`不喜欢结构维度-${index}`}
                        value={item.aspect}
                        onChange={(e) =>
                          setDislikedStructures((prev) =>
                            prev.map((row, i) =>
                              i === index ? { ...row, aspect: e.target.value } : row,
                            ),
                          )
                        }
                      >
                        {(meta.data?.structure_aspects ?? [
                          { key: "heading", label: "小标题结构" },
                          { key: "section", label: "章节组织" },
                          { key: "paragraph", label: "段落节奏" },
                          { key: "ending", label: "结尾方式" },
                          { key: "title", label: "标题写法" },
                          { key: "visual", label: "视觉排版" },
                          { key: "other", label: "整体结构" },
                        ]).map((aspect) => (
                          <option key={aspect.key} value={aspect.key}>
                            {aspect.label}
                          </option>
                        ))}
                      </Select>
                      <Input
                        aria-label={`不喜欢结构说明-${index}`}
                        placeholder="希望避免的结构问题（将生成待审核建议）"
                        value={item.note}
                        onChange={(e) =>
                          setDislikedStructures((prev) =>
                            prev.map((row, i) =>
                              i === index ? { ...row, note: e.target.value } : row,
                            ),
                          )
                        }
                      />
                      <Button
                        size="icon"
                        variant="ghost"
                        aria-label={`删除不喜欢结构-${index}`}
                        onClick={() =>
                          setDislikedStructures((prev) => prev.filter((_row, i) => i !== index))
                        }
                      >
                        <Trash2 size={13} />
                      </Button>
                    </div>
                  ))}
                </div>

                <Textarea
                  aria-label="反馈备注"
                  rows={2}
                  placeholder="整体反馈备注（可选）"
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                />

                <div className="flex flex-wrap items-center gap-1.5">
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={feedbackMutation.isPending}
                    onClick={() => feedbackMutation.mutate(false)}
                  >
                    保存反馈
                  </Button>
                  <Button
                    size="sm"
                    disabled={feedbackMutation.isPending}
                    onClick={() => feedbackMutation.mutate(true)}
                  >
                    保存并加入待学习建议
                  </Button>
                  <span className="text-[11px] text-muted">
                    {run.learning_hint ?? "反馈只作为学习证据；加入待学习建议仅生成待审核提案"}
                  </span>
                </div>
                {feedbackMutation.isError && (
                  <div className="text-xs text-danger">
                    {(feedbackMutation.error as ApiError).message}
                  </div>
                )}
                {learning && (
                  <div className="rounded bg-info-bg px-2 py-1.5 text-[11px] text-info">
                    <div>{learning.message}</div>
                    {learning.proposals.length > 0 && (
                      <ul className="mt-1 list-disc space-y-0.5 pl-4">
                        {learning.proposals.map((proposal) => (
                          <li key={proposal.id}>
                            [{proposal.category}] {proposal.rule}（{proposal.status}，置信度{" "}
                            {proposal.confidence}）
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                )}
              </div>
            )}
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <CardTitle>历史对比记录（{history.data?.length ?? 0}）</CardTitle>
        </CardHeader>
        <CardContent className="space-y-1.5">
          {history.data?.length ? (
            history.data.map((item) => (
              <div
                key={item.id}
                className="flex flex-wrap items-center gap-1.5 rounded-md border border-border px-3 py-2 text-[12px]"
              >
                <span className="font-medium">{item.topic}</span>
                <Badge tone={statusTone(item.status)}>{STATUS_LABELS[item.status] ?? item.status}</Badge>
                <Badge tone="muted">
                  {item.platform} / {item.article_type || "通用"}
                </Badge>
                <span className="text-[11px] text-muted">
                  {formatTime(item.created_at)} · {formatNumber(item.total_tokens)} tokens
                  {item.favorite_variant ? ` · 最喜欢 ${item.favorite_variant}` : ""}
                  {item.reference_closer ? ` · 最接近人工终稿 ${item.reference_closer}` : ""}
                </span>
                <Button
                  size="sm"
                  variant="ghost"
                  className="ml-auto"
                  onClick={() => {
                    setLearning(null);
                    setCurrentId(item.id);
                  }}
                >
                  查看对比
                </Button>
              </div>
            ))
          ) : (
            <EmptyState
              title="还没有 A/B/C 对比记录"
              hint="粘贴同一份素材，选择是否提供人工终稿，开始三种模式的并排对比"
            />
          )}
        </CardContent>
      </Card>
    </div>
  );
}
