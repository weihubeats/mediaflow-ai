import {
  AlertTriangle,
  AtSign,
  CheckCircle2,
  Clock,
  Eye,
  EyeOff,
  Flame,
  Github,
  Globe,
  Info,
  Link2,
  MessageCircle,
  MessageSquare,
  Newspaper,
  Plus,
  Radio,
  RotateCcw,
  Rss,
  Save,
  Sparkles,
  Trash2,
  X,
  type LucideIcon,
} from "lucide-react";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import type { SourceInfo, TrendingFeed, TrendingSettings } from "@/lib/types";
import { cn } from "@/lib/utils";

export function feedsToText(feeds: TrendingFeed[] | undefined): string {
  return (feeds ?? [])
    .map((item) => (typeof item === "string" ? item : `${item.name ? `${item.name}|` : ""}${item.url}`))
    .join("\n");
}

export function textToFeeds(text: string): TrendingFeed[] {
  const out: TrendingFeed[] = [];
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    if (!line) continue;
    const index = line.indexOf("|");
    if (index > 0) {
      const url = line.slice(index + 1).trim();
      const name = line.slice(0, index).trim();
      if (url) out.push({ name, url });
    } else {
      out.push(line);
    }
  }
  return out;
}

const DEFAULT_X_QUERY = "(AI OR opensource) -is:retweet";

export function normalizeTrendingSettings(raw: unknown): TrendingSettings {
  const obj = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const text = (value: unknown, fallback: string) =>
    typeof value === "string" ? value : fallback;
  const number = (value: unknown, fallback: number) =>
    typeof value === "number" && Number.isFinite(value) ? value : fallback;
  const sources = Array.isArray(obj.sources)
    ? obj.sources.filter((item): item is string => typeof item === "string")
    : ["github", "hackernews", "v2ex", "demo"];
  const reddit = (obj.reddit && typeof obj.reddit === "object" ? obj.reddit : {}) as Record<
    string,
    unknown
  >;
  const redditSubs = Array.isArray(reddit.subreddits)
    ? reddit.subreddits.filter((item): item is string => typeof item === "string")
    : ["programming"];
  const ph = (obj.producthunt && typeof obj.producthunt === "object"
    ? obj.producthunt
    : {}) as Record<string, unknown>;
  const rssFeeds = Array.isArray(obj.rss_feeds)
    ? (obj.rss_feeds as TrendingFeed[])
    : [];
  const customRssFeeds = Array.isArray(obj.custom_rss_feeds)
    ? (obj.custom_rss_feeds as TrendingFeed[])
    : [];
  return {
    enabled: typeof obj.enabled === "boolean" ? obj.enabled : true,
    sources,
    max_per_source: number(obj.max_per_source, 15),
    schedule_interval_minutes: number(obj.schedule_interval_minutes, 180),
    rss_feeds: rssFeeds,
    custom_rss_feeds: customRssFeeds,
    reddit: {
      enabled: Boolean(reddit.enabled),
      subreddits: redditSubs,
    },
    producthunt: {
      enabled: Boolean(ph.enabled),
      token: text(ph.token, ""),
    },
    x_enabled: Boolean(obj.x_enabled),
    x_query: text(obj.x_query, DEFAULT_X_QUERY),
  };
}

export function buildTrendingPayload(
  trending: TrendingSettings,
  rssText: string,
  customRssText: string,
): Record<string, unknown> {
  const sources = trending.sources ?? [];
  const redditBase = trending.reddit ?? { enabled: false, subreddits: [] };
  const phBase = trending.producthunt ?? { enabled: false, token: "" };
  return {
    enabled: trending.enabled,
    sources,
    max_per_source: trending.max_per_source,
    schedule_interval_minutes: trending.schedule_interval_minutes,
    rss_feeds: textToFeeds(rssText),
    custom_rss_feeds: textToFeeds(customRssText),
    // 来源启用状态以 sources 为准，同步回写各 Provider 的 enabled 标志，避免两处配置不一致
    reddit: { ...redditBase, enabled: sources.includes("reddit") },
    producthunt: { ...phBase, enabled: sources.includes("producthunt") },
    x_enabled: sources.includes("x"),
    x_query: trending.x_query ?? "",
  };
}

