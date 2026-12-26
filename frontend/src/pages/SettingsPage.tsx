import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BookOpen,
  Bot,
  Coins,
  DatabaseBackup,
  FolderOpen,
  KeyRound,
  LayoutTemplate,
  Palette,
  Radio,
  Send,
  Trash2,
  UserRound,
  type LucideIcon,
} from "lucide-react";
import { useEffect, useState } from "react";

import { AISettingsPanel, normalizeAiSettings } from "@/components/settings/AISettingsPanel";
import {
  AuthorProfilePanel,
  normalizeAuthorProfile,
  type AuthorProfileSettings,
} from "@/components/settings/AuthorProfilePanel";
import {
  PlatformProfilesPanel,
  normalizePlatformProfiles,
  type PlatformProfileData,
} from "@/components/settings/PlatformProfilesPanel";
import { PricingPanel } from "@/components/settings/PricingPanel";
import { StyleLearningPanel } from "@/components/settings/StyleLearningPanel";
import { ThemeStudioPanel } from "@/components/settings/ThemeStudioPanel";
import {
  ExternalServicesPanel,
  normalizeGithubSettings,
  normalizeReaderSettings,
  normalizeTwitterSettings,
  type GithubSettingsState,
  type ReaderSettingsState,
  type TwitterSettingsState,
} from "@/components/settings/ExternalServicesPanel";
import {
  PublishCredentialsPanel,
  normalizePublishSettings,
  type PublishSettingsState,
} from "@/components/settings/PublishCredentialsPanel";
import {
  TrendingSettingsPanel,
  buildTrendingPayload,
  feedsToText,
  normalizeTrendingSettings,
} from "@/components/settings/TrendingSettingsPanel";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle, Spinner } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import type { AISettings, BackupSettings, TrendingSettings } from "@/lib/types";
import { cn, formatBytes, formatTime } from "@/lib/utils";

type SettingsTabKey =
  | "ai"
  | "author_profile"
  | "platform_profiles"
  | "style_learning"
  | "theme_studio"
  | "pricing"
  | "trending"
  | "external_services"
  | "publish"
  | "backup"
  | "system";

interface SettingsTabMeta {
  key: SettingsTabKey;
  group: "AI 与写作" | "采集与发布" | "系统与数据";
  label: string;
  hash: string;
  icon: LucideIcon;
  title: string;
  subtitle?: string;
}

