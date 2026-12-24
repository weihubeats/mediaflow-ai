import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { Checkbox, Input, Textarea } from "@/components/ui/Input";
import { cn } from "@/lib/utils";

export interface PlatformProfileData {
  key: string;
  label: string;
  description: string;
  content_format: string;
  title_rule: string;
  heading_rule: string;
  paragraph_rule: string;
  emoji_rule: string;
  length_rule: string;
  markdown_rules: string[];
  forbidden: string[];
  mobile_friendly: boolean;
  short_paragraphs: boolean;
  paragraph_max_chars: number;
  subheading_frequency: string;
}

export const DEFAULT_PLATFORM_PROFILES: Record<string, PlatformProfileData> = {
  wechat: {
    key: "wechat",
    label: "微信公众号",
    description: "手机阅读友好：移动端阅读优先，短段落、小标题清晰、合理 Emoji、避免超长技术段落",
    content_format: "markdown",
    title_rule: "标题 10-28 字，具体、有信息量；可用数字反差/场景痛点，避免夸张标题党",
    heading_rule: "正文小标题统一用 ##（H2），每 300-500 字一个小节；不要 H1",
    paragraph_rule: "短段落：每段 1-3 句，手机阅读友好；单段尽量不超过 120 字，避免过长技术段落",
    emoji_rule: "合理克制：小标题可少量使用 1 个 Emoji，正文不堆砌",
    length_rule:
      "以任务字数模式（word_mode）为准：目标/范围模式下把篇幅控制在目标区间内，自由模式下按内容完整度自然决定",
    markdown_rules: [
      "只输出 Markdown 正文，不输出与文章无关的解释",
      "代码块必须闭合并标注语言",
      "表格仅在确实需要对比时使用，且保证每行列数一致",
    ],
    forbidden: ["HTML 标签", "未闭合代码块", "空章节", "虚假链接"],
    mobile_friendly: true,
    short_paragraphs: true,
    paragraph_max_chars: 120,
    subheading_frequency: "每 300-500 字一个小标题",
  },
  x: {
    key: "x",
    label: "Twitter / X",
    description: "推文串与短内容：短句、强钩子、自然段分节、克制 Emoji",
    content_format: "markdown",
    title_rule: "首行作为推文串钩子，简短直接",
    heading_rule: "不使用 Markdown 标题或多级结构，按自然段分节",
    paragraph_rule: "每段尽量短，单条推文不超过 280 字符",
    emoji_rule: "克制，最多少量点缀",
    length_rule: "精炼，优先保留观点与证据",
    markdown_rules: ["输出纯文本/Markdown 混合，供发布中心转为推文串"],
    forbidden: ["HTML 标签", "多级 Markdown 标题"],
    mobile_friendly: true,
    short_paragraphs: true,
    paragraph_max_chars: 140,
    subheading_frequency: "不强制小标题",
  },
  markdown_blog: {
    key: "markdown_blog",
    label: "Markdown 博客",
    description: "长文技术博客：完整标题层级、代码块与表格、可读性与检索友好",
    content_format: "markdown",
    title_rule: "标题清晰准确，体现主题与核心判断",
    heading_rule: "使用 ## 作为主小节，必要时用 ###；不要 H1，标题层级不跳级",
    paragraph_rule: "段落清晰、逻辑递进；技术段落可以较长，但一段只讲一个要点",
    emoji_rule: "默认不用；作者明确要求时可少量使用",
    length_rule: "以任务字数模式（word_mode）为准，不强行压缩或拉长",
    markdown_rules: [
      "代码块必须闭合并标注语言",
      "表格列数一致，复杂对比可使用表格",
      "链接使用真实 URL，不输出虚假链接",
    ],
    forbidden: ["HTML 标签", "未闭合代码块", "空章节", "虚假链接"],
    mobile_friendly: false,
    short_paragraphs: false,
    paragraph_max_chars: 260,
    subheading_frequency: "每 400-800 字一个小标题",
  },
  zhihu: {
    key: "zhihu",
    label: "知乎",
    description: "问答与观点文章：段落适中、逻辑递进、少用 Emoji",
    content_format: "markdown",
    title_rule: "标题清晰表达问题或判断，不夸张",
    heading_rule: "正文用 ## 分节",
    paragraph_rule: "段落适中，逻辑递进清晰",
    emoji_rule: "正文不使用 Emoji",
    length_rule: "以任务字数模式（word_mode）为准，论证完整",
    markdown_rules: ["兼容 Markdown"],
    forbidden: ["HTML 标签"],
    mobile_friendly: true,
    short_paragraphs: true,
    paragraph_max_chars: 180,
    subheading_frequency: "每 500-800 字一个小标题",
  },
  generic: {
    key: "generic",
    label: "通用 Markdown",
    description: "通用 Markdown 排版：清晰段落与二级标题",
    content_format: "markdown",
    title_rule: "标题清晰准确",
    heading_rule: "正文用 ## 分节，不使用 H1",
    paragraph_rule: "段落清晰，避免超长段落",
    emoji_rule: "克制",
    length_rule: "以任务字数模式（word_mode）为准",
    markdown_rules: ["代码块闭合", "表格列数一致"],
    forbidden: ["HTML 标签"],
    mobile_friendly: true,
    short_paragraphs: true,
    paragraph_max_chars: 180,
    subheading_frequency: "每 400-600 字一个小标题",
  },
  local_markdown: {
    key: "local_markdown",
    label: "本地 Markdown 导出",
    description: "本地导出 Markdown：结构与格式规范",
    content_format: "markdown",
    title_rule: "标题清晰准确",
    heading_rule: "正文用 ## 分节，不使用 H1",
    paragraph_rule: "段落清晰",
    emoji_rule: "不限制",
    length_rule: "以任务字数模式（word_mode）为准",
    markdown_rules: ["标准 Markdown"],
    forbidden: [],
    mobile_friendly: false,
    short_paragraphs: false,
    paragraph_max_chars: 260,
    subheading_frequency: "每 400-800 字一个小标题",
  },
};

