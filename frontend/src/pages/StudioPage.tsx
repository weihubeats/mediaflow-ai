import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Clock, ExternalLink, Play, Sparkles } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import {
  MultiSourceInput,
  type QueuedSourceEntry,
} from "@/components/studio/MultiSourceInput";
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
import type { ArticleTypeKey, GenerationMode, PlatformKey } from "@/lib/types";
import { formatTime } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

const MODE_OPTIONS: Array<{ value: GenerationMode; label: string; desc: string }> = [
  {
    value: "creative",
    label: "深度创作",
    desc: "基于多源事实二次创作，观点鲜明不编造数据",
  },
  {
    value: "technical",
    label: "技术解析",
    desc: "架构拆解、源码采样证据链与工程实践深挖",
  },
  {
    value: "faithful",
    label: "忠实编译",
    desc: "严格保留原文结构、术语、代码与基准数字",
  },
  {
    value: "summary",
    label: "精华解读",
    desc: "提炼核心信息点与可落地判断，高信息密度",
  },
];

const ARTICLE_TYPE_OPTIONS: Array<{ value: ArticleTypeKey; label: string }> = [
  { value: "project_recommendation", label: "技术项目推荐" },
  { value: "tutorial", label: "技术教程" },
  { value: "deep_analysis", label: "技术深度分析" },
  { value: "hot_take", label: "行业热点解读" },
  { value: "opinion_commentary", label: "个人观点评论" },
  { value: "product_experience", label: "产品体验分享" },
  { value: "technical_explainer", label: "技术原理解释" },
  { value: "product_comparison", label: "产品/竞品对比" },
  { value: "", label: "自动判断类型" },
];

const PLATFORM_OPTIONS: Array<{ value: PlatformKey; label: string }> = [
  { value: "wechat", label: "微信公众号" },
  { value: "blog", label: "个人技术博客" },
  { value: "juejin", label: "掘金社区" },
  { value: "zhihu", label: "知乎专栏" },
  { value: "x", label: "X / Twitter（推文串）" },
  { value: "generic", label: "通用 Markdown" },
];

const WORD_PRESETS = [1500, 3000, 5000, 8000];
const DEFAULT_TARGET_WORDS_BY_TYPE: Record<string, number> = {
  project_recommendation: 1500,
};
const defaultTargetWords = (articleType: string) =>
  DEFAULT_TARGET_WORDS_BY_TYPE[articleType] ?? 3000;

const REQUIREMENT_CHIPS = [
  "面向一线后端工程师，开头直接给结论",
  "突出架构设计取舍与真实性能数据",
  "多用短句，少用连接词，配代码示例",
  "客观克制，指出适用边界与局限性",
];

