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
  mode: string;
  status: string;
  current_stage: string;
  selected_title: string | null;
  source_id: string | null;
  task_id: string | null;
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

export interface AISettings {
  provider: string;
  timeout_seconds: number;
  openai: ProviderConfig;
  anthropic: ProviderConfig;
  openai_compatible: ProviderConfig;
}

export interface ProviderConfig {
  api_key: string;
  model: string;
  base_url: string;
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
  | "auto_apply_ending";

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
}

export interface RenderPlatformCapability {
  platform: RenderPlatformKey;
  label: string;
  html_mode: "document" | "inline_html" | "semantic_html" | "plain_text" | string;
  supports: Record<string, boolean>;
  degradations: string[];
}

export interface RenderCatalog {
  themes: RenderThemeOption[];
  default_theme: string;
  platforms: RenderPlatformCapability[];
}

export interface RenderPreviewRequest {
  markdown: string;
  title?: string;
  platform?: RenderPlatformKey;
  theme?: string;
  author_brand?: Record<string, unknown>;
  image_map?: Record<string, string>;
}

export interface RenderPreviewImage {
  alt: string;
  url: string;
  src: string;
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
  theme_source?: "explicit" | "author_brand" | "settings" | "default" | string;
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

export interface SourceItem {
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
  | "tech_analysis"
  | "tutorial"
  | "deep_review"
  | "news_brief"
  | "opinion"
  | "";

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

export interface TitleCandidate {
  title: string;
  type: string;
  formula: string;
  explanation: string;
  score: number;
}

export interface OutlineSection {
  section_id: string;
  title: string;
  purpose: string;
  key_points: string[];
  fact_ids?: string[];
  source_references: string[];
  estimated_length: number;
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
}

export interface PipelineStage {
  key: string;
  label: string;
}

export interface PromptTemplateInfo {
  key: string;
  version: number;
  content_hash: string;
  is_overridden: boolean;
  content: string;
  file_chars: number;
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
