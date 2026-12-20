/** 作者品牌前端工具：默认值、规范化、安全模板校验/渲染（与后端白名单规则一致）。
 *
 * 这里只做「展示与实时预览」，真正的持久化与权威校验在后端 API；
 * 本地渲染同样不使用第三方模板引擎，避免任何表达式执行。
 */

import type {
  AuthorBrandSettings,
  AuthorBrandValidation,
  AuthorBrandMeta,
} from "./types";

export const AUTHOR_BRAND_VARIABLES = [
  "author_name",
  "author_bio",
  "author_signature",
  "article_title",
  "article_category",
  "current_date",
] as const;

export const AUTHOR_BRAND_PLATFORMS = ["wechat", "x", "wordpress", "local_markdown", "generic"];
export const AUTHOR_BRAND_ARTICLE_TYPES = [
  "project_recommendation",
  "tutorial",
  "deep_analysis",
  "hot_take",
  "opinion_commentary",
  "product_experience",
  "technical_explainer",
  "product_comparison",
];
export const AUTHOR_BRAND_THEMES = ["default", "clean", "serif", "magazine", "minimal"];

/** 结构化表达风格字段（与后端 STYLE_FIELDS / STYLE_FIELD_ENUMS 对齐）。 */
export const AUTHOR_BRAND_STYLE_FIELDS: Array<{
  key: string;
  label: string;
  options: Array<{ value: string; label: string }>;
}> = [
  {
    key: "colloquial_level",
    label: "口语化程度",
    options: [
      { value: "low", label: "书面克制" },
      { value: "medium", label: "适度口语" },
      { value: "high", label: "明显口语化" },
    ],
  },
  {
    key: "paragraph_length_preference",
    label: "段落长度偏好",
    options: [
      { value: "short", label: "短段（1-2 句）" },
      { value: "medium", label: "中等段落" },
      { value: "long", label: "长段（3-5 句）" },
    ],
  },
  {
    key: "emoji_level",
    label: "Emoji 使用程度",
    options: [
      { value: "none", label: "不使用" },
      { value: "low", label: "少量点缀" },
      { value: "medium", label: "适中" },
      { value: "high", label: "较多" },
    ],
  },
  {
    key: "heading_style",
    label: "小标题风格",
    options: [
      { value: "statement", label: "陈述句" },
      { value: "question", label: "问句" },
      { value: "numbered", label: "编号" },
      { value: "mixed", label: "混合" },
      { value: "minimal", label: "少用小标题" },
    ],
  },
  {
    key: "metaphor_tendency",
    label: "比喻使用倾向",
    options: [
      { value: "low", label: "少用" },
      { value: "medium", label: "适度" },
      { value: "high", label: "多用" },
    ],
  },
  {
    key: "rhetorical_question_tendency",
    label: "反问使用倾向",
    options: [
      { value: "low", label: "少用" },
      { value: "medium", label: "适度" },
      { value: "high", label: "多用" },
    ],
  },
  {
    key: "opinion_strength",
    label: "观点表达强度",
    options: [
      { value: "light", label: "轻（少下判断）" },
      { value: "moderate", label: "适中" },
      { value: "strong", label: "强（明确立场）" },
    ],
  },
  {
    key: "technical_simplification",
    label: "技术解释通俗程度",
    options: [
      { value: "technical", label: "偏技术（保留术语）" },
      { value: "balanced", label: "平衡" },
      { value: "accessible", label: "通俗易懂" },
    ],
  },
  {
    key: "title_style_preference",
    label: "标题风格偏好",
    options: [
      { value: "concrete", label: "具体" },
      { value: "analytical", label: "分析型" },
      { value: "benefit", label: "收益型" },
      { value: "hook", label: "钩子型" },
      { value: "judgment", label: "判断型" },
      { value: "scene", label: "场景型" },
      { value: "concept", label: "概念型" },
      { value: "comparison", label: "对比型" },
    ],
  },
];

export const OPENING_PRESETS = [
  { key: "a", label: "开头 A", template: "大家好，我是 {{author_name}}。" },
  {
    key: "b",
    label: "开头 B",
    template: "你好，我是 {{author_name}}，这里主要分享技术、开源项目和 AI 领域的观察。",
  },
  {
    key: "c",
    label: "开头 C",
    template: "最近在关注 {{article_category}}，今天想和大家聊聊 {{article_title}}。",
  },
];

export const ENDING_PRESETS = [
  {
    key: "a",
    label: "结尾 A",
    template: "我是 {{author_name}}，持续分享技术实践与开源项目观察，我们下篇文章见。",
  },
  {
    key: "b",
    label: "结尾 B",
    template: "如果这篇文章对你有帮助，欢迎交流讨论。我是 {{author_name}}，我们下一篇见。",
  },
];