function canonicalSnapshot(
  trending: TrendingSettings,
  rssText: string,
  customRssText: string,
): string {
  return JSON.stringify({
    enabled: trending.enabled,
    max_per_source: trending.max_per_source,
    schedule_interval_minutes: trending.schedule_interval_minutes,
    sources: [...(trending.sources ?? [])].sort(),
    rss_feeds: textToFeeds(rssText),
    custom_rss_feeds: textToFeeds(customRssText),
    subreddits: trending.reddit?.subreddits ?? [],
    token: trending.producthunt?.token ?? "",
    x_query: trending.x_query ?? "",
  });
}

interface SourceMeta {
  description: string;
  icon: LucideIcon;
  accent: string;
  needsConfig?: boolean;
}

const SOURCE_META: Record<string, SourceMeta> = {
  hackernews: {
    description: "Hacker News 热门故事与讨论",
    icon: Newspaper,
    accent: "bg-warning-bg text-warning",
  },
  v2ex: {
    description: "V2EX 热门话题（中文技术社区）",
    icon: MessageSquare,
    accent: "bg-info-bg text-info",
  },
  github: {
    description: "GitHub Trending 每日热门仓库",
    icon: Github,
    accent: "bg-muted-bg text-foreground",
  },
  rss: {
    description: "标准 RSS / Atom 订阅源集合",
    icon: Rss,
    accent: "bg-warning-bg text-warning",
    needsConfig: true,
  },
  custom_rss: {
    description: "第二组独立订阅源，便于区分专题",
    icon: Globe,
    accent: "bg-info-bg text-info",
    needsConfig: true,
  },
  reddit: {
    description: "按 subreddit 抓取热门帖子",
    icon: MessageCircle,
    accent: "bg-danger-bg text-danger",
    needsConfig: true,
  },
  producthunt: {
    description: "Product Hunt 当日热门产品",
    icon: Flame,
    accent: "bg-warning-bg text-warning",
    needsConfig: true,
  },
  x: {
    description: "X / Twitter 最近推文搜索",
    icon: AtSign,
    accent: "bg-muted-bg text-foreground",
    needsConfig: true,
  },
  demo: {
    description: "内置离线示例数据，无需联网",
    icon: Sparkles,
    accent: "bg-success-bg text-success",
  },
};

const SOURCE_FALLBACK: SourceInfo[] = [
  { name: "hackernews", label: "Hacker News", group: "news", configurable: false, enabled: false },
  { name: "v2ex", label: "V2EX", group: "news", configurable: false, enabled: false },
  { name: "demo", label: "Demo（离线演示）", group: "news", configurable: false, enabled: false },
  { name: "github", label: "GitHub Trending", group: "github", configurable: false, enabled: false },
  { name: "rss", label: "RSS", group: "news", configurable: true, enabled: false },
  { name: "custom_rss", label: "自定义 RSS", group: "news", configurable: true, enabled: false },
  { name: "reddit", label: "Reddit", group: "news", configurable: true, enabled: false },
  { name: "producthunt", label: "Product Hunt", group: "news", configurable: true, enabled: false },
  { name: "x", label: "X / Twitter", group: "news", configurable: true, enabled: false },
];

const SCHEDULE_PRESETS: Array<{ minutes: number; label: string }> = [
  { minutes: 30, label: "30 分钟" },
  { minutes: 60, label: "1 小时" },
  { minutes: 180, label: "3 小时" },
  { minutes: 360, label: "6 小时" },
  { minutes: 720, label: "12 小时" },
  { minutes: 1440, label: "24 小时" },
];

const X_QUERY_PRESETS = [
  "(AI OR opensource) -is:retweet",
  "AI agent",
  "LLM",
  "开源项目",
];

function formatInterval(minutes: number): string {
  if (minutes <= 0) return "未设置间隔";
  if (minutes < 60) return `${minutes} 分钟`;
  if (minutes % 60 === 0) return `${minutes / 60} 小时`;
  return `${Math.floor(minutes / 60)} 小时 ${minutes % 60} 分钟`;
}

function isMasked(value: string): boolean {
  return value.includes("****") || (/^\*+$/.test(value) && value.length > 0);
}

function Toggle({
  checked,
  onChange,
  label,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      onClick={() => onChange(!checked)}
      className={cn(
        "relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors cursor-pointer",
        checked ? "bg-primary" : "bg-border",
      )}
    >
      <span
        className={cn(
          "absolute top-0.5 h-4 w-4 rounded-full bg-white shadow-sm transition-transform",
          checked ? "translate-x-[18px]" : "translate-x-[2px]",
        )}
      />
    </button>
  );
}

interface FeedRow {
  name: string;
  url: string;
}