const TEXT_FIELDS: Array<{ key: keyof PlatformProfileData; label: string }> = [
  { key: "label", label: "平台名称" },
  { key: "description", label: "平台风格说明" },
  { key: "title_rule", label: "标题规则" },
  { key: "heading_rule", label: "结构规则" },
  { key: "paragraph_rule", label: "段落规则" },
  { key: "emoji_rule", label: "Emoji 规则" },
  { key: "length_rule", label: "篇幅规则" },
  { key: "subheading_frequency", label: "小标题频率" },
];

function strList(value: unknown, fallback: string[]): string[] {
  if (Array.isArray(value)) {
    return value.map((item) => String(item ?? "").trim()).filter(Boolean);
  }
  if (typeof value === "string") {
    return value
      .split("\n")
      .map((item) => item.trim())
      .filter(Boolean);
  }
  return [...fallback];
}

export function normalizePlatformProfiles(raw: unknown): Record<string, PlatformProfileData> {
  const data = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const out: Record<string, PlatformProfileData> = {};
  for (const [key, base] of Object.entries(DEFAULT_PLATFORM_PROFILES)) {
    const patch = (data[key] && typeof data[key] === "object" ? data[key] : {}) as Record<
      string,
      unknown
    >;
    out[key] = {
      key,
      label: typeof patch.label === "string" ? patch.label : base.label,
      description: typeof patch.description === "string" ? patch.description : base.description,
      content_format:
        typeof patch.content_format === "string" ? patch.content_format : base.content_format,
      title_rule: typeof patch.title_rule === "string" ? patch.title_rule : base.title_rule,
      heading_rule:
        typeof patch.heading_rule === "string" ? patch.heading_rule : base.heading_rule,
      paragraph_rule:
        typeof patch.paragraph_rule === "string" ? patch.paragraph_rule : base.paragraph_rule,
      emoji_rule: typeof patch.emoji_rule === "string" ? patch.emoji_rule : base.emoji_rule,
      length_rule: typeof patch.length_rule === "string" ? patch.length_rule : base.length_rule,
      markdown_rules: strList(patch.markdown_rules, base.markdown_rules),
      forbidden: strList(patch.forbidden, base.forbidden),
      mobile_friendly:
        typeof patch.mobile_friendly === "boolean" ? patch.mobile_friendly : base.mobile_friendly,
      short_paragraphs:
        typeof patch.short_paragraphs === "boolean" ? patch.short_paragraphs : base.short_paragraphs,
      paragraph_max_chars:
        typeof patch.paragraph_max_chars === "number"
          ? patch.paragraph_max_chars
          : base.paragraph_max_chars,
      subheading_frequency:
        typeof patch.subheading_frequency === "string"
          ? patch.subheading_frequency
          : base.subheading_frequency,
    };
  }
  return out;
}