const SETTINGS_TABS: SettingsTabMeta[] = [
  {
    key: "ai",
    group: "AI 与写作",
    label: "AI 服务",
    hash: "settings-ai",
    icon: Bot,
    title: "AI 服务",
    subtitle:
      "配置任意多个模型供应商（官方 API、第三方兼容服务、本地模型）并随时切换当前生效项；每个供应商可配置多个模型，保存后立即生效。",
  },
  {
    key: "author_profile",
    group: "AI 与写作",
    label: "作者档案",
    hash: "settings-author-profile",
    icon: UserRound,
    title: "作者档案",
    subtitle:
      "只决定「怎么表达」：语气、人称、段落与标题习惯等；与文章类型、内容结构、证据系统和平台规则完全独立。",
  },
  {
    key: "platform_profiles",
    group: "AI 与写作",
    label: "平台规则",
    hash: "settings-platform-profiles",
    icon: LayoutTemplate,
    title: "平台规则",
    subtitle:
      "只决定「排版与阅读体验」：标题/结构/段落/格式要求与禁止项；生成时按任务目标平台注入。",
  },
  {
    key: "style_learning",
    group: "AI 与写作",
    label: "范文参考学习",
    hash: "settings-style-learning",
    icon: BookOpen,
    title: "范文参考学习",
    subtitle:
      "导入多篇公众号/博客范文，提取结构化作者特征并生成风格规则提案；规则需人工批准/可编辑/可禁用/可删除，范文原文不会整篇粘贴进 Prompt。",
  },
  {
    key: "theme_studio",
    group: "AI 与写作",
    label: "自定义排版主题",
    hash: "settings-theme-studio",
    icon: Palette,
    title: "自定义排版主题",
    subtitle:
      "基于内置主题创建副本，用安全 JSON Token 调整颜色/字号/行距/标题/引用/代码/提示块；支持实时预览、作用域与默认主题，内置主题不可覆盖。",
  },
  {
    key: "pricing",
    group: "AI 与写作",
    label: "模型价格表",
    hash: "settings-pricing",
    icon: Coins,
    title: "模型价格表",
    subtitle: "配置各 Provider / 模型的输入与输出单价（每百万 Token），用于估算生成任务费用。",
  },
  {
    key: "trending",
    group: "采集与发布",
    label: "热点采集",
    hash: "settings-trending",
    icon: Radio,
    title: "热点采集",
    subtitle: "配置采集调度、信息来源与各来源所需凭证；采集结果会进入「热点探索」供 AI 分析与选题创作。",
  },
  {
    key: "external_services",
    group: "采集与发布",
    label: "外部服务与采集凭证",
    hash: "settings-external-services",
    icon: KeyRound,
    title: "外部服务与采集凭证",
    subtitle: "GitHub、Reader 与 X/Twitter 抓取服务；有公共可用数据源的优先使用公共默认，没有的留空即可。",
  },
  {
    key: "publish",
    group: "采集与发布",
    label: "发布平台凭证",
    hash: "settings-publish",
    icon: Send,
    title: "发布平台凭证（发布中心）",
    subtitle: "只配置已实现真实发布的平台；未配置的平台不会假装发布，仅支持导出后手动发布。",
  },
  {
    key: "backup",
    group: "系统与数据",
    label: "备份",
    hash: "settings-backup",
    icon: DatabaseBackup,
    title: "备份",
  },
  {
    key: "system",
    group: "系统与数据",
    label: "数据目录",
    hash: "settings-system",
    icon: FolderOpen,
    title: "数据目录",
  },
];

const TAB_GROUPS: SettingsTabMeta["group"][] = ["AI 与写作", "采集与发布", "系统与数据"];

const HASH_TO_TAB: Record<string, SettingsTabKey> = {
  "settings-ai": "ai",
  "settings-author-profile": "author_profile",
  "settings-platform-profiles": "platform_profiles",
  "settings-style-learning": "style_learning",
  "settings-theme-studio": "theme_studio",
  "settings-pricing": "pricing",
  "settings-trending": "trending",
  "settings-external": "external_services",
  "settings-external-services": "external_services",
  "settings-github": "external_services",
  "settings-reader": "external_services",
  "settings-twitter": "external_services",
  "settings-publish": "publish",
  "settings-backup": "backup",
  "settings-system": "system",
  "settings-data": "system",
};

const TAB_TO_HASH: Record<SettingsTabKey, string> = {
  ai: "settings-ai",
  author_profile: "settings-author-profile",
  platform_profiles: "settings-platform-profiles",
  style_learning: "settings-style-learning",
  theme_studio: "settings-theme-studio",
  pricing: "settings-pricing",
  trending: "settings-trending",
  external_services: "settings-external-services",
  publish: "settings-publish",
  backup: "settings-backup",
  system: "settings-system",
};

