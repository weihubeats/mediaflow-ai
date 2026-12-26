/** 后端 API 类型（与 backend/mediaflow/api/schemas.py 对齐） */

export interface ArticleLineageSource {
  id: string;
  title: string;
  url: string;
  source_type: string;
  target_kind: string;
  fetch_status: string;
  role: string;
  created_at: string | null;
}

export interface ArticleLineageRepo {
  id: string | null;
  article_id: string;
  source_id: string | null;
  full_name: string;
  url: string;
  derived: boolean;
  created_at: string | null;
}

export interface ArticleLineageTopic {
  id: string;
  title: string;
  url: string;
  source: string;
  category: string;
  status: string;
  metric: number | null;
  hot_score: number;
  linked_at: string | null;
}

export interface ArticleLineageAsset {
  id: string;
  filename: string;
  url: string;
  relative_path: string;
  mime: string;
  size_bytes: number;
  width: number | null;
  height: number | null;
  format: string | null;
  source_id: string | null;
  created_at: string | null;
}

export interface ArticleLineageRun {
  id: string;
  article_type: string;
  status: string;
  current_stage: string;
  target_words: number;
  source_ids: string[];
  task_id: string | null;
  error_code: string;
  error_message: string | null;
  total_input_tokens: number;
  total_output_tokens: number;
  created_at: string | null;
  updated_at: string | null;
}