function parseFeedRows(text: string): FeedRow[] {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const index = line.indexOf("|");
      if (index > 0) {
        return { name: line.slice(0, index).trim(), url: line.slice(index + 1).trim() };
      }
      return { name: "", url: line };
    });
}

function serializeFeedRows(rows: FeedRow[]): string {
  return rows
    .filter((row) => row.name.trim() || row.url.trim())
    .map((row) => {
      const name = row.name.trim();
      const url = row.url.trim();
      return name ? `${name}|${url}` : url;
    })
    .join("\n");
}

function FeedEditor({
  value,
  onChange,
  emptyText,
}: {
  value: string;
  onChange: (next: string) => void;
  emptyText: string;
}) {
  const [rows, setRows] = useState<FeedRow[]>(() => parseFeedRows(value));

  useEffect(() => {
    setRows((prev) => (serializeFeedRows(prev) === value ? prev : parseFeedRows(value)));
  }, [value]);

  const updateRows = (nextRows: FeedRow[]) => {
    setRows(nextRows);
    onChange(serializeFeedRows(nextRows));
  };

  const invalidCount = rows.filter(
    (row) => row.url.trim() && !/^https?:\/\//i.test(row.url.trim()),
  ).length;

  return (
    <div>
      {rows.length === 0 ? (
        <div className="rounded-md border border-dashed border-border px-3 py-3 text-center text-[12px] text-muted">
          {emptyText}
        </div>
      ) : (
        <div className="space-y-2">
          {rows.map((row, index) => {
            const invalid = Boolean(row.url.trim()) && !/^https?:\/\//i.test(row.url.trim());
            return (
              <div key={index} className="flex items-center gap-2">
                <Input
                  aria-label={`订阅源 ${index + 1} 名称`}
                  className="w-32 shrink-0 sm:w-40"
                  placeholder="名称（可选）"
                  value={row.name}
                  onChange={(e) => {
                    const nextRows = rows.slice();
                    nextRows[index] = { ...row, name: e.target.value };
                    updateRows(nextRows);
                  }}
                />
                <div className="relative min-w-0 flex-1">
                  <Link2
                    size={13}
                    className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted"
                  />
                  <Input
                    aria-label={`订阅源 ${index + 1} 地址`}
                    className={cn(
                      "pl-7 font-mono text-[12px]",
                      invalid && "border-danger focus:border-danger",
                    )}
                    placeholder="https://example.com/feed.xml"
                    value={row.url}
                    onChange={(e) => {
                      const nextRows = rows.slice();
                      nextRows[index] = { ...row, url: e.target.value };
                      updateRows(nextRows);
                    }}
                  />
                </div>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  aria-label={`删除订阅源 ${index + 1}`}
                  onClick={() => updateRows(rows.filter((_, rowIndex) => rowIndex !== index))}
                >
                  <Trash2 size={14} className="text-danger" />
                </Button>
              </div>
            );
          })}
        </div>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => setRows((prev) => [...prev, { name: "", url: "" }])}
        >
          <Plus size={13} /> 添加订阅源
        </Button>
        {invalidCount > 0 && (
          <span className="inline-flex items-center gap-1 text-[11px] text-danger">
            <AlertTriangle size={12} /> {invalidCount} 个地址缺少 http(s):// 前缀
          </span>
        )}
      </div>
    </div>
  );
}

function SubredditEditor({
  value,
  onChange,
}: {
  value: string[];
  onChange: (next: string[]) => void;
}) {
  const [draft, setDraft] = useState("");

  const add = () => {
    const parts = draft
      .split(/[,\s]+/)
      .map((part) => part.trim().replace(/^r\//i, ""))
      .filter(Boolean);
    if (!parts.length) return;
    const next = [...value];
    for (const part of parts) {
      if (!next.includes(part)) next.push(part);
    }
    onChange(next);
    setDraft("");
  };

  return (
    <div className="flex flex-wrap items-center gap-1.5 rounded-md border border-border bg-white p-1.5 transition-colors focus-within:border-primary">
      {value.map((sub) => (
        <span
          key={sub}
          className="inline-flex items-center gap-1 rounded-full bg-danger-bg px-2 py-0.5 text-[12px] text-danger"
        >
          r/{sub}
          <button
            type="button"
            aria-label={`移除 r/${sub}`}
            className="rounded-full p-0.5 transition-colors hover:bg-danger/15 cursor-pointer"
            onClick={() => onChange(value.filter((item) => item !== sub))}
          >
            <X size={11} />
          </button>
        </span>
      ))}
      <input
        aria-label="添加 subreddit"
        className="min-w-36 flex-1 bg-transparent px-1 py-0.5 text-[12px] outline-none placeholder:text-muted"
        placeholder={value.length ? "继续添加，回车确认" : "输入 subreddit，如 programming"}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === ",") {
            e.preventDefault();
            add();
          } else if (e.key === "Backspace" && !draft && value.length > 0) {
            onChange(value.slice(0, -1));
          }
        }}
        onBlur={() => {
          if (draft.trim()) add();
        }}
      />
    </div>
  );
}

