import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Eye, EyeOff, RotateCcw } from "lucide-react";
import { useEffect, useState } from "react";

import { MarkdownPreview } from "@/components/markdown/MarkdownPreview";
import {
  Badge,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  Spinner,
} from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { api, ApiError } from "@/lib/api";
import type {
  ContentRole,
  MaterialFilterStrategy,
  MarkdownSection,
  SourceSectionsResponse,
} from "@/lib/types";

const ROLE_LABELS: Record<ContentRole, string> = {
  PROJECT_OVERVIEW: "项目介绍",
  FEATURE: "功能",
  ARCHITECTURE: "技术架构",
  PERFORMANCE: "性能数据",
  INSTALLATION: "安装说明",
  DEMO: "演示",
  SCREENSHOT: "界面截图",
  DOCUMENTATION: "文档",
  COMMUNITY: "社区",
  SPONSOR: "赞助",
  PROMOTION: "商业推广",
  BADGE: "状态徽章",
  AUTHOR_NOTICE: "作者声明",
  UNKNOWN: "未识别",
};

const ROLE_TONES: Record<ContentRole, "muted" | "primary" | "success" | "danger" | "warning" | "info"> = {
  PROJECT_OVERVIEW: "primary",
  FEATURE: "success",
  ARCHITECTURE: "info",
  PERFORMANCE: "info",
  INSTALLATION: "muted",
  DEMO: "info",
  SCREENSHOT: "info",
  DOCUMENTATION: "muted",
  COMMUNITY: "warning",
  SPONSOR: "danger",
  PROMOTION: "danger",
  BADGE: "muted",
  AUTHOR_NOTICE: "muted",
  UNKNOWN: "muted",
};

const STRATEGY_LABELS: Record<MaterialFilterStrategy, string> = {
  auto: "自动（按文章主题）",
  technical: "技术解读（排除赞助推广）",
  business: "商业模式 / 赞助生态（包含）",
  include_all: "包含全部内容",
};

type Tab = "sections" | "excluded" | "images" | "raw";

function SectionRow({
  section,
  expanded,
  onToggleExpand,
  onToggleInclude,
  onChangeRole,
  busy,
}: {
  section: MarkdownSection;
  expanded: boolean;
  onToggleExpand: () => void;
  onToggleInclude: () => void;
  onChangeRole: (role: ContentRole) => void;
  busy: boolean;
}) {
  const role = section.content_role;
  return (
    <li className="rounded-md border border-border">
      <div className="flex flex-wrap items-center gap-2 px-2.5 py-2">
        <button
          type="button"
          className="min-w-0 flex-1 cursor-pointer text-left"
          onClick={onToggleExpand}
          title="展开章节正文"
        >
          <span className="mr-1.5 text-[10px] text-muted">H{section.heading_level || "-"}</span>
          <span className="text-[12px] font-medium">
            {section.heading || "(无标题开头)"}
          </span>
          <span className="ml-2 text-[10px] text-muted">
            行 {section.start_line}-{section.end_line}
            {section.parent_section ? ` · 父章节 ${section.parent_section}` : ""}
          </span>
        </button>
        <Badge tone={ROLE_TONES[role] ?? "muted"}>{ROLE_LABELS[role] ?? role}</Badge>
        <select
          aria-label="调整章节分类"
          className="h-7 rounded-md border border-border bg-white px-1.5 text-[11px] text-foreground disabled:opacity-50"
          value={role}
          disabled={busy}
          onChange={(event) => onChangeRole(event.target.value as ContentRole)}
        >
          {Object.entries(ROLE_LABELS).map(([value, label]) => (
            <option key={value} value={value}>{label}</option>
          ))}
        </select>
        <Button
          variant={section.excluded ? "outline" : "ghost"}
          size="sm"
          disabled={busy}
          onClick={onToggleInclude}
          title={section.excluded ? "恢复纳入写作素材" : "从写作素材中排除"}
        >
          {section.excluded ? <Eye size={12} /> : <EyeOff size={12} />}
          {section.excluded ? "恢复" : "排除"}
        </Button>
      </div>
      {section.excluded && (
        <div className="border-t border-border bg-danger-bg/40 px-2.5 py-1.5 text-[11px] text-danger">
          {section.exclusion_reason}
        </div>
      )}
      {expanded && (
        <div className="max-h-64 overflow-y-auto border-t border-border px-2.5 py-2">
          <MarkdownPreview content={section.raw_content || "（空章节）"} />
          <div className="mt-2 text-[10px] text-muted">
            图片 {section.images.length} 张 · 链接 {section.links.length} 个
          </div>
        </div>
      )}
    </li>
  );
}