export interface ArticlePublicationItem {
  id: string;
  article_id: string;
  platform: string;
  status: string;
  status_label: string;
  url: string;
  version_no: number;
  error_message: string | null;
  published_at: string | null;
  last_export_id: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface ArticlePublishRecordItem {
  id: string;
  platform: string;
  provider: string;
  format: string;
  status: string;
  version_no: number;
  url: string;
  location: string;
  error_message: string | null;
  publish_request_id: string | null;
  created_at: string | null;
}

export interface ArticleLineage {
  sources: ArticleLineageSource[];
  github_repos: ArticleLineageRepo[];
  trending_topics: ArticleLineageTopic[];
  assets: ArticleLineageAsset[];
  pipeline_runs: ArticleLineageRun[];
  publish_records: ArticlePublishRecordItem[];
  publications: ArticlePublicationItem[];
}

export interface ArticleListItem {
  id: string;
  title: string;
  status: string;
  status_label?: string;
  tags: string[];
  tag_ids?: string[];
  current_version_no: number;
  created_at: string | null;
  updated_at: string | null;
  last_version_at: string | null;
  category_id?: string | null;
  category_name?: string | null;
  article_type?: string;
  publish_platform?: string;
  creation_source?: string;
  last_published_at?: string | null;
}

export interface ArticleDetail extends ArticleListItem {
  content: string;
  lineage?: ArticleLineage;
}

export interface ArticleUpdatePayload {
  title?: string;
  content?: string;
  status?: string;
  tags?: string[];
  tag_ids?: string[];
  category_id?: string | null;
  article_type?: string;
  publish_platform?: string;
  creation_source?: string;
  expected_updated_at?: string;
  expected_version_no?: number;
}

export interface ArticleListParams {
  q?: string;
  status?: string;
  category_id?: string;
  tag_ids?: string[];
  tag_match?: "any" | "all";
  created_from?: string;
  created_to?: string;
  updated_from?: string;
  updated_to?: string;
  sort?: string;
  order?: "asc" | "desc";
  limit?: number;
  offset?: number;
}

export interface ArticleCategoryItem {
  id: string;
  name: string;
  color: string;
  sort_order: number;
  article_count: number;
  created_at: string | null;
  updated_at: string | null;
}

export interface ArticleTagItem {
  id: string;
  name: string;
  color: string;
  article_count: number;
  created_at: string | null;
  updated_at: string | null;
}

export interface BatchOperationResult {
  updated?: number;
  ids?: string[];
  deleted?: string[];
  deleted_count?: number;
  missing: string[];
  status?: string;
}

export interface BatchExportResult {
  format: string;
  filename: string;
  content: string;
  count: number;
}

export interface VersionItem {
  version_no: number;
  title: string;
  source: string;
  note: string | null;
  created_at: string | null;
}

export interface VersionDetail extends VersionItem {
  content: string;
}

export interface AssetItem {
  id: string;
  article_id: string | null;
  source_id: string | null;
  category: "auto" | "manual";
  content_hash: string | null;
  url: string;
  relative_path: string;
  filename: string;
  mime: string;
  size_bytes: number;
  width: number | null;
  height: number | null;
  format: string | null;
  file_url: string;
  created_at: string | null;
}

export type TaskStatus = "PENDING" | "RUNNING" | "SUCCESS" | "FAILED" | "CANCELLED";

export interface TaskItem {
  id: string;
  type: string;
  payload: Record<string, unknown>;
  status: TaskStatus;
  priority: number;
  progress: number;
  progress_message: string | null;
  attempts: number;
  max_attempts: number;
  timeout_seconds: number;
  last_error: string | null;
  next_run_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  result: Record<string, unknown> | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface TaskLogItem {
  level: string;
  message: string;
  created_at: string | null;
}

export interface TopicAngle {
  name: string;
  reason?: string;
}

export interface TopicAnalysis {
  origin?: Record<string, unknown>;
  inference?: {
    summary_zh?: string;
    background?: string;
    core_event?: string;
    technical_value?: string;
    potential_impact?: string;
    article_angles?: TopicAngle[];
    titles?: string[];
    relevance_score?: number;
  };
  disclaimer?: string;
}

export interface TopicItem {
  id: string;
  source: string;
  title: string;
  url: string;
  metric: number | null;
  summary: string | null;
  summary_zh: string | null;
  bookmarked: boolean;
  category: string;
  language: string;
  hot_score: number;
  published_at: string | null;
  status: "new" | "saved" | "ignored" | "created" | string;
  ai_summary: string | null;
  ai_analysis: TopicAnalysis | null;
  relevance_score: number | null;
  source_metadata: Record<string, unknown>;
  collected_at: string | null;
}

export type ProviderKind = "openai" | "anthropic" | "openai_compatible";

export interface AIProviderEntry {
  /** 稳定 id：前端新建时生成，后端按 id 匹配已保存的脱敏密钥 */
  id: string;
  /** 用户自定义的显示名称（如「DeepSeek 官方」「硅基流动」） */
  name: string;
  kind: ProviderKind;
  api_key: string;
  base_url: string;
  /** 当前选中模型（必须是 models 中的一项） */
  model: string;
  /** 该供应商下可用的模型列表 */
  models: string[];
}

export interface AISettings {
  /** 当前生效供应商："mock" 或 providers 中某条的 id */
  active_provider_id: string;
  /** 兼容旧后端：当前生效供应商类型（mock/openai/anthropic/openai_compatible） */
  provider: string;
  timeout_seconds: number;
  /** 可配置任意多个供应商，随时切换当前生效项 */
  providers: AIProviderEntry[];
  /** 旧结构兼容字段（后端仍返回镜像，前端不再依赖） */
  openai?: ProviderConfig;
  anthropic?: ProviderConfig;
  openai_compatible?: ProviderConfig;
}

export interface ProviderConfig {
  api_key: string;
  /** 当前用于生成的模型（必须是 models 中的一项，或留空使用默认模型） */
  model: string;
  base_url: string;
  /** 同一 API 凭证下可用的模型列表（一个 API 可配置多个模型，model 为当前选中项） */
  models: string[];
}

export type TrendingFeed = string | { name?: string; url: string };

export interface TrendingSettings {
  enabled: boolean;
  sources: string[];
  max_per_source: number;
  schedule_interval_minutes: number;
  rss_feeds?: TrendingFeed[];
  custom_rss_feeds?: TrendingFeed[];
  reddit?: { enabled: boolean; subreddits: string[] };
  producthunt?: { enabled: boolean; token: string };
  x_enabled?: boolean;
  x_query?: string;
}

export interface BackupSettings {
  retention: number;
  interval_hours: number;
}

/** 作者品牌：与写作风格系统分离的作者身份 + 固定开头/结尾/签名 + 排版偏好。 */
export type AuthorBrandField =
  | "author_name"
  | "author_bio"
  | "author_signature"
  | "avatar_url"
  | "default_platform"
  | "default_article_type"
  | "opening_enabled"
  | "opening_template"
  | "ending_enabled"
  | "ending_template"
  | "signature_enabled"
  | "signature_template"
  | "default_theme"
  | "auto_apply_opening"
  | "auto_apply_ending"
  | AuthorBrandStyleField;

export interface AuthorBrandOverride {
  [field: string]: string | boolean;
}

export interface AuthorBrandMeta {
  variables: string[];
  platforms: string[];
  article_types: string[];
  themes: string[];
  opening_presets: { key: string; label: string; template: string }[];
  ending_presets: { key: string; label: string; template: string }[];
  style_fields?: { key: string; label: string; options: string[] }[];
}

export interface AuthorBrandSettings {
  author_name: string;
  author_bio: string;
  author_positioning: string;
  author_domains: string;
  target_readers: string;
  author_signature: string;
  avatar_url: string;
  tone: string;
  first_person_style: string;
  opinion_style: string;
  technical_depth: string;
  judgment_tendency: string;
  topic_angle_preference?: string;
  technical_focus?: string;
  opinion_formation?: string;
  organization_style?: string;
  allow_colloquial: boolean;
  opening_habit: string;
  body_organization: string;
  ending_habit: string;
  title_preference: string;
  paragraph_length: string;
  heading_style: string;
  emphasis_style: string;
  visual_habits?: string;
  default_platform: string;
  default_article_type: string;
  opening_enabled: boolean;
  opening_template: string;
  ending_enabled: boolean;
  ending_template: string;
  signature_enabled: boolean;
  signature_template: string;
  default_theme: string;
  auto_apply_opening: boolean;
  auto_apply_ending: boolean;
  platform_overrides: Record<string, AuthorBrandOverride>;
  article_type_overrides: Record<string, AuthorBrandOverride>;
  article_overrides: Record<string, AuthorBrandOverride>;
  // 结构化表达风格（9 项，空字符串表示未设置；heading_style 已在上方声明）
  colloquial_level?: string;
  paragraph_length_preference?: string;
  emoji_level?: string;
  metaphor_tendency?: string;
  rhetorical_question_tendency?: string;
  opinion_strength?: string;
  technical_simplification?: string;
  title_style_preference?: string;
  _meta?: AuthorBrandMeta;
}

export interface AuthorBrandValidation {
  valid: boolean;
  errors: string[];
  variables: string[];
}

export interface AuthorBrandPreview {
  valid: boolean;
  errors: string[];
  text: string;
}

export interface AuthorBrandApplyResult {
  content: string;
  changed: boolean;
  warnings: string[];
  effective: Record<string, unknown>;
}

export interface SourceInfo {
  name: string;
  label: string;
  enabled: boolean;
  group?: string;
  configurable?: boolean;
}

export interface SystemInfo {
  version: string;
  data_home: string;
  dirs: Record<string, string>;
  database_size_bytes: number;
  storage: { files: number; bytes: number };
  counts: { articles: number; assets: number; topics: number };
  tasks_by_status: Record<string, number>;
  worker: { running: number; concurrency: number };
  host: string;
  port: number;
}

export interface ProviderInfo {
  name: string;
  label: string;
  requires_key: boolean;
  requires_base_url: boolean;
  default_model: string;
}

export interface BackupInfo {
  filename: string;
  size_bytes: number;
  created_at: string;
}

export interface ExportRecordItem {
  id: string;
  article_id: string | null;
  version_no: number;
  title: string;
  provider: string;
  platform: string;
  format: string;
  status: string;
  location: string;
  url: string;
  target_url: string;
  error_message: string | null;
  images_copied: number;
  word_count: number;
  publish_request_id?: string | null;
  created_at: string | null;
}

export type ExportFormat = "markdown" | "zip" | "html" | "txt" | "pdf" | "docx";

export interface ExportFormatOption {
  key: ExportFormat;
  label: string;
}

export type PublishCapabilityMode =
  | "manual_export_only"
  | "requires_authorization"
  | "real_publish"
  | "unsupported";

export interface PublishContentMode {
  key: "single" | "thread" | "long_form" | string;
  label: string;
  supported: boolean;
  available: boolean;
  max_length?: number;
  max_tweets?: number;
  description?: string;
  reason?: string;
}

export interface PublishProviderCapability {
  platform: string;
  name: string;
  label: string;
  description: string;
  implementation: string;
  mode: PublishCapabilityMode;
  status: string;
  status_label: string;
  reason: string;
  configured: boolean;
  missing: string[];
  required_fields: string[];
  can_publish: boolean;
  supports_manual_export: boolean;
  manual_export_formats: string[];
  formats: string[];
  limits: Record<string, number | string>;
  content_modes?: PublishContentMode[];
  supports_thread?: boolean;
  warnings: string[];
}

export interface PublishProvidersResponse {
  providers: PublishProviderCapability[];
  export_formats: ExportFormatOption[];
}

// ---- 统一文章渲染（Prompt 04：编辑器预览与平台最终排版一致性） ----

export type RenderPlatformKey =
  | "generic"
  | "wechat"
  | "zhihu"
  | "wordpress"
  | "x"
  | "xiaohongshu"
  | string;

export interface RenderThemeOption {
  key: string;
  label: string;
  description: string;
  /** 内置主题不可被覆盖/删除；自定义主题追加在内置之后 */
  builtin?: boolean;
  base_theme?: string;
  updated_at?: string;
}

export type ThemeTokens = Record<string, string>;

export interface RenderThemeSnapshot {
  key: string;
  label: string;
  builtin?: boolean;
  base_theme?: string;
  tokens: ThemeTokens;
}

export interface RenderThemeDetail extends RenderThemeOption {
  builtin: boolean;
  base_theme: string;
  tokens: ThemeTokens;
  snapshot?: RenderThemeSnapshot;
  created_at?: string;
  updated_at?: string;
}

export interface ThemeTokenOption {
  value: string;
  label: string;
}

export interface ThemeTokenPreset {
  key: string;
  label: string;
  value: string;
}

export interface ThemeTokenSpec {
  key: string;
  label: string;
  group: string;
  type: "color" | "size" | "number" | "weight" | "enum" | "font" | string;
  unit?: string;
  min?: number;
  max?: number;
  step?: number;
  default?: string;
  allow_transparent?: boolean;
  advanced?: boolean;
  max_len?: number;
  options?: ThemeTokenOption[];
  presets?: ThemeTokenPreset[];
}

export interface ThemeDesignSpec {
  groups: { key: string; label: string }[];
  tokens: ThemeTokenSpec[];
}

export interface ThemeAssignments {
  default_theme: string;
  platform_overrides: Record<string, string>;
  article_type_overrides: Record<string, string>;
  article_overrides: Record<string, string>;
}

export interface ThemeListResponse {
  themes: RenderThemeDetail[];
  builtin_keys: string[];
  custom_keys: string[];
  spec: ThemeDesignSpec;
  default_theme: string;
  assignments: ThemeAssignments;
}

export interface ThemeDraftPreviewRequest {
  markdown: string;
  title?: string;
  platform?: string;
  theme?: string;
  theme_key?: string;
  base_theme?: string;
  label?: string;
  tokens?: ThemeTokens;
  image_map?: Record<string, string>;
}

export interface RenderPlatformCapability {
  platform: RenderPlatformKey;
  label: string;
  html_mode: "document" | "inline_html" | "semantic_html" | "plain_text" | string;
  supports: Record<string, boolean>;
  degradations: string[];
}

export interface RenderBlockOption {
  variant: "important" | "opinion" | "info" | "warning" | "takeaway";
  label: string;
  syntax: string;
}

export interface RenderCatalog {
  themes: RenderThemeOption[];
  default_theme: string;
  platforms: RenderPlatformCapability[];
  blocks?: RenderBlockOption[];
  custom_themes?: RenderThemeDetail[];
}

export interface RenderPreviewRequest {
  markdown: string;
  title?: string;
  platform?: RenderPlatformKey;
  theme?: string;
  /** 文章类型/文章 ID：后端按「单篇 > 文章类型 > 平台 > 全局」解析主题 */
  article_type?: string;
  article_id?: string;
  /** 历史主题快照：原样复现历史文章的样式，不随主题编辑/删除变化 */
  theme_snapshot?: RenderThemeSnapshot;
  author_brand?: Record<string, unknown>;
  image_map?: Record<string, string>;
}

export interface RenderPreviewImage {
  alt: string;
  url: string;
  src: string;
}

/** Markdown 规范化 / 校验报告（与后端 publishers.markdown_* 输出一致）。 */
export interface MarkdownNormalizationChange {
  kind: string;
  line: number;
  before: string;
  after: string;
  message: string;
}

export interface MarkdownIssue {
  code: string;
  severity: "error" | "warning";
  message: string;
  line: number;
  category: string;
}

export interface MarkdownNormalizationReport {
  original: string;
  normalized: string;
  changed: boolean;
  changes: MarkdownNormalizationChange[];
  issues: MarkdownIssue[];
  diff: Array<{ op: string; before: string[]; after: string[] }>;
}

export interface MarkdownHeading {
  level: number;
  text: string;
  line: number;
}

export interface MarkdownAstNode {
  type: string;
  start_line: number;
  end_line: number;
  level: number;
  text: string;
  attrs: Record<string, unknown>;
  children: MarkdownAstNode[];
}

export interface MarkdownStructureReport {
  ok: boolean;
  issues: MarkdownIssue[];
  headings: MarkdownHeading[];
  counts: Record<string, number>;
  /** 后端 Markdown Parser（markdown-it-py）生成的统一 AST */
  ast?: {
    nodes: MarkdownAstNode[];
    issues: MarkdownIssue[];
    counts: Record<string, number>;
    headings: MarkdownHeading[];
    parse_error: string | null;
  };
  ast_validation?: {
    ok: boolean;
    errors: MarkdownIssue[];
    warnings: MarkdownIssue[];
  };
}

export interface MarkdownImageFinding {
  url: string;
  src: string;
  alt: string;
  line: number;
  start: number;
  end: number;
  severity: "error" | "warning";
  code: string;
  message: string;
  blocked: boolean;
}

export interface MarkdownImageReport {
  ok: boolean;
  total: number;
  valid: number;
  invalid: number;
  blocked_urls: string[];
  findings: MarkdownImageFinding[];
}

export interface RenderPreviewResult {
  platform: RenderPlatformKey;
  theme: string;
  title: string;
  format: string;
  preview_html: string;
  platform_html: string;
  text: string;
  markdown: string;
  /** 规范化前的原始 Markdown（后端修复错误转义等后仍保留原文） */
  markdown_original?: string;
  normalization?: MarkdownNormalizationReport | null;
  structure?: MarkdownStructureReport | null;
  image_report?: MarkdownImageReport | null;
  capabilities: RenderPlatformCapability;
  degradations: string[];
  warnings: string[];
  errors: string[];
  images: RenderPreviewImage[];
  links: Array<{ text?: string; label?: string; url: string }>;
  char_count: number;
  max_length: number | null;
  length_unit: string;
  title_max_length?: number;
  suggested_mode?: "single" | "thread";
  long_form_supported?: boolean;
  theme_source?:
    | "explicit"
    | "author_brand"
    | "settings"
    | "scoped"
    | "article_override"
    | "default"
    | "fallback"
    | "snapshot"
    | "draft"
    | string;
  theme_snapshot?: RenderThemeSnapshot | null;
  author_brand?: {
    author_name?: string;
    author_signature?: string;
    default_platform?: string;
    default_theme?: string;
  } | null;
}

export interface PublishPreviewResponse {
  article_id: string;
  article_title: string;
  /** 预览对应的文章版本/更新时间：复制前用于确认预览与当前正文一致 */
  article_version_no?: number;
  article_updated_at?: string | null;
  platform: string;
  provider: string;
  format: string;
  title: string;
  content: string;
  html?: string;
  platform_html?: string;
  preview_html?: string;
  text?: string;
  markdown?: string;
  markdown_original?: string;
  normalization?: MarkdownNormalizationReport | null;
  structure?: MarkdownStructureReport | null;
  image_report?: MarkdownImageReport | null;
  theme?: string;
  degradations?: string[];
  capabilities?: RenderPlatformCapability;
  char_count: number;
  max_length: number | null;
  title_max_length?: number;
  length_unit: string;
  warnings: string[];
  errors: string[];
  images: string[];
  links: Array<{ label?: string; url: string }>;
  capability: PublishProviderCapability;
  publishable: boolean;
  export_format_label?: string;
  suggested_mode?: "single" | "thread";
  long_form_supported?: boolean;
}

export interface PublishActionResult extends ExportRecordItem {
  size_bytes?: number;
  format_label?: string;
  message?: string;
  meta?: Record<string, unknown>;
  request_id?: string;
  publish_request_id?: string | null;
  tweets?: PublishTweetItem[];
}

export interface ThreadTweetSource {
  article_id?: string;
  article_version_no?: number;
  paragraph_indices: number[];
  origins: string[];
  block_kinds?: string[];
  split_levels?: string[];
}

export interface ThreadTweet {
  index?: number;
  position?: number;
  text: string;
  weighted_length: number;
  max_length?: number;
  exceeds?: boolean;
  source: ThreadTweetSource;
}

export interface ThreadPreviewResponse {
  article_id: string;
  article_title: string;
  article_version_no: number;
  platform: string;
  provider?: string;
  capability?: PublishProviderCapability;
  mode: "single" | "thread";
  max_length: number;
  length_unit: string;
  tweets: ThreadTweet[];
  tweet_count: number;
  total_weighted_length: number;
  paragraph_count: number;
  split_stats?: Record<string, number>;
  truncated: boolean;
  long_form_supported?: boolean;
  warnings: string[];
  errors: string[];
  options: {
    first_tweet?: string;
    ending?: string;
    numbering?: boolean;
    include_title?: boolean;
  };
  publishable?: boolean;
}

export type PublishRequestStatus =
  | "PENDING"
  | "PUBLISHING"
  | "SUCCESS"
  | "PARTIAL_SUCCESS"
  | "FAILED"
  | "UNKNOWN";

export interface PublishTweetItem {
  id: string;
  position: number;
  text: string;
  weighted_length: number;
  max_length: number;
  status: PublishRequestStatus;
  status_label?: string;
  source: ThreadTweetSource;
  platform_tweet_id: string;
  platform_url: string;
  in_reply_to_tweet_id: string;
  error_message: string | null;
  attempt_count: number;
  published_at: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface PublishRequestItem {
  id: string;
  publish_request_id?: string;
  request_id: string;
  article_id: string | null;
  article_title: string;
  article_version_no: number;
  title?: string;
  version_no?: number;
  platform: string;
  mode: "single" | "thread" | string;
  status: PublishRequestStatus;
  status_label?: string;
  total_tweets: number;
  tweet_count?: number;
  published_count: number;
  failed_count: number;
  unknown_count: number;
  pending_count: number;
  error_message: string | null;
  root_tweet_id: string;
  root_url: string;
  article_snapshot?: {
    article_id?: string;
    title?: string;
    content?: string;
    version_no?: number;
    snapshot_at?: string;
  };
  options?: Record<string, unknown>;
  tweets: PublishTweetItem[];
  created_at: string | null;
  updated_at: string | null;
  completed_at: string | null;
  duplicate?: boolean;
}

export interface PagedResponse<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

// ---- 来源采集 ----

export type SourceType = "github" | "blog" | "twitter" | "web" | "manual";
export type SourceStatus = "PENDING" | "FETCHED" | "FAILED" | "MANUAL_REQUIRED";

export interface SourceImage {
  url: string;
  source_path: string;
  alt: string;
  kind: string;
}

// ---- README 章节语义分类与素材过滤 ----
export type ContentRole =
  | "PROJECT_OVERVIEW"
  | "FEATURE"
  | "ARCHITECTURE"
  | "PERFORMANCE"
  | "INSTALLATION"
  | "DEMO"
  | "SCREENSHOT"
  | "DOCUMENTATION"
  | "COMMUNITY"
  | "SPONSOR"
  | "PROMOTION"
  | "BADGE"
  | "AUTHOR_NOTICE"
  | "UNKNOWN";

export type MaterialFilterStrategy = "auto" | "technical" | "business" | "include_all";

export interface MarkdownSectionImage {
  url: string;
  alt: string;
  line: number;
  source: string;
  resolved_url?: string;
  junk?: boolean;
}

export interface MarkdownSectionLink {
  text: string;
  url: string;
  line: number;
}

export interface MarkdownSection {
  key: string;
  heading: string;
  heading_level: number;
  start_line: number;
  end_line: number;
  raw_content: string;
  images: MarkdownSectionImage[];
  links: MarkdownSectionLink[];
  parent_section: string;
  content_role: ContentRole;
  relevance: "high" | "medium" | "low" | "excluded";
  exclusion_reason: string;
  excluded: boolean;
  score: number;
  source_path: string;
}

export interface MaterialFilterOverride {
  section_key: string;
  included?: boolean;
  role?: ContentRole;
}

export type ImageRole =
  | "HERO" | "SCREENSHOT" | "ARCHITECTURE" | "PERFORMANCE" | "DEMO" | "DIAGRAM"
  | "LOGO" | "BADGE" | "SPONSOR" | "PROMOTION" | "AVATAR" | "UNKNOWN";

export interface ImagePreference {
  enabled?: boolean;
  role?: ImageRole;
  target_section_id?: string;
  position?: "section_start" | "after_point" | "after_feature" | "after_performance" | "after_architecture";
}

export interface ImagePreferences {
  strategy?: MaterialFilterStrategy;
  images?: Record<string, ImagePreference>;
}

export interface MaterialFilterPreferences {
  strategy: MaterialFilterStrategy;
  overrides?: MaterialFilterOverride[];
  excluded_sections?: Array<Record<string, unknown>>;
  image_preferences?: ImagePreferences;
}

export interface SourceImageMeta {
  image_id: string;
  source_url: string;
  local_asset_url: string;
  source_id: string;
  source_path: string;
  source_section: string;
  source_line: number;
  alt: string;
  caption: string;
  image_role: ImageRole;
  content_role: string;
  relevance_score: number;
  confidence: number;
  exclusion_reason: string;
  allowed: boolean;
  width: number | null;
  height: number | null;
  mime_type: string;
  suggested_section_id: string;
  suggested_section_title?: string;
  placement_reason: string;
}

export interface ArticleMaterialView {
  strategy: MaterialFilterStrategy;
  project_overview: string;
  features: string[];
  architecture: string;
  performance_evidence: string[];
  key_implementation: string;
  limitations: string[];
  available_images: Array<Record<string, string>>;
  fact_citations: Array<Record<string, string>>;
  excluded_content: Array<{
    key: string;
    heading: string;
    role: ContentRole;
    reason: string;
    preview: string;
    image_urls: string[];
    link_urls: string[];
  }>;
  excluded_images: Array<Record<string, string>>;
  included_sections: Array<Record<string, unknown>>;
  business_context: string[];
  restored_content: string[];
  warnings: string[];
}

export interface SourceSectionsResponse {
  source_id: string;
  markdown_sections: MarkdownSection[];
  material_filter: MaterialFilterPreferences;
  material_view: ArticleMaterialView;
  image_metadata: SourceImageMeta[];
}

export interface SourceItem {
  id: string;
  markdown_sections?: MarkdownSection[];
  material_filter?: MaterialFilterPreferences;
  url: string;
  source_type: SourceType;
  target_kind: string;
  fetch_status: SourceStatus;
  title: string;
  author: string;
  description: string;
  content: string;
  markdown_content: string;
  metadata: Record<string, unknown>;
  error_message: string | null;
  warnings: string[];
  task_id: string | null;
  has_analysis: boolean;
  created_at: string | null;
  updated_at: string | null;
  fetched_at: string | null;
  document?: Record<string, unknown> | null;
  task?: TaskItem;
}

export interface SourceImageDownloadStatus {
  url: string;
  alt: string;
  kind: string;
  source_path: string;
  asset_url: string | null;
}

export interface AnalysisSection {
  key: string;
  title: string;
  content: string;
  evidence: Array<{ kind: string; ref: string }>;
}

export interface RepositoryAnalysis {
  project: string;
  generated_at: string;
  sections: AnalysisSection[];
  extracted_images: SourceImage[];
  sampling: {
    stats: Record<string, unknown>;
    files: Array<{ path: string; category: string; chars: number; truncated: boolean }>;
  };
  note: string;
}

export interface SourceInspectResult {
  source_type: string;
  target_kind: string;
  normalized_url: string;
  owner?: string;
  repo?: string;
  branch?: string;
  path?: string;
  number?: number;
  tag?: string;
  tweet_id?: string;
  host?: string;
  looks_like_article?: boolean;
  title?: string;
  description?: string;
  http_status?: number;
  preview?: {
    full_name: string;
    description: string;
    stars: number;
    forks: number;
    language: string | null;
    default_branch: string;
    license: string | null;
    updated_at: string;
  };
  preview_error?: string;
  error?: string;
  capabilities?: Record<string, boolean>;
}

// ---- 多阶段生成管线 ----

export type GenerationMode = "creative" | "faithful" | "technical" | "summary";
export type RunStatus = "PENDING" | "RUNNING" | "SUCCESS" | "FAILED" | "CANCELLED";

export type PlatformKey = "wechat" | "blog" | "zhihu" | "juejin" | "x" | "generic";
export type ArticleTypeKey =
  | "project_recommendation"
  | "tutorial"
  | "deep_analysis"
  | "hot_take"
  | "opinion_commentary"
  | "product_experience"
  | "technical_explainer"
  | "product_comparison"
  // 兼容历史文章/测试数据
  | "project_intro"
  | "github_deep_dive"
  | "industry_trend"
  | "personal_opinion"
  | "tech_analysis"
  | "deep_review"
  | "news_brief"
  | "opinion"
  | "";

/** 结构化表达风格字段（与后端 STYLE_FIELDS 对齐，值为受约束枚举）。 */
export type AuthorBrandStyleField =
  | "colloquial_level"
  | "paragraph_length_preference"
  | "emoji_level"
  | "heading_style"
  | "metaphor_tendency"
  | "rhetorical_question_tendency"
  | "opinion_strength"
  | "technical_simplification"
  | "title_style_preference";

export interface ArticleTypeCatalog {
  types: ArticleTypeCatalogItem[];
  article_types?: ArticleTypeCatalogItem[];
  default_type: string;
  default_article_type?: string;
}

export interface ArticleTypePlan {
  article_type: string;
  label: string;
  short_label: string;
  source: string;
  confidence: number;
  rationale: string;
  alternatives: Array<{ article_type?: string; reason?: string }>;
  profile_snapshot: Record<string, unknown>;
  type_fit: { ok?: boolean; warnings?: string[] };
  guidance?: string;
  registry_version?: string;
  mode?: string;
}

export interface EffectiveStyleSnapshot {
  article_type?: string;
  type_default_style?: Record<string, string>;
  author_explicit_style?: Record<string, string>;
  article_override_style?: Record<string, string>;
  effective_style?: Record<string, string>;
  mode?: string;
  faithful?: boolean;
  type_baseline_applied?: boolean;
  sources?: Record<string, string>;
}

export interface StageRunInfo {
  stage_key: string;
  attempt: number;
  call_index?: number;
  item_key?: string;
  status: string;
  template_key: string;
  template_version: string;
  model: string;
  provider_name?: string;
  input_tokens: number | null;
  output_tokens: number | null;
  duration_ms?: number | null;
  estimated_cost?: number | null;
  currency?: string;
  error_code?: string;
  output: Record<string, unknown> | null;
  error_message: string | null;
  input_preview: string;
  started_at: string | null;
  finished_at: string | null;
  // AI 调试可追溯字段（Task 3）：空值表示未记录，不得在 UI 中伪造
  prompt_content?: string | null;
  prompt_hash?: string;
  prompt_meta?: Record<string, unknown>;
  raw_output?: string | null;
  raw_output_recorded?: boolean;
  input_hash?: string;
  output_hash?: string;
  input_chars?: number | null;
  output_chars?: number | null;
  token_usage?: { input: number; output: number; total: number } | null;
}

export interface StageTraceCall {
  attempt: number;
  call_index: number;
  item_key: string;
  status: string;
  template_key: string;
  template_version: string;
  prompt_hash: string;
  prompt_source: string;
  prompt_meta: Record<string, unknown>;
  prompt_content: string | null;
  prompt_truncated: boolean;
  model: string;
  provider_name: string;
  model_params: Record<string, unknown>;
  input_tokens: number | null;
  output_tokens: number | null;
  token_usage: { input: number; output: number; total: number } | null;
  duration_ms: number | null;
  input_hash: string;
  input_chars: number | null;
  raw_output: string | null;
  raw_output_recorded: boolean;
  output_hash: string;
  output_chars: number | null;
  parsed_output: Record<string, unknown> | null;
  context_audit: Record<string, unknown> | null;
  section_audit: Record<string, unknown> | null;
  error_code: string;
  error_message: string | null;
  started_at: string | null;
  finished_at: string | null;
  local: boolean;
  missing_fields: string[];
  not_applicable: string[];
}

export interface StageTraceStage {
  stage_key: string;
  label: string;
  order: number;
  status: string;
  local: boolean;
  has_ai: boolean;
  call_count: number;
  template_key: string;
  template_version: string;
  prompt_hash: string;
  prompt_source: string;
  prompt_meta: Record<string, unknown>;
  prompt_content: string | null;
  prompt_truncated: boolean;
  model: string;
  provider_name: string;
  model_params: Record<string, unknown>;
  input_tokens: number | null;
  output_tokens: number | null;
  token_usage: { input: number; output: number; total: number } | null;
  duration_ms: number | null;
  input_hash: string;
  input_chars: number | null;
  raw_output: string | null;
  raw_output_recorded: boolean;
  output_hash: string;
  output_chars: number | null;
  parsed_output: Record<string, unknown> | null;
  stage_output: Record<string, unknown> | null;
  article_content: string | null;
  article_chars: number | null;
  style_signals: Record<string, unknown>;
  fact_signals: Record<string, unknown>;
  next_stage: {
    stage_key: string;
    label: string;
    local: boolean;
    template_key: string;
    prompt_content: string | null;
    prompt_truncated: boolean;
    input_hash: string;
    input_chars: number | null;
    context_audit: Record<string, unknown> | null;
    recorded: boolean;
  } | null;
  calls: StageTraceCall[];
  missing_fields: string[];
  not_applicable: string[];
}

export interface StageTrace {
  available: boolean;
  generated_from: string;
  stages: StageTraceStage[];
  chain: string[];
  summary: {
    stage_count: number;
    ai_stage_count: number;
    call_count: number;
    complete_ai_stage_count: number;
    incomplete_stage_keys: string[];
    legacy_stage_keys: string[];
  };
}

export interface StageSummary {
  stage_key: string;
  status: string;
  attempts: number;
  retry_count: number;
  calls: number;
  has_ai?: boolean;
  provider_name: string;
  model: string;
  duration_ms: number;
  input_tokens: number;
  output_tokens: number;
  estimated_cost: number | null;
  currency: string;
  mixed_currency?: boolean;
  failed_calls: number;
  error_message: string | null;
  error_code: string;
}

export interface RunFailureInfo {
  stage_key: string;
  attempt?: number | null;
  status: string;
  error_code: string;
  error_message: string | null;
}

export interface RunObservability {
  current_stage: string;
  completed_stages: string[];
  remaining_stages: string[];
  completed_count: number;
  total_stages: number;
  current_retry_count: number;
  retry_count: number;
  total_duration_ms: number;
  total_input_tokens: number;
  total_output_tokens: number;
  estimated_cost: number | null;
  currency: string;
  failure: RunFailureInfo | null;
}

export interface ArticleCostSummary {
  article_id: string;
  runs_count: number;
  total_input_tokens: number;
  total_output_tokens: number;
  estimated_cost: number | null;
  currency: string;
  priced: boolean;
  mixed_currency?: boolean;
  unpriced_runs: number;
}

export interface RunCostSummary {
  run: {
    input_tokens: number;
    output_tokens: number;
    estimated_cost: number | null;
    currency: string;
    priced: boolean;
    mixed_currency?: boolean;
    provider_name: string;
    model: string;
  };
  article: ArticleCostSummary | null;
}

export interface ModelPrice {
  input_per_million: number;
  output_per_million: number;
  currency?: string;
}

export interface PricingSettings {
  default_currency: string;
  models: Record<string, Record<string, ModelPrice>>;
}

export interface TitleScoreBreakdown {
  attractiveness?: number;
  specificity?: number;
  pain_point_match?: number;
  core_point_match?: number;
  factual_accuracy?: number;
  length_fit?: number;
  differentiation?: number;
  [key: string]: number | undefined;
}

export interface TitleCandidate {
  id: string;
  title: string;
  category: string;
  formula: string;
  explanation: string;
  score: number;
  score_breakdown: TitleScoreBreakdown;
  target_audience: string;
  evidence_ids: string[];
  risk_flags: string[];
  source_stage: string;
}

export interface TitleSet {
  candidates: TitleCandidate[];
  recommended_candidate_id: string;
  selected_candidate_id: string;
  generation_model: string;
  prompt_version: string;
  generation_status: string;
  instruction: string;
}

export interface OutlineSection {
  section_id: string;
  title: string;
  purpose: string;
  key_points: string[];
  fact_ids?: string[];
  source_references: string[];
  estimated_length: number;
  section_purpose?: string;
  main_question?: string;
  research_question?: string;
  section_role?: "background" | "principle" | "implementation" | "comparison" | "evaluation" | "conclusion" | string;
  key_claims?: string[];
  core_message?: string;
  necessary_facts?: string[];
  recommended_expression?: string;
  required_evidence?: string[];
  must_study?: string[];
  allowed_evidence?: string[];
  new_information?: string;
  information_gain_target?: string;
  previous_section_dependency?: string;
  depends_on?: string[];
  avoid_repeating?: string[];
  author_analysis?: string;
  merged_section_ids?: string[];
  merged_titles?: string[];
}

export interface WrittenSection {
  section_id: string;
  title: string;
  content: string;
  template_version?: string;
  fact_ids?: string[];
  input_tokens?: number;
  output_tokens?: number;
}

export type FactVerificationStatus =
  | "VERIFIED"
  | "PARTIALLY_VERIFIED"
  | "UNVERIFIED"
  | "CONFLICTED"
  | string;

export interface FactSupportingSource {
  source_id?: string;
  source_url?: string;
  source_title?: string;
  source_location?: string;
  source_excerpt?: string;
  source_file_path?: string;
  source_line_start?: number | null;
  source_line_end?: number | null;
  evidence_type?: string;
  commit_sha?: string;
}

export interface FactConflict {
  source_id?: string;
  source_url?: string;
  source_title?: string;
  source_location?: string;
  source_excerpt?: string;
  source_file_path?: string;
  evidence_type?: string;
  value?: string;
  conflicts_with?: string;
}

export interface FactEvidenceItem {
  fact_id: string;
  fact_text: string;
  fact?: string;
  fact_type: string;
  source_id: string;
  source_url: string;
  source_title: string;
  source_location: string;
  source_excerpt: string;
  source_file_path: string;
  source_line_start: number | null;
  source_line_end: number | null;
  evidence_type: string;
  confidence: number;
  verification_status: FactVerificationStatus;
  commit_sha?: string;
  supporting_sources?: FactSupportingSource[];
  conflicts?: FactConflict[];
  verification_note?: string;
  manual_override?: string;
}

export interface FactVerificationSummary {
  total: number;
  verified: number;
  partially_verified: number;
  unverified: number;
  conflicted: number;
}

export interface UnsupportedClaim {
  sentence: string;
  line: number;
  numbers: string[];
}

export interface FactCoverage {
  facts_total: number;
  facts_referenced: number;
  coverage_ratio: number;
  unsupported_claims: UnsupportedClaim[];
  uncertain_claims: UnsupportedClaim[];
  unverified_facts: Array<{ fact_id: string; fact_text: string; verification_status: string }>;
  unreferenced_facts: Array<{ fact_id: string; fact_text: string; verification_status: string }>;
}

export interface RunSourceSummary {
  id: string;
  url: string;
  source_type: SourceType;
  target_kind: string;
  fetch_status: SourceStatus;
  title: string;
  author: string;
  description: string;
  content: string;
  markdown_content: string;
  metadata: Record<string, unknown>;
  warnings: string[];
  has_analysis: boolean;
}

export interface ContextOmittedItem {
  stage?: string;
  label?: string;
  kind: string;
  reason?: string;
  path?: string;
  id?: string;
  count?: number;
  ids?: string[];
  omitted_chars?: number;
  original_chars?: number;
  kept_chars?: number;
  facts_total?: number;
  facts_kept?: number;
  budget?: number;
  [key: string]: unknown;
}

export interface ContextStageAudit {
  stage_key: string;
  item_key?: string;
  model: string;
  input_budget: number;
  input_budget_unit?: string;
  actual_input_chars?: number;
  actual_input_tokens: number;
  context_usage: number;
  over_budget?: boolean;
  prompt_over_budget?: boolean;
  source_count: number;
  file_count: number;
  evidence_count: number;
  fact_count: number;
  truncated: boolean;
  omitted_items: ContextOmittedItem[];
  warnings: string[];
  included_file_paths?: string[];
  excerpt_file_paths?: string[];
  included_evidence_ids?: string[];
  dropped_file_paths?: string[];
  dropped_evidence_ids?: string[];
  github_collection?: Record<string, unknown> | null;
  compression_reports?: Array<Record<string, unknown>>;
  section_id?: string;
  call_status?: string;
  attempt?: number | null;
  call_index?: number | null;
  error_code?: string;
}

export interface ContextStageSummary {
  stage_key: string;
  calls: number;
  models: string[];
  model: string;
  input_budget: number;
  actual_input_chars: number;
  actual_input_tokens: number;
  context_usage: number;
  source_count: number;
  file_count: number;
  evidence_count: number;
  fact_count: number;
  truncated: boolean;
  truncated_calls: number;
  over_budget: boolean;
  truncation_count: number;
  omitted_item_count: number;
  warnings: string[];
}

export interface ContextSectionAudit {
  section_id: string;
  section_title: string;
  section_index?: number;
  section_total?: number;
  selected_file_paths: string[];
  selected_evidence_ids: string[];
  selected_fact_ids: string[];
  omitted_file_paths: string[];
  omitted_evidence_ids: string[];
  omitted_fact_ids?: string[];
  selected_file_count: number;
  selected_evidence_count: number;
  selected_fact_count: number;
  prompt_file_count?: number;
  omitted_file_count: number;
  omitted_evidence_count: number;
  omitted_fact_count?: number;
  evidence_complete: boolean;
  incomplete_reasons: string[];
  readme_only: boolean;
  has_source_code?: boolean;
  missing_evidence?: boolean;
  missing_required_evidence?: string[];
  affected_by_dropped_evidence?: boolean;
  warnings: string[];
  stage_warnings?: string[];
  prompt_chars?: number;
  input_budget?: number;
  actual_input_tokens?: number;
  context_usage?: number;
  truncated?: boolean;
  over_budget?: boolean;
  mode?: string;
  call_status: string;
  attempt?: number | null;
  error_code?: string;
  readme_notice?: string;
}

export interface ContextGithubFunnelItem {
  key: string;
  label: string;
  count: number;
}

export interface ContextGithubStageStats {
  selected_files?: string[];
  selected_count?: number;
  prompt_files?: string[];
  prompt_count?: number;
  excluded_files?: string[];
  excluded_count?: number;
  excluded_by_budget_files?: string[];
  excluded_by_budget_count?: number;
}

export interface ContextBudgetAllocation {
  max_total_chars?: number;
  readme_pool?: number;
  readme_used?: number;
  readme_remaining?: number;
  source_reserve?: number;
  source_pool?: number;
  source_used?: number;
  source_remaining?: number;
  total_used?: number;
}

export interface ContextTruncatedFile {
  path: string;
  original_chars: number;
  kept_chars: number;
  omitted_chars: number;
}

export interface ContextEmptyFile {
  path: string;
  reason: string;
}

export interface ContextSkippedFile {
  path: string;
  reason: string;
  original_chars?: number;
}

export interface ContextImportantEvidence {
  path: string;
  evidence_type: string;
  relevance?: number | null;
}

export interface ContextGithubOverview {
  collected_files: string[];
  collected_files_count: number;
  collected_evidence_count: number;
  has_source_code: boolean;
  has_readme: boolean;
  readme_only: boolean;
  selected_files: string[];
  selected_files_count: number;
  writing_files?: string[];
  writing_files_count?: number;
  prompt_files: string[];
  prompt_files_count: number;
  excluded_files: string[];
  excluded_files_count: number;
  excluded_by_budget_files: string[];
  excluded_by_budget_count: number;
  excluded_evidence_ids: string[];
  excluded_evidence_count: number;
  cited_files: string[];
  cited_files_count: number;
  understand?: ContextGithubStageStats;
  writing?: ContextGithubStageStats;
  all_prompt_files?: string[];
  all_prompt_files_count?: number;
  // Task 4 采集质量诊断
  attempted_files?: number;
  collection_success_rate?: number;
  budget_allocation?: ContextBudgetAllocation;
  truncated_files?: ContextTruncatedFile[];
  empty_files?: ContextEmptyFile[];
  skipped_files?: ContextSkippedFile[];
  skipped_files_count?: number;
  writing_used_source_files?: string[];
  unused_important_evidence?: ContextImportantEvidence[];
  funnel: ContextGithubFunnelItem[];
}

export interface ContextSectionSourceEvidence {
  section_id: string;
  section_title: string;
  injected_evidence_ids: string[];
  injected_file_paths: string[];
  omitted_evidence_ids: string[];
  omitted_file_paths: string[];
  unavailable_evidence_ids: string[];
  unavailable_file_paths: string[];
  source_evidence_budget: number;
  source_evidence_chars: number;
  evidence_coverage?: number;
  evidence_complete?: boolean;
  readme_only?: boolean;
}

export interface ContextSourceEvidenceOverview {
  injected_evidence_ids: string[];
  injected_file_paths: string[];
  injected_file_count: number;
  injected_excerpt_count: number;
  omitted_evidence_ids: string[];
  omitted_file_paths: string[];
  omitted_excerpt_count: number;
  unavailable_evidence_ids: string[];
  unavailable_file_paths: string[];
  total_excerpt_chars: number;
  sections: ContextSectionSourceEvidence[];
}

export interface ContextDiagnosticsWarning {
  kind: string;
  severity: "info" | "warning" | "error" | string;
  message: string;
  affected_sections: string[];
  affected_section_titles: string[];
  stages?: string[];
}

export interface ContextBudgetUsage {
  stages: ContextStageSummary[];
  totals: {
    calls: number;
    input_budget: number;
    actual_input_chars: number;
    actual_input_tokens: number;
    context_usage: number;
    truncation_count: number;
    truncated_calls: number;
    over_budget: boolean;
    truncated: boolean;
  };
}

export interface ContextTruncationItem extends ContextOmittedItem {
  stage_key?: string;
  item_key?: string;
  model?: string;
}

export interface ContextDiagnostics {
  available: boolean;
  generated_from: string;
  github_overview: ContextGithubOverview;
  github_collection: Record<string, unknown>;
  source_evidence_overview?: ContextSourceEvidenceOverview;
  stage_audits: ContextStageAudit[];
  stage_summaries: ContextStageSummary[];
  section_audits: ContextSectionAudit[];
  budget_usage: ContextBudgetUsage;
  truncations: ContextTruncationItem[];
  truncation_count: number;
  over_budget: boolean;
  truncated: boolean;
  readme_only: boolean;
  readme_only_notice: string;
  warnings: ContextDiagnosticsWarning[];
  evidence_warnings: string[];
  run_warnings: string[];
  sections_complete: boolean;
}

export interface GenerationRunItem {
  id: string;
  article_id: string | null;
  source_id: string | null;
  mode: GenerationMode;
  status: RunStatus;
  current_stage: string;
  stage_progress: string;
  stage_outputs: Record<string, Record<string, unknown>>;
  completed_stages: string[];
  config_snapshot: Record<string, unknown>;
  prompt_versions: Record<string, { template: string; version: string }>;
  model: string;
  provider_name: string;
  total_input_tokens: number;
  total_output_tokens: number;
  estimated_cost?: number | null;
  currency?: string;
  total_duration_ms?: number;
  retry_count?: number;
  instruction: string;
  target_words: number;
  selected_title: string | null;
  error_message: string | null;
  task_id: string | null;
  created_at: string | null;
  updated_at: string | null;
  stage_runs?: StageRunInfo[];
  stage_summaries?: StageSummary[];
  observability?: RunObservability;
  cost?: RunCostSummary;
  sources?: RunSourceSummary[];
  manual_source?: { title: string; content: string } | null;
  context_diagnostics?: ContextDiagnostics;
  stage_trace?: StageTrace;
}

export interface CreateRunRequest {
  mode: string;
  source_id?: string;
  source_ids?: string[];
  article_id?: string;
  instruction?: string;
  target_words?: number;
  manual_text?: string;
  manual_title?: string;
  style_rules?: string;
  platform?: string;
  article_type?: string;
  use_style?: boolean;
  auto_deai?: boolean;
  auto_title?: boolean;
  image_preferences?: ImagePreferences;
}

export interface PipelineStage {
  key: string;
  label: string;
}

export interface PromptCategory {
  key: string;
  label: string;
  order: number;
  description: string;
}

export interface PromptStageUsage {
  stage: string;
  label: string;
  kind?: string;
  detail?: string;
}

export interface PromptTemplateInfo {
  key: string;
  name?: string;
  category?: string;
  category_label?: string;
  description?: string;
  stages?: PromptStageUsage[];
  variables?: string[];
  chars?: number;
  lines?: number;
  version: number;
  content_hash: string;
  is_overridden: boolean;
  content: string;
  file_chars?: number;
  file_content?: string;
  file_hash?: string;
  file_content_hash?: string;
  file_version?: string;
  file_modified_at?: string;
  file_exists?: boolean;
  db_version?: number;
  db_content_hash?: string;
  db_updated_at?: string;
  active_source?: string;
  active_hash?: string;
  active_full_hash?: string;
  active_version?: string;
  effective_version?: string;
  sync_status?: string;
  has_sync_diff?: boolean;
  database_overrides_file?: boolean;
  file_changed_after_db?: boolean;
  last_modified_at?: string;
  source?: string;
  baseline_hash?: string;
  is_user_modified?: boolean;
  synced_at?: string;
  template_status?: string;
  update_available?: boolean;
  auto_update_allowed?: boolean;
  warning?: string;
}

export interface PromptProvenanceSummary {
  templates_total: number;
  database_overrides_file_keys: string[];
  synced: number;
  needs_attention: string[];
  by_template_status: Record<string, string[]>;
  auto_update_candidates: string[];
}

export interface PromptListResponse {
  templates: PromptTemplateInfo[];
  style_rules: string;
  summary?: PromptProvenanceSummary;
  categories?: PromptCategory[];
}

export interface PromptSyncStatus extends PromptTemplateInfo {
  diff: string;
  file_content: string;
  db_content: string;
  variables?: string[];
  file_variables?: string[];
}

export interface PromptVersionInfo {
  version: number;
  created_at: string;
  content: string;
  source: "system" | "user" | "rollback" | "legacy" | string;
  note: string;
  content_hash: string;
  chars: number;
  is_current: boolean;
}

export interface PromptValidateResult {
  valid: boolean;
  error: string;
  variables: string[];
  lines: number;
  chars: number;
}

export interface PromptVersionDiffResult {
  key: string;
  from_version: number;
  to_version: number;
  from_content_hash: string;
  to_content_hash: string;
  identical: boolean;
  diff: string;
}

export interface PromptSaveResult {
  key: string;
  version: number;
  content_hash: string;
  changed?: boolean;
}

export interface PromptDebugVariableRow {
  name: string;
  type: string;
  type_label: string;
  description: string;
  sample: unknown;
  origin: string;
  in_catalog: boolean;
  referenced: boolean;
  passed: boolean;
  input_source: "test_input" | "prompt_manager" | "missing" | string;
  auto_injected: boolean;
  empty: boolean;
  value_type: string;
  value_type_label: string;
  value_chars: number;
  value_preview: string;
  value_preview_truncated: boolean;
  truncation_rule: string;
  truncation_limit: number | null;
  truncated: boolean;
  truncation_note: string;
  unused: boolean;
  missing: boolean;
  fallback_injected?: boolean;
}

export interface PromptDebugCallSite {
  id: string;
  file: string;
  function: string;
  kind: "pipeline" | "service" | string;
  variables: string[];
  variable_count: number;
  missing: string[];
  unused: string[];
  ok: boolean;
}

export interface PromptDebugChecks {
  template_variables: string[];
  passed: string[];
  missing: string[];
  empty: string[];
  truncated: string[];
  unused: string[];
  caller_missing: string[];
  caller_unused: string[];
  unknown_template_variables: string[];
  no_caller: boolean;
}

export interface PromptDebugCatalogVariable {
  name: string;
  type: string;
  type_label: string;
  description: string;
  sample: unknown;
  origin: string;
  auto_injected: boolean;
  truncation_rule: string;
  truncation_limit: number | null;
}

export interface PromptDebugResult {
  key: string;
  template_content: string;
  template_chars: number;
  template_version: string;
  content_hash: string;
  db_version: number;
  active_source?: string;
  effective_version?: string;
  sync_status?: string;
  test_render: boolean;
  model_called: boolean;
  disclaimer: string;
  used_sample_defaults: boolean;
  variables_input: Record<string, unknown>;
  style_rules_effective: string;
  style_context_effective: string;
  rendered: string | null;
  rendered_chars: number;
  author_style_fallback_injected: boolean;
  render_error: { type: string; message: string } | null;
  template_variables: string[];
  variable_rows: PromptDebugVariableRow[];
  checks: PromptDebugChecks;
  call_sites: PromptDebugCallSite[];
  warnings: string[];
  catalog_known: boolean;
  catalog_variables: PromptDebugCatalogVariable[];
}

export interface PromptDebugRunResult extends PromptDebugResult {
  provider?: string;
  model?: string;
  input_tokens?: number | null;
  output_tokens?: number | null;
  finish_reason?: string | null;
  latency_ms?: number;
  model_output: string;
  debug_error?: string;
  model_params?: {
    model_override?: string;
    temperature?: number;
    max_tokens?: number;
    json_mode?: boolean;
  };
}

// ---- 段落级 AI 辅助 ----

export type ParagraphAction =
  | "polish"
  | "deai"
  | "expand"
  | "condense"
  | "rewrite"
  | "explain"
  | "add_case"
  | "tone";

export interface ParagraphAssistResult {
  action: ParagraphAction;
  action_label: string;
  original: string;
  revised: string;
  explanation: string;
  has_reliable_source: boolean;
  source_refs: string[];
  template_version: string;
  model: string;
  provider: string;
}

// ---- 去 AI 味引擎 ----

export type DeAIIntensity = "light" | "standard" | "deep";
export type DeAIPassStatus =
  | "ANALYZED"
  | "REWRITTEN"
  | "APPLIED"
  | "UNDONE"
  | "REJECTED"
  | "FAILED";

export interface DeAIIssue {
  rule_key: string;
  category: string;
  severity: number;
  location: number;
  excerpt: string;
  message: string;
  suggestion: string;
  confidence: number;
  source: string;
}

export interface DiffSegment {
  op: "equal" | "replace" | "insert" | "delete";
  before: string[];
  after: string[];
}

export interface DeAIPass {
  id: string;
  article_id: string;
  intensity: DeAIIntensity;
  status: DeAIPassStatus;
  issues: DeAIIssue[] | null;
  rule_hits_before: number;
  rules_config: Record<string, unknown>;
  fact_check: {
    passed: boolean;
    failures: string[];
    warnings: string[];
    model?: string;
    template_version?: string;
  } | null;
  fact_snapshot_summary: {
    numbers: number;
    code_blocks: number;
    urls: number;
    images: number;
    inline_code: number;
  } | null;
  result_preview: string | null;
  diff: DiffSegment[] | null;
  scores: Record<string, unknown> | null;
  rule_hits_after: number;
  original_version_no: number | null;
  result_version_no: number | null;
  model: string;
  provider_name: string;
  error_message: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface DeAIRuleInfo {
  key: string;
  category: string;
  severity: number;
  message: string;
  suggestion: string;
  enabled: boolean;
}

// ---- 风格系统与终稿确认 ----

export type StyleCategory =
  | "LANGUAGE"
  | "STRUCTURE"
  | "CONTENT"
  | "TITLE"
  | "FORMATTING"
  | "PLATFORM";

export interface StyleRuleExample {
  article_id?: string;
  article_title?: string;
  title?: string;
  platform?: string;
  article_type?: string;
  excerpt?: string;
  note?: string;
  before?: string;
  after?: string;
  source?: string;
  topic?: string;
  test_id?: string;
}

export interface StyleRuleItem {
  id: string;
  category: StyleCategory;
  rule: string;
  fingerprint: string;
  source: string;
  confidence: number;
  weight: number;
  evidence_count: number;
  evidence: Array<Record<string, unknown>>;
  supporting_examples?: StyleRuleExample[];
  contradicting_examples?: StyleRuleExample[];
  last_confirmed_at?: string | null;
  injectable?: boolean;
  enabled: boolean;
  platform: string;
  article_type: string;
  conflict_with: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface StyleProposalItem {
  id: string;
  category: StyleCategory;
  rule: string;
  fingerprint: string;
  status: "PENDING" | "APPROVED" | "REJECTED";
  confidence: number;
  evidence: Array<Record<string, unknown>>;
  occurrences?: number;
  suggested_action: string;
  source: string;
  platform: string;
  article_type: string;
  article_id?: string | null;
  created_at: string | null;
}

export interface FinalDraftItem {
  id: string;
  article_id: string;
  version_no: number;
  ai_draft_version_no: number | null;
  deai_version_no: number | null;
  title: string;
  platform: string;
  article_type: string;
  note: string;
  diff_stats: Record<string, number> | null;
  similarity_ratio: number | null;
  content_preview: string;
  confirmed_at: string | null;
}

export interface BrandSampleArticle {
  draft_id?: string;
  article_id?: string;
  article_title: string;
  platform: string;
  article_type: string;
  excerpt: string;
  confirmed_at?: string | null;
}

export interface BrandProposalItem {
  id: string;
  kind: string;
  field: string;
  value: string;
  description: string;
  rule: string;
  excerpt: string;
  fingerprint: string;
  status: "PENDING" | "APPROVED" | "REJECTED" | "DISABLED";
  status_label: string;
  confidence: number;
  low_confidence: boolean;
  suggestion_only: boolean;
  occurrences: number;
  platform: string;
  platform_label: string;
  article_type: string;
  article_type_label: string;
  temporary: boolean;
  edited: boolean;
  evidence: Array<Record<string, unknown>>;
  sample_articles: BrandSampleArticle[];
  sample_count: number;
  suggested_action: string;
  source: string;
  article_id?: string | null;
  run_id?: string | null;
  manual_override: boolean;
  manual_conflict: boolean;
  current_value?: unknown;
  created_at: string | null;
  updated_at: string | null;
  decided_at: string | null;
}

export interface BrandFieldMeta {
  key: string;
  field: string;
  scope: string;
  source: string;
  proposal_id?: string | null;
  updated_at?: string | null;
}

export interface BrandOverview {
  config: AuthorBrandSettings;
  field_meta: BrandFieldMeta[];
  manual_fields: string[];
  visual_habits: string[];
  pending_proposals: number;
  has_revisions: boolean;
}

export interface BrandLearningHighlight {
  kind: string;
  field: string;
  value: string;
  description: string;
  confidence: number;
  occurrences: number;
  platform: string;
  article_type: string;
  temporary: boolean;
  low_confidence: boolean;
  sample_titles: string[];
  excerpt: string;
}

export interface BrandLearningRun {
  id: string;
  trigger: string;
  platform: string;
  article_type: string;
  articles_analyzed: number;
  proposals_created: number;
  proposals_updated: number;
  proposals_skipped: number;
  article_ids: string[];
  highlights: BrandLearningHighlight[];
  created_at: string | null;
}

export interface BrandRevision {
  id: string;
  action: string;
  summary: string;
  fields: string[];
  snapshot: Record<string, unknown>;
  restore_of: string | null;
  created_at: string | null;
}

export interface BrandLearnResult {
  run_id: string;
  trigger: string;
  articles_analyzed: number;
  proposals_created: number;
  proposals_updated: number;
  proposals_skipped: number;
  low_confidence_count: number;
  highlights: BrandLearningHighlight[];
  proposals: BrandProposalItem[];
  config_changed: boolean;
}

export interface FinalDraftPreview {
  article_id: string;
  title: string;
  status: string;
  current_version_no: number;
  word_count: number;
  content: string;
  ai_draft_version_no: number | null;
  ai_draft_title: string;
  ai_draft_content: string;
  deai_applied: boolean;
  deai_version_no: number | null;
  latest_deai_status: string | null;
  title_selected: boolean;
  selected_title: string | null;
  run_id: string | null;
  platform: string;
  article_type: string;
  diff_stats: Record<string, number>;
  similarity_ratio: number | null;
  chapter_reorg: boolean;
  diff_segments: DiffSegment[];
  already_confirmed: boolean;
  last_confirmed_at: string | null;
}

export interface EvolutionItem {
  id: string;
  trigger: string;
  articles_analyzed: number;
  proposals_created: number;
  rules_boosted: number;
  rules_ignored: number;
  reason: string;
  model: string;
  undone: boolean;
  changes?: Array<Record<string, unknown>>;
  created_at: string | null;
}

export interface StyleProfileItem {
  text: string;
  evidence: string;
  source: string;
  rule_id?: string | null;
  confidence?: number;
  injectable?: boolean;
}

export interface StyleProfileDimension {
  key: string;
  label: string;
  rule_count: number;
  items: StyleProfileItem[];
}

export interface StylePlatformDifference {
  platform: string;
  platform_label: string;
  drafts: number;
  avg_sentence_len: number;
  short_sentence_ratio: number;
  avg_paragraph_len: number;
  question_heading_ratio: number;
  code_blocks_per_1000: number;
  opening_types: Record<string, number>;
  hollow_ending_ratio: number;
}

export interface StyleProfile {
  total_rules: number;
  enabled_rules: number;
  injectable_rules?: number;
  low_confidence_rules?: number;
  by_category: Record<
    string,
    { total: number; enabled: number; avg_confidence: number; rules: StyleRuleItem[] }
  >;
  platforms: string[];
  summary?: string;
  dimensions?: Record<string, StyleProfileDimension>;
  platform_differences?: StylePlatformDifference[];
  evidence?: {
    final_drafts: number;
    enabled_rules: number;
    injectable_rules: number;
    low_confidence_rules: number;
    platforms: string[];
    generated_at?: string;
  };
}

export interface StyleConflict {
  rule_a: StyleRuleItem;
  rule_b: StyleRuleItem;
  similarity: number;
  topic_similarity?: number;
  kind?: "similar" | "contradiction";
  reason?: string;
}

export interface StyleRuleHit {
  rule_id: string | null;
  rule: string;
  category: string;
  hit: boolean;
  evidence: string;
}

export interface StyleABComparisonDimension {
  label: string;
  plain: Record<string, number | string | boolean>;
  styled: Record<string, number | string | boolean>;
  delta: Record<string, number>;
}

export interface StyleABComparison {
  structure: StyleABComparisonDimension;
  sentence: StyleABComparisonDimension;
  language: StyleABComparisonDimension;
  information_density: StyleABComparisonDimension;
  title: StyleABComparisonDimension;
  rule_hits: StyleRuleHit[];
  rule_hit_summary: { total: number; hit: number };
  highlights: string[];
  metrics: {
    plain: Record<string, number | string | boolean>;
    styled: Record<string, number | string | boolean>;
  };
}

export interface StyleTrialRule {
  rule_id?: string | null;
  rule: string;
  category: string;
  confidence: number;
  source: string;
  fingerprint?: string;
  dimension?: string;
  matched?: boolean;
  evidence?: string;
}

export interface StyleTrialUnappliedRule {
  rule_id?: string | null;
  rule: string;
  category: string;
  confidence: number;
  source: string;
  reason: string;
  fingerprint?: string;
}

export interface StyleTrialDiffExplanation {
  summary: string[];
  applied_count: number;
  unapplied_count: number;
  rule_hits?: StyleRuleHit[];
}

export interface StyleABTestItem {
  id: string;
  test_id?: string;
  topic: string;
  platform: string;
  article_type: string;
  plain: string;
  styled: string;
  comparison: StyleABComparison;
  rule_hits: StyleRuleHit[];
  style_context: Record<string, unknown>;
  rules_injected: StyleRuleItem[];
  model: string;
  provider: string;
  chosen: "" | "A" | "B";
  chosen_at: string | null;
  created_at: string | null;
  disclaimer?: string;
  prompt_version?: string;
  warning?: string;
  /** 风格试写（基于历史范文）：mode=reference 时返回以下字段 */
  mode?: string;
  reference_article_id?: string | null;
  reference_title?: string;
  applied_rules?: StyleTrialRule[];
  unapplied_rules?: StyleTrialUnappliedRule[];
  diff_explanation?: StyleTrialDiffExplanation;
}

export interface StyleReferenceEvidence {
  evidence_id?: string;
  imported_article_id?: string;
  article_id?: string;
  article_title?: string;
  dimension?: string;
  trait?: string;
  excerpt: string;
  position?: number;
  line?: number;
  source?: string;
  usage?: string;
  source_url?: string;
}

export interface StyleReferenceTrait {
  trait: string;
  category: string;
  rule: string;
  summary: string;
  excerpts: string[];
  apply_eligible?: boolean;
  strength?: number;
}

export interface StyleReferenceDimensionItem {
  trait: string;
  dimension: string;
  category: string;
  rule: string;
  summary: string;
  occurrences: number;
  confidence: number;
  low_confidence: boolean;
  apply_eligible?: boolean;
  article_ids: string[];
  article_titles?: string[];
  evidence: StyleReferenceEvidence[];
}

export interface StyleReferenceDimension {
  key: string;
  label: string;
  summary: string;
  article_count?: number;
  traits?: StyleReferenceTrait[];
  evidence?: StyleReferenceEvidence[];
  items?: StyleReferenceDimensionItem[];
}

export interface StyleReferenceSample {
  text: string;
  position?: number;
  line?: number;
  article_id?: string;
  article_title?: string;
  reason?: string;
  kind?: string;
  level?: number;
}

export interface StyleReferenceRuleProposal {
  rule: string;
  category: string;
  dimension: string;
  trait: string;
  confidence: number;
  low_confidence: boolean;
  apply_eligible?: boolean;
  strength?: number;
  summary?: string;
  suggested_action: string;
  evidence: StyleReferenceEvidence[];
  fingerprint: string;
}

export interface StyleReferenceProfileRule {
  fingerprint: string;
  rule: string;
  category: string;
  dimension: string;
  trait: string;
  occurrences: number;
  confidence: number;
  low_confidence: boolean;
  injectable: boolean;
  apply_eligible?: boolean;
  article_ids: string[];
  evidence: StyleReferenceEvidence[];
  proposal_id?: string | null;
  proposal_status?: string | null;
}

export interface StyleReferenceProfile {
  scope?: { platform: string; article_type: string };
  total_articles: number;
  total_rules: number;
  high_confidence_rules: number;
  low_confidence_rules: number;
  by_article_type: Record<string, number>;
  by_platform: Record<string, number>;
  metrics: Record<string, number>;
  dimensions: Record<string, StyleReferenceDimension>;
  rules: StyleReferenceProfileRule[];
  representative_samples: Record<string, StyleReferenceSample[]>;
  evidence: StyleReferenceEvidence[];
  articles: Array<Record<string, unknown>>;
  summary: string;
  generated_at?: string;
}

export interface StyleReferenceAnalysis {
  title?: string;
  author?: string;
  source_url?: string;
  source_kind?: string;
  platform?: string;
  article_type?: string;
  content_hash?: string;
  structure?: Record<string, unknown>;
  metrics: Record<string, number>;
  dimensions: Record<string, StyleReferenceDimension>;
  profile?: Record<string, unknown>;
  rule_proposals: StyleReferenceRuleProposal[];
  evidence: StyleReferenceEvidence[];
  representative_samples: Record<string, StyleReferenceSample[]>;
  style_rules?: string[];
}

export interface StyleReferenceArticle {
  id: string;
  title: string;
  author: string;
  url: string;
  platform: string;
  article_type: string;
  source_kind: string;
  content_hash: string;
  usage: string;
  markdown_preview?: string;
  content?: string;
  analysis: StyleReferenceAnalysis;
  profile?: Record<string, unknown>;
  dimensions?: Record<string, StyleReferenceDimension>;
  rule_proposals?: StyleReferenceRuleProposal[];
  evidence?: StyleReferenceEvidence[];
  representative_samples?: Record<string, StyleReferenceSample[]>;
}

export interface StyleReferenceImportResult {
  imported_count: number;
  imported_ids: string[];
  duplicates: Array<{
    title: string;
    reason: string;
    existing_id?: string | null;
    existing_title?: string;
    content_hash?: string;
  }>;
  fetch_errors: Array<{
    url: string;
    source_kind?: string;
    error: string;
    attempts?: string[];
    manual_required?: boolean;
    guidance?: string;
  }>;
  manual_required?: boolean;
  proposals_created: number;
  proposals_updated: number;
  proposals_skipped?: number;
  proposal_ids: string[];
  style_rules: string[];
  low_confidence_proposals?: number;
  articles: StyleReferenceArticle[];
  profile: StyleReferenceProfile;
  representative_samples: Record<string, StyleReferenceSample[]>;
}

export interface StyleImportedSummary {
  id: string;
  url: string;
  title: string;
  author: string;
  platform: string;
  article_type: string;
  usage: string;
  source_kind: string;
  content_hash: string;
  style_rules: string[];
  content_preview: string;
  created_at: string | null;
  analysis_summary?: {
    summary: string;
    dimensions: Record<string, string>;
    rule_count: number;
    image_count: number;
    subheading_count: number;
    quote_count: number;
    block_count: number;
    low_confidence: boolean;
  };
}

export interface StyleArticleRuleUsage {
  article_id: string;
  title: string;
  run_id: string | null;
  platform: string;
  article_type: string;
  used_style: boolean;
  rules: StyleRuleItem[];
  rule_count: number;
  context_sources: string[];
  style_context: string;
  /** Prompt 02：本次生成时固化的作者品牌与写作上下文快照（改配置不回溯） */
  author_brand: Record<string, unknown>;
  writing_context: {
    version?: number;
    author_profile?: Record<string, string>;
    writing_personality?: Record<string, string>;
    article_preferences?: Record<string, string>;
    mode?: string;
    platform?: string;
    article_type?: string;
    allow_colloquial?: boolean;
  };
  corpus_samples: {
    draft_id: string;
    title: string;
    section: string;
    platform: string;
    article_type: string;
  }[];
  prompt_versions: Record<string, { template?: string; version?: string }>;
  mode: string;
  created_at: string | null;
  message: string;
}

export interface StyleContextPreview {
  rules_text: string;
  corpus_text: string;
  rule_count: number;
  excerpt_count: number;
  total_chars: number;
  sources: string[];
  rendered: string;
}

// ---- 文章质量评估（Prompt 02） ----

export type QualityDimensionKey =
  | "factual_accuracy"
  | "source_coverage"
  | "technical_depth"
  | "information_density"
  | "readability"
  | "logical_coherence"
  | "originality"
  | "style_consistency"
  | "structure_quality"
  | "completeness";

export type QualitySeverity = "critical" | "major" | "minor" | "info";

export type QualityReportStatus =
  | "EVALUATED"
  | "REVISED"
  | "REVISE_FAILED"
  | "ACCEPTED"
  | "REJECTED";

export interface QualityIssue {
  issue_id: string;
  dimension: QualityDimensionKey;
  dimension_label: string;
  severity: QualitySeverity;
  issue_type: string;
  excerpt: string;
  line: number | null;
  message: string;
  why: string;
  suggestion: string;
  need_regenerate: boolean;
  source: "deterministic" | "ai" | string;
  fixable: boolean;
  evidence: Record<string, unknown>;
}

export interface QualityDimension {
  dimension: QualityDimensionKey;
  label: string;
  weight: number;
  score: number;
  issues: QualityIssue[];
  issue_count: number;
  evidence: string[];
  suggestions: string[];
}

export interface QualityDimensionFeedback {
  score: number | null;
  evidence: string[];
  suggestions: string[];
}

export interface QualityAiReview {
  available: boolean;
  skipped?: boolean;
  model?: string;
  provider?: string;
  summary?: string;
  dropped_invalid_excerpts?: number;
  raw_issue_count?: number;
  accepted_issue_count?: number;
  dimension_feedback?: Record<string, QualityDimensionFeedback>;
  error?: string;
}

export interface QualityReportData {
  overall_score: number;
  grade: string;
  dimensions: Record<QualityDimensionKey, QualityDimension>;
  issues: QualityIssue[];
  severity_counts: Record<QualitySeverity, number>;
  metrics: Record<string, number | boolean>;
  deterministic: {
    checks_run: string[];
    issue_count: number;
    metrics: Record<string, number | boolean>;
  };
  ai_review: QualityAiReview;
  disclaimer: string;
}

export interface QualityFactCheck {
  passed: boolean;
  failures: string[];
  warnings: string[];
  has_context?: boolean;
  fact_guard?: { passed: boolean; failures: string[]; warnings: string[] };
  before: {
    coverage_ratio: number;
    facts_total: number;
    facts_referenced: number;
    unsupported_claims: number;
    uncertain_claims: number;
    unverified_facts: number;
  };
  after: {
    coverage_ratio: number;
    facts_total: number;
    facts_referenced: number;
    unsupported_claims: number;
    uncertain_claims: number;
    unverified_facts: number;
  };
  new_unsupported_claims?: Array<{ sentence: string; line: number; numbers: string[] }>;
}

export interface QualityReport {
  id: string;
  article_id: string;
  run_id: string | null;
  parent_report_id: string | null;
  round: number;
  revision_depth: number;
  status: QualityReportStatus;
  report: QualityReportData;
  overall_score: number;
  grade: string;
  content_hash: string;
  base_content_hash: string;
  version_no: number;
  selected_issue_ids: string[];
  revised_content: string | null;
  diff: DiffSegment[] | null;
  fact_check: QualityFactCheck | null;
  score_delta: number | null;
  original_version_no: number | null;
  result_version_no: number | null;
  model: string;
  provider_name: string;
  error_message: string | null;
  accepted_at: string | null;
  created_at: string | null;
  updated_at: string | null;
  can_revise: boolean;
  can_accept: boolean;
  max_revision_rounds: number;
}

// ---- 作者风格生成效果对比 A/B/C（Prompt 05） ----

export type StyleCompareVariantKey = "A" | "B" | "C";

export interface StyleCompareInjection {
  brand: boolean;
  rules: boolean;
  corpus: boolean;
  visual_habits: boolean;
  facts: boolean;
  faithful_guarded?: boolean;
}

export interface StyleCompareEstimateVariant {
  variant: StyleCompareVariantKey;
  label: string;
  estimated_input_tokens: number;
  estimated_output_tokens: number;
  estimated_cost: number | null;
  currency: string;
  injections: StyleCompareInjection;
  context_chars: number;
}

export interface StyleCompareEstimate {
  expected_calls: number;
  calls: number;
  variants: StyleCompareEstimateVariant[];
  total_estimated_input_tokens: number;
  total_estimated_output_tokens: number;
  total_estimated_tokens: number;
  estimated_cost: number | null;
  currency: string;
  priced: boolean;
  pricing_configured: boolean;
  provider_name: string;
  model: string;
  temperature: number;
  max_tokens: number;
  target_words: number;
  tokens_note: string;
  cost_note: string;
  topic?: string;
  platform?: string;
  article_type?: string;
  mode?: string;
  warnings?: string[];
  disclaimer?: string;
}

export interface StyleCompareVariantItem {
  id: string;
  run_id: string;
  variant: StyleCompareVariantKey;
  label: string;
  status: "PENDING" | "RUNNING" | "SUCCESS" | "FAILED" | "CANCELLED" | string;
  title: string;
  content: string;
  injections: StyleCompareInjection;
  prompt_snapshot: string;
  prompt_version: string;
  input_tokens: number;
  output_tokens: number;
  estimated_cost: number | null;
  currency: string;
  duration_ms: number;
  finish_reason: string;
  model: string;
  provider_name: string;
  attempt: number;
  error_message: string;
  started_at: string | null;
  finished_at: string | null;
  updated_at: string | null;
}

export interface StyleCompareDimension {
  key: string;
  label: string;
  values: Record<string, Record<string, unknown>>;
}

export interface StyleCompareCloseness {
  score: number;
  style_distance: number;
  style_similarity: number;
  structure_similarity: number;
  opening_similarity: number;
  ending_similarity: number;
  title_similarity: number;
  signature_consistency: number;
  rule_hits: number;
}

export interface StyleCompareReference {
  provided: boolean;
  title: string;
  closeness: Record<string, StyleCompareCloseness>;
  ranking: string[];
  closer: string;
  deltas: Record<string, number>;
  reference_metrics?: Record<string, unknown>;
}

export interface StyleComparePairwise {
  text_similarity: number;
  different: boolean;
  identical: boolean;
  metric_gaps: Record<string, number>;
  signature_gap: number;
  opening_gap: number;
}

export interface StyleCompareComparison {
  method_note: string;
  variants: Record<string, Record<string, unknown>>;
  dimensions: StyleCompareDimension[];
  feature_deltas: Record<string, Record<string, number>>;
  pairwise: Record<string, StyleComparePairwise>;
  reference: StyleCompareReference | null;
  rule_hits: Record<string, StyleRuleHit[]>;
  highlights: string[];
  warnings: string[];
  fact_accuracy: Record<
    string,
    {
      material_number_count: number;
      variant_number_count: number;
      fabricated_numbers: string[];
      fabricated_count: number;
      coverage_ratio: number;
      passed: boolean;
    }
  >;
}

export interface StyleCompareVisualHabits {
  configured: Record<string, string>;
  draft_count: number;
  stats: Record<string, number>;
  scope: { platform: string; article_type: string };
}

export interface StyleCompareContextSnapshot {
  platform: string;
  article_type: string;
  mode: string;
  faithful_guarded: boolean;
  injections: Record<string, StyleCompareInjection>;
  writing_context: Record<string, unknown>;
  writing_context_text: string;
  style_context: Record<string, unknown>;
  style_context_text: string;
  style_rule_snapshots: StyleRuleItem[];
  style_rule_ids: string[];
  corpus_sources: string[];
  corpus_samples: Array<{
    draft_id: string;
    title: string;
    section: string;
    platform: string;
    article_type: string;
  }>;
  visual_habits: StyleCompareVisualHabits;
  visual_habits_text: string;
  brand_segments: Record<string, string>;
  effective_brand: Record<string, unknown>;
  facts: string[];
  warnings: string[];
}

export interface StyleCompareFeedbackItem {
  id: string;
  run_id: string;
  favorite_variant: string;
  most_like_me: string[];
  disliked_sentences: Array<{ variant: string; text: string; reason: string }>;
  disliked_structures: Array<{ variant: string; aspect: string; note: string }>;
  notes: string;
  learning_status: string;
  proposal_ids: string[];
  submitted_at: string | null;
  updated_at: string | null;
}

export interface StyleCompareLearningResult {
  run_id: string;
  created: number;
  skipped: Array<{ rule: string; reason: string; proposal_id?: string }>;
  proposals: Array<{
    id: string;
    category: string;
    rule: string;
    fingerprint: string;
    status: string;
    confidence: number;
    source: string;
    platform: string;
    article_type: string;
    suggested_action: string;
  }>;
  learning_status: string;
  message: string;
  rules_modified: boolean;
}

export interface StyleCompareFeedbackResponse {
  feedback: StyleCompareFeedbackItem | null;
  proposals: StyleCompareLearningResult["proposals"];
  learning: StyleCompareLearningResult | null;
}

export interface StyleCompareRunItem {
  id: string;
  run_id: string;
  topic: string;
  platform: string;
  article_type: string;
  mode: string;
  source_type: string;
  source_id: string | null;
  article_id: string | null;
  material_title: string;
  instruction: string;
  target_words: number;
  reference_source: string;
  reference_draft_id: string | null;
  reference_title: string;
  has_reference: boolean;
  provider_name: string;
  provider: string;
  model: string;
  temperature: number;
  max_tokens: number;
  params: Record<string, unknown>;
  status: "PENDING" | "RUNNING" | "PARTIAL" | "SUCCESS" | "FAILED" | "CANCELLED" | string;
  task_id: string | null;
  estimated_calls: number;
  expected_calls: number;
  estimate: StyleCompareEstimate;
  total_input_tokens: number;
  total_output_tokens: number;
  total_tokens: number;
  total_calls: number;
  successful_calls?: number | null;
  estimated_cost: number | null;
  currency: string;
  priced: boolean;
  error_message: string;
  prompt_versions: Record<string, string>;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  updated_at: string | null;
  reference_closer: string | null;
  favorite_variant?: string;
  has_feedback?: boolean;
  disclaimer?: string;
  method_note?: string;
  learning_hint?: string;
  deduped?: boolean;
  resumed?: boolean;
  skipped_variants?: string[];
  // detail
  material_text?: string;
  material_hash?: string;
  material_truncated?: boolean;
  reference_text?: string;
  context_snapshot?: StyleCompareContextSnapshot;
  comparison?: StyleCompareComparison;
  variants?: StyleCompareVariantItem[];
  feedback?: StyleCompareFeedbackItem | null;
}

export interface StyleCompareOptions {
  variants: Array<{ key: StyleCompareVariantKey; label: string; description: string }>;
  modes: Array<{ key: string; label: string }>;
  platforms: Array<{ key: string; label: string }>;
  article_types: Array<{ key: string; label: string }>;
  defaults: {
    temperature: number;
    target_words: number;
    provider_name: string;
    model: string;
    expected_calls: number;
  };
  structure_aspects: Array<{ key: string; label: string }>;
  disclaimer: string;
  method_note: string;
}

export interface StyleComparePayload {
  material_text?: string;
  material_title?: string;
  source_id?: string;
  article_id?: string;
  platform?: string;
  article_type?: string;
  mode?: string;
  instruction?: string;
  target_words?: number;
  temperature?: number;
  reference_text?: string;
  reference_title?: string;
  final_draft_id?: string;
}

export interface StyleCompareFeedbackPayload {
  favorite_variant?: string;
  most_like_me?: string[];
  disliked_sentences?: Array<{ variant?: string; text: string; reason?: string }>;
  disliked_structures?: Array<{ variant?: string; aspect?: string; note?: string }>;
  notes?: string;
  add_to_learning?: boolean;
}

// ---- 新生成架构（16 阶段 Pipeline：generation_jobs / generation_stage_runs） ----

export interface ArticleStructureBlueprint {
  role: string;
  title: string;
  purpose: string;
}

export interface ArticleTypeCatalogItem {
  key: string;
  label: string;
  description: string;
  writing_goal: string;
  target_reader: string;
  core_content: string[];
  recommended_structure: ArticleStructureBlueprint[];
  required_sections: string[];
  forbidden_content: string[];
  recommended_words: number;
  word_range: number[];
  quality_criteria: string[];
}

export interface GenerationStageInfo {
  key: string;
  label: string;
  reads: string[];
  writes: string;
  output_schema: string;
  status?: string;
  attempt?: number;
  error_code?: string;
  error_message?: string | null;
  duration_ms?: number | null;
  model?: string;
}

export interface GenerationCatalog {
  stages: GenerationStageInfo[];
  article_types: ArticleTypeCatalogItem[];
  default_article_type: string;
}

export interface GenerationJob {
  id: string;
  article_id: string | null;
  task_id: string | null;
  status: "PENDING" | "RUNNING" | "SUCCEEDED" | "FAILED" | "CANCELLED" | string;
  current_stage: string;
  article_type: string;
  platform: string;
  target_words: number;
  target_audience: string;
  content_goal: string;
  tone: string;
  source_ids: string[];
  config: Record<string, unknown>;
  config_snapshot?: RegenerationConfigSnapshot;
  custom_instruction: string;
  model: string;
  provider_name: string;
  total_input_tokens: number;
  total_output_tokens: number;
  total_duration_ms: number;
  retry_count: number;
  error_code: string;
  error_message: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface QualityIssueItem {
  issue_id: string;
  category: "factual" | "editorial" | "structural" | "platform" | string;
  code: string;
  message: string;
  severity: "blocker" | "warning" | "suggestion" | string;
  location?: string;
  fix_suggestion?: string;
  revision_status?: string;
  revision_task_id?: string;
  excerpt?: string;
}

export type ValidationIssueItem = QualityIssueItem;

export interface QualityLayerReportData {
  issues: QualityIssueItem[];
  passed: boolean;
  summary?: string;
  word_count?: number;
  heading_count?: number;
  table_count?: number;
  image_count?: number;
  numbers_checked?: number;
  checks?: Record<string, boolean>;
}

export interface QualityFixTaskData {
  task_id: string;
  category: string;
  action: string;
  issue_ids: string[];
  instruction: string;
  status: string;
  changed: boolean;
  result: string;
  error: string;
}

export interface ValidationReportData {
  status: "PASSED" | "WARNING" | "BLOCKED" | string;
  publishable: boolean;
  requires_confirmation: boolean;
  blocked?: boolean;
  factual?: QualityLayerReportData;
  editorial?: QualityLayerReportData;
  structural?: QualityLayerReportData;
  platform?: QualityLayerReportData;
  issues?: QualityIssueItem[];
  blockers: QualityIssueItem[];
  warnings: QualityIssueItem[];
  suggestions: QualityIssueItem[];
  fix_tasks?: QualityFixTaskData[];
  revised_content?: string;
  layers?: Record<string, string>;
  summary: string;
  content_hash: string;
}

export interface FinalArticleData {
  title: string;
  content: string;
  word_count: number;
  gate_status: string;
  evidence_used: string[];
  content_hash: string;
  title_candidate_id?: string;
}

export interface StyleConflict {
  field: string;
  higher_layer: string;
  lower_layer: string;
  higher_value: string;
  lower_value: string;
  winner: string;
  resolution: string;
  message: string;
}

export interface StyleResolution {
  priority: string[];
  conflicts: StyleConflict[];
  effective: Record<string, string>;
  learned_rules: string[];
  learned_rule_details?: Array<{
    id: string | null;
    learned_rule: string;
    field: string;
    category: string;
    confidence: number | null;
    sample_count: number | null;
    source_samples: string[];
    article_type: string;
    platform: string;
  }>;
  notes: string[];
  article_type_key: string;
  article_type_label: string;
  summary: string;
}

export interface AuthorProfileData {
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

export interface StyleResolutionSnapshot {
  article_type: string;
  author_profile: AuthorProfileData | null;
  platform_profile: PlatformProfileData | null;
  resolution: StyleResolution | null;
}

export interface GenerationStageRun {
  id: string;
  job_id: string;
  stage_key: string;
  attempt: number;
  status: string;
  model: string;
  provider_name: string;
  prompt_key: string;
  prompt_version: string;
  prompt_hash: string;
  input_tokens: number | null;
  output_tokens: number | null;
  duration_ms: number | null;
  input_snapshot: Record<string, unknown> | null;
  output: Record<string, unknown> | null;
  trace: { calls?: Array<Record<string, unknown>> } | null;
  error_code: string;
  error_message: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface GenerationTraceCall {
  stage_key?: string;
  attempt?: number;
  call_index?: number;
  prompt_id?: string;
  prompt_key: string;
  prompt_version: string;
  prompt_hash?: string;
  template_content?: string;
  template_source?: string;
  rendered_prompt?: string;
  prompt_content?: string;
  prompt_chars?: number;
  variables_snapshot?: Record<string, unknown>;
  missing_variables?: string[];
  raw_output?: string;
  model: string;
  provider?: string;
  model_parameters?: Record<string, unknown>;
  input_tokens?: number | null;
  output_tokens?: number | null;
  duration_ms?: number;
  latency_ms?: number;
  latency?: number;
  error?: string;
  redacted?: boolean;
}

export interface GenerationStageAttempt {
  id: string;
  stage_key: string;
  attempt: number;
  status: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  model: string;
  provider_name: string;
  prompt_key: string;
  prompt_version: string;
  prompt_hash: string;
  input_tokens: number | null;
  output_tokens: number | null;
  error_code: string;
  error_message: string | null;
  input_snapshot: Record<string, unknown> | null;
  output: Record<string, unknown> | null;
  calls: GenerationTraceCall[];
}

export interface GenerationStageTimelineEntry {
  stage_key: string;
  label: string;
  reads: string[];
  writes: string;
  output_schema: string;
  status: string;
  attempt: number;
  attempt_count: number;
  retry_count: number;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  model: string;
  provider_name: string;
  prompt_key: string;
  prompt_version: string;
  prompt_hash: string;
  input_tokens: number;
  output_tokens: number;
  error_code: string;
  error_message: string | null;
  input_snapshot: Record<string, unknown> | null;
  output: Record<string, unknown> | null;
  calls: GenerationTraceCall[];
  attempts: GenerationStageAttempt[];
}

export interface GenerationTraceSummary {
  stage_count: number;
  status_counts: Record<string, number>;
  retry_count: number;
  call_count: number;
  input_tokens: number;
  output_tokens: number;
  first_failed_stage: string;
  first_error_code: string;
}

export interface EvidenceTraceEvidence {
  evidence_id: string;
  claim: string;
  content: string;
  source_id: string;
  source_type: string;
  source_url: string;
  source_file: string;
  file_path: string;
  commit_sha: string;
  line_range: [number, number] | null;
  line_start: number | null;
  line_end: number | null;
  location: string;
  evidence_type: string;
  verification_status: string;
  official_claim: boolean;
  source_verified: boolean;
  human_confirmed: boolean;
  confidence?: number | null;
  metadata: Record<string, unknown>;
  used_fact_ids: string[];
  used_in_sections: string[];
  used_in_stages: string[];
  used_in_article: boolean;
}

export interface EvidenceTraceFact {
  fact_id: string;
  claim: string;
  criticality: string;
  section_id: string;
  paragraph_index: number;
  numbers: string[];
  units: string[];
  evidence_ids: string[];
  article_excerpt: string;
  used_in_article: boolean;
  official_claim: boolean;
  source_verified: boolean;
  human_confirmed: boolean;
  missing_evidence_ids: string[];
}

export interface LostSourceEvidence {
  evidence_id: string;
  claim: string;
  source_file: string;
  source_url: string;
  commit_sha: string;
  line_range: [number, number] | null;
  last_seen_stage: string;
  dropped_at_stage: string;
}

export interface EvidenceTrace {
  facts: EvidenceTraceFact[];
  evidence: EvidenceTraceEvidence[];
  summary: {
    fact_count: number;
    evidence_count: number;
    source_evidence_count: number;
    used_evidence_count: number;
    official_claim_count: number;
    source_verified_count: number;
    human_confirmed_count: number;
    lost_source_evidence_count: number;
    missing_evidence_id_count: number;
  };
  stage_coverage: Record<
    string,
    { count: number; evidence_ids: string[] }
  >;
  lost_source_evidence: LostSourceEvidence[];
  missing_evidence_ids: string[];
  missing_fact_evidence: Array<{ fact_id: string; evidence_ids: string[] }>;
  diagnostics?: GenerationDiagnostic[];
}

export interface GenerationDiagnostic {
  code: string;
  severity: string;
  stage_key: string;
  stage_label?: string;
  title: string;
  message: string;
  error_code?: string;
  error_message?: string;
  attempt?: number;
  task?: string;
  task_label?: string;
  issues?: Array<Record<string, string>>;
  before_hash?: string;
  after_hash?: string;
  issue_id?: string;
  category?: string;
  issue_code?: string;
  location?: string;
  revision_status?: string;
  revision_task_id?: string;
  fix_suggestion?: string;
  related_calls?: Array<Record<string, unknown>>;
  evidence_id?: string;
  source_file?: string;
  source_url?: string;
  commit_sha?: string;
  line_range?: [number, number] | null;
  last_seen_stage?: string;
  dropped_at_stage?: string;
  evidence_ids?: string[];
  blockers?: string[];
}

export interface GenerationTrace {
  job_id?: string;
  status?: string;
  quality_status?: string;
  timeline: GenerationStageTimelineEntry[];
  calls: GenerationTraceCall[];
  summary: GenerationTraceSummary;
  evidence_trace?: EvidenceTrace;
  diagnostics?: GenerationDiagnostic[];
}

export interface GenerationJobDetail extends GenerationJob {
  artifacts: Record<string, unknown>;
  stage_runs: GenerationStageRun[];
  stages: GenerationStageInfo[];
  validation: ValidationReportData | null;
  final_article: FinalArticleData | null;
  title_set?: TitleSet | null;
  title_plan_set?: TitleSet | null;
  style?: StyleResolutionSnapshot;
  trace?: GenerationTrace | null;
  evidence_trace?: EvidenceTrace | null;
  diagnostics?: GenerationDiagnostic[];
}

export interface RunComparisonMetric {
  key: string;
  label: string;
  left_value: unknown;
  right_value: unknown;
  left: unknown;
  right: unknown;
  delta: unknown;
  winner: "left" | "right" | "tie" | "different" | "incomparable" | string;
  note: string;
}

export interface ParagraphDiffOp {
  type: "equal" | "replace" | "delete" | "insert" | string;
  left_start: number;
  left_end: number;
  right_start: number;
  right_end: number;
  left: string[];
  right: string[];
  similarity: number | null;
}

export interface RunComparison {
  left: {
    id: string;
    status: string;
    quality_status: string;
    title: string;
    article_type: string;
    platform: string;
    model: string;
    created_at: string | null;
    article_id: string | null;
  };
  right: RunComparison["left"];
  differences: Array<{ field: string; label: string; left: unknown; right: unknown }>;
  same_source: boolean;
  metrics: RunComparisonMetric[];
  paragraph_diff: {
    left_paragraph_count: number;
    right_paragraph_count: number;
    similarity: number;
    ops: ParagraphDiffOp[];
  };
  summary: {
    changed_fields: string[];
    left_quality_status: string;
    right_quality_status: string;
    left_word_count: number;
    right_word_count: number;
  };
}

export interface ExperimentVariableMeta {
  key: string;
  label: string;
  description: string;
  value_type: string;
}

export interface ExperimentArm {
  label: string;
  value: unknown;
  job_id: string;
  status: string;
  job_status?: string;
  quality_status?: string;
  title?: string;
  word_count?: number | null;
  article_id?: string | null;
  error_code?: string;
  error_message?: string | null;
}

export interface GenerationExperiment {
  id: string;
  name: string;
  variable: string;
  status: string;
  error_message: string | null;
  base_config: Record<string, unknown>;
  fixed_fields: {
    source: {
      source_ids: string[];
      article_id: string | null;
      manual_title: string;
      manual_text: string;
    };
    model: string;
    model_parameters: Record<string, unknown>;
    article_type: string;
    platform: string;
    author_profile: Record<string, unknown>;
  };
  arms: ExperimentArm[];
  created_at: string | null;
  updated_at: string | null;
}

export interface ExperimentMeta {
  variables: ExperimentVariableMeta[];
  fixed_fields: string[];
}

export interface ExperimentCreatePayload {
  name?: string;
  variable: string;
  values: unknown[];
  base: Record<string, unknown>;
}

export interface GenerationJobListResponse {
  items: GenerationJob[];
  total: number;
}

export interface GenerationCreatePayload {
  source_ids?: string[];
  source_id?: string;
  article_id?: string | null;
  manual_title?: string;
  manual_text?: string;

