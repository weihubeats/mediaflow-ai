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

export interface TopicItem {
  id: string;
  source: string;
  title: string;
  url: string;
  metric: number | null;
  summary: string | null;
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

export interface TrendingSettings {
  enabled: boolean;
  sources: string[];
  max_per_source: number;
  schedule_interval_minutes: number;
}

export interface BackupSettings {
  retention: number;
  interval_hours: number;
}

export interface SourceInfo {
  name: string;
  label: string;
  enabled: boolean;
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

export interface PagedResponse<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}
