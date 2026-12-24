import { Checkbox, Input, Textarea } from "@/components/ui/Input";
import { Button } from "@/components/ui/Button";

export interface AuthorProfileSettings {
  name: string;
  enabled: boolean;
  tone: string;
  self_reference: string;
  fixed_opening: string;
  fixed_ending: string;
  opening_enabled: boolean;
  ending_enabled: boolean;
  common_vocabulary: string[];
  sentence_length: string;
  paragraph_habit: string;
  opinion_expression: string;
  colloquial_level: string;
  emoji_usage: string;
  title_habit: string;
  taboos: string[];
}

export const DEFAULT_AUTHOR_PROFILE: AuthorProfileSettings = {
  name: "",
  enabled: true,
  tone: "",
  self_reference: "我（与读者交流时用“你”）",
  fixed_opening: "大家好，这里是**小奏技术**，觉得文章不错可以点个赞和关注",
  fixed_ending: "",
  opening_enabled: true,
  ending_enabled: true,
  common_vocabulary: [],
  sentence_length: "短句为主，每句 15-25 字，避免连续长句",
  paragraph_habit: "短段落：每段 1-3 句，手机一屏能读完",
  opinion_expression: "先给判断，再给证据与适用边界；不把推断写成事实",
  colloquial_level: "中等：自然口语，避免学术腔与公文腔",
  emoji_usage: "克制：小标题可少量使用，正文默认不用",
  title_habit: "具体、有信息量，优先问题/数字/反差，不标题党",
  taboos: ["不编造未核实的数据", "不写官话套话", "不堆砌术语"],
};

function toList(value: unknown, fallback: string[]): string[] {
  if (Array.isArray(value)) {
    return value.map((item) => String(item ?? "").trim()).filter(Boolean);
  }
  if (typeof value === "string") {
    return value
      .split(/\n/)
      .map((item) => item.trim())
      .filter(Boolean);
  }
  return fallback;
}

export function normalizeAuthorProfile(raw: unknown): AuthorProfileSettings {
  const data = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const out: AuthorProfileSettings = { ...DEFAULT_AUTHOR_PROFILE };
  for (const key of [
    "name",
    "tone",
    "self_reference",
    "fixed_opening",
    "fixed_ending",
    "sentence_length",
    "paragraph_habit",
    "opinion_expression",
    "colloquial_level",
    "emoji_usage",
    "title_habit",
  ] as const) {
    if (key in data && data[key] !== null && data[key] !== undefined) {
      out[key] = String(data[key]);
    }
  }
  out.common_vocabulary = toList(data.common_vocabulary, DEFAULT_AUTHOR_PROFILE.common_vocabulary);
  out.taboos = toList(data.taboos, DEFAULT_AUTHOR_PROFILE.taboos);
  out.enabled = typeof data.enabled === "boolean" ? data.enabled : true;
  out.opening_enabled =
    typeof data.opening_enabled === "boolean" ? data.opening_enabled : true;
  out.ending_enabled =
    typeof data.ending_enabled === "boolean" ? data.ending_enabled : true;
  return out;
}

function linesToList(text: string): string[] {
  return text
    .split("\n")
    .map((item) => item.trim())
    .filter(Boolean);
}

const FIELDS: Array<{
  key: keyof AuthorProfileSettings;
  label: string;
  placeholder?: string;
  multiline?: boolean;
}> = [
  { key: "name", label: "作者名", placeholder: "署名/笔名" },
  { key: "tone", label: "语气", placeholder: "如：务实克制、像同事聊天" },
  { key: "self_reference", label: "自称方式", placeholder: "如：我 / 笔者 / 我们" },
  { key: "fixed_opening", label: "固定开场（每篇首段固定）", placeholder: "如：大家好，这里是……" },
  { key: "fixed_ending", label: "固定结尾", placeholder: "可选：固定的结尾句或签名" },
  { key: "sentence_length", label: "句子长度", placeholder: "如：短句为主，每句 15-25 字" },
  { key: "paragraph_habit", label: "段落习惯", placeholder: "如：短段落，每段 1-3 句" },
  { key: "opinion_expression", label: "观点表达", placeholder: "如：先给判断，再给证据与边界" },
  { key: "colloquial_level", label: "口语化程度", placeholder: "如：中等，自然口语" },
  { key: "emoji_usage", label: "Emoji 使用习惯", placeholder: "如：克制，正文默认不用" },
  { key: "title_habit", label: "标题习惯", placeholder: "如：问题式标题，避免标题党" },
];

export function AuthorProfilePanel({
  value,
  saved,
  onChange,
  onSave,
  onReset,
  saving,
}: {
  value: AuthorProfileSettings;
  saved: AuthorProfileSettings;
  onChange: (next: AuthorProfileSettings) => void;
  onSave: () => void;
  onReset: () => void;
  saving: boolean;
}) {
  const update = <K extends keyof AuthorProfileSettings>(
    key: K,
    next: AuthorProfileSettings[K],
  ) => onChange({ ...value, [key]: next });
  const dirty = JSON.stringify(value) !== JSON.stringify(saved);

  return (
    <div className="space-y-3">
      <label className="flex items-center gap-2 text-[12.5px]">
        <Checkbox
          checked={value.enabled}
          onChange={(e) => update("enabled", e.target.checked)}
        />
        <span>启用作者档案（只影响表达方式，不改变文章类型、内容结构、证据和平台排版）</span>
      </label>

      <div className="flex flex-wrap items-center gap-4 text-[12.5px]">
        <label className="flex items-center gap-2">
          <Checkbox
            checked={value.opening_enabled}
            onChange={(e) => update("opening_enabled", e.target.checked)}
          />
          <span>每篇固定插入开场白</span>
        </label>
        <label className="flex items-center gap-2">
          <Checkbox
            checked={value.ending_enabled}
            onChange={(e) => update("ending_enabled", e.target.checked)}
          />
          <span>每篇固定插入结尾/签名</span>
        </label>
      </div>

      <div className="grid gap-2.5 sm:grid-cols-2">
        {FIELDS.map(({ key, label, placeholder }) => (
          <label key={key} className="block text-[12px]">
            <div className="mb-1 text-muted">{label}</div>
            <Input
              value={value[key] as string}
              placeholder={placeholder}
              onChange={(e) => update(key, e.target.value as never)}
            />
          </label>
        ))}
      </div>

      <div className="grid gap-2.5 sm:grid-cols-2">
        <label className="block text-[12px]">
          <div className="mb-1 text-muted">常用词汇（每行一条）</div>
          <Textarea
            className="min-h-24"
            value={value.common_vocabulary.join("\n")}
            onChange={(e) => update("common_vocabulary", linesToList(e.target.value))}
          />
        </label>
        <label className="block text-[12px]">
          <div className="mb-1 text-muted">个人表达禁忌（每行一条）</div>
          <Textarea
            className="min-h-24"
            value={value.taboos.join("\n")}
            onChange={(e) => update("taboos", linesToList(e.target.value))}
          />
        </label>
      </div>

      <div className="flex items-center gap-2">
        <Button onClick={onSave} disabled={saving || !dirty}>
          保存作者档案
        </Button>
        <Button variant="outline" onClick={onReset} disabled={!dirty || saving}>
          重置
        </Button>
        {dirty && <span className="text-[11px] text-warning">有未保存修改</span>}
      </div>
    </div>
  );
}
