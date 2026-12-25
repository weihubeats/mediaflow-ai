import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  FileText,
  FlaskConical,
  FolderKanban,
  GitCompare,
  Info,
  Layers,
  Play,
  RefreshCw,
  RotateCcw,
  Search,
  Sparkles,
  X,
} from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";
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

const MANUAL_MIN_CHARS = 15;

function FormSection({
  step,
  title,
  hint,
  children,
}: {
  step: number;
  title: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <section className="space-y-3">
      <div className="flex items-center gap-2">
        <span className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-primary/10 text-[11px] font-semibold text-primary">
          {step}
        </span>
        <h2 className="text-[13px] font-semibold text-foreground">{title}</h2>
        {hint ? <span className="text-[11px] text-muted">{hint}</span> : null}
      </div>
      {children}
    </section>
  );
}

function FieldHelp({ children }: { children?: ReactNode }) {
  return (
    <p className="mt-1 min-h-4 text-[11px] leading-4 text-muted">
      {children ?? "\u00A0"}
    </p>
  );
}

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
  const [sourceQuery, setSourceQuery] = useState("");
  const [sourceTab, setSourceTab] = useState<"all" | "selected">("all");
  const [manualTitle, setManualTitle] = useState("");
  const [manualText, setManualText] = useState("");
  const [authorEnabled, setAuthorEnabled] = useState(true);
  const [templateId, setTemplateId] = useState("");
  const [pipelineExpanded, setPipelineExpanded] = useState(false);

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

  const visibleSources = useMemo(() => {
    const q = sourceQuery.trim().toLowerCase();
    return fetchedSources.filter((src) => {
      if (sourceTab === "selected" && !selectedSourceIds.includes(src.id)) return false;
      if (!q) return true;
      return (
        (src.title || "").toLowerCase().includes(q) ||
        (src.url || "").toLowerCase().includes(q) ||
        src.source_type.toLowerCase().includes(q)
      );
    });
  }, [fetchedSources, sourceQuery, sourceTab, selectedSourceIds]);

  const currentArticleType = (catalog.data?.article_types ?? []).find(
    (item) => item.key === articleType,
  );
  const platformLabel = PLATFORM_OPTIONS.find((item) => item.value === platform)?.label ?? platform;
  const manualCount = manualText.trim().length;
  const hasManual = manualCount >= MANUAL_MIN_CHARS;
  const canStart = selectedSourceIds.length > 0 || hasManual;
  const runningJob = jobs.data?.items.find(
    (job) => job.status === "RUNNING" || job.status === "PENDING",
  );

  const isDirty =
    Boolean(templateId || customInstruction || targetAudience || contentGoal || tone || manualText) ||
    selectedSourceIds.length > 0 ||
    wordMode !== "free" ||
    !authorEnabled;

  const resetForm = () => {
    setTemplateId("");
    setArticleType(catalog.data?.default_article_type || catalog.data?.article_types[0]?.key || "");
    setPlatform("wechat");
    setWritingProfile("quick_take");
    setWritingProfileTouched(false);
    setWordMode("free");
    setTargetWordsTouched(false);
    setTargetAudience("");
    setContentGoal("");
    setTone("");
    setCustomInstruction("");
    setSelectedSourceIds([]);
    setSourceQuery("");
    setSourceTab("all");
    setManualTitle("");
    setManualText("");
    setAuthorEnabled(true);
  };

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

  const toggleRequirementChip = (chip: string) => {
    setCustomInstruction((prev) => {
      const parts = prev
        .split(/[；;]/)
        .map((item) => item.trim())
        .filter(Boolean);
      return parts.includes(chip)
        ? parts.filter((item) => item !== chip).join("；")
        : [...parts, chip].join("；");
    });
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
      resetForm();
      pushToast({
        tone: "success",
        title: "生成任务已创建",
        description: "进入任务详情页实时查看 16 个阶段的状态与产物",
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

  const selectAllVisible = () => {
    setSelectedSourceIds((prev) =>
      Array.from(new Set([...prev, ...visibleSources.map((src) => src.id)])),
    );
  };

  const clearSelected = () => setSelectedSourceIds([]);

  return (
    <div className="p-6">
      <div className="mx-auto max-w-6xl space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-xl font-bold text-foreground">创作中心</h1>
            <p className="mt-0.5 text-xs text-muted">
              选择素材 → 配置写作定位 → 启动 16 阶段生成管线
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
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

        {runningJob ? (
          <button
            type="button"
            onClick={() => navigate(`/studio/runs/${runningJob.id}`)}
            className="flex w-full cursor-pointer items-center gap-2 rounded-lg border border-primary/20 bg-primary/[0.04] px-3.5 py-2 text-left text-xs transition-colors hover:bg-primary/[0.08]"
          >
            <span className="relative flex h-2 w-2 shrink-0">
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-primary opacity-60" />
              <span className="relative inline-flex h-2 w-2 rounded-full bg-primary" />
            </span>
            <Sparkles size={13} className="shrink-0 text-primary" />
            <span className="font-medium text-foreground">后台正在生成</span>
            {runningJob.current_stage ? (
              <span className="truncate text-muted">· 当前阶段：{runningJob.current_stage}</span>
            ) : null}
            <span className="ml-auto inline-flex shrink-0 items-center gap-1 font-medium text-primary">
              查看进度 <ArrowRight size={12} />
            </span>
          </button>
        ) : null}

        <Card>
          <CardHeader className="flex items-center justify-between">
            <CardTitle className="flex items-center gap-2">
              <span>新建生成任务</span>
              <Badge tone="muted">16 阶段</Badge>
            </CardTitle>
            {isDirty ? (
              <Button variant="ghost" size="sm" onClick={resetForm}>
                <RotateCcw size={12} /> 重置配置
              </Button>
            ) : null}
          </CardHeader>
          <CardContent className="space-y-6">
            {/* 1. 素材来源（置顶） */}
            <FormSection
              step={1}
              title="素材来源"
              hint="勾选采集素材与手动粘贴可同时使用，至少提供一项"
            >
              <div className="grid grid-cols-1 gap-3 lg:grid-cols-2 lg:items-stretch">
                <div className="flex flex-col rounded-lg border border-border p-3">
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
                      <FileText size={13} className="text-primary" />
                      已采集素材
                      <Badge tone={selectedSourceIds.length ? "primary" : "muted"}>
                        已选 {selectedSourceIds.length}
                      </Badge>
                    </div>
                    <div className="flex items-center gap-1">
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => sources.refetch()}
                        disabled={sources.isFetching}
                        title="刷新素材列表"
                      >
                        <RefreshCw size={12} className={sources.isFetching ? "animate-spin" : ""} />
                      </Button>
                      {visibleSources.length > 0 ? (
                        <button
                          type="button"
                          onClick={sourceTab === "all" ? selectAllVisible : clearSelected}
                          className="cursor-pointer rounded px-1.5 py-1 text-[11px] text-muted hover:bg-muted-bg hover:text-primary"
                        >
                          {sourceTab === "all" ? "全选" : "清空已选"}
                        </button>
                      ) : null}
                    </div>
                  </div>

                  <div className="mb-2 flex items-center gap-2">
                    <div className="relative flex-1">
                      <Search
                        size={12}
                        className="pointer-events-none absolute left-2 top-1/2 -translate-y-1/2 text-muted"
                      />
                      <Input
                        className="pl-7"
                        placeholder="搜索标题、链接或来源类型…"
                        value={sourceQuery}
                        onChange={(e) => setSourceQuery(e.target.value)}
                        aria-label="搜索已采集素材"
                      />
                    </div>
                    <div className="inline-flex shrink-0 rounded-md border border-border p-0.5 text-[11px]">
                      <button
                        type="button"
                        onClick={() => setSourceTab("all")}
                        className={cn(
                          "cursor-pointer rounded px-2 py-0.5 transition-colors",
                          sourceTab === "all"
                            ? "bg-primary/10 font-medium text-primary"
                            : "text-muted hover:text-foreground",
                        )}
                      >
                        全部
                      </button>
                      <button
                        type="button"
                        onClick={() => setSourceTab("selected")}
                        className={cn(
                          "cursor-pointer rounded px-2 py-0.5 transition-colors",
                          sourceTab === "selected"
                            ? "bg-primary/10 font-medium text-primary"
                            : "text-muted hover:text-foreground",
                        )}
                      >
                        已选
                      </button>
                    </div>
                  </div>

                  {sources.isLoading ? (
                    <div className="flex flex-1 items-center gap-2 py-6 text-xs text-muted">
                      <Spinner /> 加载素材中…
                    </div>
                  ) : fetchedSources.length === 0 ? (
                    <div className="flex flex-1 flex-col items-center justify-center gap-1.5 rounded-md border border-dashed border-border py-6 text-center text-xs text-muted">
                      <FolderKanban size={18} className="text-muted/60" />
                      <span>暂无就绪素材</span>
                      <span>
                        去
                        <Link to="/sources" className="mx-1 text-primary hover:underline">
                          素材中心
                        </Link>
                        采集，或在右侧直接粘贴
                      </span>
                    </div>
                  ) : visibleSources.length === 0 ? (
                    <div className="flex flex-1 items-center justify-center py-6 text-center text-xs text-muted">
                      {sourceTab === "selected" ? "还没有勾选素材" : "没有匹配的素材"}
                    </div>
                  ) : (
                    <div className="max-h-64 flex-1 space-y-1 overflow-auto pr-1">
                      {visibleSources.map((src) => {
                        const checked = selectedSourceIds.includes(src.id);
                        return (
                          <label
                            key={src.id}
                            className={cn(
                              "flex cursor-pointer items-start gap-2.5 rounded-md border px-2.5 py-2 text-xs transition-colors",
                              checked
                                ? "border-primary/40 border-l-2 border-l-primary bg-primary/[0.05]"
                                : "border-transparent hover:bg-muted-bg/70",
                            )}
                          >
                            <Checkbox
                              className="mt-0.5"
                              checked={checked}
                              onChange={() => toggleSource(src.id)}
                            />
                            <span className="min-w-0 flex-1">
                              <span className="flex items-center gap-1.5">
                                <span className="truncate font-medium text-foreground">
                                  {src.title || src.url || src.id}
                                </span>
                                {checked ? (
                                  <Check size={12} className="shrink-0 text-primary" />
                                ) : null}
                              </span>
                              <span className="mt-1 flex items-center gap-1.5 text-[10.5px] text-muted">
                                <Badge tone="muted" className="px-1.5 py-0 text-[10px]">
                                  {src.source_type}
                                </Badge>
                                <Badge
                                  tone={src.fetch_status === "FETCHED" ? "success" : "warning"}
                                  className="px-1.5 py-0 text-[10px]"
                                >
                                  {src.fetch_status}
                                </Badge>
                                <span className="truncate font-mono text-[10px] text-muted/80">
                                  {truncate(src.url || "", 56)}
                                </span>
                              </span>
                            </span>
                          </label>
                        );
                      })}
                    </div>
                  )}
                </div>

                <div className="flex flex-col rounded-lg border border-border p-3">
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
                      <FileText size={13} className="text-primary" />
                      手动粘贴素材
                      <span className="text-[11px] font-normal text-muted">或补充原文</span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <Badge tone={hasManual ? "success" : "muted"}>
                        {hasManual ? "已就绪" : `还需 ${Math.max(0, MANUAL_MIN_CHARS - manualCount)} 字`}
                      </Badge>
                      {manualText ? (
                        <button
                          type="button"
                          onClick={() => {
                            setManualText("");
                            setManualTitle("");
                          }}
                          className="cursor-pointer rounded px-1 py-0.5 text-[11px] text-muted hover:bg-muted-bg hover:text-foreground"
                        >
                          清空
                        </button>
                      ) : null}
                    </div>
                  </div>
                  <Input
                    placeholder="素材标题（可选）"
                    value={manualTitle}
                    onChange={(e) => setManualTitle(e.target.value)}
                    aria-label="手动素材标题"
                  />
                  <Textarea
                    className="mt-2 min-h-[116px] flex-1"
                    placeholder="粘贴参考文章正文或原始资料（至少 15 字）…"
                    value={manualText}
                    onChange={(e) => setManualText(e.target.value)}
                    aria-label="手动素材正文"
                  />
                  <div className="mt-2 flex items-center gap-2">
                    <div className="h-1 flex-1 overflow-hidden rounded-full bg-muted-bg">
                      <div
                        className={cn(
                          "h-full rounded-full transition-all",
                          hasManual ? "bg-success" : "bg-primary",
                        )}
                        style={{
                          width: `${Math.min(100, (manualCount / MANUAL_MIN_CHARS) * 100)}%`,
                        }}
                      />
                    </div>
                    <span
                      className={cn(
                        "text-[11px] tabular-nums",
                        hasManual ? "text-success" : "text-muted",
                      )}
                    >
                      {manualCount} 字
                    </span>
                  </div>
                </div>
              </div>
            </FormSection>

            {/* 2. 写作定位 */}
            <FormSection step={2} title="写作定位" hint="决定文章写什么、给谁看、在哪发布">
              <div className="rounded-lg border border-border bg-muted-bg/25 p-3">
                <div className="flex flex-wrap items-center gap-3">
                  <label className="shrink-0 text-xs font-medium text-foreground">创作模板</label>
                  <div className="min-w-56 flex-1">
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
                  </div>
                  {templateId ? (
                    <button
                      type="button"
                      onClick={() => setTemplateId("")}
                      className="inline-flex cursor-pointer items-center gap-1 text-[11px] text-muted hover:text-foreground"
                    >
                      <X size={12} /> 取消套用
                    </button>
                  ) : null}
                </div>
                {templateId ? (
                  <p className="mt-1.5 text-[11px] leading-relaxed text-muted">
                    {(templates.data?.items ?? []).find((item) => item.id === templateId)?.description}
                  </p>
                ) : null}
              </div>

              <div className="grid grid-cols-1 gap-x-4 gap-y-2 md:grid-cols-2 lg:grid-cols-3">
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
                  <FieldHelp>{currentArticleType?.writing_goal}</FieldHelp>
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
                    <option value="quick_take">轻量推荐 · 钩子 + 数字 + 步骤</option>
                    <option value="deep_review">深度评估 · 证据链长文</option>
                  </Select>
                  <FieldHelp>
                    {writingProfile === "quick_take"
                      ? "4–7 节结构，给出可核对数字与上手路径"
                      : "按章节展开证据、代价与来源限定"}
                  </FieldHelp>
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
                  <FieldHelp>
                    {platform === "x"
                      ? "X API 当前不支持长文发布：生成内容适合拆分为推文串，请在发布中心使用推文串工具发布"
                      : "排版规则按平台自动应用，与内容结构解耦"}
                  </FieldHelp>
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium text-muted">目标读者</label>
                  <Input
                    placeholder="如：一线后端工程师 / 独立开发者"
                    value={targetAudience}
                    onChange={(e) => setTargetAudience(e.target.value)}
                    aria-label="目标读者"
                  />
                  <FieldHelp>可选，留空由文章类型推断</FieldHelp>
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium text-muted">发布目的</label>
                  <Input
                    placeholder="如：帮读者判断是否值得尝试"
                    value={contentGoal}
                    onChange={(e) => setContentGoal(e.target.value)}
                    aria-label="发布目的"
                  />
                  <FieldHelp>可选，决定论证与结论落点</FieldHelp>
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium text-muted">语气</label>
                  <Input
                    placeholder="如：专业克制 / 轻松口语"
                    value={tone}
                    onChange={(e) => setTone(e.target.value)}
                    aria-label="语气"
                  />
                  <FieldHelp>可选，作者档案优先决定表达风格</FieldHelp>
                </div>

                <div className="lg:col-span-3">
                  <div className="max-w-xl rounded-lg border border-border bg-muted-bg/25 px-3 py-2.5">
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
                  </div>
                </div>
              </div>
            </FormSection>

            {/* 3. 创作要求 */}
            <FormSection step={3} title="创作要求" hint="补充切入角度、重点数据或禁忌写法">
              <div>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label className="text-xs font-medium text-muted">
                    自定义要求{" "}
                    <span className="font-mono text-[10px] text-muted/70">custom_instruction</span>
                  </label>
                  <span className="text-[11px] text-muted">点击标签可快捷加入 / 移除</span>
                </div>
                <Textarea
                  className="min-h-16"
                  placeholder="切入角度、重点关注的数据、避免的写法…"
                  value={customInstruction}
                  onChange={(e) => setCustomInstruction(e.target.value)}
                  aria-label="创作要求"
                />
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {REQUIREMENT_CHIPS.map((chip) => {
                    const active = customInstruction.includes(chip);
                    return (
                      <button
                        key={chip}
                        type="button"
                        onClick={() => toggleRequirementChip(chip)}
                        aria-pressed={active}
                        className={cn(
                          "inline-flex cursor-pointer items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] transition-colors",
                          active
                            ? "border-primary/40 bg-primary/10 font-medium text-primary"
                            : "border-border bg-white text-muted hover:border-primary/30 hover:text-primary",
                        )}
                      >
                        {active ? <Check size={11} /> : <span className="text-primary">+</span>}
                        {chip}
                      </button>
                    );
                  })}
                </div>
              </div>
            </FormSection>

            {/* 4. 生成选项 */}
            <FormSection step={4} title="生成选项">
              <div className="flex flex-col gap-3 rounded-lg border border-border bg-muted-bg/25 p-3 md:flex-row md:items-center">
                <label className="flex flex-1 cursor-pointer items-start gap-2.5">
                  <Checkbox
                    className="mt-0.5"
                    checked={authorEnabled}
                    onChange={(e) => setAuthorEnabled(e.target.checked)}
                  />
                  <div>
                    <div className="text-[12.5px] font-semibold text-foreground">注入作者档案</div>
                    <div className="mt-0.5 text-[11px] text-muted">
                      使用「设置 → 作者档案」中的表达习惯；文章类型只决定内容结构，不决定风格
                    </div>
                  </div>
                </label>
                <div className="flex items-start gap-1.5 border-t border-border pt-2 text-[11px] text-muted md:max-w-[38%] md:border-l md:border-t-0 md:pl-3 md:pt-0">
                  <Info size={12} className="mt-0.5 shrink-0" />
                  <span>平台排版规则自动应用，无需手动设置</span>
                </div>
              </div>
            </FormSection>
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

        {/* 16 阶段说明：默认折叠，减少首屏噪音 */}
        <Card>
          <button
            type="button"
            onClick={() => setPipelineExpanded((prev) => !prev)}
            aria-expanded={pipelineExpanded}
            className="flex w-full cursor-pointer items-center justify-between px-4 py-3 text-left"
          >
            <span className="flex items-center gap-2 text-sm font-semibold text-foreground">
              <Layers size={14} className="text-primary" />
              16 阶段生成管线
              <span className="text-[11px] font-normal text-muted">各阶段读取与写入的产物</span>
            </span>
            {pipelineExpanded ? (
              <ChevronUp size={15} className="text-muted" />
            ) : (
              <ChevronDown size={15} className="text-muted" />
            )}
          </button>
          {pipelineExpanded ? (
            <CardContent className="border-t border-border pt-3">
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
          ) : null}
        </Card>
      </div>

      {/* 全局固定底部生成栏：随主区域滚动始终可见 */}
      <div className="sticky bottom-0 z-20 -mx-6 mt-6 border-t border-border bg-white/95 px-6 py-3 shadow-[0_-4px_16px_rgba(15,23,42,0.06)] backdrop-blur">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 flex-wrap items-center gap-1.5 text-[11px] text-muted">
            <Layers size={13} className="shrink-0 text-primary" />
            <Badge tone="muted">{currentArticleType?.label ?? "未选类型"}</Badge>
            <Badge tone="muted">
              {writingProfile === "quick_take" ? "轻量推荐" : "深度评估"}
            </Badge>
            <Badge tone="muted">{platformLabel}</Badge>
            <Badge tone="muted">
              {describeWordBudget(
                {
                  ...wordModePayload({
                    mode: wordMode,
                    target: targetWords,
                    min: wordMin,
                    max: wordMax,
                  }),
                },
                targetWords,
                platform,
              )}
            </Badge>
            {canStart ? (
              <span className="inline-flex items-center gap-1 text-success">
                <CheckCircle2 size={12} />
                {selectedSourceIds.length > 0 ? `${selectedSourceIds.length} 个采集素材` : ""}
                {selectedSourceIds.length > 0 && hasManual ? " + " : ""}
                {hasManual ? "手动素材" : ""}
              </span>
            ) : (
              <span className="text-warning">还需选择或粘贴素材</span>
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
      </div>
    </div>
  );
}
