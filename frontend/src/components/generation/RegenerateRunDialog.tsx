import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Info, Sparkles } from "lucide-react";
import { useDeferredValue, useEffect, useMemo, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Card";
import { Dialog } from "@/components/ui/Dialog";
import {
  WordModeField,
  describeWordBudget,
  resolveWordMode,
  wordModePayload,
  type WordMode,
} from "@/components/generation/WordModeField";
import { Checkbox, Input, Select, Textarea } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import type {
  AISettings,
  ArticleTypeCatalogItem,
  CreationTemplate,
  GenerationJobDetail,
  RegenerationPayload,
  RegenerationPreflight,
  RegenerationPreviewResponse,
} from "@/lib/types";
import { useUiStore } from "@/stores/ui";

const PLATFORM_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "wechat", label: "微信公众号" },
  { value: "zhihu", label: "知乎专栏" },
  { value: "x", label: "X / Twitter（推文串）" },
  { value: "wordpress", label: "WordPress" },
  { value: "markdown_blog", label: "Markdown 博客" },
  { value: "generic", label: "通用 Markdown" },
  { value: "local_markdown", label: "本地 Markdown" },
];

const DEFAULT_MAX_TOKENS = 8192;
const DEFAULT_TEMPERATURE = 0.4;

type Mode = "inherit" | "reconfigure";

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function asString(value: unknown, fallback = ""): string {
  if (value === null || value === undefined) return fallback;
  return String(value);
}

function asNumber(value: unknown, fallback: number): number {
  const num = Number(value);
  return Number.isFinite(num) && value !== "" && value !== null && value !== undefined
    ? num
    : fallback;
}

function summarizeDiffValue(key: string, value: unknown): string {
  if (value === null || value === undefined || value === "") return "未设置";
  if (key === "author_profile" && typeof value === "object" && !Array.isArray(value)) {
    const profile = value as Record<string, unknown>;
    if (profile.enabled === false) return "已关闭作者风格";
    const parts = [
      ["colloquial_level", "口语化"],
      ["paragraph_habit", "段落"],
      ["title_habit", "标题"],
      ["opinion_expression", "观点表达"],
      ["tone", "语气"],
    ]
      .map(([field, label]) => {
        const text = asString(profile[field]).trim();
        return text ? `${label}：${text}` : "";
      })
      .filter(Boolean);
    return parts.join("；") || "使用默认作者风格";
  }
  if (key === "source_ids" && Array.isArray(value)) return `${value.length} 个来源`;
  if (key === "manual_text") return `${asString(value).length} 字手动素材`;
  if (key === "target_words") return `${asString(value)} 字`;
  if (key === "platform") {
    return PLATFORM_OPTIONS.find((item) => item.value === value)?.label ?? asString(value);
  }
  if (key === "model_parameters" && typeof value === "object" && !Array.isArray(value)) {
    const entries = Object.entries(value as Record<string, unknown>);
    return entries.length ? entries.map(([k, v]) => `${k}=${String(v)}`).join("；") : "默认参数";
  }
  if (typeof value === "object") return JSON.stringify(value);
  return asString(value, "未设置");
}

function parseSourceIds(raw: string): string[] {
  return raw
    .split(/[,，\n]/)
    .map((item) => item.trim())
    .filter(Boolean);
}

function modelOptionsFromSettings(
  settings: Record<string, unknown> | undefined,
  currentModel: string,
  jobModel: string,
): string[] {
  const ai = asRecord(settings?.ai) as Partial<AISettings>;
  const providers = Array.isArray(ai.providers) ? ai.providers : [];
  const active =
    providers.find((item) => item.id === ai.active_provider_id) ?? providers[0] ?? undefined;
  const models = [
    ...(Array.isArray(active?.models) ? active.models : []),
    active?.model,
    jobModel,
    currentModel,
  ]
    .map((item) => asString(item).trim())
    .filter(Boolean);
  return Array.from(new Set(models));
}

export interface RegenerateRunDialogProps {
  open: boolean;
  onClose: () => void;
  job: GenerationJobDetail;
  articleTypes: ArticleTypeCatalogItem[];
  onCreated: (newJobId: string) => void;
}