function linesToList(text: string): string[] {
  return text
    .split("\n")
    .map((item) => item.trim())
    .filter(Boolean);
}

export function PlatformProfilesPanel({
  value,
  saved,
  onChange,
  onSave,
  onReset,
  saving,
}: {
  value: Record<string, PlatformProfileData>;
  saved: Record<string, PlatformProfileData>;
  onChange: (next: Record<string, PlatformProfileData>) => void;
  onSave: () => void;
  onReset: () => void;
  saving: boolean;
}) {
  const keys = Object.keys(DEFAULT_PLATFORM_PROFILES);
  const [active, setActive] = useState(keys[0]);
  const profile = value[active] ?? DEFAULT_PLATFORM_PROFILES[active];
  const dirty = JSON.stringify(value) !== JSON.stringify(saved);

  const update = <K extends keyof PlatformProfileData>(
    key: K,
    next: PlatformProfileData[K],
  ) => onChange({ ...value, [active]: { ...profile, [key]: next } });

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-1">
        {keys.map((key) => (
          <button
            key={key}
            type="button"
            onClick={() => setActive(key)}
            className={cn(
              "cursor-pointer rounded-md border px-2.5 py-1 text-[12px] transition-colors",
              active === key
                ? "border-primary bg-primary text-primary-fg"
                : "border-border bg-white text-foreground hover:border-primary/50",
            )}
          >
            {value[key]?.label ?? key}
          </button>
        ))}
      </div>

      <div className="flex flex-wrap gap-4 text-[12px]">
        <label className="flex items-center gap-2">
          <Checkbox
            checked={profile.mobile_friendly}
            onChange={(e) => update("mobile_friendly", e.target.checked)}
          />
          手机阅读友好
        </label>
        <label className="flex items-center gap-2">
          <Checkbox
            checked={profile.short_paragraphs}
            onChange={(e) => update("short_paragraphs", e.target.checked)}
          />
          短段落优先
        </label>
        <label className="flex items-center gap-2">
          最大段长
          <Input
            type="number"
            className="h-7 w-20 text-xs"
            value={profile.paragraph_max_chars}
            onChange={(e) =>
              update("paragraph_max_chars", Number(e.target.value) || profile.paragraph_max_chars)
            }
          />
          字
        </label>
      </div>

      <div className="grid gap-2.5 sm:grid-cols-2">
        {TEXT_FIELDS.map(({ key, label }) => (
          <label key={key} className="block text-[12px]">
            <div className="mb-1 text-muted">{label}</div>
            <Input
              value={String(profile[key] ?? "")}
              onChange={(e) => update(key, e.target.value as never)}
            />
          </label>
        ))}
      </div>

      <div className="grid gap-2.5 sm:grid-cols-2">
        <label className="block text-[12px]">
          <div className="mb-1 text-muted">格式要求（每行一条）</div>
          <Textarea
            className="min-h-24"
            value={profile.markdown_rules.join("\n")}
            onChange={(e) => update("markdown_rules", linesToList(e.target.value))}
          />
        </label>
        <label className="block text-[12px]">
          <div className="mb-1 text-muted">禁止项（每行一条）</div>
          <Textarea
            className="min-h-24"
            value={profile.forbidden.join("\n")}
            onChange={(e) => update("forbidden", linesToList(e.target.value))}
          />
        </label>
      </div>

      <div className="flex items-center gap-2">
        <Button onClick={onSave} disabled={saving || !dirty}>
          保存平台规则
        </Button>
        <Button variant="outline" onClick={onReset} disabled={!dirty || saving}>
          重置
        </Button>
        {dirty && <span className="text-[11px] text-warning">有未保存修改</span>}
      </div>
    </div>
  );
}
