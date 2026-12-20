import {
  BadgeCheck,
  Eye,
  Info,
  RotateCcw,
  Save,
  Sparkles,
  UserRound,
} from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { Badge } from "@/components/ui/Card";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/Button";
import { Checkbox, Input, Select, Textarea } from "@/components/ui/Input";
import {
  AUTHOR_BRAND_ARTICLE_TYPES,
  AUTHOR_BRAND_PLATFORMS,
  AUTHOR_BRAND_STYLE_FIELDS,
  AUTHOR_BRAND_THEMES,
  AUTHOR_BRAND_VARIABLES,
  ENDING_PRESETS,
  OPENING_PRESETS,
  normalizeAuthorBrand,
  renderBrandTemplate,
  sampleContext,
  validateBrandTemplate,
} from "@/lib/authorBrand";
import type { AuthorBrandOverride, AuthorBrandSettings } from "@/lib/types";
import { cn } from "@/lib/utils";

type OverrideBucket = "platform_overrides" | "article_type_overrides" | "article_overrides";

interface AuthorBrandingPanelProps {
  value: AuthorBrandSettings;
  saved: AuthorBrandSettings;
  onChange: (next: AuthorBrandSettings) => void;
  onSave: () => void;
  onReset: () => void;
  saving?: boolean;
}

const PLATFORM_LABELS: Record<string, string> = {
  wechat: "微信公众号",
  x: "X / Twitter",
  wordpress: "WordPress",
  local_markdown: "本地 Markdown",
  generic: "通用",
};
const THEME_LABELS: Record<string, string> = {
  default: "默认",
  clean: "清爽",
  serif: "衬线",
  magazine: "杂志",
  minimal: "极简",
};
const TYPE_LABELS: Record<string, string> = {
  project_recommendation: "技术项目推荐",
  tutorial: "技术教程",
  deep_analysis: "技术深度分析",
  hot_take: "行业热点解读",
  opinion_commentary: "个人观点评论",
  product_experience: "产品体验分享",
  technical_explainer: "技术原理解释",
  product_comparison: "产品/竞品对比",
  project_intro: "技术项目介绍",
  github_deep_dive: "GitHub 开源项目深度分析",
  industry_trend: "行业趋势分析",
  personal_opinion: "个人观点文章",
  technical: "技术解析",
  opinion: "观点",
  story: "故事",
  news: "资讯",
};

const OVERRIDE_FIELDS: {
  key: string;
  label: string;
  type: "text" | "bool" | "select";
  options?: Array<{ value: string; label: string }>;
}[] = [
  { key: "opening_enabled", label: "启用开头", type: "bool" },
  { key: "opening_template", label: "开头模板", type: "text" },
  { key: "ending_enabled", label: "启用结尾", type: "bool" },
  { key: "ending_template", label: "结尾模板", type: "text" },
  { key: "signature_enabled", label: "显示签名", type: "bool" },
  { key: "signature_template", label: "签名模板", type: "text" },
  { key: "default_theme", label: "排版主题", type: "text" },
];

function SectionBlock({
  icon,
  title,
  hint,
  children,
}: {
  icon?: React.ReactNode;
  title: string;
  hint?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="rounded-lg border border-border bg-white p-3.5">
      <div className="mb-3 flex items-center gap-2">
        {icon && <span className="text-primary">{icon}</span>}
        <span className="text-[13px] font-semibold">{title}</span>
      </div>
      {hint && <p className="mb-3 text-[11px] leading-relaxed text-muted">{hint}</p>}
      {children}
    </div>
  );
}

function VariableHint({ compact = false }: { compact?: boolean }) {
  return (
    <div className={cn("flex flex-wrap items-center gap-1", compact ? "mt-1" : "mt-1.5")}>
      <span className="mr-0.5 text-[10px] text-muted">可用变量：</span>
      {AUTHOR_BRAND_VARIABLES.map((v) => (
        <code
          key={v}
          className="rounded bg-muted-bg px-1.5 py-0.5 font-mono text-[10px] text-foreground"
        >
          {`{{${v}}}`}
        </code>
      ))}
    </div>
  );
}

