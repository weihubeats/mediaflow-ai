import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Braces,
  CheckCircle2,
  Code2,
  Database,
  FileText,
  GitCompareArrows,
  History,
  Layers,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  ShieldAlert,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

import { PromptCodeEditor } from "@/components/prompts/PromptCodeEditor";
import { PromptDebugPanel } from "@/components/prompts/PromptDebugPanel";
import { Button } from "@/components/ui/Button";
import {
  Badge,
  Card,
  CardContent,
  EmptyState,
  ErrorState,
  Spinner,
} from "@/components/ui/Card";
import { ConfirmDialog } from "@/components/ui/Dialog";
import { DiffViewer } from "@/components/ui/DiffViewer";
import { SegmentedTabs } from "@/components/ui/Drawer";
import { Input, Select } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import { computeLineDiff } from "@/lib/diffUtils";
import type {
  PromptCategory,
  PromptTemplateInfo,
  PromptVersionInfo,
} from "@/lib/types";
import { cn, formatTime } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

type PageTab = "editor" | "debug" | "file_diff" | "history" | "variables";
type FeedbackTone = "success" | "danger" | "info";

const FALLBACK_CATEGORIES: PromptCategory[] = [
  { key: "material_understanding", label: "素材理解", order: 1, description: "" },
  { key: "topic_planning", label: "选题策划", order: 2, description: "" },
  { key: "outline", label: "大纲生成", order: 3, description: "" },
  { key: "writing", label: "正文写作", order: 4, description: "" },
  { key: "style_polish", label: "风格润色", order: 5, description: "" },
  { key: "deai", label: "去 AI 味", order: 6, description: "" },
  { key: "quality_review", label: "质量审查", order: 7, description: "" },
  { key: "quality_revise", label: "质量修订", order: 8, description: "" },
  { key: "technical_review", label: "技术审查", order: 9, description: "" },
  { key: "final_validation", label: "最终校验", order: 10, description: "" },
];

const SOURCE_LABELS: Record<string, string> = {
  system: "系统模板",
  user: "用户修改",
  legacy: "历史模板",
  rollback: "历史回滚",
};

const SYNC_STATUS_LABELS: Record<string, string> = {
  synced: "已同步",
  db_not_seeded: "数据库未初始化",
  file_missing: "本地文件缺失",
  file_changed_after_db: "本地文件晚于数据库",
  db_overrides_file: "数据库覆盖本地文件",
};

const TEMPLATE_STATUS_LABELS: Record<string, string> = {
  synced: "系统模板已同步",
  system_update_available: "系统模板有新版本可自动更新",
  user_modified: "用户已修改，自动同步不会覆盖",
  user_modified_update_available: "用户已修改且本地文件有新版",
  legacy_baseline_missing: "历史模板缺少同步基线",
  file_missing: "本地文件缺失",
  db_not_seeded: "数据库未初始化",
  system_dirty: "系统模板内容偏移（已保护）",
};

function shortHash(value: string | null | undefined): string {
  if (!value) return "-";
  return value.length > 12 ? `${value.slice(0, 12)}…` : value;
}

function sourceTone(source: string | undefined): "primary" | "warning" | "muted" | "info" {
  if (source === "system") return "primary";
  if (source === "user") return "warning";
  if (source === "rollback") return "info";
  return "muted";
}

function versionSourceTone(source: string): "primary" | "warning" | "muted" | "info" {
  if (source === "system") return "primary";
  if (source === "user") return "warning";
  if (source === "rollback") return "info";
  return "muted";
}

function feedbackClass(tone: FeedbackTone): string {
  if (tone === "success") return "border-success/30 bg-success-bg/50 text-success";
  if (tone === "danger") return "border-danger/30 bg-danger-bg/50 text-danger";
  return "border-info/30 bg-info-bg/50 text-info";
}

function MetaItem({
  label,
  value,
  sub,
}: {
  label: string;
  value: string;
  sub?: string;
}) {
  return (
    <div className="rounded-md border border-border bg-muted-bg/20 px-2.5 py-2">
      <div className="text-[10.5px] text-muted">{label}</div>
      <div className="mt-0.5 truncate text-[12px] font-medium text-foreground" title={value}>
        {value}
      </div>
      {sub && (
        <div className="mt-0.5 truncate font-mono text-[10px] text-muted/80" title={sub}>
          {sub}
        </div>
      )}
    </div>
  );
}