export function SourceSectionsPanel({
  sourceId,
  markdownContent,
  onPreferencesChanged,
}: {
  sourceId: string;
  markdownContent: string;
  onPreferencesChanged?: () => void;
}) {
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<Tab>("sections");
  const [strategy, setStrategy] = useState<MaterialFilterStrategy>("auto");
  const [expanded, setExpanded] = useState<string | null>(null);
  const sections = useQuery({
    queryKey: ["source-sections", sourceId],
    queryFn: () => api.getSourceSections(sourceId),
    retry: false,
  });
  const data: SourceSectionsResponse | undefined = sections.data;

  useEffect(() => {
    if (data?.material_filter?.strategy) setStrategy(data.material_filter.strategy);
  }, [data?.material_filter?.strategy]);

  const mutation = useMutation({
    mutationFn: (body: { strategy?: MaterialFilterStrategy; overrides?: Array<{ section_key: string; included?: boolean; role?: ContentRole }> }) =>
      api.updateSourceSections(sourceId, body),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["source-sections", sourceId] });
      void queryClient.invalidateQueries({ queryKey: ["source", sourceId] });
      onPreferencesChanged?.();
    },
  });

  if (sections.isPending) return <Spinner />;
  if (sections.isError || !data) {
    return <div className="text-xs text-danger">{(sections.error as ApiError)?.message ?? "章节解析失败"}</div>;
  }

  const view = data.material_view;
  const allSections = data.markdown_sections;
  if (!allSections.length) {
    return <EmptyState title="该素材没有可识别的 README 章节" hint="手动素材与非 GitHub 来源无需内容分类" />;
  }

  const currentOverrides = data.material_filter.overrides ?? [];
  const overrideFor = (section: MarkdownSection) =>
    currentOverrides.find((item) => item.section_key === section.key);
  const excludedByView = new Set((view.excluded_content ?? []).map((item) => item.key));

  const updateSection = (section: MarkdownSection, patch: { included?: boolean; role?: ContentRole }) => {
    const existing = overrideFor(section) ?? { section_key: section.key };
    const overrides = [
      ...currentOverrides.filter((item) => item.section_key !== section.key),
      { ...existing, ...patch },
    ];
    mutation.mutate({ overrides });
  };

  const tabs: Array<{ key: Tab; label: string }> = [
    { key: "sections", label: `章节分类（${allSections.length}）` },
    { key: "excluded", label: `被排除内容（${view.excluded_content?.length ?? 0}）` },
    { key: "images", label: `过滤图片（${view.excluded_images?.length ?? 0}）` },
    { key: "raw", label: "原始 README" },
  ];

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle>README 内容分类与素材过滤</CardTitle>
          <div className="flex items-center gap-1.5">
            <select
              aria-label="过滤策略"
              className="h-7 rounded-md border border-border bg-white px-2 text-[11px]"
              value={strategy}
              onChange={(event) => setStrategy(event.target.value as MaterialFilterStrategy)}
            >
              {Object.entries(STRATEGY_LABELS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
            <Button
              size="sm"
              disabled={mutation.isPending || strategy === data.material_filter.strategy}
              onClick={() => mutation.mutate({ strategy })}
            >
              应用策略
            </Button>
          </div>
        </div>
      </CardHeader>
      <CardContent>
        <div className="mb-2 flex flex-wrap items-center gap-2 text-[11px] text-muted">
          <Badge tone="info">生效策略：{STRATEGY_LABELS[view.strategy] ?? view.strategy}</Badge>
          <span>纳入章节 {view.included_sections?.length ?? 0}</span>
          <span>排除章节 {view.excluded_content?.length ?? 0}</span>
          <span>可用图片 {view.available_images?.length ?? 0}</span>
          <span>过滤图片 {view.excluded_images?.length ?? 0}</span>
        </div>
        {mutation.isError && (
          <div className="mb-2 text-[11px] text-danger">
            {(mutation.error as ApiError)?.message ?? "保存失败"}
          </div>
        )}

        <div className="mb-3 flex gap-1 border-b border-border pb-1">
          {tabs.map((item) => (
            <button
              key={item.key}
              type="button"
              onClick={() => setTab(item.key)}
              className={`cursor-pointer rounded-md px-2 py-1 text-[11px] ${
                tab === item.key ? "bg-primary text-primary-fg" : "text-muted hover:bg-muted-bg"
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>

        {tab === "sections" && (
          <ul className="max-h-[420px] space-y-1.5 overflow-y-auto">
            {allSections.map((section) => {
              const excluded = excludedByView.has(section.key) || Boolean(overrideFor(section)?.included === false);
              const display: MarkdownSection = section.excluded === excluded
                ? section
                : { ...section, excluded };
              return (
                <SectionRow
                  key={section.key}
                  section={display}
                  expanded={expanded === section.key}
                  busy={mutation.isPending}
                  onToggleExpand={() => setExpanded(expanded === section.key ? null : section.key)}
                  onToggleInclude={() => updateSection(section, { included: excluded })}
                  onChangeRole={(role) => updateSection(section, { role })}
                />
              );
            })}
          </ul>
        )}

        {tab === "excluded" && (
          <div className="max-h-[420px] space-y-2 overflow-y-auto">
            {(view.excluded_content ?? []).length === 0 ? (
              <div className="text-xs text-muted">当前策略下没有排除的章节。</div>
            ) : (
              (view.excluded_content ?? []).map((item) => (
                <div key={item.key} className="rounded-md border border-danger/30 p-2.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-[12px] font-medium">{item.heading || "(无标题)"}</span>
                    <Badge tone="danger">{ROLE_LABELS[item.role] ?? item.role}</Badge>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={mutation.isPending}
                      onClick={() => {
                        const section = allSections.find((s) => s.key === item.key);
                        if (section) updateSection(section, { included: true });
                      }}
                    >
                      <RotateCcw size={12} /> 恢复纳入
                    </Button>
                  </div>
                  <div className="mt-1 text-[11px] text-danger">{item.reason}</div>
                  {item.preview && (
                    <div className="mt-1 max-h-24 overflow-y-auto whitespace-pre-wrap text-[11px] text-muted">
                      {item.preview}
                    </div>
                  )}
                  {(item.link_urls?.length ?? 0) > 0 && (
                    <div className="mt-1 truncate text-[10px] text-muted" title={item.link_urls.join("\n")}>
                      推广链接：{item.link_urls.join("、")}
                    </div>
                  )}
                </div>
              ))
            )}
          </div>
        )}

        {tab === "images" && (
          <div className="grid gap-3 md:grid-cols-2">
            <div>
              <div className="mb-1 text-[12px] font-medium text-success">
                可用图片（{view.available_images?.length ?? 0}）
              </div>
              <ul className="max-h-80 space-y-1 overflow-y-auto text-[11px] text-muted">
                {(view.available_images ?? []).map((img, index) => (
                  <li key={`${img.url}-${index}`} className="truncate" title={img.url}>
                    {img.alt || "来源图片"} · {img.source_path || img.section || ""}
                  </li>
                ))}
                {!view.available_images?.length && <li>无可用图片</li>}
              </ul>
            </div>
            <div>
              <div className="mb-1 text-[12px] font-medium text-danger">
                已过滤图片（{view.excluded_images?.length ?? 0}）
              </div>
              <ul className="max-h-80 space-y-1 overflow-y-auto text-[11px]">
                {(view.excluded_images ?? []).map((img, index) => (
                  <li key={`${img.url}-${index}`} className="rounded border border-border p-1.5">
                    <div className="truncate text-muted" title={img.url}>{img.alt || img.url}</div>
                    <div className="text-danger">{img.reason}</div>
                  </li>
                ))}
                {!view.excluded_images?.length && <li className="text-muted">无过滤图片</li>}
              </ul>
            </div>
          </div>
        )}

        {tab === "raw" && (
          <div className="max-h-[420px] overflow-y-auto rounded-md border border-border p-3">
            <MarkdownPreview content={markdownContent} />
          </div>
        )}
      </CardContent>
    </Card>
  );
}