  platform?: string;
  article_type?: string;
  /** 文章形态：quick_take 轻量推荐 / deep_review 深度评估；留空按深度评估处理 */
  writing_profile?: "quick_take" | "deep_review" | "";
  target_audience?: string;
  content_goal?: string;
  target_words?: number;
  /** 字数策略：free 默认自由写作；target/range/platform_limit 需显式启用 */
  word_mode?: "free" | "target" | "range" | "platform_limit" | "";
  word_min?: number;
  word_max?: number;
  tone?: string;
  author_profile?: { enabled?: boolean } | boolean | Record<string, unknown>;
  custom_instruction?: string;
  model?: string;
  model_parameters?: {
    max_tokens?: number;
    temperature?: number;
    disable_thinking?: boolean;
  };
  template_id?: string;
}

export interface RegenerationModelParameters {
  max_tokens?: number;
  temperature?: number;
  disable_thinking?: boolean;
  [key: string]: unknown;
}

export interface RegenerationConfigSnapshot {
  version?: number;
  mode?: "create" | "inherit" | "reconfigure" | string;
  source_job_id?: string | null;
  submitted?: Record<string, unknown>;
  submitted_config?: Record<string, unknown>;
  template?: {
    id?: string;
    name?: string;
    builtin?: boolean;
    description?: string;
  } | null;
  template_source?: RegenerationConfigSnapshot["template"];
  template_values?: Record<string, unknown> | null;
  defaults?: Record<string, unknown>;
  user_overrides?: Record<string, unknown>;
  effective?: Record<string, unknown>;
  effective_config?: Record<string, unknown>;
  conflict_diagnostics?: Array<Record<string, unknown>>;
  model?: {
    provider?: string;
    model?: string;
    configured_model?: string;
    parameters?: RegenerationModelParameters;
    available?: boolean;
  };
  model_parameters?: RegenerationModelParameters;
  preflight?: RegenerationPreflight | Record<string, unknown>;
  diff?: RegenerationDiff | null;
  created_at?: string;
  template_id?: string | null;
  interrupt?: boolean;
}

export interface RegenerationDiffField {
  key: string;
  label: string;
  group?: string;
  old: unknown;
  new: unknown;
  old_summary: string;
  new_summary: string;
}

export interface RegenerationDiff {
  changed_fields: RegenerationDiffField[];
  changed_keys: string[];
  structure_changed: boolean;
  style_changed: boolean;
  material_changed?: boolean;
  model_changed?: boolean;
  is_simple_polish: boolean;
  impact_level: "low" | "medium" | "high" | string;
  summary: string;
  message: string;
}

export interface RegenerationPreflightCheck {
  key: string;
  label: string;
  status: "pass" | "warning" | "error" | string;
  message: string;
  suggestion?: string;
}

export interface RegenerationPreflightWarning {
  key: string;
  label?: string;
  severity?: string;
  message: string;
  suggestion?: string;
}

export interface RegenerationPreflight {
  ok: boolean;
  checks: RegenerationPreflightCheck[];
  warnings: RegenerationPreflightWarning[];
  suggestions: string[];
  conflicts: Array<Record<string, unknown>>;
  model?: {
    provider?: string;
    model?: string;
    configured_model?: string;
    parameters?: RegenerationModelParameters;
    available?: boolean;
  };
  evidence?: { count?: number; previous_job_id?: string | null };
  prompts?: {
    required?: string[];
    missing?: string[];
    available?: string[];
    checked?: number;
  };
  template?: { id?: string; name?: string; builtin?: boolean } | null;
}

export interface RegenerationPreviewResponse {
  job_id: string;
  source_job_id: string;
  mode: "inherit" | "reconfigure" | string;
  old_config: Record<string, unknown>;
  new_config: Record<string, unknown>;
  effective_config: Record<string, unknown>;
  diff: RegenerationDiff;
  preflight: RegenerationPreflight;
  template: CreationTemplate | null;
  config_snapshot: RegenerationConfigSnapshot;
}

export interface CreationTemplate {
  id: string;
  name: string;
  description: string;
  builtin: boolean;
  config: GenerationCreatePayload & Record<string, unknown>;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface CreationTemplateList {
  items: CreationTemplate[];
  templates: CreationTemplate[];
  builtin: CreationTemplate[];
  custom: CreationTemplate[];
  total: number;
}

export interface RegenerationPayload {
  mode: "inherit" | "reconfigure";
  template_id?: string;
  custom_instruction?: string;
  article_type?: string;
  platform?: string;
  target_audience?: string;
  content_goal?: string;
  target_words?: number;
  word_mode?: "free" | "target" | "range" | "platform_limit" | "";
  word_min?: number;
  word_max?: number;
  tone?: string;
  author_profile?: { enabled?: boolean } | boolean | Record<string, unknown>;
  model?: string;
  model_parameters?: RegenerationModelParameters;
  source_ids?: string[];
  manual_text?: string;
  manual_title?: string;
  interrupt?: boolean;
  [key: string]: unknown;
}

export interface PromptVariableDefinition {
  name: string;
  label: string;
  description: string;
  required: boolean;
  type: string;
  sample: unknown;
}

export interface PromptCatalogItem {
  key: string;
  name: string;
  description: string;
  stage_key: string;
  stage_label: string;
  stage_order: number;
  version: string;
  effective_version: string;
  content_hash: string;
  content: string;
  source: string;
  template_source: string;
  has_override: boolean;
  is_user_modified: boolean;
  file_content: string;
  file_version: string;
  file_hash: string;
  db_version: string;
  db_hash: string;
  db_content: string;
  variables: string[];
  variable_definitions: PromptVariableDefinition[];
  sample_variables: Record<string, unknown>;
}

export interface PromptStageFilter {
  key: string;
  label: string;
  order: number;
  count: number;
}

export interface PromptCatalogResponse {
  items: PromptCatalogItem[];
  total?: number;
  template_count?: number;
  stages?: PromptStageFilter[];
}

export interface PromptVersionItem {
  version: string;
  version_no: number;
  label: string;
  source: string;
  note: string;
  content: string;
  content_hash: string;
  created_at: string | null;
  active: boolean;
}

export interface PromptVersionsResponse {
  key: string;
  active_version: string;
  effective_version: string;
  versions: PromptVersionItem[];
}

export interface PromptDiffResult {
  key: string;
  from_version: string;
  to_version: string;
  from_content_hash: string;
  to_content_hash: string;
  identical: boolean;
  diff: string;
  from_content: string;
  to_content: string;
}

export interface PromptRenderResult {
  key: string;
  rendered: string | null;
  rendered_chars: number;
  rendered_lines: number;
  template_content: string;
  version: string;
  content_hash: string;
  active_version: string;
  source: string;
  variables_input: Record<string, unknown>;
  variables: string[];
  missing_variables: string[];
  extra_variables: string[];
  variable_definitions: PromptVariableDefinition[];
  error: string;
}

export interface PromptTestResult {
  id: string;
  key: string;
  prompt_key: string;
  prompt_id: string;
  prompt_version: string;
  prompt_hash: string;
  template_content: string;
  rendered_prompt: string;
  variables_snapshot: Record<string, unknown>;
  missing_variables: string[];
  model: string;
  provider: string;
  model_parameters: Record<string, unknown>;
  input_tokens: number | null;
  output_tokens: number | null;
  latency_ms: number | null;
  raw_output: string;
  model_output: string;
  error: string;
  redacted: boolean;
  created_at: string | null;
  template_source?: string;
}

export interface PromptTestRunListResponse {
  items: PromptTestResult[];
  total: number;
}

export interface PromptCallRecord {
  prompt_id: string;
  prompt_key: string;
  prompt_version: string;
  prompt_hash: string;
  template_content: string;
  template_source: string;
  rendered_prompt: string;
  variables_snapshot: Record<string, unknown>;
  missing_variables: string[];
  model: string;
  provider: string;
  model_parameters: Record<string, unknown>;
  input_tokens: number | null;
  output_tokens: number | null;
  latency_ms: number | null;
  raw_output: string;
  error: string;
  redacted: boolean;
}

export interface PromptRunStage {
  stage_key: string;
  stage_label: string;
  run_id: string;
  attempt: number;
  status: string;
  model: string;
  provider: string;
  prompt_key: string;
  prompt_version: string;
  prompt_hash: string;
  calls: PromptCallRecord[];
}

export interface PromptRunReplay {
  job_id: string;
  status: string;
  model: string;
  provider: string;
  article_type: string;
  platform: string;
  target_words: number;
  custom_instruction: string;
  style?: StyleResolutionSnapshot;
  stages: PromptRunStage[];
}

export interface StyleReferenceFeatures {
  char_count: number;
  paragraph_count: number;
  sentence_count: number;
  avg_paragraph_chars: number;
  avg_sentence_chars: number;
  emoji_count: number;
  heading_count: number;
  self_reference: string;
  opening_pattern: string;
  ending_pattern: string;
  common_vocabulary: string[];
  sentence_length: string;
  paragraph_habit: string;
  opinion_expression: string;
  colloquial_level: string;
  emoji_usage: string;
  title_habit: string;
  [key: string]: unknown;
}

export interface StyleRuleData {
  id: string;
  reference_id: string | null;
  field: string;
  category: string;
  label: string;
  rule: string;
  rule_value: unknown;
  description: string;
  confidence: number;
  evidence: string;
  status: "proposed" | "approved" | "disabled" | string;
  manually_edited: boolean;
  approved_at: string | null;
  disabled_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface StyleReferenceData {
  id: string;
  title: string;
  source: string;
  platform: string;
  content: string;
  content_hash: string;
  char_count: number;
  enabled: boolean;
  features: StyleReferenceFeatures;
  metadata: Record<string, unknown>;
  rule_counts: {
    total: number;
    proposed: number;
    approved: number;
    disabled: number;
  };
  rules?: StyleRuleData[];
  created_at: string | null;
  updated_at: string | null;
}

export interface StyleReferenceListResponse {
  items: StyleReferenceData[];
  total: number;
}

export interface StyleRuleListResponse {
  items: StyleRuleData[];
  total: number;
}

export interface StyleCompareResult {
  reference_id: string;
  article_id: string | null;
  reference: { title: string; features: StyleReferenceFeatures };
  article: { title: string; features: StyleReferenceFeatures };
  differences: Array<{
    metric: string;
    label: string;
    reference: unknown;
    article: unknown;
    delta?: number;
    same?: boolean;
    message: string;
  }>;
  summary: {
    style_match_score: number;
    matched_dimensions: number;
    total_text_dimensions: number;
  };
  note: string;
}

export interface StyleProfilesResponse {
  priority: string[];
  priority_labels: Record<string, string>;
  author_profile_schema: Record<string, unknown>;
  platform_profiles: Record<string, Record<string, unknown>>;
  effective_preview: StyleResolution;
}

export interface StyleLearningSampleData {
  id: string;
  article_id: string | null;
  run_id: string | null;
  article_type: string;
  platform: string;
  ai_title: string;
  final_title: string;
  ai_content: string;
  final_content: string;
  diff: {
    changed?: boolean;
    ai_char_count?: number;
    final_char_count?: number;
    char_delta?: number;
    added_paragraphs?: number;
    removed_paragraphs?: number;
    modified_paragraphs?: Array<{ ai: string; final: string }>;
    unified_diff?: string;
    summary?: string;
  };
  analysis: {
    edited_dimensions?: string[];
    final_values?: Record<string, unknown>;
    summary?: string;
    [key: string]: unknown;
  };
  confirmed: boolean;
  confirmed_at: string | null;
  modified_at: string | null;
  created_at: string | null;
  updated_at: string | null;
  analysis_summary?: {
    analyzed_samples: number;
    proposed: number;
    updated: number;
  };
}

export interface StyleLearningSampleListResponse {
  items: StyleLearningSampleData[];
  total: number;
}

export interface LearnedStyleRuleData {
  id: string;
  learned_rule: string;
  rule?: string;
  field: string;
  category: string;
  label: string;
  article_type: string;
  platform: string;
  rule_value: unknown;
  description: string;
  evidence: string;
  confidence: number;
  sample_count: number;
  source_samples: string[];
  status: "proposed" | "approved" | "disabled" | string;
  manually_edited: boolean;
  approved_at: string | null;
  disabled_at: string | null;
  created_at: string | null;
  updated_at: string | null;
  profile_updates?: { applied: string[]; skipped: string[] };
  source_sample_details?: StyleLearningSampleData[];
  versions?: LearnedStyleRuleVersionData[];
}

export interface LearnedStyleRuleVersionData {
  id: string;
  rule_id: string;
  version: number;
  action: string;
  note: string;
  created_by: string;
  created_at: string | null;
  snapshot: Record<string, unknown>;
  learned_rule?: string;
  status?: string;
  confidence?: number;
  sample_count?: number;
  source_samples?: string[];
}

export interface LearnedStyleRuleListResponse {
  items: LearnedStyleRuleData[];
  total: number;
}

export interface LearnedStyleRuleVersionListResponse {
  rule_id: string;
  items: LearnedStyleRuleVersionData[];
  versions: LearnedStyleRuleVersionData[];
  total: number;
}

// ---- 指令直达出稿（Brief-to-WeChat） ----

export interface BriefMaterialData {
  kind: "text" | "url";
  role: "primary" | "reaction" | "fact" | "quote";
  content: string;
  url: string;
  label: string;
  context_hint: string;
}

export interface BriefStyleReferenceData {
  url: string;
  title: string;
  content: string;
}

export interface BriefIntentData {
  platform: string;
  article_type: string;
  title_count: number;
  title_count_explicit?: boolean;
  deliverables: string[];
  goal_text: string;
}

export interface BriefDefaultsData {
  style_reference_id: string;
  style_reference_url: string;
  style_title: string;
  style_features: Record<string, unknown>;
  title_count: number;
  platform: string;
  has_style_anchor: boolean;
}

export interface ParsedBriefData {
  intent: BriefIntentData;
  materials: BriefMaterialData[];
  style_reference: BriefStyleReferenceData | null;
  warnings: string[];
}

export interface BriefTitleCandidate {
  id: string;
  title: string;
  category?: string;
  formula?: string;
  explanation?: string;
  score?: number;
  recommended?: boolean;
  selected?: boolean;
  risk_flags?: string[];
}

export interface BriefResultData {
  article_id: string;
  job_id: string;
  title: string;
  titles: BriefTitleCandidate[];
  title_count: number;
  markdown: string;
  preview_html: string;
  wechat_html: string;
  plain_text: string;
  copy_guard: {
    article_version_no: number | null;
    article_updated_at: string | null;
    reference_status: string | null;
    publishable: boolean | null;
  };
  quality: Record<string, unknown>;
  warnings: string[];
}

export interface BriefData {
  id: string;
  status: "draft" | "queued" | "running" | "succeeded" | "failed";
  raw_instruction: string;
  parsed: ParsedBriefData;
  source_ids: string[];
  style_reference_id: string | null;
  style_features: Record<string, unknown>;
  warnings: string[];
  result: BriefResultData;
  task_id: string | null;
  job_id: string | null;
  article_id: string | null;
  error_message: string | null;
  created_at: string | null;
  updated_at: string | null;
}