/** 重新生产配置弹窗：按原配置（仅改 instruction）或重新配置创作任务，带配置差异与预检。 */
export function RegenerateRunDialog({
  open,
  onClose,
  job,
  articleTypes,
  onCreated,
}: RegenerateRunDialogProps) {
  const pushToast = useUiStore((s) => s.pushToast);
  const queryClient = useQueryClient();
  const [mode, setMode] = useState<Mode>("inherit");
  const [templateId, setTemplateId] = useState("");
  const [templateName, setTemplateName] = useState("");
  const [instruction, setInstruction] = useState("");
  const [articleType, setArticleType] = useState("");
  const [platform, setPlatform] = useState("wechat");
  const [targetWords, setTargetWords] = useState(1500);
  const [wordMode, setWordMode] = useState<WordMode>("free");
  const [wordMin, setWordMin] = useState(1000);
  const [wordMax, setWordMax] = useState(2000);
  const [targetAudience, setTargetAudience] = useState("");
  const [contentGoal, setContentGoal] = useState("");
  const [tone, setTone] = useState("");
  const [authorEnabled, setAuthorEnabled] = useState(true);
  const [authorTone, setAuthorTone] = useState("");
  const [authorColloquial, setAuthorColloquial] = useState("");
  const [authorParagraph, setAuthorParagraph] = useState("");
  const [authorTitleHabit, setAuthorTitleHabit] = useState("");
  const [authorOpinion, setAuthorOpinion] = useState("");
  const [model, setModel] = useState("");
  const [maxTokens, setMaxTokens] = useState(DEFAULT_MAX_TOKENS);
  const [temperature, setTemperature] = useState(DEFAULT_TEMPERATURE);
  const [disableThinking, setDisableThinking] = useState(false);
  const [sourceIdsText, setSourceIdsText] = useState("");
  const [manualText, setManualText] = useState("");
  const [manualTitle, setManualTitle] = useState("");
  const [interrupt, setInterrupt] = useState(false);

  const templatesQuery = useQuery({
    queryKey: ["creation-templates"],
    queryFn: api.listCreationTemplates,
    enabled: open,
    staleTime: 60_000,
  });

  const settingsQuery = useQuery({
    queryKey: ["settings"],
    queryFn: api.getSettings,
    enabled: open,
    staleTime: 60_000,
  });

  useEffect(() => {
    if (!open) return;
    const cfg = asRecord(job.config);
    const profile = {
      ...asRecord(job.style?.author_profile),
      ...asRecord(cfg.author_profile),
    };
    const params = asRecord(cfg.model_parameters);
    setMode("inherit");
    setTemplateId("");
    setTemplateName("");
    setInstruction(asString(job.custom_instruction ?? cfg.custom_instruction));
    setArticleType(asString(cfg.article_type, job.article_type || ""));
    setPlatform(asString(cfg.platform, job.platform || "wechat"));
    setTargetWords(asNumber(cfg.target_words, job.target_words || 1500));
    setWordMode(resolveWordMode(cfg));
    setWordMin(asNumber(cfg.word_min, 1000));
    setWordMax(asNumber(cfg.word_max, 2000));
    setTargetAudience(asString(cfg.target_audience, job.target_audience || ""));
    setContentGoal(asString(cfg.content_goal, job.content_goal || ""));
    setTone(asString(cfg.tone, job.tone || ""));
    setAuthorEnabled(
      profile.enabled === undefined ? true : Boolean(profile.enabled),
    );
    setAuthorTone(asString(profile.tone, job.tone || ""));
    setAuthorColloquial(asString(profile.colloquial_level));
    setAuthorParagraph(asString(profile.paragraph_habit));
    setAuthorTitleHabit(asString(profile.title_habit));
    setAuthorOpinion(asString(profile.opinion_expression));
    setModel(asString(cfg.model, ""));
    setMaxTokens(asNumber(params.max_tokens, DEFAULT_MAX_TOKENS));
    setTemperature(asNumber(params.temperature, DEFAULT_TEMPERATURE));
    setDisableThinking(Boolean(params.disable_thinking));
    const sourceIds = Array.isArray(cfg.source_ids)
      ? (cfg.source_ids as unknown[])
      : Array.isArray(job.source_ids)
        ? job.source_ids
        : [];
    setSourceIdsText(sourceIds.map((item) => asString(item)).filter(Boolean).join(", "));
    setManualText(asString(cfg.manual_text));
    setManualTitle(asString(cfg.manual_title));
    setInterrupt(false);
  }, [open, job]);

  const configuredModels = useMemo(
    () => modelOptionsFromSettings(settingsQuery.data, model, job.model),
    [settingsQuery.data, model, job.model],
  );

  const payload = useMemo<RegenerationPayload>(() => {
    if (mode === "inherit") {
      const cfg = asRecord(job.config);
      const next: RegenerationPayload = {
        mode: "inherit",
        custom_instruction: instruction,
        article_type: asString(cfg.article_type, job.article_type || ""),
        platform: asString(cfg.platform, job.platform || "wechat"),
        target_words: asNumber(cfg.target_words, job.target_words || 1500),
        word_mode: resolveWordMode(cfg),
        word_min: asNumber(cfg.word_min, 0) || undefined,
        word_max: asNumber(cfg.word_max, 0) || undefined,
        target_audience: asString(cfg.target_audience, job.target_audience || ""),
        content_goal: asString(cfg.content_goal, job.content_goal || ""),
        tone: asString(cfg.tone, job.tone || ""),
        source_ids: Array.isArray(cfg.source_ids)
          ? (cfg.source_ids as string[])
          : job.source_ids,
        interrupt: interrupt || undefined,
      };
      // 原配置存在的字段必须原样带回，避免后端按原配置模式判定为修改了配置
      if (cfg.author_profile !== undefined) next.author_profile = cfg.author_profile as never;
      if (cfg.model !== undefined) next.model = asString(cfg.model);
      if (cfg.model_parameters !== undefined) {
        next.model_parameters = cfg.model_parameters as never;
      }
      if (cfg.manual_text !== undefined) next.manual_text = asString(cfg.manual_text);
      if (cfg.manual_title !== undefined) next.manual_title = asString(cfg.manual_title);
      if (cfg.prompt_overrides !== undefined) {
        next.prompt_overrides = cfg.prompt_overrides as never;
      }
      return next;
    }
    return {
      mode: "reconfigure",
      template_id: templateId || undefined,
      custom_instruction: instruction,
      article_type: articleType,
      platform,
      target_audience: targetAudience,
      content_goal: contentGoal,
      ...wordModePayload({ mode: wordMode, target: targetWords, min: wordMin, max: wordMax }),
      tone,
      author_profile: {
        enabled: authorEnabled,
        tone: authorTone,
        colloquial_level: authorColloquial,
        paragraph_habit: authorParagraph,
        title_habit: authorTitleHabit,
        opinion_expression: authorOpinion,
      },
      model: model.trim(),
      model_parameters: {
        max_tokens: maxTokens,
        temperature,
        disable_thinking: disableThinking,
      },
      source_ids: parseSourceIds(sourceIdsText),
      manual_text: manualText,
      manual_title: manualTitle,
      interrupt: interrupt || undefined,
    };
  }, [
    mode,
    job,
    instruction,
    templateId,
    articleType,
    platform,
    targetAudience,
    contentGoal,
    targetWords,
    wordMode,
    wordMin,
    wordMax,
    tone,
    authorEnabled,
    authorTone,
    authorColloquial,
    authorParagraph,
    authorTitleHabit,
    authorOpinion,
    model,
    maxTokens,
    temperature,
    disableThinking,
    sourceIdsText,
    manualText,
    manualTitle,
    interrupt,
  ]);

  const payloadKey = useMemo(() => JSON.stringify(payload), [payload]);
  const deferredPayloadKey = useDeferredValue(payloadKey);
  const previewQuery = useQuery<RegenerationPreviewResponse>({
    queryKey: ["regeneration-preview", job.id, deferredPayloadKey],
    queryFn: ({ signal }) =>
      api.previewGenerationJobRegeneration(
        job.id,
        JSON.parse(deferredPayloadKey) as RegenerationPayload,
        { signal },
      ),
    enabled: open && Boolean(job.id),
    retry: false,
    staleTime: 500,
  });

  const mutation = useMutation({
    mutationFn: () => api.regenerateGenerationJob(job.id, payload),
    onSuccess: (res) => {
      pushToast({
        tone: "success",
        title: "已创建新的生成任务",
        description: "新任务将使用本次确认的创作配置，完成后写回同一篇文章的新版本",
      });
      onClose();
      if (res?.job?.id) onCreated(res.job.id);
    },
    onError: (err) =>
      pushToast({
        tone: "danger",
        title: "重新生产失败",
        description: (err as ApiError).message,
      }),
  });

  const saveTemplateMutation = useMutation({
    mutationFn: () => {
      const profile: Record<string, unknown> = { enabled: authorEnabled };
      if (authorTone.trim()) profile.tone = authorTone.trim();
      if (authorColloquial.trim()) profile.colloquial_level = authorColloquial.trim();
      if (authorParagraph.trim()) profile.paragraph_habit = authorParagraph.trim();
      if (authorTitleHabit.trim()) profile.title_habit = authorTitleHabit.trim();
      if (authorOpinion.trim()) profile.opinion_expression = authorOpinion.trim();
      const templateConfig: Record<string, unknown> = {
        article_type: articleType,
        platform,
        ...wordModePayload({ mode: wordMode, target: targetWords, min: wordMin, max: wordMax }),
        target_audience: targetAudience,
        content_goal: contentGoal,
        tone,
        author_profile: profile,
        custom_instruction: instruction,
        model_parameters: {
          max_tokens: maxTokens,
          temperature,
          disable_thinking: disableThinking,
        },
      };
      if (model.trim()) templateConfig.model = model.trim();
      return api.saveCreationTemplate({
        name: templateName.trim(),
        config: templateConfig,
      });
    },
    onSuccess: async (res) => {
      await queryClient.invalidateQueries({ queryKey: ["creation-templates"] });
      if (res?.template?.id) setTemplateId(res.template.id);
      setTemplateName("");
      pushToast({ tone: "success", title: "创作模板已保存" });
    },
    onError: (err) =>
      pushToast({
        tone: "danger",
        title: "模板保存失败",
        description: (err as ApiError).message,
      }),
  });

  const deleteTemplateMutation = useMutation({
    mutationFn: (id: string) => api.deleteCreationTemplate(id),
    onSuccess: async () => {
      const removed = templateId;
      setTemplateId("");
      await queryClient.invalidateQueries({ queryKey: ["creation-templates"] });
      pushToast({ tone: "success", title: "创作模板已删除", description: removed });
    },
    onError: (err) =>
      pushToast({
        tone: "danger",
        title: "模板删除失败",
        description: (err as ApiError).message,
      }),
  });

  const applyTemplate = (nextId: string) => {
    setTemplateId(nextId);
    if (!nextId) return;
    const template = (templatesQuery.data?.items ?? []).find((item) => item.id === nextId);
    if (!template) return;
    const cfg = asRecord(template.config);
    if (cfg.article_type !== undefined) setArticleType(asString(cfg.article_type));
    if (cfg.platform !== undefined) setPlatform(asString(cfg.platform));
    if (cfg.target_words !== undefined) setTargetWords(asNumber(cfg.target_words, targetWords));
    if (cfg.word_mode !== undefined) setWordMode(resolveWordMode(cfg));
    if (cfg.word_min !== undefined) setWordMin(asNumber(cfg.word_min, wordMin));
    if (cfg.word_max !== undefined) setWordMax(asNumber(cfg.word_max, wordMax));
    if (cfg.target_audience !== undefined) setTargetAudience(asString(cfg.target_audience));
    if (cfg.content_goal !== undefined) setContentGoal(asString(cfg.content_goal));
    if (cfg.tone !== undefined) setTone(asString(cfg.tone));
    if (cfg.custom_instruction !== undefined) setInstruction(asString(cfg.custom_instruction));
    if (cfg.model !== undefined) setModel(asString(cfg.model));
    const params = asRecord(cfg.model_parameters);
    if (params.max_tokens !== undefined) setMaxTokens(asNumber(params.max_tokens, maxTokens));
    if (params.temperature !== undefined) {
      setTemperature(asNumber(params.temperature, temperature));
    }
    if (params.disable_thinking !== undefined) {
      setDisableThinking(Boolean(params.disable_thinking));
    }
    const profile = asRecord(cfg.author_profile);
    if (profile.enabled !== undefined) setAuthorEnabled(Boolean(profile.enabled));
    if (profile.tone !== undefined) setAuthorTone(asString(profile.tone));
    if (profile.colloquial_level !== undefined) {
      setAuthorColloquial(asString(profile.colloquial_level));
    }
    if (profile.paragraph_habit !== undefined) {
      setAuthorParagraph(asString(profile.paragraph_habit));
    }
    if (profile.title_habit !== undefined) setAuthorTitleHabit(asString(profile.title_habit));
    if (profile.opinion_expression !== undefined) {
      setAuthorOpinion(asString(profile.opinion_expression));
    }
  };

  const preview = previewQuery.data;
  const preflight: RegenerationPreflight | undefined = preview?.preflight;
  const diff = preview?.diff;
  const templateList: CreationTemplate[] = templatesQuery.data?.items ?? [];
  const builtinTemplates = templateList.filter((item) => item.builtin);
  const customTemplates = templateList.filter((item) => !item.builtin);

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="重新生产（写回同一篇文章新版本）"
      width="min(1080px, 95vw)"
    >
      <div className="max-h-[82vh] space-y-4 overflow-y-auto pr-1 text-xs">
        <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
          <button
            type="button"
            role="radio"
            aria-checked={mode === "inherit"}
            className={`rounded-md border p-3 text-left transition-colors ${
              mode === "inherit"
                ? "border-primary bg-primary/5"
                : "border-border hover:bg-muted-bg/40"
            }`}
            onClick={() => setMode("inherit")}
          >
            <span className="flex items-center gap-1.5 font-semibold text-foreground">
              <CheckCircle2 size={14} /> 按原配置重新生成
            </span>
            <span className="mt-1 block text-[11px] leading-relaxed text-muted">
              完整复制原 Run 的文章类型、平台、字数、作者风格、模型与素材，只允许修改创作要求（instruction）。
            </span>
          </button>
          <button
            type="button"
            role="radio"
            aria-checked={mode === "reconfigure"}
            className={`rounded-md border p-3 text-left transition-colors ${
              mode === "reconfigure"
                ? "border-primary bg-primary/5"
                : "border-border hover:bg-muted-bg/40"
            }`}
            onClick={() => setMode("reconfigure")}
          >
            <span className="flex items-center gap-1.5 font-semibold text-foreground">
              <Sparkles size={14} /> 重新配置创作任务
            </span>
            <span className="mt-1 block text-[11px] leading-relaxed text-muted">
              重新选择文章类型、平台、字数、读者、内容目标、作者风格、模型参数与素材，提交前查看配置差异与预检。
            </span>
          </button>
        </div>

        {mode === "inherit" ? (
          <div className="space-y-3 rounded-md border border-border bg-muted-bg/20 p-3">
            <div className="grid grid-cols-2 gap-2 text-[11px] text-muted md:grid-cols-4">
              <div>文章类型：{articleTypes.find((item) => item.key === articleType)?.label ?? articleType}</div>
              <div>平台：{PLATFORM_OPTIONS.find((item) => item.value === platform)?.label ?? platform}</div>
              <div>
                字数：{describeWordBudget({ ...asRecord(job.config), word_mode: wordMode, word_min: wordMin, word_max: wordMax }, targetWords, platform)}
              </div>
              <div>作者风格：{authorEnabled ? "启用" : "未启用"}</div>
            </div>
            <div>
              <label className="mb-1 block font-medium text-muted">创作要求（instruction）</label>
              <Textarea
                className="min-h-24"
                value={instruction}
                onChange={(event) => setInstruction(event.target.value)}
                aria-label="重新生产创作要求"
                placeholder="只修改本次重新生成的创作要求，其余配置完全沿用原 Run"
              />
            </div>
          </div>
        ) : (
          <div className="space-y-4">
            <div className="rounded-md border border-border bg-muted-bg/20 p-3">
              <label className="mb-1 block font-medium text-muted">创作模板</label>
              <Select
                value={templateId}
                onChange={(event) => applyTemplate(event.target.value)}
                aria-label="创作模板"
              >
                <option value="">不使用模板（手动配置）</option>
                {builtinTemplates.length ? (
                  <optgroup label="内置模板">
                    {builtinTemplates.map((template) => (
                      <option key={template.id} value={template.id}>
                        {template.name}
                      </option>
                    ))}
                  </optgroup>
                ) : null}
                {customTemplates.length ? (
                  <optgroup label="我的模板">
                    {customTemplates.map((template) => (
                      <option key={template.id} value={template.id}>
                        {template.name}
                      </option>
                    ))}
                  </optgroup>
                ) : null}
              </Select>
              {templateId ? (
                <p className="mt-1 text-[11px] text-muted">
                  {templateList.find((item) => item.id === templateId)?.description}
                </p>
              ) : (
                <p className="mt-1 text-[11px] text-muted">
                  选择模板会带入文章类型、平台、字数、作者风格与额外指令，仍可继续微调。
                </p>
              )}
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <Input
                  className="max-w-56"
                  value={templateName}
                  onChange={(event) => setTemplateName(event.target.value)}
                  aria-label="模板名称"
                  placeholder="当前配置另存为模板名称"
                />
                <Button
                  variant="outline"
                  size="sm"
                  disabled={!templateName.trim() || saveTemplateMutation.isPending}
                  onClick={() => saveTemplateMutation.mutate()}
                >
                  {saveTemplateMutation.isPending ? "保存中…" : "保存当前配置为模板"}
                </Button>
                {templateId &&
                templateList.some((item) => item.id === templateId && !item.builtin) ? (
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={deleteTemplateMutation.isPending}
                    onClick={() => deleteTemplateMutation.mutate(templateId)}
                  >
                    删除模板
                  </Button>
                ) : null}
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
              <div>
                <label className="mb-1 block font-medium text-muted">文章类型</label>
                <Select
                  value={articleType}
                  onChange={(event) => setArticleType(event.target.value)}
                  aria-label="重新生产文章类型"
                >
                  {articleTypes.map((item) => (
                    <option key={item.key} value={item.key}>
                      {item.label}
                    </option>
                  ))}
                  {articleTypes.every((item) => item.key !== articleType) && articleType ? (
                    <option value={articleType}>{articleType}</option>
                  ) : null}
                </Select>
              </div>
              <div>
                <label className="mb-1 block font-medium text-muted">发布平台</label>
                <Select
                  value={platform}
                  onChange={(event) => setPlatform(event.target.value)}
                  aria-label="发布平台"
                >
                  {PLATFORM_OPTIONS.map((item) => (
                    <option key={item.value} value={item.value}>
                      {item.label}
                    </option>
                  ))}
                  {PLATFORM_OPTIONS.every((item) => item.value !== platform) ? (
                    <option value={platform}>{platform}</option>
                  ) : null}
                </Select>
              </div>
              <WordModeField
                value={{ mode: wordMode, target: targetWords, min: wordMin, max: wordMax }}
                platform={platform}
                onChange={(next) => {
                  setWordMode(next.mode);
                  setTargetWords(next.target);
                  setWordMin(next.min);
                  setWordMax(next.max);
                }}
              />
              <div>
                <label className="mb-1 block font-medium text-muted">目标读者</label>
                <Input
                  value={targetAudience}
                  onChange={(event) => setTargetAudience(event.target.value)}
                  aria-label="目标读者"
                  placeholder="例如：正在评估项目的一线开发者"
                />
              </div>
              <div>
                <label className="mb-1 block font-medium text-muted">内容目标</label>
                <Input
                  value={contentGoal}
                  onChange={(event) => setContentGoal(event.target.value)}
                  aria-label="内容目标"
                  placeholder="例如：给出明确的推荐结论"
                />
              </div>
              <div>
                <label className="mb-1 block font-medium text-muted">语气</label>
                <Input
                  value={tone}
                  onChange={(event) => setTone(event.target.value)}
                  aria-label="语气"
                  placeholder="例如：专业克制 / 自然口语"
                />
              </div>
            </div>

            <div className="rounded-md border border-border p-3">
              <div className="mb-2 flex items-center justify-between">
                <span className="font-medium text-muted">作者风格</span>
                <label className="flex cursor-pointer items-center gap-2">
                  <Checkbox
                    checked={authorEnabled}
                    onChange={(event) => setAuthorEnabled(event.target.checked)}
                    aria-label="启用作者风格"
                  />
                  <span>启用作者风格</span>
                </label>
              </div>
              <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
                <div>
                  <label className="mb-1 block font-medium text-muted">作者语气</label>
                  <Input
                    value={authorTone}
                    onChange={(event) => setAuthorTone(event.target.value)}
                    aria-label="作者语气"
                  />
                </div>
                <div>
                  <label className="mb-1 block font-medium text-muted">口语化程度</label>
                  <Input
                    value={authorColloquial}
                    onChange={(event) => setAuthorColloquial(event.target.value)}
                    aria-label="口语化程度"
                  />
                </div>
                <div>
                  <label className="mb-1 block font-medium text-muted">段落习惯</label>
                  <Input
                    value={authorParagraph}
                    onChange={(event) => setAuthorParagraph(event.target.value)}
                    aria-label="段落习惯"
                  />
                </div>
                <div>
                  <label className="mb-1 block font-medium text-muted">标题习惯</label>
                  <Input
                    value={authorTitleHabit}
                    onChange={(event) => setAuthorTitleHabit(event.target.value)}
                    aria-label="标题习惯"
                  />
                </div>
                <div className="md:col-span-2">
                  <label className="mb-1 block font-medium text-muted">观点表达</label>
                  <Input
                    value={authorOpinion}
                    onChange={(event) => setAuthorOpinion(event.target.value)}
                    aria-label="观点表达"
                  />
                </div>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 rounded-md border border-border p-3 md:grid-cols-3">
              <div>
                <label className="mb-1 block font-medium text-muted">生成模型</label>
                <Select
                  value={model}
                  onChange={(event) => setModel(event.target.value)}
                  aria-label="生成模型"
                >
                  <option value="">使用当前设置默认模型</option>
                  {configuredModels.map((item) => (
                    <option key={item} value={item}>
                      {item}
                    </option>
                  ))}
                  {model && !configuredModels.includes(model) ? (
                    <option value={model}>{model}</option>
                  ) : null}
                </Select>
              </div>
              <div>
                <label className="mb-1 block font-medium text-muted">最大 Token</label>
                <Input
                  type="number"
                  min={1}
                  max={32768}
                  value={maxTokens}
                  onChange={(event) => setMaxTokens(Number(event.target.value) || 0)}
                  aria-label="最大 Token"
                />
              </div>
              <div>
                <label className="mb-1 block font-medium text-muted">Temperature</label>
                <Input
                  type="number"
                  min={0}
                  max={2}
                  step={0.1}
                  value={temperature}
                  onChange={(event) => setTemperature(Number(event.target.value) || 0)}
                  aria-label="Temperature"
                />
              </div>
              <label className="flex cursor-pointer items-center gap-2 md:col-span-3">
                <Checkbox
                  checked={disableThinking}
                  onChange={(event) => setDisableThinking(event.target.checked)}
                  aria-label="禁用思考"
                />
                <span>禁用思考（disable_thinking）</span>
              </label>
            </div>

            <div className="rounded-md border border-border p-3">
              <div className="mb-2 font-medium text-muted">素材</div>
              <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
                <div>
                  <label className="mb-1 block font-medium text-muted">素材来源 ID</label>
                  <Input
                    value={sourceIdsText}
                    onChange={(event) => setSourceIdsText(event.target.value)}
                    aria-label="素材来源 ID"
                    placeholder="多个来源用逗号分隔"
                  />
                </div>
                <div className="md:col-span-2">
                  <label className="mb-1 block font-medium text-muted">素材标题</label>
                  <Input
                    value={manualTitle}
                    onChange={(event) => setManualTitle(event.target.value)}
                    aria-label="素材标题"
                  />
                </div>
                <div className="md:col-span-3">
                  <label className="mb-1 block font-medium text-muted">手动素材文本</label>
                  <Textarea
                    className="min-h-20"
                    value={manualText}
                    onChange={(event) => setManualText(event.target.value)}
                    aria-label="手动素材文本"
                    placeholder="可粘贴项目说明、文档或数据；留空则沿用原素材或已选来源"
                  />
                </div>
              </div>
            </div>

            <div>
              <label className="mb-1 block font-medium text-muted">额外创作指令</label>
              <Textarea
                className="min-h-20"
                value={instruction}
                onChange={(event) => setInstruction(event.target.value)}
                aria-label="重新生产创作要求"
                placeholder="例如：用场景化开头，给出明确的推荐结论"
              />
            </div>
          </div>
        )}

        <div className="rounded-md border border-border p-3">
          <div className="mb-2 flex items-center gap-2">
            <span className="font-semibold text-foreground">配置差异</span>
            {diff?.structure_changed || diff?.style_changed ? (
              <Badge tone="warning">将改变文章结构 / 表达</Badge>
            ) : diff?.is_simple_polish ? (
              <Badge tone="muted">仅调整创作要求</Badge>
            ) : null}
          </div>
          {previewQuery.isLoading ? (
            <p className="text-[11px] text-muted">正在计算配置差异与预检…</p>
          ) : previewQuery.isError ? (
            <p className="flex items-start gap-1.5 text-[11px] text-muted">
              <Info size={13} className="mt-0.5 shrink-0" />
              预检暂不可用（不影响提交，后端会在创建任务前再次校验并返回差异）。
            </p>
          ) : diff ? (
            <div className="space-y-2">
              <p
                className={`rounded-md border px-2.5 py-2 text-[11px] ${
                  !diff.is_simple_polish || diff.structure_changed
                    ? "border-warning/40 bg-warning-bg/40 text-warning"
                    : "border-border bg-muted-bg/30 text-muted"
                }`}
              >
                {diff.message}
              </p>
              {diff.changed_fields.length ? (
                <div className="space-y-1.5">
                  {diff.changed_fields.map((field) => (
                    <div
                      key={field.key}
                      className="grid grid-cols-1 gap-1 rounded border border-border px-2.5 py-2 md:grid-cols-[6rem_1fr_1fr]"
                    >
                      <span className="font-medium text-foreground">{field.label}</span>
                      <span className="text-danger">
                        {field.old_summary || summarizeDiffValue(field.key, field.old)}
                      </span>
                      <span className="text-success">
                        {field.new_summary || summarizeDiffValue(field.key, field.new)}
                      </span>
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          ) : (
            <p className="text-[11px] text-muted">暂无配置差异信息</p>
          )}
        </div>

        {preflight ? (
          <div className="rounded-md border border-border p-3">
            <div className="mb-2 flex items-center gap-2">
              <span className="font-semibold text-foreground">提交前预检</span>
              {preflight.ok ? (
                <Badge tone="success">通过</Badge>
              ) : (
                <Badge tone="warning">有提醒</Badge>
              )}
            </div>
            {preflight.warnings.length ? (
              <div className="space-y-1.5">
                {preflight.warnings.map((warning, index) => (
                  <div
                    key={`${warning.key}-${index}`}
                    className="flex items-start gap-2 rounded border border-warning/30 bg-warning-bg/30 px-2.5 py-2"
                  >
                    <AlertTriangle size={13} className="mt-0.5 shrink-0 text-warning" />
                    <div>
                      <div className="font-medium text-foreground">
                        {warning.label ? `${warning.label}：` : ""}
                        {warning.message}
                      </div>
                      {warning.suggestion ? (
                        <div className="mt-0.5 text-[11px] text-muted">
                          建议：{warning.suggestion}
                        </div>
                      ) : null}
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="flex items-center gap-1.5 text-[11px] text-success">
                <CheckCircle2 size={13} /> 未发现需要提醒的问题
              </div>
            )}
            {preflight.suggestions.length ? (
              <ul className="mt-2 list-disc space-y-0.5 pl-4 text-[11px] text-muted">
                {preflight.suggestions.map((suggestion, index) => (
                  <li key={index}>{suggestion}</li>
                ))}
              </ul>
            ) : null}
            <p className="mt-2 text-[11px] text-muted">
              预检只提供警告与建议，不会静默修改你的配置。
            </p>
          </div>
        ) : null}

        <label className="flex cursor-pointer items-start gap-2 rounded-md border border-border p-2">
          <Checkbox
            className="mt-0.5"
            checked={interrupt}
            onChange={(event) => setInterrupt(event.target.checked)}
          />
          <span>
            <span className="block font-medium text-foreground">若当前任务仍在运行则先中断</span>
            <span className="text-[11px] text-muted">不勾选时，任务进行中会拒绝重新生产</span>
          </span>
        </label>

        <div className="flex justify-end gap-2 pt-1">
          <Button variant="outline" size="sm" onClick={onClose}>
            取消
          </Button>
          <Button
            size="sm"
            disabled={mutation.isPending}
            onClick={() => mutation.mutate()}
          >
            {mutation.isPending ? "提交中…" : "开始重新生产"}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