export function StudioPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [searchParams] = useSearchParams();
  const pushToast = useUiStore((s) => s.pushToast);
  const setLastActiveRunId = useUiStore((s) => s.setLastActiveRunId);

  // 如果 URL 带了 ?run_id=xxx，直接跳转到独立三栏任务详情页（兼容旧深链）
  const legacyRunId = searchParams.get("run_id");
  useEffect(() => {
    if (legacyRunId) {
      navigate(`/studio/runs/${legacyRunId}`, { replace: true });
    }
  }, [legacyRunId, navigate]);

  const [entries, setEntries] = useState<QueuedSourceEntry[]>([]);
  const [manualTitle, setManualTitle] = useState("");
  const [manualText, setManualText] = useState("");

  // 支持从素材中心 ?source_id=xxx 一键带入已抓取素材
  const initialSourceId = searchParams.get("source_id");
  useEffect(() => {
    if (!initialSourceId) return;
    api
      .getSource(initialSourceId)
      .then((src) => {
        setEntries((prev) => {
          if (prev.some((p) => p.sourceId === src.id)) return prev;
          return [
            ...prev,
            {
              key: `init-${src.id}`,
              url: src.url,
              detectedType: src.source_type,
              sourceId: src.id,
              taskId: null,
              title: src.title || src.url || "已选素材",
              status: src.fetch_status as QueuedSourceEntry["status"],
              progress: src.fetch_status === "FETCHED" ? 100 : 20,
              message: "从素材中心带入",
            },
          ];
        });
      })
      .catch(() => {
        // ignore invalid source_id
      });
  }, [initialSourceId]);

  // 创作配置项（Prompt 05 第二节全部 8 项）
  const [mode, setMode] = useState<GenerationMode>("creative");
  const [articleType, setArticleType] = useState<ArticleTypeKey>("project_recommendation");
  const [platform, setPlatform] = useState<PlatformKey>("wechat");
  const [instruction, setInstruction] = useState("");
  const [targetWords, setTargetWords] = useState(1500);
  const [targetWordsTouched, setTargetWordsTouched] = useState(false);
  const [useStyle, setUseStyle] = useState(true);
  const [autoDeai, setAutoDeai] = useState(true);
  const [autoTitle, setAutoTitle] = useState(true);

  const styleProfile = useQuery({
    queryKey: ["style", "profile"],
    queryFn: api.styleProfile,
  });

  const runs = useQuery({
    queryKey: ["pipeline-runs"],
    queryFn: () => api.listRuns({ limit: 15 }),
    refetchInterval: 5000,
  });

  const readySourceIds = entries
    .filter((e) => e.status === "FETCHED" && e.sourceId)
    .map((e) => e.sourceId as string);
  const busySourcesCount = entries.filter(
    (e) => e.status === "QUEUING" || e.status === "PENDING" || e.status === "RUNNING",
  ).length;
  const hasManual = manualText.trim().length >= 15;
  const canStart = (readySourceIds.length > 0 || hasManual) && busySourcesCount === 0;

  const startRun = useMutation({
    mutationFn: () =>
      api.createRun({
        mode,
        source_ids: readySourceIds.length > 0 ? readySourceIds : undefined,
        source_id: readySourceIds[0],
        manual_text: hasManual ? manualText.trim() : undefined,
        manual_title: hasManual ? manualTitle.trim() : undefined,
        instruction: instruction.trim(),
        target_words: targetWordsTouched ? targetWords : undefined,
        platform,
        article_type: articleType,
        use_style: useStyle,
        auto_deai: mode === "faithful" ? false : autoDeai,
        auto_title: autoTitle,
      }),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ["pipeline-runs"] });
      setLastActiveRunId(res.run.id);
      pushToast({
        tone: "success",
        title: "创作管线已启动",
        description: "已进入三栏创作任务详情页，实时追踪每个阶段",
      });
      navigate(`/studio/runs/${res.run.id}`);
    },
    onError: (err) =>
      pushToast({
        tone: "danger",
        title: "启动创作任务失败",
        description: (err as ApiError).message,
      }),
  });

  return (
    <div className="mx-auto max-w-6xl space-y-5 p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-foreground">创作中心</h1>
          <p className="mt-0.5 text-xs text-muted">
            多来源事实采集 → 20 阶段可恢复生成管线 → 分屏精修与去 AI 味 → 终稿沉淀个人风格
          </p>
        </div>
        <div className="flex items-center gap-2">
          {runs.data?.items[0] && (
            <Button
              variant="outline"
              size="sm"
              onClick={() => navigate(`/studio/runs/${runs.data!.items[0].id}`)}
            >
              <ExternalLink size={13} /> 打开最近生成任务
            </Button>
          )}
        </div>
      </div>

      {/* 一、多来源输入队列 */}
      <MultiSourceInput
        entries={entries}
        setEntries={setEntries}
        manualTitle={manualTitle}
        setManualTitle={setManualTitle}
        manualText={manualText}
        setManualText={setManualText}
      />

      {/* 二、创作配置卡片 */}
      <Card>
        <CardHeader>
          <CardTitle>二、创作配置与质量控制开关</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          {/* 生成模式卡片单选 */}
          <div>
            <div className="mb-1.5 text-xs font-medium text-muted">生成模式</div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
              {MODE_OPTIONS.map((opt) => {
                const active = mode === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => setMode(opt.value)}
                    className={`cursor-pointer rounded-lg border p-3 text-left transition-all ${
                      active
                        ? "border-primary bg-primary/[0.04] shadow-2xs"
                        : "border-border bg-white hover:border-primary/40"
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-[13px] font-semibold text-foreground">
                        {opt.label}
                      </span>
                      {active && <Badge tone="primary">当前</Badge>}
                    </div>
                    <div className="mt-1 text-[11px] leading-relaxed text-muted">{opt.desc}</div>
                  </button>
                );
              })}
            </div>
          </div>

          {/* 文章类型 / 目标平台 / 目标字数 */}
          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            <div>
              <label className="mb-1 block text-xs font-medium text-muted">文章类型</label>
              <Select
                value={articleType}
                onChange={(e) => {
                  const next = e.target.value as ArticleTypeKey;
                  setArticleType(next);
                  if (!targetWordsTouched) setTargetWords(defaultTargetWords(next));
                }}
                aria-label="文章类型"
              >
                {ARTICLE_TYPE_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </Select>
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-muted">目标平台</label>
              <Select
                value={platform}
                onChange={(e) => setPlatform(e.target.value as PlatformKey)}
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
                  X / Twitter 目标用于生成适合拆分为推文串的文章；X API 当前不支持长文发布，
                  发布时请在发布中心使用推文串（ThreadComposer），不会把推文串伪装成长文。
                </p>
              ) : null}
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-muted">目标字数</label>
              <div className="flex items-center gap-1.5">
                <Input
                  type="number"
                  min={300}
                  max={20000}
                  value={targetWords}
                  onChange={(e) => {
                    setTargetWordsTouched(true);
                    setTargetWords(Number(e.target.value) || defaultTargetWords(articleType));
                  }}
                  aria-label="目标字数"
                />
                <div className="flex shrink-0 gap-1">
                  {WORD_PRESETS.map((num) => (
                    <button
                      key={num}
                      type="button"
                      onClick={() => {
                        setTargetWordsTouched(true);
                        setTargetWords(num);
                      }}
                      className={`cursor-pointer rounded border px-1.5 py-1 text-[11px] ${
                        targetWords === num
                          ? "border-primary bg-primary text-white"
                          : "border-border bg-white text-muted hover:text-foreground"
                      }`}
                    >
                      {num}
                    </button>
                  ))}
                </div>
              </div>
              {articleType === "project_recommendation" ? (
                <p className="mt-1 text-[11px] leading-relaxed text-muted">
                  项目推荐默认 1500 字（建议 1200-1800 字）；手动修改后按你指定的字数生成。
                </p>
              ) : null}
            </div>
          </div>

          {/* 创作要求 + 快捷灵感标签 */}
          <div>
            <div className="mb-1 flex flex-wrap items-center justify-between gap-1">
              <label className="text-xs font-medium text-muted">创作要求与读者定位</label>
              <div className="flex flex-wrap gap-1">
                {REQUIREMENT_CHIPS.map((chip) => (
                  <button
                    key={chip}
                    type="button"
                    onClick={() =>
                      setInstruction((prev) => (prev ? `${prev}；${chip}` : chip))
                    }
                    className="cursor-pointer rounded-full bg-muted-bg px-2 py-0.5 text-[10.5px] text-muted hover:bg-primary/10 hover:text-primary"
                  >
                    + {chip}
                  </button>
                ))}
              </div>
            </div>
            <Textarea
              className="min-h-20"
              placeholder="输入切入角度、目标读者、重点关注的数据或避免的写法…"
              value={instruction}
              onChange={(e) => setInstruction(e.target.value)}
            />
          </div>

          {/* 三个核心开关：是否使用个人风格 / 是否自动去 AI 味 / 是否自动生成标题 */}
          <div className="grid grid-cols-1 gap-2.5 md:grid-cols-3">
            <label className="flex cursor-pointer items-start gap-2.5 rounded-lg border border-border bg-muted-bg/25 p-3">
              <Checkbox
                className="mt-0.5"
                checked={useStyle}
                onChange={(e) => setUseStyle(e.target.checked)}
              />
              <div>
                <div className="text-[12.5px] font-semibold text-foreground">使用个人写作风格</div>
                <div className="mt-0.5 text-[11px] text-muted">
                  自动注入风格工场已生效的 {styleProfile.data?.enabled_rules ?? 0} 条偏好规则与语料片段
                </div>
              </div>
            </label>

            <label className="flex cursor-pointer items-start gap-2.5 rounded-lg border border-border bg-muted-bg/25 p-3">
              <Checkbox
                className="mt-0.5"
                checked={mode === "faithful" ? false : autoDeai}
                disabled={mode === "faithful"}
                onChange={(e) => setAutoDeai(e.target.checked)}
              />
              <div>
                <div className="text-[12.5px] font-semibold text-foreground">自动去 AI 味</div>
                <div className="mt-0.5 text-[11px] text-muted">
                  {mode === "faithful"
                    ? "忠实编译模式自动关闭，以严格保持原文表达"
                    : "组装后自动清理机械套话与排比腔，保留事实"}
                </div>
              </div>
            </label>

            <label className="flex cursor-pointer items-start gap-2.5 rounded-lg border border-border bg-muted-bg/25 p-3">
              <Checkbox
                className="mt-0.5"
                checked={autoTitle}
                onChange={(e) => setAutoTitle(e.target.checked)}
              />
              <div>
                <div className="text-[12.5px] font-semibold text-foreground">自动生成标题候选</div>
                <div className="mt-0.5 text-[11px] text-muted">
                  产出 6 个带类型、推荐理由和 AI 评分的标题方案
                </div>
              </div>
            </label>
          </div>

          {/* 启动栏 */}
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border pt-3">
            <div className="text-xs text-muted">
              {busySourcesCount > 0 ? (
                <span className="text-warning">
                  还有 {busySourcesCount} 个来源正在抓取中，完成后即可启动…
                </span>
              ) : canStart ? (
                <span className="text-success">
                  素材已就绪（{readySourceIds.length} 个采集源
                  {hasManual ? " + 手动粘贴素材" : ""}），点击右侧启动完整创作管线
                </span>
              ) : (
                <span>请先在上方添加至少 1 个就绪 URL 素材，或填写 ≥ 15 字的手动文本</span>
              )}
            </div>
            <Button
              size="lg"
              disabled={!canStart || startRun.isPending}
              onClick={() => startRun.mutate()}
            >
              {startRun.isPending ? (
                <Spinner className="h-4 w-4 border-white border-t-transparent" />
              ) : (
                <Play size={15} />
              )}
              启动创作并进入任务详情页
            </Button>
          </div>
        </CardContent>
      </Card>

      {/* 三、创作运行历史（点击直接进入独立三栏任务详情页） */}
      <Card>
        <CardHeader className="flex items-center justify-between">
          <CardTitle className="flex items-center gap-1.5">
            <Clock size={14} className="text-primary" />
            创作任务记录（点击进入三栏工作台恢复状态）
          </CardTitle>
          <Link to="/tasks" className="text-xs text-primary hover:underline">
            底层队列监控 →
          </Link>
        </CardHeader>
        <CardContent className="p-0">
          {runs.data?.items.length ? (
            <div className="divide-y divide-border">
              {runs.data.items.map((item) => {
                const snap = item.config_snapshot ?? {};
                return (
                  <Link
                    key={item.id}
                    to={`/studio/runs/${item.id}`}
                    className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-xs transition-colors hover:bg-muted-bg/60"
                  >
                    <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
                      <Badge
                        tone={
                          item.status === "SUCCESS"
                            ? "success"
                            : item.status === "FAILED"
                              ? "danger"
                              : item.status === "RUNNING"
                                ? "warning"
                                : "muted"
                        }
                      >
                        {item.status}
                      </Badge>
                      <Badge tone="info">{item.mode}</Badge>
                      {Boolean(snap.platform) && (
                        <Badge tone="muted">{String(snap.platform)}</Badge>
                      )}
                      <span className="truncate font-medium text-foreground">
                        {item.selected_title ||
                          item.instruction ||
                          `目标 ${item.target_words} 字创作任务`}
                      </span>
                      {item.status === "RUNNING" && item.stage_progress && (
                        <span className="inline-flex items-center gap-1 text-primary">
                          <Sparkles size={11} /> {item.stage_progress}
                        </span>
                      )}
                    </div>
                    <div className="flex shrink-0 items-center gap-3 text-muted">
                      <span>已完成 {item.completed_stages.length}/20 阶段</span>
                      <span>{formatTime(item.created_at)}</span>
                      <span className="inline-flex items-center gap-0.5 font-medium text-primary">
                        进入工作台 <ArrowRight size={12} />
                      </span>
                    </div>
                  </Link>
                );
              })}
            </div>
          ) : (
            <EmptyState
              title="还没有创作运行记录"
              hint="在上方输入 URL 或文本后点击「启动创作并进入任务详情页」"
            />
          )}
        </CardContent>
      </Card>
    </div>
  );
}