function tabFromHash(hash: string): SettingsTabKey | undefined {
  return HASH_TO_TAB[hash.replace(/^#/, "")];
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="mb-3 flex items-center gap-3 text-[13px]">
      <span className="w-40 shrink-0 text-muted">{label}</span>
      {children}
    </label>
  );
}

export function SettingsPage() {
  const queryClient = useQueryClient();
  const [message, setMessage] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<SettingsTabKey>(() =>
    tabFromHash(window.location.hash) ?? "ai",
  );

  const settings = useQuery({ queryKey: ["settings"], queryFn: api.getSettings });
  const providers = useQuery({ queryKey: ["ai", "providers"], queryFn: api.aiProviders });
  const sources = useQuery({ queryKey: ["trending", "sources"], queryFn: api.trendingSources });
  const system = useQuery({ queryKey: ["system", "info"], queryFn: api.systemInfo });
  const backups = useQuery({ queryKey: ["backups"], queryFn: api.listBackups });

  const [ai, setAi] = useState<AISettings | null>(null);
  const [trending, setTrending] = useState<TrendingSettings | null>(null);
  const [rssText, setRssText] = useState("");
  const [customRssText, setCustomRssText] = useState("");
  const [backup, setBackup] = useState<BackupSettings | null>(null);
  const [github, setGithub] = useState<GithubSettingsState | null>(null);
  const [reader, setReader] = useState<ReaderSettingsState | null>(null);
  const [twitter, setTwitter] = useState<TwitterSettingsState | null>(null);
  const [publish, setPublish] = useState<PublishSettingsState | null>(null);
  const [authorProfile, setAuthorProfile] = useState<AuthorProfileSettings | null>(null);
  const [platformProfiles, setPlatformProfiles] = useState<Record<
    string,
    PlatformProfileData
  > | null>(null);

  useEffect(() => {
    const syncFromHash = () => {
      const next = tabFromHash(window.location.hash);
      if (next) setActiveTab(next);
    };
    syncFromHash();
    window.addEventListener("hashchange", syncFromHash);
    return () => window.removeEventListener("hashchange", syncFromHash);
  }, []);

  // 面板内的锚点链接（如 #settings-github / #settings-twitter）直接切换分类，无需整页跳转
  const handleAnchorClick = (event: React.MouseEvent<HTMLDivElement>) => {
    const anchor = (event.target as HTMLElement | null)?.closest?.("a[href^='#settings-']");
    if (!anchor) return;
    const next = tabFromHash(anchor.getAttribute("href") ?? "");
    if (next) setActiveTab(next);
  };

  const selectTab = (key: SettingsTabKey) => {
    setActiveTab(key);
    const hash = `#${TAB_TO_HASH[key]}`;
    if (window.location.hash !== hash) {
      window.history.replaceState(null, "", hash);
    }
  };

  useEffect(() => {
    if (settings.data) {
      setAi(normalizeAiSettings(settings.data.ai));
      const trendingCfg = normalizeTrendingSettings(settings.data.trending);
      setTrending(trendingCfg);
      setRssText(feedsToText(trendingCfg.rss_feeds));
      setCustomRssText(feedsToText(trendingCfg.custom_rss_feeds));
      setBackup(settings.data.backup as BackupSettings);
      setGithub(normalizeGithubSettings(settings.data.github));
      setReader(normalizeReaderSettings(settings.data.reader));
      setTwitter(normalizeTwitterSettings(settings.data.twitter));
      setPublish(normalizePublishSettings(settings.data.publish));
      setAuthorProfile(normalizeAuthorProfile(settings.data.author_profile));
      setPlatformProfiles(normalizePlatformProfiles(settings.data.platform_profiles));
    }
  }, [settings.data]);

  const saveGithub = useMutation({
    mutationFn: (patch: Record<string, unknown>) => api.updateSettings("github", patch),
    onSuccess: () => {
      setMessage("GitHub 设置已保存");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (error) => setMessage(`保存失败：${(error as ApiError).message}`),
  });

  const saveReader = useMutation({
    mutationFn: (patch: Record<string, unknown>) => api.updateSettings("reader", patch),
    onSuccess: () => {
      setMessage("Reader 设置已保存");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (error) => setMessage(`保存失败：${(error as ApiError).message}`),
  });

  const saveTwitter = useMutation({
    mutationFn: (patch: Record<string, unknown>) => api.updateSettings("twitter", patch),
    onSuccess: () => {
      setMessage("Twitter 设置已保存");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (error) => setMessage(`保存失败：${(error as ApiError).message}`),
  });

  const savePublish = useMutation({
    mutationFn: (patch: Record<string, unknown>) => api.updateSettings("publish", patch),
    onSuccess: () => {
      setMessage("发布平台凭证已保存");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
      queryClient.invalidateQueries({ queryKey: ["publish", "providers"] });
    },
    onError: (error) => setMessage(`保存失败：${(error as ApiError).message}`),
  });

  const saveAuthorProfile = useMutation({
    mutationFn: (patch: AuthorProfileSettings) =>
      api.updateSettings("author_profile", patch as unknown as Record<string, unknown>),
    onSuccess: () => {
      setMessage("作者档案已保存");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
      queryClient.invalidateQueries({ queryKey: ["render", "catalog"] });
    },
    onError: (error) => setMessage(`保存失败：${(error as ApiError).message}`),
  });

  const savePlatformProfiles = useMutation({
    mutationFn: (patch: Record<string, PlatformProfileData>) =>
      api.updateSettings("platform_profiles", patch as unknown as Record<string, unknown>),
    onSuccess: () => {
      setMessage("平台规则已保存");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (error) => setMessage(`保存失败：${(error as ApiError).message}`),
  });

  const saveAi = useMutation({
    mutationFn: (patch: AISettings) =>
      api.updateSettings("ai", patch as unknown as Record<string, unknown>),
    onSuccess: () => {
      setMessage("AI 设置已保存");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (error) => setMessage(`保存失败：${(error as ApiError).message}`),
  });

  const savePricing = useMutation({
    mutationFn: (patch: Record<string, unknown>) => api.updateSettings("pricing", patch),
    onSuccess: () => {
      setMessage("模型价格表已保存");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (error) => setMessage(`保存失败：${(error as ApiError).message}`),
  });

  const saveTrending = useMutation({
    mutationFn: (patch: Record<string, unknown>) => api.updateSettings("trending", patch),
    onSuccess: () => {
      setMessage("热点设置已保存");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
      queryClient.invalidateQueries({ queryKey: ["trending", "sources"] });
    },
    onError: (error) => setMessage(`保存失败：${(error as ApiError).message}`),
  });

  const saveBackup = useMutation({
    mutationFn: (patch: Record<string, unknown>) => api.updateSettings("backup", patch),
    onSuccess: () => {
      setMessage("备份设置已保存");
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (error) => setMessage(`保存失败：${(error as ApiError).message}`),
  });

  const backupNow = useMutation({
    mutationFn: () => api.createBackup(),
    onSuccess: (result) => {
      setMessage(`备份完成：${result.filename}（${result.integrity}）`);
      queryClient.invalidateQueries({ queryKey: ["backups"] });
    },
    onError: (error) => setMessage(`备份失败：${(error as ApiError).message}`),
  });

  const deleteBackup = useMutation({
    mutationFn: (filename: string) => api.deleteBackup(filename),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["backups"] }),
  });

  if (
    settings.isPending ||
    !settings.data ||
    !ai ||
    !trending ||
    !backup ||
    !publish ||
    !github ||
    !reader ||
    !twitter ||
    !authorProfile ||
    !platformProfiles
  ) {
    return (
      <div className="flex justify-center py-24">
        <Spinner />
      </div>
    );
  }

  const info = system.data;
  const githubTokenMissing = !github.token.trim();
  const activeMeta = SETTINGS_TABS.find((tab) => tab.key === activeTab) ?? SETTINGS_TABS[0];

  const panel = (key: SettingsTabKey, content: React.ReactNode) => {
    const meta = SETTINGS_TABS.find((tab) => tab.key === key);
    return (
      <div
        key={key}
        id={meta?.hash}
        hidden={activeTab !== key}
        className={cn(activeTab !== key && "hidden")}
      >
        <Card>
          <CardHeader>
            <CardTitle>{meta?.title}</CardTitle>
            {meta?.subtitle && <p className="mt-1 text-[12px] text-muted">{meta.subtitle}</p>}
          </CardHeader>
          <CardContent>{content}</CardContent>
        </Card>
      </div>
    );
  };

  return (
    <div className="mx-auto max-w-6xl p-6" onClickCapture={handleAnchorClick}>
      <div className="mb-5 flex flex-wrap items-baseline justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold">设置</h1>
          <p className="mt-0.5 text-[12px] text-muted">按分类管理模型、写作风格、采集凭证与本地数据</p>
        </div>
        {message && (
          <span className="rounded-md bg-success-bg px-2.5 py-1 text-xs text-success">{message}</span>
        )}
      </div>

      <div className="grid gap-6 lg:grid-cols-[224px_minmax(0,1fr)]">
        {/* 分组导航：窄屏横向滚动，宽屏左侧吸顶 */}
        <nav
          aria-label="设置分类"
          className="flex gap-4 overflow-x-auto pb-1 lg:sticky lg:top-4 lg:block lg:self-start lg:overflow-visible lg:pb-0"
        >
          {TAB_GROUPS.map((group) => (
            <div key={group} className="shrink-0 lg:mb-4">
              <div className="mb-1.5 px-2.5 text-[10.5px] font-semibold tracking-wide text-muted/80">
                {group}
              </div>
              <div className="flex gap-1 lg:block lg:space-y-0.5">
                {SETTINGS_TABS.filter((tab) => tab.group === group).map((tab) => {
                  const Icon = tab.icon;
                  const selected = activeTab === tab.key;
                  return (
                    <button
                      key={tab.key}
                      type="button"
                      aria-current={selected ? "page" : undefined}
                      onClick={() => selectTab(tab.key)}
                      className={cn(
                        "flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-[12.5px] font-medium transition-colors cursor-pointer whitespace-nowrap",
                        selected
                          ? "bg-primary/10 text-primary"
                          : "text-foreground hover:bg-muted-bg",
                      )}
                    >
                      <Icon size={14} className="shrink-0" />
                      <span className="truncate">{tab.label}</span>
                      {tab.key === "external_services" && githubTokenMissing && (
                        <span
                          aria-hidden="true"
                          title="GitHub 未配置 Token，匿名 API 仅 60 次/小时，容易触发限流"
                          className="ml-auto shrink-0 rounded bg-warning-bg px-1.5 py-0.5 text-[10px] font-medium text-warning"
                        >
                          需 Token
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </nav>

        <div className="min-w-0">
          <div className="mb-2.5 flex items-center gap-1.5 text-[11px] text-muted lg:hidden">
            <span>当前分类</span>
            <span className="font-medium text-foreground">{activeMeta.label}</span>
          </div>

          {panel(
            "ai",
            <AISettingsPanel
              ai={ai}
              saved={normalizeAiSettings(settings.data.ai)}
              providers={providers.data?.providers ?? []}
              onChange={setAi}
              onSave={(payload) => saveAi.mutate(payload)}
              saving={saveAi.isPending}
              onReset={() => setAi(normalizeAiSettings(settings.data.ai))}
            />,
          )}

          {panel(
            "author_profile",
            <AuthorProfilePanel
              value={authorProfile}
              saved={normalizeAuthorProfile(settings.data.author_profile)}
              onChange={setAuthorProfile}
              onSave={() => saveAuthorProfile.mutate(authorProfile)}
              onReset={() => setAuthorProfile(normalizeAuthorProfile(settings.data.author_profile))}
              saving={saveAuthorProfile.isPending}
            />,
          )}

          {panel(
            "platform_profiles",
            <PlatformProfilesPanel
              value={platformProfiles}
              saved={normalizePlatformProfiles(settings.data.platform_profiles)}
              onChange={setPlatformProfiles}
              onSave={() => savePlatformProfiles.mutate(platformProfiles)}
              onReset={() =>
                setPlatformProfiles(normalizePlatformProfiles(settings.data.platform_profiles))
              }
              saving={savePlatformProfiles.isPending}
            />,
          )}

          {panel("style_learning", <StyleLearningPanel />)}

          {panel("theme_studio", <ThemeStudioPanel />)}

          {panel(
            "pricing",
            <PricingPanel
              value={settings.data.pricing}
              saving={savePricing.isPending}
              onSave={(pricing) =>
                savePricing.mutate(pricing as unknown as Record<string, unknown>)
              }
            />,
          )}

          {panel(
            "trending",
            <TrendingSettingsPanel
              trending={trending}
              saved={normalizeTrendingSettings(settings.data.trending)}
              sources={sources.data ?? []}
              twitterToken={twitter?.bearer_token ?? ""}
              githubToken={github?.token ?? ""}
              rssText={rssText}
              customRssText={customRssText}
              onChange={(patch) => setTrending((prev) => ({ ...(prev as TrendingSettings), ...patch }))}
              onRssTextChange={setRssText}
              onCustomRssTextChange={setCustomRssText}
              onSave={() => saveTrending.mutate(buildTrendingPayload(trending, rssText, customRssText))}
              onReset={() => {
                const savedTrending = normalizeTrendingSettings(settings.data.trending);
                setTrending(savedTrending);
                setRssText(feedsToText(savedTrending.rss_feeds));
                setCustomRssText(feedsToText(savedTrending.custom_rss_feeds));
              }}
              saving={saveTrending.isPending}
            />,
          )}

          {panel(
            "external_services",
            <ExternalServicesPanel
              github={github}
              savedGithub={normalizeGithubSettings(settings.data.github)}
              reader={reader}
              savedReader={normalizeReaderSettings(settings.data.reader)}
              twitter={twitter}
              savedTwitter={normalizeTwitterSettings(settings.data.twitter)}
              onChangeGithub={setGithub}
              onChangeReader={setReader}
              onChangeTwitter={setTwitter}
              onSaveGithub={(patch) => saveGithub.mutate(patch)}
              onSaveReader={(patch) => saveReader.mutate(patch)}
              onSaveTwitter={(patch) => saveTwitter.mutate(patch)}
              savingGithub={saveGithub.isPending}
              savingReader={saveReader.isPending}
              savingTwitter={saveTwitter.isPending}
            />,
          )}

          {panel(
            "publish",
            <PublishCredentialsPanel
              publish={publish}
              saved={normalizePublishSettings(settings.data.publish)}
              onChange={setPublish}
              onSave={() => savePublish.mutate({ ...publish })}
              onReset={() => setPublish(normalizePublishSettings(settings.data.publish))}
              saving={savePublish.isPending}
            />,
          )}

          {panel(
            "backup",
            <>
              <Field label="自动备份间隔">
                <Input
                  type="number"
                  className="w-24"
                  value={backup.interval_hours}
                  onChange={(e) => setBackup({ ...backup, interval_hours: Number(e.target.value) })}
                />
                <span className="text-xs text-muted">小时；0 表示关闭定时备份</span>
              </Field>
              <Field label="保留份数">
                <Input
                  type="number"
                  className="w-24"
                  value={backup.retention}
                  onChange={(e) => setBackup({ ...backup, retention: Number(e.target.value) })}
                />
              </Field>
              <div className="flex gap-2">
                <Button
                  onClick={() => saveBackup.mutate({ ...backup })}
                  disabled={saveBackup.isPending}
                >
                  保存备份设置
                </Button>
                <Button
                  variant="outline"
                  onClick={() => backupNow.mutate()}
                  disabled={backupNow.isPending}
                >
                  <DatabaseBackup size={14} /> 立即备份
                </Button>
              </div>
              <ul className="mt-3 max-h-40 overflow-y-auto text-[12px]">
                {backups.data?.map((item) => (
                  <li key={item.filename} className="flex items-center justify-between py-1.5">
                    <span className="text-muted">
                      {item.filename} · {formatBytes(item.size_bytes)} ·{" "}
                      {formatTime(item.created_at)}
                    </span>
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label="删除备份"
                      onClick={() => deleteBackup.mutate(item.filename)}
                    >
                      <Trash2 size={13} className="text-danger" />
                    </Button>
                  </li>
                ))}
              </ul>
            </>,
          )}

          {panel(
            "system",
            <>
              <div className="grid gap-y-1.5 text-[12px]">
                <span className="text-muted">根目录（MEDIAFLOW_DATA_HOME 可改）</span>
                <span className="break-all">{info?.data_home ?? "-"}</span>
                {Object.entries(info?.dirs ?? {}).map(([name, path]) => (
                  <div key={name} className="contents">
                    <span className="text-muted">{name}/</span>
                    <span className="break-all">{path}</span>
                  </div>
                ))}
              </div>
              <p className="mt-2 text-[11px] text-muted/70">
                数据库 {formatBytes(info?.database_size_bytes ?? 0)} · 素材{" "}
                {info?.storage.files ?? 0} 个（{formatBytes(info?.storage.bytes ?? 0)}）
              </p>
            </>,
          )}
        </div>
      </div>
    </div>
  );
}
