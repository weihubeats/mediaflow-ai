import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  CheckCircle2,
  Clock,
  FlaskConical,
  FolderKanban,
  GitCompare,
  Play,
  RefreshCw,
  Sparkles,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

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
import {
  WordModeField,
  type WordMode,
  type WordModeValue,
  wordModePayload,
  describeWordBudget,
} from "@/components/generation/WordModeField";
import { api, ApiError } from "@/lib/api";
import type { GenerationJob } from "@/lib/types";
import { cn, formatTime, truncate } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

const PLATFORM_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "wechat", label: "微信公众号" },
  { value: "zhihu", label: "知乎专栏" },
  { value: "x", label: "X / Twitter（推文串）" },
  { value: "markdown_blog", label: "Markdown 博客" },
  { value: "generic", label: "通用 Markdown" },
  { value: "local_markdown", label: "本地 Markdown" },
];

const REQUIREMENT_CHIPS = [
  "面向一线后端工程师，开头直接给结论",
  "突出架构设计取舍与真实性能数据",
  "多用短句，少用连接词，配代码示例",
  "客观克制，指出适用边界与局限性",
];

const JOB_TONE: Record<string, "success" | "danger" | "warning" | "muted" | "info"> = {
  SUCCEEDED: "success",
  FAILED: "danger",
  RUNNING: "warning",
  PENDING: "info",
  CANCELLED: "muted",
};