function TemplateListItem({
  template,
  active,
  onSelect,
}: {
  template: PromptTemplateInfo;
  active: boolean;
  onSelect: () => void;
}) {
  const dbVersion = template.db_version ?? template.version;
  const fileVersion =
    template.file_exists === false
      ? "无本地文件"
      : template.file_version || `file@${shortHash(template.file_hash)}`;
  const activeSourceLabel =
    template.active_source === "database"
      ? "生效:DB"
      : template.active_source === "file"
        ? "生效:文件"
        : "生效:-";
  return (
    <button
      type="button"
      onClick={onSelect}
      aria-current={active ? "true" : undefined}
      className={cn(
        "mb-1.5 w-full cursor-pointer rounded-md border px-2.5 py-2 text-left transition-colors",
        active
          ? "border-primary bg-primary/[0.05] shadow-xs"
          : "border-transparent hover:border-border hover:bg-muted-bg/50",
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="truncate text-[12.5px] font-medium text-foreground">
          {template.name || template.key}
        </span>
        <code className="shrink-0 rounded bg-muted-bg px-1 py-0.5 text-[10px] text-muted">
          {template.key}
        </code>
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-1">
        <Badge tone="muted" className="px-1.5 py-0 text-[10px]">
          DB v{dbVersion}
        </Badge>
        <Badge tone="muted" className="px-1.5 py-0 text-[10px]">
          {fileVersion}
        </Badge>
        <Badge
          tone={template.active_source === "database" ? "primary" : "muted"}
          className="px-1.5 py-0 text-[10px]"
        >
          {activeSourceLabel}
        </Badge>
        {template.is_user_modified && (
          <Badge tone="warning" className="px-1.5 py-0 text-[10px]">
            用户已改
          </Badge>
        )}
        {template.has_sync_diff && (
          <Badge tone="warning" className="px-1.5 py-0 text-[10px]">
            同步差异
          </Badge>
        )}
      </div>
      <div className="mt-1 truncate font-mono text-[10px] text-muted">
        hash {shortHash(template.active_hash || template.content_hash)} ·{" "}
        {formatTime(template.last_modified_at)}
      </div>
    </button>
  );
}

/** 独立 Prompt 可视化管理中心：分类列表 + 详情 + Jinja2 编辑器 + 文件 Diff + 版本历史。 */
export function PromptsPage() {
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);

  const [selectedKey, setSelectedKey] = useState<string>("");
  const [activeCategory, setActiveCategory] = useState<string>("all");
  const [search, setSearch] = useState("");
  const [tab, setTab] = useState<PageTab>("editor");
  const [draft, setDraft] = useState("");
  const [revision, setRevision] = useState(0);
  const [validation, setValidation] = useState<{
    valid: boolean;
    variables: string[];
  } | null>(null);
  const [editorMessage, setEditorMessage] = useState<{
    tone: FeedbackTone;
    text: string;
  } | null>(null);
  const [feedback, setFeedback] = useState<{
    tone: FeedbackTone;
    text: string;
  } | null>(null);
  const [confirmSyncOpen, setConfirmSyncOpen] = useState(false);
  const [restoreTarget, setRestoreTarget] = useState<number | null>(null);
  const [viewVersion, setViewVersion] = useState<number | null>(null);
  const [compareFrom, setCompareFrom] = useState<number | null>(null);
  const [compareTo, setCompareTo] = useState<number | null>(null);
  const loadedStampRef = useRef("");

  const promptsQuery = useQuery({
    queryKey: ["prompts"],
    queryFn: () => api.listPrompts(),
  });

  const templates = useMemo(
    () => promptsQuery.data?.templates ?? [],
    [promptsQuery.data],
  );
  const categories = useMemo(() => {
    const raw = promptsQuery.data?.categories;
    if (raw && raw.length > 0) return [...raw].sort((a, b) => a.order - b.order);
    return FALLBACK_CATEGORIES;
  }, [promptsQuery.data]);

  useEffect(() => {
    if (templates.length === 0) return;
    if (!selectedKey || !templates.some((item) => item.key === selectedKey)) {
      setSelectedKey(templates[0].key);
    }
  }, [templates, selectedKey]);

  const selectedTemplate = useMemo(
    () => templates.find((item) => item.key === selectedKey) ?? null,
    [templates, selectedKey],
  );

  useEffect(() => {
    if (!selectedTemplate) return;
    const stamp = `${selectedTemplate.key}:${selectedTemplate.version}:${selectedTemplate.content_hash}`;
    if (loadedStampRef.current === stamp) return;
    loadedStampRef.current = stamp;
    setDraft(selectedTemplate.content);
    setRevision((value) => value + 1);
    setValidation(null);
    setEditorMessage(null);
    setViewVersion(null);
    setCompareFrom(null);
    setCompareTo(null);
  }, [selectedTemplate]);

  const syncQuery = useQuery({
    queryKey: ["prompt-sync-status", selectedKey],
    queryFn: () => api.getPromptSyncStatus(selectedKey),
    enabled: Boolean(selectedKey),
  });

  const versionsQuery = useQuery({
    queryKey: ["prompt-versions", selectedKey],
    queryFn: () => api.listPromptVersions(selectedKey),
    enabled: Boolean(selectedKey),
  });

  const versions = versionsQuery.data ?? [];
  const uniqueVersions = useMemo(() => {
    const seen = new Set<number>();
    return versions.filter((item) => {
      if (seen.has(item.version)) return false;
      seen.add(item.version);
      return true;
    });
  }, [versions]);

  useEffect(() => {
    if (versions.length === 0) {
      setViewVersion(null);
      setCompareFrom(null);
      setCompareTo(null);
      return;
    }
    const nums = versions.map((item) => item.version);
    setCompareTo((prev) =>
      prev !== null && nums.includes(prev) ? prev : versions[0].version,
    );
    setCompareFrom((prev) =>
      prev !== null && nums.includes(prev)
        ? prev
        : (versions[1]?.version ?? versions[0].version),
    );
    setViewVersion((prev) =>
      prev !== null && nums.includes(prev) ? prev : versions[0].version,
    );
  }, [versions]);

  const dirty = Boolean(selectedTemplate && draft !== selectedTemplate.content);

  const validateMutation = useMutation({
    mutationFn: (content: string) => api.validatePrompt(content),
    onSuccess: (result) => {
      setValidation({ valid: result.valid, variables: result.variables });
      if (result.valid) {
        setEditorMessage({
          tone: "success",
          text: `Jinja2 语法校验通过 · ${result.variables.length} 个模板变量 · ${result.lines} 行`,
        });
        pushToast({
          tone: "success",
          title: "语法校验通过",
          description: `${result.variables.length} 个模板变量 · ${result.lines} 行`,
        });
      } else {
        const message = result.error || "模板语法错误";
        setEditorMessage({ tone: "danger", text: `语法校验失败：${message}` });
        pushToast({ tone: "danger", title: "Jinja2 语法校验失败", description: message });
      }
    },
    onError: (error) => {
      const message = (error as ApiError).message || "语法校验请求失败";
      setEditorMessage({ tone: "danger", text: `语法校验失败：${message}` });
      pushToast({ tone: "danger", title: "语法校验失败", description: message });
    },
  });

  const saveMutation = useMutation({
    mutationFn: async (content: string) => {
      const result = await api.validatePrompt(content);
      setValidation({ valid: result.valid, variables: result.variables });
      if (!result.valid) {
        throw new ApiError(422, "validation_error", result.error || "模板语法错误");
      }
      return api.updatePrompt(selectedKey, content);
    },
    onSuccess: (result) => {
      const unchanged = result.changed === false;
      const text = unchanged
        ? `内容未变化，当前仍为 v${result.version}`
        : `已保存为 v${result.version}，下一次生成将使用新版本`;
      setEditorMessage({ tone: "success", text });
      setFeedback({ tone: "success", text });
      pushToast({
        tone: "success",
        title: unchanged ? "内容未变化" : `已保存 Prompt v${result.version}`,
        description: text,
      });
      queryClient.invalidateQueries({ queryKey: ["prompts"] });
      queryClient.invalidateQueries({ queryKey: ["prompt-versions", selectedKey] });
      queryClient.invalidateQueries({ queryKey: ["prompt-sync-status", selectedKey] });
    },
    onError: (error) => {
      const apiError = error as ApiError;
      const message = apiError.message || "保存失败";
      const validationFailed = apiError.code === "validation_error";
      const text = validationFailed ? `语法校验失败：${message}` : `保存失败：${message}`;
      setEditorMessage({ tone: "danger", text });
      setFeedback({ tone: "danger", text });
      pushToast({
        tone: "danger",
        title: validationFailed ? "Jinja2 语法校验失败" : "保存失败",
        description: message,
      });
    },
  });

  const syncMutation = useMutation({
    mutationFn: () => api.syncPromptFromFile(selectedKey),
    onSuccess: (result) => {
      const unchanged = result.changed === false;
      const text = unchanged
        ? "本地文件与数据库内容一致，已刷新同步基线并交还系统管理"
        : `已从本地文件同步为 v${result.version}，并交还系统管理`;
      setFeedback({ tone: "success", text });
      pushToast({ tone: "success", title: "已同步本地文件到数据库", description: text });
      setConfirmSyncOpen(false);
      queryClient.invalidateQueries({ queryKey: ["prompts"] });
      queryClient.invalidateQueries({ queryKey: ["prompt-versions", selectedKey] });
      queryClient.invalidateQueries({ queryKey: ["prompt-sync-status", selectedKey] });
    },
    onError: (error) => {
      const message = (error as ApiError).message || "同步失败";
      setFeedback({ tone: "danger", text: `同步失败：${message}` });
      pushToast({ tone: "danger", title: "同步本地文件失败", description: message });
    },
  });

  const restoreMutation = useMutation({
    mutationFn: (version: number) => api.restorePromptVersion(selectedKey, version),
    onSuccess: (result) => {
      const unchanged = result.changed === false;
      const text = unchanged
        ? `当前内容已与 v${result.restored_from} 一致，未产生新版本`
        : `已回滚到 v${result.restored_from}，生成新版本 v${result.version}（历史版本保留）`;
      setFeedback({ tone: "success", text });
      pushToast({ tone: "success", title: "Prompt 版本回滚成功", description: text });
      setRestoreTarget(null);
      queryClient.invalidateQueries({ queryKey: ["prompts"] });
      queryClient.invalidateQueries({ queryKey: ["prompt-versions", selectedKey] });
      queryClient.invalidateQueries({ queryKey: ["prompt-sync-status", selectedKey] });
    },
    onError: (error) => {
      const message = (error as ApiError).message || "回滚失败";
      setFeedback({ tone: "danger", text: `回滚失败：${message}` });
      pushToast({ tone: "danger", title: "回滚失败", description: message });
    },
  });

  const systemSyncMutation = useMutation({
    mutationFn: () => api.syncSystemPrompts(),
    onSuccess: (report) => {
      const text = `扫描 ${report.scanned} 个模板：自动更新 ${report.auto_updated.length}，用户修改跳过 ${report.skipped_user_modified.length}，待确认基线跳过 ${report.skipped_legacy.length}，失败 ${report.errors.length}`;
      setFeedback({ tone: "success", text });
      pushToast({ tone: "success", title: "系统模板同步完成", description: text });
      queryClient.invalidateQueries({ queryKey: ["prompts"] });
      queryClient.invalidateQueries({ queryKey: ["prompt-versions", selectedKey] });
      queryClient.invalidateQueries({ queryKey: ["prompt-sync-status", selectedKey] });
    },
    onError: (error) => {
      const message = (error as ApiError).message || "同步系统模板失败";
      setFeedback({ tone: "danger", text: `同步系统模板失败：${message}` });
      pushToast({ tone: "danger", title: "同步系统模板失败", description: message });
    },
  });

  const searchLower = search.trim().toLowerCase();
  const groups = useMemo(() => {
    const known = new Set(categories.map((cat) => cat.key));
    const extras = Array.from(
      new Set(
        templates
          .map((item) => item.category || "uncategorized")
          .filter((key) => !known.has(key)),
      ),
    ).map((key, index) => ({
      key,
      label: templates.find((item) => (item.category || "uncategorized") === key)?.category_label || "未分类",
      order: 100 + index,
      description: "",
    }));
    const allCategories = [...categories, ...extras];
    return allCategories
      .map((category) => {
        const items = templates.filter((item) => {
          if ((item.category || "uncategorized") !== category.key) return false;
          if (!searchLower) return true;
          const haystack = `${item.name ?? ""} ${item.key} ${item.description ?? ""} ${item.category_label ?? ""}`.toLowerCase();
          return haystack.includes(searchLower);
        });
        return { ...category, templates: items };
      })
      .filter((group) => activeCategory === "all" || group.key === activeCategory)
      .filter((group) => !searchLower || group.templates.length > 0 || activeCategory === group.key);
  }, [activeCategory, categories, searchLower, templates]);

  const fileDiffSegments = useMemo(() => {
    const dbContent = syncQuery.data?.db_content ?? selectedTemplate?.content ?? "";
    const fileContent =
      syncQuery.data?.file_content ?? selectedTemplate?.file_content ?? "";
    return computeLineDiff(dbContent, fileContent);
  }, [selectedTemplate, syncQuery.data]);

  const fromVersionContent =
    versions.find((item) => item.version === compareFrom)?.content ?? "";
  const toVersionContent =
    versions.find((item) => item.version === compareTo)?.content ?? "";
  const versionDiffSegments = useMemo(
    () => computeLineDiff(fromVersionContent, toVersionContent),
    [fromVersionContent, toVersionContent],
  );
  const viewingVersionContent =
    versions.find((item) => item.version === viewVersion)?.content ?? "";

  const variables = validation?.variables ?? selectedTemplate?.variables ?? [];
  const stages = selectedTemplate?.stages ?? [];
  const summary = promptsQuery.data?.summary;

  const handleResetDraft = () => {
    if (!selectedTemplate) return;
    setDraft(selectedTemplate.content);
    setRevision((value) => value + 1);
    setValidation(null);
    setEditorMessage({ tone: "info", text: "已重置为数据库当前生效内容" });
  };

  const handleCopyVariable = async (name: string) => {
    const token = `{{ ${name} }}`;
    try {
      await navigator.clipboard?.writeText(token);
      pushToast({ tone: "success", title: "已复制变量占位符", description: token });
    } catch {
      pushToast({ tone: "info", title: "变量占位符", description: token });
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-background">
      <header className="flex h-12 shrink-0 items-center gap-3 border-b border-border bg-white px-4">
        <div className="flex min-w-0 items-center gap-2">
          <Code2 size={16} className="shrink-0 text-primary" />
          <h1 className="text-sm font-bold">Prompt 管理</h1>
          {summary && (
            <span className="hidden truncate text-[11px] text-muted md:inline">
              共 {summary.templates_total} 个模板 · 已同步 {summary.synced} · 需关注{" "}
              {summary.needs_attention.length}
            </span>
          )}
        </div>
        <div className="ml-auto flex shrink-0 items-center gap-1.5">
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              queryClient.invalidateQueries({ queryKey: ["prompts"] });
              queryClient.invalidateQueries({ queryKey: ["prompt-sync-status", selectedKey] });
              queryClient.invalidateQueries({ queryKey: ["prompt-versions", selectedKey] });
            }}
          >
            <RefreshCw size={12} /> 刷新
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() => systemSyncMutation.mutate()}
            disabled={systemSyncMutation.isPending}
            title="只自动升级未被用户修改的系统模板；用户修改与 legacy 模板会跳过"
          >
            <ShieldAlert size={12} />
            {systemSyncMutation.isPending ? "同步中…" : "同步系统模板"}
          </Button>
        </div>
      </header>

      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <aside className="flex min-h-0 w-full shrink-0 flex-col border-b border-border bg-white lg:h-full lg:w-80 lg:border-r lg:border-b-0">
          <div className="space-y-2 border-b border-border p-3">
            <div className="relative">
              <Search
                size={13}
                className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted"
              />
              <Input
                className="h-7 pl-7 text-[12px]"
                placeholder="搜索模板名称 / key / 说明"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                aria-label="搜索 Prompt 模板"
              />
            </div>
            <div className="flex flex-wrap gap-1">
              <button
                type="button"
                onClick={() => setActiveCategory("all")}
                className={cn(
                  "cursor-pointer rounded-md border px-1.5 py-0.5 text-[10.5px] transition-colors",
                  activeCategory === "all"
                    ? "border-primary bg-primary text-primary-fg"
                    : "border-border text-muted hover:bg-muted-bg hover:text-foreground",
                )}
              >
                全部 {templates.length}
              </button>
              {categories.map((category) => {
                const count = templates.filter(
                  (item) => (item.category || "uncategorized") === category.key,
                ).length;
                return (
                  <button
                    key={category.key}
                    type="button"
                    onClick={() =>
                      setActiveCategory((prev) =>
                        prev === category.key ? "all" : category.key,
                      )
                    }
                    title={category.description}
                    className={cn(
                      "cursor-pointer rounded-md border px-1.5 py-0.5 text-[10.5px] transition-colors",
                      activeCategory === category.key
                        ? "border-primary bg-primary text-primary-fg"
                        : "border-border text-muted hover:bg-muted-bg hover:text-foreground",
                    )}
                  >
                    {category.label} {count}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto p-2">
            {promptsQuery.isPending ? (
              <div className="flex justify-center py-10">
                <Spinner />
              </div>
            ) : promptsQuery.isError ? (
              <ErrorState
                message={((promptsQuery.error as ApiError) ?? new Error("加载失败")).message}
              />
            ) : groups.length === 0 ? (
              <div className="px-2 py-6 text-center text-[12px] text-muted">
                没有匹配的模板
              </div>
            ) : (
              groups.map((group) => (
                <div key={group.key} className="mb-3">
                  <div className="flex items-center justify-between px-1.5 py-1 text-[11px] font-semibold text-muted">
                    <span>{group.label}</span>
                    <span className="tabular-nums">{group.templates.length}</span>
                  </div>
                  {group.templates.length === 0 ? (
                    <div className="px-2 pb-1 text-[10.5px] leading-relaxed text-muted/75">
                      {group.description || "暂无模板"}
                    </div>
                  ) : (
                    group.templates.map((template) => (
                      <TemplateListItem
                        key={template.key}
                        template={template}
                        active={template.key === selectedKey}
                        onSelect={() => {
                          setSelectedKey(template.key);
                          setTab("editor");
                          setFeedback(null);
                        }}
                      />
                    ))
                  )}
                </div>
              ))
            )}
          </div>
        </aside>

        <main className="min-h-0 min-w-0 flex-1 overflow-y-auto p-4">
          {promptsQuery.isPending ? (
            <div className="flex justify-center py-24">
              <Spinner />
            </div>
          ) : promptsQuery.isError ? (
            <ErrorState
              message={((promptsQuery.error as ApiError) ?? new Error("加载失败")).message}
            />
          ) : !selectedTemplate ? (
            <EmptyState title="请选择一个 Prompt 模板" hint="从左侧分类列表中选择要查看或编辑的模板" />
          ) : (
            <>
              <Card className="mb-3">
                <CardContent className="space-y-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="text-base font-bold text-foreground">
                        {selectedTemplate.name || selectedTemplate.key}
                      </h2>
                      <code className="rounded bg-muted-bg px-1.5 py-0.5 text-[11px] text-muted">
                        {selectedTemplate.key}
                      </code>
                      <Badge tone="info">
                        {selectedTemplate.category_label || "未分类"}
                      </Badge>
                      <Badge tone={sourceTone(selectedTemplate.source)}>
                        {SOURCE_LABELS[selectedTemplate.source ?? "system"] ??
                          selectedTemplate.source ??
                          "未知来源"}
                      </Badge>
                      {selectedTemplate.is_user_modified && (
                        <Badge tone="warning">用户已修改</Badge>
                      )}
                      <Badge
                        tone={selectedTemplate.has_sync_diff ? "warning" : "success"}
                      >
                        {selectedTemplate.has_sync_diff ? "存在同步差异" : "已同步"}
                      </Badge>
                    </div>
                    {selectedTemplate.description && (
                      <p className="mt-1.5 text-[12px] leading-relaxed text-muted">
                        {selectedTemplate.description}
                      </p>
                    )}
                  </div>

                  {selectedTemplate.warning && (
                    <div className="flex items-start gap-1.5 rounded-md border border-warning/30 bg-warning-bg/50 px-2.5 py-2 text-[12px] leading-relaxed text-foreground">
                      <AlertTriangle size={13} className="mt-0.5 shrink-0 text-warning" />
                      <span>{selectedTemplate.warning}</span>
                    </div>
                  )}

                  {feedback && (
                    <div
                      role="status"
                      className={cn(
                        "flex items-center gap-1.5 rounded-md border px-2.5 py-2 text-[12px]",
                        feedbackClass(feedback.tone),
                      )}
                    >
                      {feedback.tone === "success" ? (
                        <CheckCircle2 size={13} className="shrink-0" />
                      ) : (
                        <AlertTriangle size={13} className="shrink-0" />
                      )}
                      <span>{feedback.text}</span>
                    </div>
                  )}

                  <div className="grid gap-2 text-[11px] sm:grid-cols-2 xl:grid-cols-4">
                    <MetaItem
                      label="数据库版本"
                      value={`v${selectedTemplate.db_version ?? selectedTemplate.version}`}
                      sub={`hash ${shortHash(
                        selectedTemplate.db_content_hash ?? selectedTemplate.content_hash,
                      )}`}
                    />
                    <MetaItem
                      label="本地文件版本"
                      value={
                        selectedTemplate.file_exists === false
                          ? "文件不存在"
                          : selectedTemplate.file_version ||
                            `file@${shortHash(selectedTemplate.file_hash)}`
                      }
                      sub={
                        selectedTemplate.file_modified_at
                          ? formatTime(selectedTemplate.file_modified_at)
                          : "—"
                      }
                    />
                    <MetaItem
                      label="实际生效来源"
                      value={
                        selectedTemplate.active_source === "database"
                          ? "数据库版本"
                          : selectedTemplate.active_source === "file"
                            ? "本地文件"
                            : "未知"
                      }
                      sub={
                        selectedTemplate.active_version ||
                        selectedTemplate.effective_version ||
                        "—"
                      }
                    />
                    <MetaItem
                      label="内容 Hash"
                      value={shortHash(
                        selectedTemplate.active_hash ?? selectedTemplate.content_hash,
                      )}
                      sub={
                        selectedTemplate.active_full_hash
                          ? `${selectedTemplate.active_full_hash.slice(0, 24)}…`
                          : "SHA-256"
                      }
                    />
                    <MetaItem
                      label="同步状态"
                      value={
                        SYNC_STATUS_LABELS[selectedTemplate.sync_status ?? ""] ??
                        selectedTemplate.sync_status ??
                        "—"
                      }
                      sub={
                        TEMPLATE_STATUS_LABELS[selectedTemplate.template_status ?? ""] ??
                        selectedTemplate.template_status ??
                        "—"
                      }
                    />
                    <MetaItem
                      label="最近修改时间"
                      value={formatTime(selectedTemplate.last_modified_at)}
                      sub={`DB 更新 ${formatTime(selectedTemplate.db_updated_at)}`}
                    />
                    <MetaItem
                      label="是否被用户修改"
                      value={
                        selectedTemplate.is_user_modified
                          ? "是（自动同步不会覆盖）"
                          : "否"
                      }
                      sub={`模板来源：${
                        SOURCE_LABELS[selectedTemplate.source ?? "system"] ??
                        selectedTemplate.source ??
                        "-"
                      }`}
                    />
                    <MetaItem
                      label="内容规模"
                      value={`${selectedTemplate.chars ?? selectedTemplate.content.length} 字符 / ${
                        selectedTemplate.lines ??
                        selectedTemplate.content.split("\n").length
                      } 行`}
                      sub={`本地文件 ${
                        selectedTemplate.file_chars ??
                        selectedTemplate.file_content?.length ??
                        0
                      } 字符`}
                    />
                  </div>
                </CardContent>
              </Card>

              <SegmentedTabs
                value={tab}
                onChange={setTab}
                options={[
                  { value: "editor", label: "编辑" },
                  { value: "debug", label: "调试" },
                  {
                    value: "file_diff",
                    label: "本地文件 Diff",
                    badge: selectedTemplate.has_sync_diff ? "!" : undefined,
                  },
                  {
                    value: "history",
                    label: "历史版本",
                    badge: versions.length || undefined,
                  },
                  { value: "variables", label: "变量与调用" },
                ]}
              />

              {tab === "editor" && (
                <Card className="mt-3">
                  <CardContent className="space-y-2.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        size="sm"
                        onClick={() => saveMutation.mutate(draft)}
                        disabled={saveMutation.isPending || !dirty || !draft.trim()}
                      >
                        <Save size={13} />
                        {saveMutation.isPending ? "校验并保存中…" : "保存"}
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => validateMutation.mutate(draft)}
                        disabled={validateMutation.isPending}
                      >
                        <CheckCircle2 size={13} />
                        {validateMutation.isPending ? "校验中…" : "语法校验"}
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={handleResetDraft}
                        disabled={!dirty}
                      >
                        <RotateCcw size={13} /> 重置
                      </Button>
                      {dirty && <Badge tone="warning">未保存修改</Badge>}
                      <span className="ml-auto text-[11px] text-muted">
                        {draft.length} 字符 · {draft.split("\n").length} 行 · 支持
                        Ctrl/Cmd+F 搜索与行号
                      </span>
                    </div>

                    {editorMessage && (
                      <div
                        role="status"
                        className={cn(
                          "flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-[12px]",
                          feedbackClass(editorMessage.tone),
                        )}
                      >
                        {editorMessage.tone === "success" ? (
                          <CheckCircle2 size={13} className="shrink-0" />
                        ) : (
                          <AlertTriangle size={13} className="shrink-0" />
                        )}
                        <span>{editorMessage.text}</span>
                      </div>
                    )}

                    <PromptCodeEditor
                      value={draft}
                      onChange={(next) => {
                        setDraft(next);
                        setValidation(null);
                        setEditorMessage(null);
                      }}
                      documentKey={selectedTemplate.key}
                      revision={revision}
                    />

                    <p className="text-[11px] leading-relaxed text-muted">
                      保存前会先执行 Jinja2 语法校验；每次保存都会产生新的版本记录，不覆盖历史版本。模板实际生效来源为数据库，保存后下一次生成立即使用新版本；用户修改的模板不会被系统自动同步覆盖。
                    </p>
                  </CardContent>
                </Card>
              )}

              {tab === "debug" && (
                <PromptDebugPanel
                  key={`${selectedTemplate.key}:${selectedTemplate.version}:${selectedTemplate.content_hash}`}
                  templateKey={selectedTemplate.key}
                />
              )}

              {tab === "file_diff" && (
                <Card className="mt-3">
                  <CardContent className="space-y-3">
                    {syncQuery.isPending ? (
                      <div className="flex justify-center py-12">
                        <Spinner />
                      </div>
                    ) : syncQuery.isError ? (
                      <ErrorState
                        message={
                          ((syncQuery.error as ApiError) ?? new Error("加载同步状态失败"))
                            .message
                        }
                      />
                    ) : (
                      <>
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2 text-[12px] text-muted">
                            <Database size={13} />
                            <span>
                              数据库生效版本 v
                              {syncQuery.data.db_version ?? syncQuery.data.version} ·
                              同步状态：
                              {SYNC_STATUS_LABELS[syncQuery.data.sync_status ?? ""] ??
                                syncQuery.data.sync_status}
                              {syncQuery.data.has_sync_diff
                                ? "（存在差异）"
                                : "（内容一致）"}
                            </span>
                          </div>
                          <Button
                            size="sm"
                            onClick={() => setConfirmSyncOpen(true)}
                            disabled={
                              syncQuery.data.file_exists === false ||
                              syncMutation.isPending
                            }
                          >
                            <RefreshCw size={13} />
                            {syncMutation.isPending ? "同步中…" : "同步本地文件到数据库"}
                          </Button>
                        </div>
                        {syncQuery.data.warning && (
                          <div className="flex items-start gap-1.5 rounded-md border border-warning/30 bg-warning-bg/50 px-2.5 py-2 text-[12px] leading-relaxed">
                            <AlertTriangle
                              size={13}
                              className="mt-0.5 shrink-0 text-warning"
                            />
                            <span>{syncQuery.data.warning}</span>
                          </div>
                        )}
                        {syncQuery.data.file_exists === false ? (
                          <div className="rounded-md border border-border bg-muted-bg/30 p-4 text-center text-[12px] text-muted">
                            本地 {selectedTemplate.key}.j2 文件不存在，当前仅使用数据库版本 v
                            {syncQuery.data.db_version ?? syncQuery.data.version}
                          </div>
                        ) : (
                          <DiffViewer
                            segments={fileDiffSegments}
                            leftLabel={`数据库生效版本 v${
                              syncQuery.data.db_version ?? syncQuery.data.version
                            }`}
                            rightLabel={`本地文件 ${selectedTemplate.key}.j2`}
                            defaultMode="split"
                            maxHeight="30rem"
                          />
                        )}
                        <p className="text-[11px] leading-relaxed text-muted">
                          渲染时始终以数据库版本为准。若直接修改了 .j2 文件，需要在此查看差异后显式同步到数据库；显式同步会生成新版本并将模板交还系统管理（清除用户修改标记），系统自动同步不会覆盖用户修改。
                        </p>
                      </>
                    )}
                  </CardContent>
                </Card>
              )}

              {tab === "history" && (
                <Card className="mt-3">
                  <CardContent className="space-y-3">
                    {versionsQuery.isPending ? (
                      <div className="flex justify-center py-12">
                        <Spinner />
                      </div>
                    ) : versionsQuery.isError ? (
                      <ErrorState
                        message={
                          ((versionsQuery.error as ApiError) ??
                            new Error("加载历史版本失败")).message
                        }
                      />
                    ) : versions.length === 0 ? (
                      <EmptyState
                        title="暂无历史版本"
                        hint="保存、同步或回滚后会生成版本记录"
                      />
                    ) : (
                      <div className="grid gap-4 lg:grid-cols-2">
                        <div className="space-y-2">
                          <div className="flex items-center gap-1.5 text-[12px] font-semibold">
                            <History size={13} />
                            版本历史（共 {versions.length} 条，永不覆盖）
                          </div>
                          <div className="max-h-[30rem] space-y-1.5 overflow-y-auto pr-1">
                            {versions.map((version, index) => (
                              <VersionRow
                                key={`${version.version}-${version.created_at}-${index}`}
                                version={version}
                                active={viewVersion === version.version}
                                restoring={restoreMutation.isPending}
                                onView={() => setViewVersion(version.version)}
                                onRestore={() => setRestoreTarget(version.version)}
                              />
                            ))}
                          </div>
                        </div>

                        <div className="space-y-3">
                          <div>
                            <div className="mb-1 flex items-center gap-1.5 text-[12px] font-semibold">
                              <FileText size={13} />
                              版本内容 {viewVersion ? `v${viewVersion}` : ""}
                            </div>
                            <pre className="max-h-56 overflow-auto rounded-md border border-border bg-muted-bg/30 p-2.5 font-mono text-[11px] leading-relaxed whitespace-pre-wrap">
                              {viewingVersionContent || "（无内容）"}
                            </pre>
                          </div>

                          <div className="space-y-2 rounded-md border border-border p-2.5">
                            <div className="flex items-center gap-1.5 text-[12px] font-semibold">
                              <GitCompareArrows size={13} />
                              两个版本之间的 Diff
                            </div>
                            <div className="flex flex-wrap items-center gap-2 text-[11px]">
                              <label className="flex items-center gap-1">
                                基准
                                <Select
                                  className="h-7 w-24 text-[11px]"
                                  aria-label="基准版本"
                                  value={compareFrom ?? ""}
                                  onChange={(event) =>
                                    setCompareFrom(Number(event.target.value))
                                  }
                                >
                                  {uniqueVersions.map((item) => (
                                    <option key={item.version} value={item.version}>
                                      v{item.version}
                                    </option>
                                  ))}
                                </Select>
                              </label>
                              <span className="text-muted">→</span>
                              <label className="flex items-center gap-1">
                                对比
                                <Select
                                  className="h-7 w-24 text-[11px]"
                                  aria-label="对比版本"
                                  value={compareTo ?? ""}
                                  onChange={(event) =>
                                    setCompareTo(Number(event.target.value))
                                  }
                                >
                                  {uniqueVersions.map((item) => (
                                    <option key={item.version} value={item.version}>
                                      v{item.version}
                                    </option>
                                  ))}
                                </Select>
                              </label>
                            </div>
                            <DiffViewer
                              segments={versionDiffSegments}
                              leftLabel={`版本 v${compareFrom ?? "-"}`}
                              rightLabel={`版本 v${compareTo ?? "-"}`}
                              defaultMode="inline"
                              maxHeight="22rem"
                            />
                          </div>
                        </div>
                      </div>
                    )}
                  </CardContent>
                </Card>
              )}

              {tab === "variables" && (
                <Card className="mt-3">
                  <CardContent className="space-y-4">
                    <div>
                      <div className="mb-2 flex items-center gap-1.5 text-[12px] font-semibold">
                        <Braces size={13} />
                        模板变量
                        <Badge tone="muted">{variables.length}</Badge>
                      </div>
                      {variables.length === 0 ? (
                        <div className="text-[12px] text-muted">
                          当前模板未声明 Jinja2 变量（或内容尚未通过语法解析）。
                        </div>
                      ) : (
                        <div className="flex flex-wrap gap-1.5">
                          {variables.map((name) => (
                            <button
                              key={name}
                              type="button"
                              onClick={() => handleCopyVariable(name)}
                              title="点击复制变量占位符"
                              className="inline-flex cursor-pointer items-center rounded-md border border-border bg-muted-bg/40 px-2 py-1 font-mono text-[11px] transition-colors hover:border-primary/40 hover:text-primary"
                            >
                              {`{{ ${name} }}`}
                            </button>
                          ))}
                        </div>
                      )}
                      <p className="mt-1.5 text-[11px] text-muted">
                        变量由后端基于 Jinja2 AST 静态提取；
                        {validation
                          ? "当前展示草稿校验结果。"
                          : "当前展示生效版本变量，编辑后点击「语法校验」可刷新草稿变量。"}
                      </p>
                    </div>

                    <div>
                      <div className="mb-2 flex items-center gap-1.5 text-[12px] font-semibold">
                        <Layers size={13} />
                        调用阶段
                        <Badge tone="muted">{stages.length}</Badge>
                      </div>
                      {stages.length === 0 ? (
                        <div className="rounded-md border border-border bg-muted-bg/30 p-3 text-[12px] text-muted">
                          当前未检测到调用（确定性阶段或历史模板）。
                        </div>
                      ) : (
                        <div className="grid gap-2 sm:grid-cols-2">
                          {stages.map((stage, index) => (
                            <div
                              key={`${stage.stage}-${index}`}
                              className="rounded-md border border-border p-2.5"
                            >
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="text-[12px] font-medium">
                                  {stage.label}
                                </span>
                                <Badge tone={stage.kind === "service" ? "info" : "primary"}>
                                  {stage.kind === "service" ? "服务调用" : "管线阶段"}
                                </Badge>
                              </div>
                              <div className="mt-1 font-mono text-[10.5px] text-muted">
                                {stage.stage}
                                {stage.detail ? ` · ${stage.detail}` : ""}
                              </div>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  </CardContent>
                </Card>
              )}
            </>
          )}
        </main>
      </div>

      <ConfirmDialog
        open={confirmSyncOpen}
        onClose={() => setConfirmSyncOpen(false)}
        onConfirm={() => syncMutation.mutate()}
        title="同步本地文件到数据库"
        message={`将用本地 ${selectedKey}.j2 覆盖数据库当前版本并生成新版本；模板将交还系统管理（清除用户修改标记）。历史版本仍会保留。`}
        confirmLabel="确认同步"
      />

      <ConfirmDialog
        open={restoreTarget !== null}
        onClose={() => setRestoreTarget(null)}
        onConfirm={() => {
          if (restoreTarget !== null) restoreMutation.mutate(restoreTarget);
        }}
        title={`回滚到 v${restoreTarget ?? ""}`}
        message="将基于该历史版本内容生成一个新版本（不会删除或覆盖任何历史版本），并标记为用户修改，系统自动同步不会覆盖它。"
        confirmLabel="确认回滚"
      />
    </div>
  );
}

function VersionRow({
  version,
  active,
  restoring,
  onView,
  onRestore,
}: {
  version: PromptVersionInfo;
  active: boolean;
  restoring: boolean;
  onView: () => void;
  onRestore: () => void;
}) {
  return (
    <div
      className={cn(
        "rounded-md border p-2.5 text-[12px] transition-colors",
        active ? "border-primary/50 bg-primary/[0.03]" : "border-border",
      )}
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          onClick={onView}
          className="cursor-pointer font-semibold text-primary hover:underline"
        >
          v{version.version}
        </button>
        <Badge tone={versionSourceTone(version.source)}>
          {SOURCE_LABELS[version.source] ?? version.source}
        </Badge>
        {version.is_current && <Badge tone="success">当前生效</Badge>}
        <span className="ml-auto text-[10.5px] text-muted">
          {formatTime(version.created_at)}
        </span>
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-muted">
        <span className="font-mono">hash {shortHash(version.content_hash)}</span>
        <span>{version.chars} 字符</span>
        {version.note && <span>备注：{version.note}</span>}
      </div>
      <div className="mt-1.5 flex gap-1.5">
        <Button
          size="sm"
          variant="ghost"
          className="h-6 px-2 text-[11px]"
          onClick={onView}
        >
          查看内容
        </Button>
        <Button
          size="sm"
          variant="outline"
          className="h-6 px-2 text-[11px]"
          onClick={onRestore}
          disabled={version.is_current || restoring}
        >
          <RotateCcw size={11} /> 回滚到此版本
        </Button>
      </div>
    </div>
  );
}