function ConfigCard({
  icon: Icon,
  title,
  subtitle,
  status,
  children,
}: {
  icon: LucideIcon;
  title: string;
  subtitle?: string;
  status: { tone: "success" | "warning" | "muted" | "danger"; label: string };
  children: React.ReactNode;
}) {
  return (
    <div className="overflow-hidden rounded-lg border border-border bg-white">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-3.5 py-2.5">
        <div className="flex min-w-0 items-center gap-2">
          <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-muted-bg text-muted">
            <Icon size={13} />
          </span>
          <span className="text-[13px] font-semibold">{title}</span>
          {subtitle && <span className="truncate text-[11px] text-muted">{subtitle}</span>}
        </div>
        <Badge tone={status.tone}>{status.label}</Badge>
      </div>
      <div className="p-3.5">{children}</div>
    </div>
  );
}

interface TrendingSettingsPanelProps {
  trending: TrendingSettings;
  saved: TrendingSettings;
  sources: SourceInfo[];
  twitterToken: string;
  githubToken: string;
  rssText: string;
  customRssText: string;
  onChange: (patch: Partial<TrendingSettings>) => void;
  onRssTextChange: (text: string) => void;
  onCustomRssTextChange: (text: string) => void;
  onSave: () => void;
  onReset: () => void;
  saving: boolean;
}

