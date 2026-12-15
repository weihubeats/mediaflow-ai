/** 后端 API 类型（与 backend/mediaflow/api/schemas.py 对齐） */

export interface ArticleListItem {
  id: string;
  title: string;
  status: string;
  tags: string[];
  current_version_no: number;
  created_at: string | null;
  updated_at: string | null;
  last_version_at: string | null;
}

export interface ArticleDetail extends ArticleListItem {
  content: string;
}

export interface ArticleUpdatePayload {
  title?: string;
  content?: string;
  status?: string;
  tags?: string[];
  expected_updated_at?: string;
  expected_version_no?: number;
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
  warnings: string[];
}

export interface PublishProvidersResponse {
  providers: PublishProviderCapability[];
  export_formats: ExportFormatOption[];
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
  text?: string;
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
}

export interface PublishActionResult extends ExportRecordItem {
  size_bytes?: number;
  format_label?: string;
  message?: string;
  meta?: Record<string, unknown>;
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
  status: string;
  template_key: string;
  template_version: string;
  model: string;
  input_tokens: number | null;
  output_tokens: number | null;
  output: Record<string, unknown> | null;
  error_message: string | null;
  input_preview: string;
  started_at: string | null;
  finished_at: string | null;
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
  source_references: string[];
  estimated_length: number;
}

export interface WrittenSection {
  section_id: string;
  title: string;
  content: string;
  template_version?: string;
  input_tokens?: number;
  output_tokens?: number;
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
  instruction: string;
  target_words: number;
  selected_title: string | null;
  error_message: string | null;
  task_id: string | null;
  created_at: string | null;
  updated_at: string | null;
  stage_runs?: StageRunInfo[];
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
  suggested_action: string;
  source: string;
  platform: string;
  article_type: string;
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
  created_at: string | null;
}

export interface StyleProfile {
  total_rules: number;
  enabled_rules: number;
  by_category: Record<
    string,
    { total: number; enabled: number; avg_confidence: number; rules: StyleRuleItem[] }
  >;
  platforms: string[];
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