/** 默认配置：全部关闭，保证升级后旧文章不受影响。 */
export const AUTHOR_BRAND_DEFAULTS: AuthorBrandSettings = {
  author_name: "",
  author_bio: "",
  author_positioning: "",
  author_domains: "",
  target_readers: "",
  author_signature: "",
  avatar_url: "",
  tone: "",
  first_person_style: "",
  opinion_style: "",
  technical_depth: "",
  judgment_tendency: "",
  topic_angle_preference: "",
  technical_focus: "",
  opinion_formation: "",
  organization_style: "",
  allow_colloquial: false,
  opening_habit: "",
  body_organization: "",
  ending_habit: "",
  title_preference: "",
  paragraph_length: "",
  heading_style: "",
  emphasis_style: "",
  visual_habits: "",
  colloquial_level: "",
  paragraph_length_preference: "",
  emoji_level: "",
  metaphor_tendency: "",
  rhetorical_question_tendency: "",
  opinion_strength: "",
  technical_simplification: "",
  title_style_preference: "",
  default_platform: "wechat",
  default_article_type: "project_recommendation",
  opening_enabled: false,
  opening_template: OPENING_PRESETS[0].template,
  ending_enabled: false,
  ending_template: ENDING_PRESETS[0].template,
  signature_enabled: false,
  signature_template: "{{author_signature}}",
  default_theme: "default",
  auto_apply_opening: false,
  auto_apply_ending: false,
  platform_overrides: {},
  article_type_overrides: {},
  article_overrides: {},
  _meta: {
    variables: [...AUTHOR_BRAND_VARIABLES],
    platforms: AUTHOR_BRAND_PLATFORMS,
    article_types: AUTHOR_BRAND_ARTICLE_TYPES,
    themes: AUTHOR_BRAND_THEMES,
    opening_presets: OPENING_PRESETS,
    ending_presets: ENDING_PRESETS,
    style_fields: AUTHOR_BRAND_STYLE_FIELDS.map((field) => ({
      key: field.key,
      label: field.label,
      options: field.options.map((option) => option.value),
    })),
  },
};

const BOOL_FIELDS = new Set([
  "opening_enabled",
  "ending_enabled",
  "signature_enabled",
  "auto_apply_opening",
  "auto_apply_ending",
  "allow_colloquial",
]);

/** 把后端返回（可能缺字段/旧数据）规范化为完整配置。 */
export function normalizeAuthorBrand(raw: unknown): AuthorBrandSettings {
  const obj = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const out: Record<string, unknown> = { ...AUTHOR_BRAND_DEFAULTS };
  for (const key of Object.keys(AUTHOR_BRAND_DEFAULTS)) {
    if (key === "_meta") continue;
    const value = obj[key];
    if (value === undefined || value === null) continue;
    if (BOOL_FIELDS.has(key)) out[key] = Boolean(value);
    else if (key.endsWith("_overrides")) out[key] = value && typeof value === "object" ? value : {};
    else out[key] = typeof value === "string" ? value : String(value);
  }
  // 后端 _meta 优先（允许服务端扩展变量/主题），否则用本地默认
  out._meta = (obj._meta as AuthorBrandMeta) ?? AUTHOR_BRAND_DEFAULTS._meta;
  return out as unknown as AuthorBrandSettings;
}

/** 本地模板校验：与后端规则一致——只接受白名单标识符，拒绝 Jinja/表达式/未闭合。 */
export function validateBrandTemplate(template: string): AuthorBrandValidation {
  const errors: string[] = [];
  const variables: string[] = [];
  if (typeof template !== "string") {
    return { valid: false, errors: ["模板必须是文本"], variables };
  }
  if (/\{%.*?%\}|\{#.*?#\}/s.test(template)) {
    errors.push("不允许 Jinja 语句或注释（{% ... %} / {# ... #}）");
  }
  const allowed = new Set<string>(AUTHOR_BRAND_VARIABLES);
  const token = /\{\{(.*?)\}\}/gs;
  let match: RegExpExecArray | null;
  let stripped = template;
  while ((match = token.exec(template)) !== null) {
    const name = (match[1] ?? "").trim();
    if (/^[A-Za-z_][A-Za-z0-9_]*$/.test(name) && allowed.has(name)) {
      if (!variables.includes(name)) variables.push(name);
    } else {
      errors.push(`未知或非法变量：{{${name}}}`);
    }
  }
  stripped = template.replace(/\{\{(.*?)\}\}/gs, "");
  if (stripped.includes("{{") || stripped.includes("}}")) {
    errors.push("存在未闭合的 {{ 或 }}");
  }
  return { valid: errors.length === 0, errors, variables };
}

/** 本地安全渲染：仅白名单变量替换，缺失变量用空串（不产生 undefined）。 */
export function renderBrandTemplate(
  template: string,
  values: Record<string, string>,
): string {
  const check = validateBrandTemplate(template);
  if (!check.valid) return "";
  return template.replace(/\{\{(.*?)\}\}/gs, (_full, raw: string) => {
    const name = (raw ?? "").trim();
    const value = values[name];
    return value == null ? "" : value;
  });
}

/** 生成示例上下文字段（current_date 用本地日期 YYYY-MM-DD）。 */
export function sampleContext(
  config: AuthorBrandSettings,
  articleTitle = "示例文章标题",
  articleCategory = "技术",
): Record<string, string> {
  const now = new Date();
  const date = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(
    now.getDate(),
  ).padStart(2, "0")}`;
  return {
    author_name: config.author_name || "作者名称",
    author_bio: config.author_bio || "作者简介",
    author_signature: config.author_signature || "作者签名",
    article_title: articleTitle,
    article_category: articleCategory,
    current_date: date,
  };
}