export function TrendingSettingsPanel({
  trending,
  saved,
  sources,
  twitterToken,
  githubToken,
  rssText,
  customRssText,
  onChange,
  onRssTextChange,
  onCustomRssTextChange,
  onSave,
  onReset,
  saving,
}: TrendingSettingsPanelProps) {
  const [showPhToken, setShowPhToken] = useState(false);

  const current = normalizeTrendingSettings(trending);
  const savedNorm = normalizeTrendingSettings(saved);
  const catalog = sources.length > 0 ? sources : SOURCE_FALLBACK;
  const activeSources = new Set(current.sources ?? []);
  const rssRows = parseFeedRows(rssText);
  const customRssRows = parseFeedRows(customRssText);
  const redditSubs = current.reddit?.subreddits ?? [];
  const phToken = current.producthunt?.token ?? "";
  const xQuery = current.x_query ?? DEFAULT_X_QUERY;

  const dirty =
    canonicalSnapshot(current, rssText, customRssText) !==
    canonicalSnapshot(
      savedNorm,
      feedsToText(savedNorm.rss_feeds),
      feedsToText(savedNorm.custom_rss_feeds),
    );

  const toggleSchedule = (next: boolean) => onChange({ enabled: next });

  const updateMax = (value: number) => {
    onChange({ max_per_source: Math.max(1, Math.min(100, Math.round(value || 1))) });
  };

  const toggleSource = (name: string) => {
    const enabled = !activeSources.has(name);
    const nextSources = enabled
      ? [...current.sources, name]
      : current.sources.filter((item) => item !== name);
    const patch: Partial<TrendingSettings> = { sources: nextSources };
    // 同步冗余开关，保证「卡片启用」与 Provider 实际生效条件一致
    if (name === "reddit") {
      patch.reddit = { ...(current.reddit ?? { subreddits: [] }), enabled };
    } else if (name === "producthunt") {
      patch.producthunt = { ...(current.producthunt ?? { token: "" }), enabled };
    } else if (name === "x") {
      patch.x_enabled = enabled;
    }
    onChange(patch);
  };

  const readiness = (name: string): { ok: boolean; reason?: string } => {
    if (!activeSources.has(name)) return { ok: true };
    if (name === "rss") {
      if (rssRows.length === 0) return { ok: false, reason: "缺少订阅源" };
      if (rssRows.some((row) => row.url && !/^https?:\/\//i.test(row.url))) {
        return { ok: false, reason: "链接格式有误" };
      }
      return { ok: true };
    }
    if (name === "custom_rss") {
      if (customRssRows.length === 0) return { ok: false, reason: "缺少订阅源" };
      if (customRssRows.some((row) => row.url && !/^https?:\/\//i.test(row.url))) {
        return { ok: false, reason: "链接格式有误" };
      }
      return { ok: true };
    }
    if (name === "reddit") {
      return redditSubs.length > 0 ? { ok: true } : { ok: false, reason: "缺少 subreddit" };
    }
    if (name === "producthunt") {
      return phToken.trim() ? { ok: true } : { ok: false, reason: "缺少 API Token" };
    }
    if (name === "x") {
      if (!twitterToken.trim()) return { ok: false, reason: "缺少 Bearer Token" };
      if (!xQuery.trim()) return { ok: false, reason: "缺少搜索查询" };
      return { ok: true };
    }
    return { ok: true };
  };

  const enabledCount = catalog.filter((source) => activeSources.has(source.name)).length;
  const missingConfig = catalog
    .filter((source) => activeSources.has(source.name))
    .map((source) => ({ name: source.name, label: source.label, ...readiness(source.name) }))
    .filter((item) => !item.ok);

  const scheduleOn = current.enabled;
  const interval = current.schedule_interval_minutes;
  const scheduleActive = scheduleOn && interval > 0;

  const showRssCard = activeSources.has("rss") || rssRows.length > 0;
  const showCustomRssCard = activeSources.has("custom_rss") || customRssRows.length > 0;
  const showRedditCard = activeSources.has("reddit") || redditSubs.length > 0;
  const showProductHuntCard = activeSources.has("producthunt") || Boolean(phToken.trim());
  const showXCard =
    activeSources.has("x") ||
    Boolean(twitterToken.trim()) ||
    (Boolean(xQuery.trim()) && xQuery.trim() !== DEFAULT_X_QUERY);
  const showConfigArea =
    showRssCard || showCustomRssCard || showRedditCard || showProductHuntCard || showXCard;

  const statusOf = (name: string, readyLabel: string): {
    tone: "success" | "warning" | "muted" | "danger";
    label: string;
  } => {
    if (!activeSources.has(name)) return { tone: "muted", label: "来源未启用" };
    const result = readiness(name);
    if (!result.ok) return { tone: "warning", label: result.reason ?? "缺少配置" };
    return { tone: "success", label: readyLabel };
  };

  return (
    <div>
      {/* 摘要 */}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-muted-bg/50 px-3 py-2.5">
        <div className="flex min-w-0 items-center gap-2.5">
          <span
            className={cn(
              "flex h-8 w-8 shrink-0 items-center justify-center rounded-md",
              scheduleActive ? "bg-primary/10 text-primary" : "bg-muted-bg text-muted",
            )}
          >
            <Radio size={16} />
          </span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-1.5 text-[13px] font-medium">
              <span>
                {scheduleActive
                  ? `定时采集运行中 · 每 ${formatInterval(interval)}`
                  : scheduleOn
                    ? "定时采集已开启，但间隔为 0"
                    : "定时采集已暂停"}
              </span>
            </div>
            <div className="mt-0.5 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11px] text-muted">
              <span>已启用 {enabledCount} 个来源</span>
              <span className="inline-flex items-center gap-1">
                <Clock size={11} /> 每源上限 {current.max_per_source} 条
              </span>
              {missingConfig.length > 0 && (
                <span className="inline-flex items-center gap-1 text-warning">
                  <AlertTriangle size={11} /> {missingConfig.length} 个来源缺少配置
                </span>
              )}
            </div>
          </div>
        </div>
        <Badge tone={dirty ? "warning" : "success"}>
          {dirty ? "采集设置有修改" : "采集设置已保存"}
        </Badge>
      </div>

      {/* 调度 */}
      <div className="mb-4 rounded-lg border border-border bg-white">
        <div className="flex items-center justify-between gap-3 border-b border-border px-3.5 py-2.5">
          <div className="flex items-center gap-2">
            <Clock size={14} className="text-muted" />
            <span className="text-[13px] font-semibold">采集调度</span>
          </div>
          <div className="flex items-center gap-2">
            <span className="text-[11px] text-muted">{scheduleOn ? "已开启" : "已关闭"}</span>
            <Toggle checked={scheduleOn} onChange={toggleSchedule} label="定时采集" />
          </div>
        </div>
        <div className="p-3.5">
          <div className="mb-3 flex items-start gap-2 rounded-md bg-muted-bg/60 px-3 py-2 text-[12px] text-muted">
            <Info size={14} className="mt-0.5 shrink-0" />
            <span>
              开启后按间隔自动创建采集任务（任务系统会去重，不会并发重复采集）；关闭后仍可在「热点探索」中手动触发采集。
            </span>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <div className="mb-1 flex items-center gap-1.5">
                <label htmlFor="trending-interval" className="text-[12px] font-medium">
                  采集间隔
                </label>
                <span className="text-[11px] text-muted">分钟</span>
              </div>
              <Input
                id="trending-interval"
                type="number"
                min={0}
                max={10080}
                step={30}
                value={interval}
                onChange={(e) =>
                  onChange({
                    schedule_interval_minutes:
                      e.target.value === "" ? 0 : Math.max(0, Number(e.target.value)),
                  })
                }
                onBlur={() =>
                  onChange({
                    schedule_interval_minutes: Math.max(
                      0,
                      Math.min(10080, Math.round(Number(interval) || 0)),
                    ),
                  })
                }
              />
              <div className="mt-1.5 flex flex-wrap gap-1.5">
                {SCHEDULE_PRESETS.map((preset) => (
                  <button
                    key={preset.minutes}
                    type="button"
                    onClick={() => onChange({ schedule_interval_minutes: preset.minutes })}
                    className={cn(
                      "rounded-full border px-2 py-0.5 text-[11px] transition-colors cursor-pointer",
                      interval === preset.minutes
                        ? "border-primary bg-primary/10 text-primary"
                        : "border-border text-muted hover:border-primary/50 hover:text-foreground",
                    )}
                  >
                    {preset.label}
                  </button>
                ))}
              </div>
              <div className="mt-1.5 text-[11px] text-muted">
                设为 0 表示不自动采集，仅手动触发。
              </div>
            </div>
            <div>
              <div className="mb-1 flex items-center gap-1.5">
                <label htmlFor="trending-max" className="text-[12px] font-medium">
                  每源条数上限
                </label>
                <span className="text-[11px] text-muted">1–100</span>
              </div>
              <Input
                id="trending-max"
                type="number"
                min={1}
                max={100}
                value={current.max_per_source}
                onChange={(e) => updateMax(Number(e.target.value))}
              />
              <div className="mt-1.5 text-[11px] leading-relaxed text-muted">
                每个启用来源单次最多采集的条目数；实际数量还受来源自身返回量限制。
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* 来源卡片 */}
      <div className="mb-1 flex items-center justify-between gap-2">
        <div className="text-[12px] font-medium text-foreground">启用的信息来源</div>
        <div className="text-[11px] text-muted">点击卡片切换启用状态</div>
      </div>
      <div className="mb-1 grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
        {catalog.map((source) => {
          const meta =
            SOURCE_META[source.name] ??
            {
              description: "扩展采集来源",
              icon: Globe,
              accent: "bg-muted-bg text-muted",
            };
          const SourceIcon = meta.icon;
          const active = activeSources.has(source.name);
          const ready = readiness(source.name);
          return (
            <button
              key={source.name}
              type="button"
              role="switch"
              aria-checked={active}
              aria-label={source.label}
              onClick={() => toggleSource(source.name)}
              className={cn(
                "flex items-start gap-2.5 rounded-lg border p-3 text-left transition-all cursor-pointer",
                active
                  ? "border-primary/60 bg-primary/[0.03]"
                  : "border-border bg-white hover:border-primary/30 hover:bg-muted-bg/40",
              )}
            >
              <span
                className={cn(
                  "mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-md",
                  meta.accent,
                )}
              >
                <SourceIcon size={16} />
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex items-start justify-between gap-2">
                  <span className="truncate text-[13px] font-semibold">{source.label}</span>
                  <span
                    className={cn(
                      "mt-0.5 inline-flex h-4 w-7 shrink-0 items-center rounded-full transition-colors",
                      active ? "bg-primary" : "bg-border",
                    )}
                    aria-hidden="true"
                  >
                    <span
                      className={cn(
                        "h-3 w-3 rounded-full bg-white transition-transform",
                        active ? "translate-x-[14px]" : "translate-x-[2px]",
                      )}
                    />
                  </span>
                </div>
                <div className="mt-0.5 text-[11px] leading-relaxed text-muted">
                  {meta.description}
                </div>
                {active && (
                  <div className="mt-1.5">
                    {meta.needsConfig ? (
                      ready.ok ? (
                        <span className="inline-flex items-center gap-1 text-[11px] text-success">
                          <CheckCircle2 size={11} /> 配置完整
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 text-[11px] text-warning">
                          <AlertTriangle size={11} /> {ready.reason}
                        </span>
                      )
                    ) : (
                      <span className="inline-flex items-center gap-1 text-[11px] text-muted">
                        <CheckCircle2 size={11} className="text-success" /> 无需额外配置
                      </span>
                    )}
                  </div>
                )}
              </div>
            </button>
          );
        })}
      </div>
      <p className="mb-4 text-[11px] leading-relaxed text-muted/80">
        已启用的可配置来源如未补齐配置，采集任务会在结果中返回明确失败原因，不会静默跳过。
      </p>

      {/* 来源详细配置 */}
      {activeSources.has("github") && (
        <div
          className={cn(
            "mb-4 flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3.5 py-2.5 text-[12px]",
            githubToken.trim()
              ? "border-success/25 bg-success-bg/40"
              : "border-warning/30 bg-warning-bg/40",
          )}
        >
          <div className="flex min-w-0 items-center gap-2">
            {githubToken.trim() ? (
              <CheckCircle2 size={14} className="shrink-0 text-success" />
            ) : (
              <AlertTriangle size={14} className="shrink-0 text-warning" />
            )}
            <span>
              {githubToken.trim()
                ? "GitHub Token 已配置，API 限额提升至 5,000 次/小时"
                : "GitHub 采集未配置 Token：匿名 API 仅 60 次/小时，批量采集容易触发限流"}
            </span>
          </div>
          <a
            href="#settings-github"
            className="shrink-0 text-[11px] font-medium text-primary hover:underline"
          >
            {githubToken.trim() ? "管理 GitHub Token" : "前往配置 GitHub Token →"}
          </a>
        </div>
      )}

      {showConfigArea && (
        <div className="mb-4">
          <div className="mb-2 text-[12px] font-medium text-foreground">来源详细配置</div>
          <div className="grid gap-3">
            {showRssCard && (
              <ConfigCard
                icon={Rss}
                title="RSS 订阅源"
                subtitle="为每个订阅源填写名称（可选）与 XML 地址"
                status={statusOf("rss", `已配置 ${rssRows.length} 条`)}
              >
                <FeedEditor
                  value={rssText}
                  onChange={onRssTextChange}
                  emptyText="还没有 RSS 订阅源，点击下方按钮添加"
                />
              </ConfigCard>
            )}

            {showCustomRssCard && (
              <ConfigCard
                icon={Globe}
                title="自定义 RSS"
                subtitle="第二组订阅源，用于区分专题或实验性订阅"
                status={statusOf("custom_rss", `已配置 ${customRssRows.length} 条`)}
              >
                <FeedEditor
                  value={customRssText}
                  onChange={onCustomRssTextChange}
                  emptyText="还没有自定义 RSS 订阅源"
                />
              </ConfigCard>
            )}

            {showRedditCard && (
              <ConfigCard
                icon={MessageCircle}
                title="Reddit"
                subtitle="按 subreddit 抓取热门帖子，回车或逗号添加"
                status={statusOf("reddit", `${redditSubs.length} 个社区`)}
              >
                <SubredditEditor
                  value={redditSubs}
                  onChange={(next) =>
                    onChange({
                      reddit: { ...(current.reddit ?? { enabled: true }), subreddits: next },
                    })
                  }
                />
                <div className="mt-1.5 text-[11px] text-muted">
                  通过公开 JSON 接口读取，每个社区按上限均分条数；社区名称无需带 r/ 前缀。
                </div>
              </ConfigCard>
            )}

            {showProductHuntCard && (
              <ConfigCard
                icon={Flame}
                title="Product Hunt"
                subtitle="官方 GraphQL API，需要 API Token 授权"
                status={statusOf("producthunt", "Token 已配置")}
              >
                <div>
                  <div className="mb-1 flex items-center justify-between gap-2">
                    <label htmlFor="trending-ph-token" className="text-[12px] font-medium">
                      API Token
                    </label>
                    {isMasked(phToken) && (
                      <span className="inline-flex items-center gap-1 text-[11px] text-muted">
                        <CheckCircle2 size={11} className="text-success" /> 已保存（脱敏显示）
                      </span>
                    )}
                  </div>
                  <div className="relative">
                    <Input
                      id="trending-ph-token"
                      type={showPhToken ? "text" : "password"}
                      className="pr-9 font-mono text-[12px]"
                      autoComplete="off"
                      spellCheck={false}
                      placeholder="Product Hunt Developer Token"
                      value={phToken}
                      onChange={(e) =>
                        onChange({
                          producthunt: {
                            ...(current.producthunt ?? { enabled: true }),
                            token: e.target.value,
                          },
                        })
                      }
                    />
                    <button
                      type="button"
                      aria-label={showPhToken ? "隐藏 Product Hunt Token" : "显示 Product Hunt Token"}
                      className="absolute top-1/2 right-1.5 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded text-muted transition-colors hover:bg-muted-bg hover:text-foreground cursor-pointer"
                      onClick={() => setShowPhToken((value) => !value)}
                    >
                      {showPhToken ? <EyeOff size={14} /> : <Eye size={14} />}
                    </button>
                  </div>
                  <div className="mt-1.5 text-[11px] leading-relaxed text-muted">
                    Token 保存在本地数据库并脱敏返回；已保存时保持脱敏值不变，输入新值将覆盖，清空后保存即清除。
                  </div>
                </div>
              </ConfigCard>
            )}

            {showXCard && (
              <ConfigCard
                icon={AtSign}
                title="X / Twitter"
                subtitle="官方 API v2 近期搜索（不进行匿名抓取）"
                status={statusOf("x", "已配置")}
              >
                <div className="grid gap-3 sm:grid-cols-2">
                  <div>
                    <label
                      htmlFor="trending-x-query"
                      className="mb-1 block text-[12px] font-medium"
                    >
                      搜索查询
                    </label>
                    <Input
                      id="trending-x-query"
                      placeholder={DEFAULT_X_QUERY}
                      value={xQuery}
                      onChange={(e) => onChange({ x_query: e.target.value })}
                    />
                    <div className="mt-1.5 flex flex-wrap gap-1.5">
                      {X_QUERY_PRESETS.map((preset) => (
                        <button
                          key={preset}
                          type="button"
                          onClick={() => onChange({ x_query: preset })}
                          className={cn(
                            "rounded-full border px-2 py-0.5 text-[11px] transition-colors cursor-pointer",
                            xQuery === preset
                              ? "border-primary bg-primary/10 text-primary"
                              : "border-border text-muted hover:border-primary/50 hover:text-foreground",
                          )}
                        >
                          {preset}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div>
                    <div className="mb-1 text-[12px] font-medium">Bearer Token 授权</div>
                    <div
                      className={cn(
                        "rounded-md border px-3 py-2 text-[12px]",
                        twitterToken.trim()
                          ? "border-success/25 bg-success-bg/40 text-foreground"
                          : "border-warning/30 bg-warning-bg/40 text-foreground",
                      )}
                    >
                      {twitterToken.trim() ? (
                        <div className="flex items-start gap-3">
                          <CheckCircle2 size={14} className="mt-0.5 shrink-0 text-success" />
                          <div>
                            <div>已配置 Official API Bearer Token（脱敏保存）。</div>
                            <a
                              href="#settings-twitter"
                              className="mt-1 inline-block text-[11px] text-primary hover:underline"
                            >
                              管理 X / Twitter Token
                            </a>
                          </div>
                        </div>
                      ) : (
                        <div className="flex items-start gap-3">
                          <AlertTriangle size={14} className="mt-0.5 shrink-0 text-warning" />
                          <div>
                            <div>尚未配置 Bearer Token，采集会失败并提示需要授权。</div>
                            <a
                              href="#settings-twitter"
                              className="mt-1 inline-block text-[11px] text-primary hover:underline"
                            >
                              前往 X / Twitter 设置填写 Token
                            </a>
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              </ConfigCard>
            )}
          </div>
        </div>
      )}

      {/* 操作栏 */}
      <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3.5">
        <Button onClick={onSave} disabled={saving}>
          <Save size={14} />
          {saving ? "保存中..." : "保存热点设置"}
        </Button>
        <Button variant="ghost" onClick={onReset} disabled={!dirty || saving}>
          <RotateCcw size={13} />
          恢复已保存
        </Button>
        <span className="ml-auto text-[11px] text-muted">
          {dirty ? "存在未保存修改，保存后对后续采集生效" : "修改配置后请保存"}
        </span>
      </div>
    </div>
  );
}