export function StudioPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [searchParams] = useSearchParams();
  const pushToast = useUiStore((s) => s.pushToast);
  const setLastActiveRunId = useUiStore((s) => s.setLastActiveRunId);

  const initialSourceId = searchParams.get("source_id");

  const catalog = useQuery({
    queryKey: ["generation", "catalog"],
    queryFn: api.generationCatalog,
    staleTime: 60_000,
  });
  const sources = useQuery({
    queryKey: ["sources", { studio: true, limit: 100 }],
    queryFn: () => api.listSources({ limit: 100 }),
    refetchInterval: 5000,
  });
  const jobs = useQuery({
    queryKey: ["generation-jobs", { studio: true }],
    queryFn: () => api.listGenerationJobs({ limit: 20 }),
    refetchInterval: 4000,
  });
  const templates = useQuery({
    queryKey: ["creation-templates"],
    queryFn: api.listCreationTemplates,
    staleTime: 60_000,
  });

  const [articleType, setArticleType] = useState("");
  const [platform, setPlatform] = useState("wechat");
  const [targetWords, setTargetWords] = useState(1500);
  const [targetWordsTouched, setTargetWordsTouched] = useState(false);
  // 文章形态：轻量推荐（短、钩子+数字+步骤）与深度评估（证据链长文）
  const [writingProfile, setWritingProfile] = useState<"quick_take" | "deep_review">("quick_take");
  const [writingProfileTouched, setWritingProfileTouched] = useState(false);
  // 统一字数策略：默认自由写作，只有显式选择时才向生成链路传约束
  const [wordMode, setWordMode] = useState<WordMode>("free");
  const [wordMin, setWordMin] = useState(1000);
  const [wordMax, setWordMax] = useState(2000);
  const [targetAudience, setTargetAudience] = useState("");
  const [contentGoal, setContentGoal] = useState("");
  const [tone, setTone] = useState("");
  const [customInstruction, setCustomInstruction] = useState("");
  const [selectedSourceIds, setSelectedSourceIds] = useState<string[]>([]);
  const [manualTitle, setManualTitle] = useState("");
  const [manualText, setManualText] = useState("");
  const [authorEnabled, setAuthorEnabled] = useState(true);
  const [templateId, setTemplateId] = useState("");

  // 目录就绪后确定默认文章类型与默认字数（用户已手动改过则不覆盖）
  useEffect(() => {
    const data = catalog.data;
    if (!data) return;
    const types = data.article_types ?? [];
    setArticleType((prev) => {
      if (prev) return prev;
      return data.default_article_type || types[0]?.key || "";
    });
    if (!targetWordsTouched) {
      const def = types.find((item) => item.key === (articleType || data.default_article_type));
      if (def) setTargetWords(def.recommended_words);
    }
  }, [catalog.data, articleType, targetWordsTouched]);

  // 从素材中心 ?source_id= 一键带入
  useEffect(() => {
    if (!initialSourceId) return;
    setSelectedSourceIds((prev) =>
      prev.includes(initialSourceId) ? prev : [...prev, initialSourceId],
    );
  }, [initialSourceId]);

  const fetchedSources = useMemo(
    () =>
      (sources.data?.items ?? []).filter(
        (s) => s.fetch_status === "FETCHED" || s.fetch_status === "MANUAL_REQUIRED",
      ),
    [sources.data],
  );

  const currentArticleType = (catalog.data?.article_types ?? []).find(
    (item) => item.key === articleType,
  );
  const hasManual = manualText.trim().length >= 15;
  const canStart = selectedSourceIds.length > 0 || hasManual;

  const applyTemplate = (nextId: string) => {
    setTemplateId(nextId);
    if (!nextId) return;
    const template = (templates.data?.items ?? []).find((item) => item.id === nextId);
    if (!template) return;
    const cfg = template.config as Record<string, unknown>;
    if (typeof cfg.article_type === "string") setArticleType(cfg.article_type);
    if (cfg.writing_profile === "quick_take" || cfg.writing_profile === "deep_review") {
      setWritingProfile(cfg.writing_profile);
      setWritingProfileTouched(true);
    }
    if (typeof cfg.platform === "string") setPlatform(cfg.platform);
    if (cfg.target_words !== undefined) {
      setTargetWordsTouched(true);
      setTargetWords(Number(cfg.target_words) || 1500);
    }
    if (typeof cfg.word_mode === "string" && cfg.word_mode) {
      setWordMode(cfg.word_mode as WordMode);
    }
    if (cfg.word_min !== undefined) setWordMin(Number(cfg.word_min) || 0);
    if (cfg.word_max !== undefined) setWordMax(Number(cfg.word_max) || 0);
    if (typeof cfg.target_audience === "string") setTargetAudience(cfg.target_audience);
    if (typeof cfg.content_goal === "string") setContentGoal(cfg.content_goal);
    if (typeof cfg.tone === "string") setTone(cfg.tone);
    if (typeof cfg.custom_instruction === "string") {
      setCustomInstruction(cfg.custom_instruction);
    }
    const profile = cfg.author_profile as Record<string, unknown> | undefined;
    if (profile && profile.enabled !== undefined) {
      setAuthorEnabled(Boolean(profile.enabled));
    }
  };

  const createJob = useMutation({
    mutationFn: () =>
      api.createGenerationJob({
        article_type: articleType || undefined,
        platform,
        writing_profile: writingProfile,
        target_audience: targetAudience.trim() || undefined,
        content_goal: contentGoal.trim() || undefined,
        ...wordModePayload({
          mode: wordMode,
          target: targetWords,
          min: wordMin,
          max: wordMax,
        }),
        tone: tone.trim() || undefined,
        author_profile: { enabled: authorEnabled },
        custom_instruction: customInstruction.trim() || undefined,
        source_ids: selectedSourceIds,
        manual_title: hasManual ? manualTitle.trim() || undefined : undefined,
        manual_text: hasManual ? manualText.trim() : undefined,
        template_id: templateId || undefined,
      }),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ["generation-jobs"] });
      setLastActiveRunId(res.job.id);
      pushToast({
        tone: "success",
        title: "生成任务已创建",
        description: "进入任务详情页实时查看 15 个阶段的状态与产物",
      });
      navigate(`/studio/runs/${res.job.id}`);
    },
    onError: (err) =>
      pushToast({
        tone: "danger",
        title: "创建生成任务失败",
        description: (err as ApiError).message,
      }),
  });

  const toggleSource = (id: string) => {
    setSelectedSourceIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id],
    );
  };

  return (
    <div className="mx-auto max-w-6xl space-y-5 p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-foreground">创作中心</h1>
          <p className="mt-0.5 text-xs text-muted">
            文章类型决定写什么与结构 · 语气与作者档案决定表达 · 平台规则决定排版 ·
            证据决定哪些能当事实 · 质量门禁决定能否发布
          </p>
        </div>
        <div className="flex items-center gap-2">
          {jobs.data?.items[0] && (
            <Button
              variant="outline"
              size="sm"
              onClick={() => navigate(`/studio/runs/${jobs.data!.items[0].id}`)}
            >
              <ArrowRight size={13} /> 打开最近生成任务
            </Button>
          )}
          <Link to="/studio/compare">
            <Button variant="outline" size="sm">
              <GitCompare size={13} /> Run 对比
            </Button>
          </Link>
          <Link to="/studio/experiments">
            <Button variant="outline" size="sm">
              <FlaskConical size={13} /> A/B 实验
            </Button>
          </Link>
          <Link to="/sources">
            <Button variant="outline" size="sm">
              <FolderKanban size={13} /> 素材中心
            </Button>
          </Link>
        </div>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>新建生成任务</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="max-w-sm">
            <label className="mb-1 block text-xs font-medium text-muted">创作模板</label>
            <Select
              value={templateId}
              onChange={(e) => applyTemplate(e.target.value)}
              aria-label="创作模板"
            >
              <option value="">不使用模板（手动配置）</option>
              {(templates.data?.items ?? []).filter((item) => item.builtin).length ? (
                <optgroup label="内置模板">
                  {(templates.data?.items ?? [])
                    .filter((item) => item.builtin)
                    .map((item) => (
                      <option key={item.id} value={item.id}>
                        {item.name}
                      </option>
                    ))}
                </optgroup>
              ) : null}
              {(templates.data?.items ?? []).filter((item) => !item.builtin).length ? (
                <optgroup label="我的模板">
                  {(templates.data?.items ?? [])
                    .filter((item) => !item.builtin)
                    .map((item) => (
                      <option key={item.id} value={item.id}>
                        {item.name}
                      </option>
                    ))}
                </optgroup>
              ) : null}
            </Select>
            {templateId ? (
              <p className="mt-1 text-[11px] leading-relaxed text-muted">
                {(templates.data?.items ?? []).find((item) => item.id === templateId)?.description}
              </p>
            ) : null}
          </div>

          {/* 创作配置：文章类型 / 平台 / 字数 / 读者 / 发布目的 / 语气 */}
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
            <div>
              <label className="mb-1 block text-xs font-medium text-muted">文章类型</label>
              <Select
                value={articleType}
                onChange={(e) => {
                  const next = e.target.value;
                  setArticleType(next);
                  if (!targetWordsTouched) {
                    const def = catalog.data?.article_types.find((item) => item.key === next);
                    if (def) setTargetWords(def.recommended_words);
                  }
                  if (!writingProfileTouched) {
                    setWritingProfile(
                      next === "project_recommendation" || next === "product_experience"
                        ? "quick_take"
                        : "deep_review",
                    );
                  }
                }}
                aria-label="文章类型"
              >
                {(catalog.data?.article_types ?? []).map((item) => (
                  <option key={item.key} value={item.key}>
                    {item.label}
                  </option>
                ))}
              </Select>
              {currentArticleType ? (
                <p className="mt-1 text-[11px] leading-relaxed text-muted">
                  {currentArticleType.writing_goal}
                </p>
              ) : null}
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-muted">文章形态</label>
              <Select
                value={writingProfile}
                onChange={(e) => {
                  setWritingProfile(e.target.value as "quick_take" | "deep_review");
                  setWritingProfileTouched(true);
                }}
                aria-label="文章形态"
              >
                <option value="quick_take">轻量推荐（钩子+数字+步骤，字数按你的设置）</option>
                <option value="deep_review">深度评估（证据链长文，字数按你的设置）</option>
              </Select>
              <p className="mt-1 text-[11px] leading-relaxed text-muted">
                {writingProfile === "quick_take"
                  ? "4-7 节结构，要求一组可核对数字与 2-3 步上手路径；字数按你的设置，不设就不限。"
                  : "按章节展开证据与代价分析，保留来源限定与推断标注；字数同样按你的设置。"}
              </p>
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-muted">目标平台</label>
              <Select
                value={platform}
                onChange={(e) => setPlatform(e.target.value)}
                aria-label="目标平台"
              >
                {PLATFORM_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </Select>
              {platform === "x" ? (
                <p className="mt-1 text-[11px] leading-relaxed text-muted">
                  X API 当前不支持长文发布：X / Twitter 目标生成的内容适合拆分为推文串，请在发布中心使用推文串工具发布。
                </p>
              ) : null}
            </div>

            <WordModeField
              value={{ mode: wordMode, target: targetWords, min: wordMin, max: wordMax }}
              platform={platform}
              onChange={(next: WordModeValue) => {
                setWordMode(next.mode);
                setTargetWords(next.target);
                setWordMin(next.min);
                setWordMax(next.max);
                setTargetWordsTouched(true);
              }}
            />

            <div>
              <label className="mb-1 block text-xs font-medium text-muted">目标读者</label>
              <Input
                placeholder="例如：一线后端工程师 / 独立开发者"
                value={targetAudience}
                onChange={(e) => setTargetAudience(e.target.value)}
                aria-label="目标读者"
              />
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-muted">发布目的</label>
              <Input
                placeholder="例如：帮读者判断是否值得尝试，并愿意按步骤体验"
                value={contentGoal}
                onChange={(e) => setContentGoal(e.target.value)}
                aria-label="发布目的"
              />
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-muted">语气</label>
              <Input
                placeholder="例如：专业克制 / 轻松口语 / 面向团队决策者"
                value={tone}
                onChange={(e) => setTone(e.target.value)}
                aria-label="语气"
              />
            </div>
          </div>

          {/* 创作要求 */}
          <div>
            <div className="mb-1 flex flex-wrap items-center justify-between gap-1">
              <label className="text-xs font-medium text-muted">创作要求（custom_instruction）</label>
              <div className="flex flex-wrap gap-1">
                {REQUIREMENT_CHIPS.map((chip) => (
                  <button
                    key={chip}
                    type="button"
                    onClick={() =>
                      setCustomInstruction((prev) => (prev ? `${prev}；${chip}` : chip))
                    }
                    className="cursor-pointer rounded-full bg-muted-bg px-2 py-0.5 text-[10.5px] text-muted hover:bg-primary/10 hover:text-primary"
                  >
                    + {chip}
                  </button>
                ))}
              </div>
            </div>
            <Textarea
              className="min-h-16"
              placeholder="切入角度、重点关注的数据、避免的写法…"
              value={customInstruction}
              onChange={(e) => setCustomInstruction(e.target.value)}
              aria-label="创作要求"
            />
          </div>

          {/* 素材选择 */}
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            <div className="rounded-lg border border-border p-3">
              <div className="mb-2 flex items-center justify-between">
                <div className="text-xs font-semibold text-foreground">
                  选择已采集素材（{selectedSourceIds.length}）
                </div>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => sources.refetch()}
                  disabled={sources.isFetching}
                >
                  <RefreshCw size={12} className={sources.isFetching ? "animate-spin" : ""} />
                  刷新
                </Button>
              </div>
              {sources.isLoading ? (
                <div className="flex items-center gap-2 py-4 text-xs text-muted">
                  <Spinner /> 加载素材中…
                </div>
              ) : fetchedSources.length === 0 ? (
                <div className="py-4 text-center text-xs text-muted">
                  暂无就绪素材，去
                  <Link to="/sources" className="mx-1 text-primary hover:underline">
                    素材中心
                  </Link>
                  采集，或在右侧粘贴手动素材
                </div>
              ) : (
                <div className="max-h-44 space-y-1 overflow-auto pr-1">
                  {fetchedSources.map((src) => {
                    const checked = selectedSourceIds.includes(src.id);
                    return (
                      <label
                        key={src.id}
                        className={cn(
                          "flex cursor-pointer items-start gap-2 rounded-md border p-2 text-xs transition-colors",
                          checked
                            ? "border-primary/50 bg-primary/[0.04]"
                            : "border-transparent hover:bg-muted-bg/60",
                        )}
                      >
                        <Checkbox
                          className="mt-0.5"
                          checked={checked}
                          onChange={() => toggleSource(src.id)}
                        />
                        <span className="min-w-0 flex-1">
                          <span className="block truncate font-medium text-foreground">
                            {src.title || src.url || src.id}
                          </span>
                          <span className="mt-0.5 flex items-center gap-1.5 text-[11px] text-muted">
                            <Badge tone="muted">{src.source_type}</Badge>
                            <Badge tone={src.fetch_status === "FETCHED" ? "success" : "warning"}>
                              {src.fetch_status}
                            </Badge>
                            <span className="truncate">{truncate(src.url || "", 48)}</span>
                          </span>
                        </span>
                      </label>
                    );
                  })}
                </div>
              )}
            </div>

            <div className="rounded-lg border border-border p-3">
              <div className="mb-2 text-xs font-semibold text-foreground">
                手动粘贴素材（至少 15 字）
              </div>
              <Input
                placeholder="素材标题（可选）"
                value={manualTitle}
                onChange={(e) => setManualTitle(e.target.value)}
                aria-label="手动素材标题"
              />
              <Textarea
                className="mt-2 min-h-28"
                placeholder="粘贴参考文章正文或原始资料…"
                value={manualText}
                onChange={(e) => setManualText(e.target.value)}
                aria-label="手动素材正文"
              />
              <div className="mt-1 text-right text-[11px] text-muted">
                {manualText.trim().length} 字
              </div>
            </div>
          </div>

          {/* 作者档案开关 */}
          <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
            <label className="flex cursor-pointer items-start gap-2.5 rounded-lg border border-border bg-muted-bg/25 p-3">
              <Checkbox
                className="mt-0.5"
                checked={authorEnabled}
                onChange={(e) => setAuthorEnabled(e.target.checked)}
              />
              <div>
                <div className="text-[12.5px] font-semibold text-foreground">注入作者档案</div>
                <div className="mt-0.5 text-[11px] text-muted">
                  在设置 → 作者档案中维护的表达习惯将进入写作与修订阶段；文章类型不决定表达风格
                </div>
              </div>
            </label>
            <div className="flex items-start gap-2.5 rounded-lg border border-border bg-muted-bg/25 p-3 text-[11px] text-muted">
              平台排版规则会按目标平台自动应用，并与文章类型的内容结构解耦。
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border pt-3">
            <div className="text-xs text-muted">
              {canStart ? (
                <span className="inline-flex items-center gap-1 text-success">
                  <CheckCircle2 size={13} />
                  素材已就绪（{selectedSourceIds.length} 个采集素材
                  {hasManual ? " + 手动素材" : ""}）
                </span>
              ) : (
                <span>请先选择至少 1 个已采集素材，或填写 ≥ 15 字的手动素材</span>
              )}
            </div>
            <Button
              size="lg"
              disabled={!canStart || createJob.isPending}
              onClick={() => createJob.mutate()}
            >
              {createJob.isPending ? (
                <Spinner className="h-4 w-4 border-white border-t-transparent" />
              ) : (
                <Play size={15} />
              )}
              创建生成任务
            </Button>
          </div>
        </CardContent>
      </Card>

      {/* 最近生成任务 */}
      <Card>
        <CardHeader className="flex items-center justify-between">
          <CardTitle className="flex items-center gap-1.5">
            <Clock size={14} className="text-primary" />
            最近生成任务
          </CardTitle>
          <Link to="/tasks" className="text-xs text-primary hover:underline">
            底层队列监控 →
          </Link>
        </CardHeader>
        <CardContent className="p-0">
          {jobs.data?.items.length ? (
            <div className="divide-y divide-border">
              {jobs.data.items.map((job: GenerationJob) => (
                <Link
                  key={job.id}
                  to={`/studio/runs/${job.id}`}
                  className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-xs transition-colors hover:bg-muted-bg/60"
                >
                  <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
                    <Badge tone={JOB_TONE[job.status] ?? "muted"}>{job.status}</Badge>
                    <Badge tone="muted">{job.article_type}</Badge>
                    <Badge tone="muted">{job.platform}</Badge>
                    <span className="truncate font-medium text-foreground">
                      {job.custom_instruction ||
                        describeWordBudget(job.config, job.target_words, job.platform)}
                    </span>
                    {job.status === "RUNNING" && job.current_stage && (
                      <span className="inline-flex items-center gap-1 text-primary">
                        <Sparkles size={11} /> {job.current_stage}
                      </span>
                    )}
                  </div>
                  <div className="flex shrink-0 items-center gap-3 text-muted">
                    <span>{describeWordBudget(job.config, job.target_words, job.platform)}</span>
                    <span>{formatTime(job.created_at)}</span>
                    <span className="inline-flex items-center gap-0.5 font-medium text-primary">
                      查看详情 <ArrowRight size={12} />
                    </span>
                  </div>
                </Link>
              ))}
            </div>
          ) : (
            <EmptyState
              title="还没有生成任务"
              hint="选择素材并填写创作要求后点击「创建生成任务」"
            />
          )}
        </CardContent>
      </Card>

      {/* 16 阶段说明 */}
      <Card>
        <CardHeader>
          <CardTitle>16 阶段生成管线</CardTitle>
        </CardHeader>
        <CardContent>
          {catalog.isLoading ? (
            <div className="flex items-center gap-2 text-xs text-muted">
              <Spinner /> 加载阶段目录…
            </div>
          ) : (
            <ol className="grid grid-cols-1 gap-2 md:grid-cols-2 lg:grid-cols-3">
              {(catalog.data?.stages ?? []).map((stage, index) => (
                <li
                  key={stage.key}
                  className="rounded-lg border border-border bg-muted-bg/20 p-2.5 text-xs"
                >
                  <div className="flex items-center gap-1.5">
                    <span className="inline-flex h-4 w-4 items-center justify-center rounded-full bg-primary/10 text-[10px] font-semibold text-primary">
                      {index + 1}
                    </span>
                    <span className="font-semibold text-foreground">{stage.label}</span>
                    <span className="ml-auto font-mono text-[10px] text-muted">{stage.key}</span>
                  </div>
                  <div className="mt-1 flex flex-wrap items-center gap-1 text-[10.5px] text-muted">
                    {stage.reads.length > 0 ? (
                      <span className="truncate">读取：{stage.reads.join(" / ")}</span>
                    ) : (
                      <span>读取：用户请求</span>
                    )}
                  </div>
                  <div className="mt-0.5 text-[10.5px] text-muted">
                    写入：<span className="font-mono">{stage.writes}</span>
                  </div>
                </li>
              ))}
            </ol>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