function TemplateValidation({ template }: { template: string }) {
  const result = useMemo(() => validateBrandTemplate(template), [template]);
  if (result.valid) {
    return (
      <p className="mt-1 flex items-center gap-1 text-[11px] text-success">
        <BadgeCheck size={12} /> 模板有效{result.variables.length ? ` · 使用 ${result.variables.length} 个变量` : ""}
      </p>
    );
  }
  return (
    <div className="mt-1 text-[11px] leading-relaxed text-danger">
      {result.errors.map((err, i) => (
        <p key={i} className="flex items-center gap-1">
          <Info size={12} /> {err}
        </p>
      ))}
      <p className="mt-0.5 text-muted">存在错误时不会插入任何内容，请修正后再保存。</p>
    </div>
  );
}

export function AuthorBrandingPanel({
  value,
  saved,
  onChange,
  onSave,
  onReset,
  saving = false,
}: AuthorBrandingPanelProps) {
  const [previewTitle, setPreviewTitle] = useState("示例文章标题");
  const [previewCategory, setPreviewCategory] = useState("技术");
  const [activeBucket, setActiveBucket] = useState<OverrideBucket>("article_type_overrides");
  const [overrideKey, setOverrideKey] = useState<string>(
    () => AUTHOR_BRAND_ARTICLE_TYPES[0] ?? "technical",
  );

  const set = <K extends keyof AuthorBrandSettings>(key: K, val: AuthorBrandSettings[K]) => {
    onChange({ ...value, [key]: val });
  };

  const dirty = JSON.stringify(normalizeAuthorBrand(value)) !== JSON.stringify(normalizeAuthorBrand(saved));

  const ctx = sampleContext(value, previewTitle, previewCategory);
  const openingPreview = value.opening_enabled
    ? renderBrandTemplate(value.opening_template, ctx)
    : "";
  const endingPreview = value.ending_enabled ? renderBrandTemplate(value.ending_template, ctx) : "";
  const signaturePreview = value.signature_enabled
    ? renderBrandTemplate(value.signature_template, ctx)
    : "";

  const meta = value._meta;
  const platforms = meta?.platforms?.length ? meta.platforms : AUTHOR_BRAND_PLATFORMS;
  const articleTypes = meta?.article_types?.length ? meta.article_types : AUTHOR_BRAND_ARTICLE_TYPES;
  const styleFields = useMemo(() => {
    const metaFields = meta?.style_fields;
    if (metaFields?.length) {
      return metaFields.map((item) => {
        const local = AUTHOR_BRAND_STYLE_FIELDS.find((f) => f.key === item.key);
        const optionLabels = new Map((local?.options ?? []).map((o) => [o.value, o.label]));
        return {
          key: item.key,
          label: item.label,
          options: item.options.map((v) => ({ value: v, label: optionLabels.get(v) ?? v })),
        };
      });
    }
    return AUTHOR_BRAND_STYLE_FIELDS;
  }, [meta]);
  const overrideFields = useMemo(
    () => [
      ...OVERRIDE_FIELDS,
      ...styleFields.map((field) => ({
        key: field.key,
        label: field.label,
        type: "select" as const,
        options: field.options,
      })),
    ],
    [styleFields],
  );
  const themesQuery = useQuery({
    queryKey: ["themes"],
    queryFn: api.getThemes,
    staleTime: 30_000,
    retry: false,
  });
  const themeDetails = themesQuery.data?.themes ?? [];
  const themes = themeDetails.length
    ? themeDetails.map((item) => item.key)
    : meta?.themes?.length
      ? meta.themes
      : AUTHOR_BRAND_THEMES;
  const themeLabel = (key: string) =>
    themeDetails.find((item) => item.key === key)?.label ??
    THEME_LABELS[key] ??
    key;
  const openingPresets = meta?.opening_presets?.length ? meta.opening_presets : OPENING_PRESETS;
  const endingPresets = meta?.ending_presets?.length ? meta.ending_presets : ENDING_PRESETS;

  const bucket = (value[activeBucket] ?? {}) as Record<string, AuthorBrandOverride>;
  const currentOverride = bucket[overrideKey] ?? {};
  const setOverride = (key: string, val: string | boolean) => {
    const nextBucket = { ...bucket, [overrideKey]: { ...currentOverride, [key]: val } };
    set(activeBucket, nextBucket as never);
  };
  const keyOptions = activeBucket === "platform_overrides" ? platforms : articleTypes;

  return (
    <div className="space-y-3">
      <p className="text-[11px] leading-relaxed text-muted/80">
        作者身份与文章模板独立于写作风格规则。默认全部关闭，升级后不会改动任何历史文章；
        配置保存在本地数据库，经真实 API 读写。写作风格请在「风格」页单独管理。
      </p>

      {/* 1. 作者身份 */}
      <SectionBlock icon={<UserRound size={15} />} title="作者身份">
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">作者名称</span>
            <Input
              aria-label="作者名称"
              value={value.author_name}
              placeholder="例如：阿伟"
              onChange={(e) => set("author_name", e.target.value)}
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">头像链接（可选）</span>
            <Input
              aria-label="头像链接"
              value={value.avatar_url}
              placeholder="https://..."
              onChange={(e) => set("avatar_url", e.target.value)}
            />
          </label>
        </div>
        <label className="mt-3 block">
          <span className="mb-1 block text-[12px] font-medium">作者简介</span>
          <Textarea
            aria-label="作者简介"
            rows={2}
            value={value.author_bio}
            placeholder="一句话介绍自己"
            onChange={(e) => set("author_bio", e.target.value)}
          />
        </label>
        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">作者定位</span>
            <Input
              aria-label="作者定位"
              value={value.author_positioning}
              placeholder="例如：一线后端工程师 / 开源实践者"
              onChange={(e) => set("author_positioning", e.target.value)}
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">主要创作领域</span>
            <Input
              aria-label="主要创作领域"
              value={value.author_domains}
              placeholder="例如：后端架构、数据库、AI 工程"
              onChange={(e) => set("author_domains", e.target.value)}
            />
          </label>
        </div>
        <label className="mt-3 block">
          <span className="mb-1 block text-[12px] font-medium">目标读者</span>
          <Input
            aria-label="目标读者"
            value={value.target_readers}
            placeholder="例如：有 1-3 年经验的后端开发者"
            onChange={(e) => set("target_readers", e.target.value)}
          />
        </label>
      </SectionBlock>

      {/* 2. 写作个性 */}
      <SectionBlock
        icon={<Sparkles size={15} />}
        title="写作个性"
        hint="只影响表达方式与判断风格，不会让模型虚构个人经历。留空表示不约束。"
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">表达语气</span>
            <Input
              aria-label="表达语气"
              value={value.tone}
              placeholder="例如：理性克制，直接给结论"
              onChange={(e) => set("tone", e.target.value)}
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">第一人称使用习惯</span>
            <Input
              aria-label="第一人称使用习惯"
              value={value.first_person_style}
              placeholder="例如：少用「我」，必要时用「我倾向于」"
              onChange={(e) => set("first_person_style", e.target.value)}
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">观点表达方式</span>
            <Input
              aria-label="观点表达方式"
              value={value.opinion_style}
              placeholder="例如：先给判断，再列依据与反例"
              onChange={(e) => set("opinion_style", e.target.value)}
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">技术解释深度</span>
            <Input
              aria-label="技术解释深度"
              value={value.technical_depth}
              placeholder="例如：讲到实现细节与取舍，不停留在概念"
              onChange={(e) => set("technical_depth", e.target.value)}
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">个人判断倾向</span>
            <Input
              aria-label="个人判断倾向"
              value={value.judgment_tendency}
              placeholder="例如：明确说适用与不适用，不回避局限"
              onChange={(e) => set("judgment_tendency", e.target.value)}
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">选题角度偏好</span>
            <Input
              aria-label="选题角度偏好"
              value={value.topic_angle_preference ?? ""}
              placeholder="例如：从真实使用问题与适用边界切入"
              onChange={(e) => set("topic_angle_preference", e.target.value)}
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">关注的技术细节</span>
            <Input
              aria-label="关注的技术细节"
              value={value.technical_focus ?? ""}
              placeholder="例如：架构取舍、性能口径、失败模式"
              onChange={(e) => set("technical_focus", e.target.value)}
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">观点形成方式</span>
            <Input
              aria-label="观点形成方式"
              value={value.opinion_formation ?? ""}
              placeholder="例如：先证据后判断，交代反方与边界"
              onChange={(e) => set("opinion_formation", e.target.value)}
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">事实与观点组织方式</span>
            <Input
              aria-label="事实与观点组织方式"
              value={value.organization_style ?? ""}
              placeholder="例如：问题 → 证据 → 取舍 → 选择条件"
              onChange={(e) => set("organization_style", e.target.value)}
            />
          </label>
          <label className="flex items-center gap-1.5 self-end pb-2 text-[12px]">
            <Checkbox
              aria-label="允许适度口语化"
              checked={value.allow_colloquial}
              onChange={(e) => set("allow_colloquial", e.target.checked)}
            />
            允许适度口语化
          </label>
        </div>
      </SectionBlock>

      {/* 3. 文章习惯 */}
      <SectionBlock
        icon={<Info size={15} />}
        title="文章习惯"
        hint="结构偏好会进入写作 Prompt，但不得覆盖事实与大纲职责。"
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">开头习惯</span>
            <Input
              aria-label="开头习惯"
              value={value.opening_habit}
              placeholder="例如：用具体问题或数据切入"
              onChange={(e) => set("opening_habit", e.target.value)}
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">正文组织习惯</span>
            <Input
              aria-label="正文组织习惯"
              value={value.body_organization}
              placeholder="例如：问题 → 方案比较 → 结论"
              onChange={(e) => set("body_organization", e.target.value)}
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">结尾习惯</span>
            <Input
              aria-label="结尾习惯"
              value={value.ending_habit}
              placeholder="例如：给明确判断，不写空泛展望"
              onChange={(e) => set("ending_habit", e.target.value)}
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">标题偏好</span>
            <Input
              aria-label="标题偏好"
              value={value.title_preference}
              placeholder="例如：具体、克制，少用夸张词"
              onChange={(e) => set("title_preference", e.target.value)}
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">段落长度</span>
            <Input
              aria-label="段落长度"
              value={value.paragraph_length}
              placeholder="例如：每段 3-5 句"
              onChange={(e) => set("paragraph_length", e.target.value)}
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">小标题风格</span>
            <Input
              aria-label="小标题风格"
              value={value.heading_style}
              placeholder="例如：用问题句，不用名词堆叠"
              onChange={(e) => set("heading_style", e.target.value)}
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">强调方式</span>
            <Input
              aria-label="强调方式"
              value={value.emphasis_style}
              placeholder="例如：用短句与并列对比，少用感叹号"
              onChange={(e) => set("emphasis_style", e.target.value)}
            />
          </label>
        </div>
      </SectionBlock>

      {/* 3b. 结构化表达风格 */}
      <SectionBlock
        icon={<Sparkles size={15} />}
        title="结构化表达风格（9 项）"
        hint="文章类型默认基线 + 这里显式设置的字段共同决定最终表达风格；留空表示沿用文章类型默认基线。"
      >
        <div className="grid gap-3 sm:grid-cols-2">
          {styleFields.map((field) => (
            <label key={field.key} className="block">
              <span className="mb-1 block text-[12px] font-medium">{field.label}</span>
              <Select
                aria-label={field.label}
                value={String(
                  (value as unknown as Record<string, unknown>)[field.key] ?? "",
                )}
                onChange={(e) => set(field.key as never, e.target.value as never)}
              >
                <option value="">未设置（沿用类型默认基线）</option>
                {(() => {
                  const current = String(
                    (value as unknown as Record<string, unknown>)[field.key] ?? "",
                  );
                  if (current && !field.options.some((opt) => opt.value === current)) {
                    return (
                      <option value={current}>{current}（历史自定义值）</option>
                    );
                  }
                  return null;
                })()}
                {field.options.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </Select>
            </label>
          ))}
        </div>
      </SectionBlock>

      {/* 2. 开头模板 */}
      <SectionBlock
        icon={<Sparkles size={15} />}
        title="开头模板"
        hint="选择示例或自由编辑；模板经过安全替换，不执行任何表达式。"
      >
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-1.5 text-[12px]">
            <Checkbox
              aria-label="启用固定开头"
              checked={value.opening_enabled}
              onChange={(e) => set("opening_enabled", e.target.checked)}
            />
            启用固定开头
          </label>
          <label className="flex items-center gap-1.5 text-[12px]">
            <Checkbox
              aria-label="新文章自动应用开头"
              checked={value.auto_apply_opening}
              onChange={(e) => set("auto_apply_opening", e.target.checked)}
            />
            新文章自动生成时应用
          </label>
        </div>
        <div className="mb-2 flex flex-wrap gap-1.5">
          {openingPresets.map((preset) => (
            <Button
              key={preset.key}
              type="button"
              size="sm"
              variant={value.opening_template === preset.template ? "default" : "outline"}
              onClick={() => set("opening_template", preset.template)}
            >
              {preset.label}
            </Button>
          ))}
        </div>
        <Textarea
          aria-label="开头模板"
          rows={3}
          value={value.opening_template}
          placeholder="例如：大家好，我是 {{author_name}}。"
          onChange={(e) => set("opening_template", e.target.value)}
        />
        <VariableHint />
        <TemplateValidation template={value.opening_template} />
        {value.opening_enabled && (
          <PreviewBox label="开头预览" text={openingPreview} />
        )}
      </SectionBlock>

      {/* 3. 结尾模板 */}
      <SectionBlock icon={<Sparkles size={15} />} title="结尾模板">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-1.5 text-[12px]">
            <Checkbox
              aria-label="启用固定结尾"
              checked={value.ending_enabled}
              onChange={(e) => set("ending_enabled", e.target.checked)}
            />
            启用固定结尾
          </label>
          <label className="flex items-center gap-1.5 text-[12px]">
            <Checkbox
              aria-label="新文章自动应用结尾"
              checked={value.auto_apply_ending}
              onChange={(e) => set("auto_apply_ending", e.target.checked)}
            />
            新文章自动生成时应用
          </label>
        </div>
        <div className="mb-2 flex flex-wrap gap-1.5">
          {endingPresets.map((preset) => (
            <Button
              key={preset.key}
              type="button"
              size="sm"
              variant={value.ending_template === preset.template ? "default" : "outline"}
              onClick={() => set("ending_template", preset.template)}
            >
              {preset.label}
            </Button>
          ))}
        </div>
        <Textarea
          aria-label="结尾模板"
          rows={3}
          value={value.ending_template}
          placeholder="例如：我是 {{author_name}}，我们下篇文章见。"
          onChange={(e) => set("ending_template", e.target.value)}
        />
        <VariableHint />
        <TemplateValidation template={value.ending_template} />
        {value.ending_enabled && <PreviewBox label="结尾预览" text={endingPreview} />}
      </SectionBlock>

      {/* 4. 签名 */}
      <SectionBlock icon={<BadgeCheck size={15} />} title="文章签名">
        <label className="mb-2 flex items-center gap-1.5 text-[12px]">
          <Checkbox
            aria-label="显示签名"
            checked={value.signature_enabled}
            onChange={(e) => set("signature_enabled", e.target.checked)}
          />
          在文章末尾显示签名
        </label>
        <Textarea
          aria-label="签名模板"
          rows={2}
          value={value.signature_template}
          placeholder="例如：—— {{author_signature}}"
          onChange={(e) => set("signature_template", e.target.value)}
        />
        <VariableHint />
        <TemplateValidation template={value.signature_template} />
        {value.signature_enabled && <PreviewBox label="签名预览" text={signaturePreview} />}
      </SectionBlock>

      {/* 5. 默认文章风格 */}
      <SectionBlock title="默认文章风格" hint="新建文章时的默认平台与文章类型。">
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">默认平台</span>
            <Select
              aria-label="默认平台"
              value={value.default_platform}
              onChange={(e) => set("default_platform", e.target.value)}
            >
              {platforms.map((p) => (
                <option key={p} value={p}>
                  {PLATFORM_LABELS[p] ?? p}
                </option>
              ))}
            </Select>
          </label>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">默认文章类型</span>
            <Select
              aria-label="默认文章类型"
              value={value.default_article_type}
              onChange={(e) => set("default_article_type", e.target.value)}
            >
              {articleTypes.map((t) => (
                <option key={t} value={t}>
                  {TYPE_LABELS[t] ?? t}
                </option>
              ))}
            </Select>
          </label>
        </div>
      </SectionBlock>

      {/* 6. 公众号排版主题 */}
      <SectionBlock title="公众号排版主题" hint="用于公众号发布时的品牌视觉偏好。">
        <div className="flex flex-wrap gap-1.5">
          {themes.map((t) => (
            <Button
              key={t}
              type="button"
              size="sm"
              variant={value.default_theme === t ? "default" : "outline"}
              onClick={() => set("default_theme", t)}
            >
              {themeLabel(t)}
            </Button>
          ))}
        </div>
      </SectionBlock>

      {/* 分层独立模板：文章类型 / 平台 / 单篇 */}
      <SectionBlock
        title="独立模板（按文章类型 / 平台 / 单篇）"
        hint="优先级：单篇 > 文章类型 > 平台 > 全局。为不同场景配置独立开头/结尾/签名。"
      >
        <div className="mb-3 flex flex-wrap gap-1.5" role="tablist" aria-label="覆盖层级">
          {(
            [
              ["article_type_overrides", "按文章类型"],
              ["platform_overrides", "按平台"],
              ["article_overrides", "按单篇 ID"],
            ] as [OverrideBucket, string][]
          ).map(([key, label]) => (
            <Button
              key={key}
              type="button"
              role="tab"
              aria-selected={activeBucket === key}
              size="sm"
              variant={activeBucket === key ? "default" : "outline"}
              onClick={() => {
                setActiveBucket(key);
                const options =
                  key === "platform_overrides" ? platforms : articleTypes;
                setOverrideKey(options[0] ?? "");
              }}
            >
              {label}
            </Button>
          ))}
        </div>
        <label className="mb-3 block">
          <span className="mb-1 block text-[12px] font-medium">
            {activeBucket === "article_overrides" ? "文章 ID" : "目标"}
          </span>
          <Input
            aria-label="覆盖目标"
            list="branding-override-options"
            value={overrideKey}
            placeholder={activeBucket === "article_overrides" ? "输入文章 ID" : "选择或输入"}
            onChange={(e) => setOverrideKey(e.target.value)}
          />
          {activeBucket !== "article_overrides" && (
            <datalist id="branding-override-options">
              {keyOptions.map((k) => (
                <option key={k} value={k} />
              ))}
            </datalist>
          )}
        </label>
        {overrideKey ? (
          <div className="space-y-2.5 rounded-md border border-border bg-muted-bg/30 p-3">
            {overrideFields.map((field) => (
              <div key={field.key}>
                {field.type === "bool" ? (
                  <label className="flex items-center gap-1.5 text-[12px]">
                    <Checkbox
                      aria-label={`覆盖-${field.label}`}
                      checked={Boolean(currentOverride[field.key])}
                      onChange={(e) => setOverride(field.key, e.target.checked)}
                    />
                    {field.label}
                  </label>
                ) : (
                  <label className="block">
                    <span className="mb-1 block text-[12px] font-medium">{field.label}</span>
                    {field.type === "select" ? (
                      <Select
                        aria-label={`覆盖-${field.label}`}
                        value={String(currentOverride[field.key] ?? "")}
                        onChange={(e) => setOverride(field.key, e.target.value)}
                      >
                        <option value="">不覆盖（继承上层）</option>
                        {(field.options ?? []).map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </Select>
                    ) : field.key === "default_theme" ? (
                      <Select
                        aria-label={`覆盖-${field.label}`}
                        value={String(currentOverride[field.key] ?? "")}
                        onChange={(e) => setOverride(field.key, e.target.value)}
                      >
                        <option value="">不覆盖（继承上层）</option>
                        {themes.map((t) => (
                          <option key={t} value={t}>
                            {themeLabel(t)}
                          </option>
                        ))}
                      </Select>
                    ) : (
                      <Input
                        aria-label={`覆盖-${field.label}`}
                        value={String(currentOverride[field.key] ?? "")}
                        placeholder="留空表示不覆盖"
                        onChange={(e) => setOverride(field.key, e.target.value)}
                      />
                    )}
                    {field.key.includes("template") && <VariableHint compact />}
                  </label>
                )}
              </div>
            ))}
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={() => {
                const nextBucket = { ...bucket };
                delete nextBucket[overrideKey];
                set(activeBucket, nextBucket as never);
              }}
            >
              清除该覆盖
            </Button>
          </div>
        ) : (
          <p className="text-[11px] text-muted">先选择或输入目标，再配置独立模板。</p>
        )}
      </SectionBlock>

      {/* 实时预览上下文 */}
      <SectionBlock title="实时预览上下文">
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">示例标题</span>
            <Input
              aria-label="示例标题"
              value={previewTitle}
              onChange={(e) => setPreviewTitle(e.target.value)}
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[12px] font-medium">示例分类</span>
            <Input
              aria-label="示例分类"
              value={previewCategory}
              onChange={(e) => setPreviewCategory(e.target.value)}
            />
          </label>
        </div>
      </SectionBlock>

      {/* 操作区 */}
      <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
        <Button onClick={onSave} disabled={!dirty || saving}>
          <Save size={14} />
          {saving ? "保存中..." : "保存作者品牌"}
        </Button>
        <Button variant="ghost" onClick={onReset} disabled={!dirty || saving}>
          <RotateCcw size={13} />
          恢复已保存
        </Button>
        <Badge tone={dirty ? "warning" : "success"} className="ml-auto">
          {dirty ? "有未保存修改" : "已保存"}
        </Badge>
      </div>
    </div>
  );
}

function PreviewBox({ label, text }: { label: string; text: string }) {
  return (
    <div className="mt-2 rounded-md border border-primary/20 bg-primary/5 px-3 py-2">
      <div className="mb-1 flex items-center gap-1 text-[10px] font-medium text-primary">
        <Eye size={11} /> {label}
      </div>
      <p className="whitespace-pre-wrap break-words text-[12px] leading-relaxed text-foreground">
        {text || "（空 · 不会插入任何内容）"}
      </p>
    </div>
  );
}

export { normalizeAuthorBrand };
