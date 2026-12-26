import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  Copy,
  Palette,
  Plus,
  RotateCcw,
  Save,
  Star,
  Trash2,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { RenderDocumentFrame } from "@/components/markdown/ArticleRendererPreview";
import { Badge, ErrorState, Spinner } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Checkbox, Input, Select } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import { hashRenderText, useDebouncedValue } from "@/lib/render";
import type {
  RenderThemeDetail,
  ThemeTokenSpec,
  ThemeTokens,
} from "@/lib/types";

const SAMPLE_MARKDOWN = `## 一、为什么要自定义排版

排版不是装饰，而是阅读节奏的一部分。合适的字号、行距和留白，能让长文更容易读完。

> 好的主题应该服务于内容，而不是抢走注意力。

### 1. 代码块

\`\`\`python
def render(theme: str) -> str:
    return f"theme={theme}"
\`\`\`

### 2. 列表与提示块

- 正文字号、行高、段落间距可调
- 引用、代码、提示块颜色独立
- 所有参数经过类型与范围校验

:::callout type="important"
提示块会使用主题里的 callout 背景、边框和标题颜色。
:::

| 参数 | 作用 |
| --- | --- |
| 内容宽度 | 控制版心 |
| 标题装饰 | 色条 / 下划线 / 无装饰 |
`;

const PLATFORM_OPTIONS = [
  { value: "wechat", label: "微信公众号" },
  { value: "x", label: "X / Twitter" },
  { value: "wordpress", label: "WordPress" },
  { value: "local_markdown", label: "本地 Markdown" },
  { value: "generic", label: "通用" },
];
const ARTICLE_TYPES = [
  { value: "project_recommendation", label: "技术项目推荐" },
  { value: "tutorial", label: "技术教程" },
  { value: "deep_analysis", label: "技术深度分析" },
  { value: "hot_take", label: "行业热点解读" },
  { value: "opinion_commentary", label: "个人观点评论" },
  { value: "product_experience", label: "产品体验分享" },
  { value: "technical_explainer", label: "技术原理解释" },
  { value: "product_comparison", label: "产品/竞品对比" },
];
const WEIGHT_OPTIONS = [400, 500, 600, 700, 800, 900];

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return String(error);
}

function TokenEditor({
  spec,
  value,
  disabled,
  onChange,
}: {
  spec: ThemeTokenSpec;
  value: string;
  disabled?: boolean;
  onChange: (next: string) => void;
}) {
  const label = (
    <span className="mb-1 block text-[11px] text-slate-500">{spec.label}</span>
  );
  if (spec.type === "color") {
    const isTransparent = value === "transparent";
    const pickerValue = /^#[0-9a-fA-F]{6}$/.test(value)
      ? value
      : /^#[0-9a-fA-F]{3}$/.test(value)
        ? `#${value[1]}${value[1]}${value[2]}${value[2]}${value[3]}${value[3]}`
        : "#ffffff";
    return (
      <label className="block">
        {label}
        <div className="flex items-center gap-1.5">
          <input
            type="color"
            aria-label={`${spec.label}-取色`}
            disabled={disabled || isTransparent}
            value={pickerValue}
            onChange={(e) => onChange(e.target.value)}
            className="h-8 w-8 shrink-0 cursor-pointer rounded border border-border bg-white p-0.5 disabled:cursor-not-allowed disabled:opacity-40"
          />
          <Input
            aria-label={spec.label}
            disabled={disabled}
            value={value}
            onChange={(e) => onChange(e.target.value)}
            placeholder="#1f2937"
            className="font-mono"
          />
        </div>
        {spec.allow_transparent && (
          <label className="mt-1 flex items-center gap-1.5 text-[11px] text-muted">
            <Checkbox
              aria-label={`${spec.label}-透明`}
              disabled={disabled}
              checked={isTransparent}
              onChange={(e) => onChange(e.target.checked ? "transparent" : "#ffffff")}
            />
            透明背景
          </label>
        )}
      </label>
    );
  }
  if (spec.type === "size") {
    const min = spec.min ?? 0;
    const max = spec.max ?? 100;
    const step = spec.step ?? 1;
    const numeric = Number.parseFloat(value);
    const safeNumber = Number.isFinite(numeric) ? numeric : min;
    return (
      <label className="block">
        {label}
        <div className="flex items-center gap-2">
          <input
            type="range"
            aria-label={`${spec.label}-滑块`}
            disabled={disabled}
            min={min}
            max={max}
            step={step}
            value={Math.min(max, Math.max(min, safeNumber))}
            onChange={(e) => onChange(`${e.target.value}px`)}
            className="h-1.5 flex-1 accent-emerald-600"
          />
          <Input
            aria-label={spec.label}
            disabled={disabled}
            value={value}
            onChange={(e) => onChange(e.target.value)}
            className="!w-20 font-mono"
          />
        </div>
        <span className="mt-0.5 block text-[10px] text-muted">
          范围 {min}–{max}px
        </span>
      </label>
    );
  }
  if (spec.type === "number") {
    const min = spec.min ?? 0;
    const max = spec.max ?? 10;
    const step = spec.step ?? 0.05;
    const numeric = Number.parseFloat(value);
    const safeNumber = Number.isFinite(numeric) ? numeric : min;
    return (
      <label className="block">
        {label}
        <div className="flex items-center gap-2">
          <input
            type="range"
            aria-label={`${spec.label}-滑块`}
            disabled={disabled}
            min={min}
            max={max}
            step={step}
            value={Math.min(max, Math.max(min, safeNumber))}
            onChange={(e) => onChange(e.target.value)}
            className="h-1.5 flex-1 accent-emerald-600"
          />
          <Input
            aria-label={spec.label}
            disabled={disabled}
            value={value}
            onChange={(e) => onChange(e.target.value)}
            className="!w-20 font-mono"
          />
        </div>
        <span className="mt-0.5 block text-[10px] text-muted">
          范围 {min}–{max}
        </span>
      </label>
    );
  }
  if (spec.type === "weight") {
    return (
      <label className="block">
        {label}
        <Select
          aria-label={spec.label}
          disabled={disabled}
          value={value}
          onChange={(e) => onChange(e.target.value)}
        >
          {WEIGHT_OPTIONS.map((weight) => (
            <option key={weight} value={String(weight)}>
              {weight}
            </option>
          ))}
        </Select>
      </label>
    );
  }
  if (spec.type === "text") {
    return (
      <label className="block">
        {label}
        <Input
          aria-label={spec.label}
          disabled={disabled}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={spec.default || "留空则不自动插入"}
          maxLength={spec.max_len ?? 120}
        />
      </label>
    );
  }
  if (spec.type === "enum") {
    return (
      <label className="block">
        {label}
        <Select
          aria-label={spec.label}
          disabled={disabled}
          value={value}
          onChange={(e) => onChange(e.target.value)}
        >
          {(spec.options ?? []).map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </Select>
      </label>
    );
  }
  if (spec.type === "font") {
    const presets = spec.presets ?? [];
    const matched = presets.find(
      (preset) => preset.value === value || preset.key === value,
    );
    const selectValue = matched?.key ?? "__custom";
    return (
      <label className="block sm:col-span-2">
        {label}
        <Select
          aria-label={spec.label}
          disabled={disabled}
          value={selectValue}
          onChange={(e) => {
            if (e.target.value === "__custom") onChange(value || "sans-serif");
            else onChange(e.target.value);
          }}
        >
          {presets.map((preset) => (
            <option key={preset.key} value={preset.key}>
              {preset.label}
            </option>
          ))}
          <option value="__custom">自定义安全字体栈</option>
        </Select>
        {selectValue === "__custom" && (
          <Input
            aria-label="自定义字体栈"
            disabled={disabled}
            value={value}
            onChange={(e) => onChange(e.target.value)}
            placeholder="'PingFang SC', 'Microsoft YaHei', sans-serif"
            className="mt-1 font-mono"
          />
        )}
        <span className="mt-0.5 block text-[10px] text-muted">
          只允许预设或安全字体栈（必须以 sans-serif/serif/monospace 结尾，禁止
          url()/expression/分号/花括号）
        </span>
      </label>
    );
  }
  return (
    <label className="block">
      {label}
      <Input
        aria-label={spec.label}
        disabled={disabled}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  );
}

export function ThemeStudioPanel() {
  const queryClient = useQueryClient();
  const [selectedKey, setSelectedKey] = useState("default");
  const [draftLabel, setDraftLabel] = useState("");
  const [draftDescription, setDraftDescription] = useState("");
  const [draftTokens, setDraftTokens] = useState<ThemeTokens>({});
  const [message, setMessage] = useState<string | null>(null);
  const [scope, setScope] = useState<"global" | "platform" | "article_type" | "article">(
    "platform",
  );
  const [scopeTarget, setScopeTarget] = useState("wechat");
  const [scopeTheme, setScopeTheme] = useState("");
  const [showAdvanced, setShowAdvanced] = useState(false);

  const themesQuery = useQuery({
    queryKey: ["themes"],
    queryFn: api.getThemes,
    staleTime: 30_000,
    retry: false,
  });

  const data = themesQuery.data;
  const themes = data?.themes ?? [];
  const selected: RenderThemeDetail | undefined =
    themes.find((item) => item.key === selectedKey) ?? themes[0];
  const isBuiltin = selected?.builtin !== false;
  const canEdit = Boolean(selected) && !isBuiltin;

  useEffect(() => {
    if (!selected) return;
    setDraftLabel(selected.label);
    setDraftDescription(selected.description ?? "");
    setDraftTokens(selected.tokens ?? {});
  }, [selected?.key, selected?.updated_at]); // eslint-disable-line react-hooks/exhaustive-deps

  const debouncedTokens = useDebouncedValue(draftTokens, 250);
  const previewKey = useMemo(
    () => [
      "themes",
      "preview",
      selected?.key ?? "none",
      selected?.updated_at ?? "",
      hashRenderText(JSON.stringify(debouncedTokens)),
      isBuiltin ? "builtin" : "custom",
    ],
    [selected?.key, selected?.updated_at, debouncedTokens, isBuiltin],
  );

  const preview = useQuery({
    queryKey: previewKey,
    queryFn: ({ signal }) =>
      api.previewThemeDraft(
        {
          markdown: SAMPLE_MARKDOWN,
          title: "排版主题实时预览",
          platform: "wechat",
          ...(isBuiltin
            ? { theme: selected?.key ?? "default" }
            : {
                theme_key: selected?.key,
                base_theme: selected?.base_theme,
                label: draftLabel || "草稿预览",
                tokens: debouncedTokens,
              }),
        },
        { signal },
      ),
    enabled: Boolean(selected),
    retry: false,
    staleTime: 30_000,
  });

  const invalidateAll = () => {
    queryClient.invalidateQueries({ queryKey: ["themes"] });
    queryClient.invalidateQueries({ queryKey: ["branding"] });
    queryClient.invalidateQueries({ queryKey: ["render", "catalog"] });
    queryClient.invalidateQueries({ queryKey: ["render", "preview"] });
    queryClient.invalidateQueries({ queryKey: ["publish", "preview"] });
  };

  const fail = (error: unknown) => {
    setMessage(`操作失败：${errorMessage(error)}`);
  };

  const duplicateMutation = useMutation({
    mutationFn: ({ key, label }: { key: string; label?: string }) =>
      api.duplicateTheme(key, label ? { label } : {}),
    onSuccess: (created) => {
      setMessage(`已基于内置/现有主题创建副本：${created.label}`);
      setSelectedKey(created.key);
      invalidateAll();
    },
    onError: fail,
  });

  const createBlankMutation = useMutation({
    mutationFn: () =>
      api.createTheme({
        label: draftLabel.trim() || "我的自定义主题",
        description: draftDescription,
        base_theme: selected?.builtin ? selected.key : selected?.base_theme || "default",
        tokens: draftTokens,
      }),
    onSuccess: (created) => {
      setMessage(`已保存自定义主题：${created.label}`);
      setSelectedKey(created.key);
      invalidateAll();
    },
    onError: fail,
  });

  const saveMutation = useMutation({
    mutationFn: () => {
      if (!selected) throw new Error("未选择主题");
      return api.updateTheme(selected.key, {
        label: draftLabel,
        description: draftDescription,
        tokens: draftTokens,
      });
    },
    onSuccess: (updated) => {
      setMessage(`已保存主题：${updated.label}`);
      invalidateAll();
    },
    onError: fail,
  });

  const renameMutation = useMutation({
    mutationFn: () => {
      if (!selected) throw new Error("未选择主题");
      return api.updateTheme(selected.key, { label: draftLabel });
    },
    onSuccess: (updated) => {
      setMessage(`已重命名为：${updated.label}`);
      invalidateAll();
    },
    onError: fail,
  });

  const deleteMutation = useMutation({
    mutationFn: (key: string) => api.deleteTheme(key),
    onSuccess: (result) => {
      setMessage(
        `已删除自定义主题 ${result.deleted}，已引用该主题的作用域回退为：${result.fallback_theme}`,
      );
      setSelectedKey("default");
      invalidateAll();
    },
    onError: fail,
  });

  const restoreMutation = useMutation({
    mutationFn: (key: string) => api.restoreTheme(key),
    onSuccess: (restored) => {
      setMessage(
        restored.builtin_protected
          ? `内置主题 ${restored.label} 保持原始样式（不可覆盖）`
          : `已将主题 ${restored.label} 恢复为其基础内置主题样式`,
      );
      invalidateAll();
    },
    onError: fail,
  });

  const defaultMutation = useMutation({
    mutationFn: (key: string) => api.setDefaultTheme(key),
    onSuccess: (result) => {
      setMessage(`已将 ${result.theme.label} 设为全局默认主题`);
      invalidateAll();
    },
    onError: fail,
  });

  const scopeMutation = useMutation({
    mutationFn: () =>
      api.setThemeScope({
        scope,
        target: scope === "global" ? null : scopeTarget.trim(),
        theme: scopeTheme || null,
      }),
    onSuccess: (result) => {
      setMessage(
        result.theme
          ? `已设置 ${result.scope}${result.target ? `:${result.target}` : ""} 专属主题`
          : `已清除 ${result.scope}${result.target ? `:${result.target}` : ""} 专属主题（跟随上层）`,
      );
      invalidateAll();
    },
    onError: fail,
  });

  const spec = data?.spec;
  const groups = spec?.groups ?? [];
  const tokensByGroup = useMemo(() => {
    const map = new Map<string, ThemeTokenSpec[]>();
    for (const token of spec?.tokens ?? []) {
      if (token.advanced && !showAdvanced) continue;
      const list = map.get(token.group) ?? [];
      list.push(token);
      map.set(token.group, list);
    }
    return map;
  }, [spec, showAdvanced]);

  const assignments = data?.assignments;
  const themeLabel = (key: string) =>
    themes.find((item) => item.key === key)?.label ?? key;

  const onCreateFromBuiltin = (theme: RenderThemeDetail) => {
    duplicateMutation.mutate({ key: theme.key, label: `${theme.label} 副本` });
  };

  const updateToken = (key: string, value: string) => {
    setDraftTokens((prev) => ({ ...prev, [key]: value }));
  };

  if (themesQuery.isPending) {
    return (
      <div className="flex items-center gap-2 py-6 text-xs text-muted">
        <Spinner /> 正在加载主题目录…
      </div>
    );
  }
  if (themesQuery.isError) {
    return (
      <ErrorState
        message={`主题目录加载失败：${errorMessage(themesQuery.error)}`}
      />
    );
  }

  return (
    <div className="space-y-4" data-testid="theme-studio">
      {message && (
        <div
          data-testid="theme-studio-message"
          className="rounded-md border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-[11px] text-emerald-800"
        >
          {message}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <Button
          size="sm"
          variant="outline"
          onClick={() =>
            duplicateMutation.mutate({
              key: selected?.key ?? "default",
              label: `${draftLabel || selected?.label || "默认"} 副本`,
            })
          }
          disabled={!selected || duplicateMutation.isPending}
        >
          <Copy size={13} /> 复制当前主题
        </Button>
        <Button
          size="sm"
          variant="outline"
          onClick={() => createBlankMutation.mutate()}
          disabled={createBlankMutation.isPending}
        >
          <Plus size={13} /> 另存为新主题
        </Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => defaultMutation.mutate("default")}
          disabled={defaultMutation.isPending}
        >
          <RotateCcw size={13} /> 恢复为内置默认主题
        </Button>
      </div>

      <div className="grid gap-3 lg:grid-cols-[16rem_1fr]">
        <div className="space-y-2">
          <div className="rounded-lg border border-border bg-white p-2">
            <div className="mb-1.5 flex items-center gap-1.5 text-[11px] font-semibold text-slate-600">
              <Palette size={12} /> 内置主题（不可修改）
            </div>
            <div className="flex flex-wrap gap-1.5" role="list" aria-label="内置主题">
              {themes
                .filter((item) => item.builtin !== false)
                .map((item) => {
                  const active = selected?.key === item.key;
                  const isDefault = assignments?.default_theme === item.key;
                  return (
                    <div key={item.key} className="flex items-center gap-0.5">
                      <Button
                        size="sm"
                        variant={active ? "default" : "outline"}
                        data-testid={`theme-option-${item.key}`}
                        onClick={() => {
                          setSelectedKey(item.key);
                          setMessage(null);
                        }}
                      >
                        {item.label}
                        {isDefault && <Star size={10} />}
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        title={`基于「${item.label}」创建副本`}
                        aria-label={`基于${item.label}创建副本`}
                        data-testid={`theme-duplicate-${item.key}`}
                        onClick={() => onCreateFromBuiltin(item)}
                        disabled={duplicateMutation.isPending}
                      >
                        <Copy size={11} />
                      </Button>
                    </div>
                  );
                })}
            </div>
          </div>

          <div className="rounded-lg border border-border bg-white p-2">
            <div className="mb-1.5 text-[11px] font-semibold text-slate-600">
              我的自定义主题
            </div>
            {themes.some((item) => item.builtin === false) ? (
              <ul className="space-y-1" role="list" aria-label="自定义主题">
                {themes
                  .filter((item) => item.builtin === false)
                  .map((item) => {
                    const active = selected?.key === item.key;
                    const isDefault = assignments?.default_theme === item.key;
                    return (
                      <li key={item.key} className="flex items-center gap-1">
                        <button
                          type="button"
                          data-testid={`theme-option-${item.key}`}
                          onClick={() => {
                            setSelectedKey(item.key);
                            setMessage(null);
                          }}
                          className={`flex min-w-0 flex-1 cursor-pointer items-center justify-between gap-1 rounded-md px-2 py-1 text-left text-[12px] ${
                            active
                              ? "bg-primary/10 font-semibold text-primary"
                              : "hover:bg-muted-bg/60"
                          }`}
                        >
                          <span className="truncate">{item.label}</span>
                          {isDefault && <Star size={10} />}
                        </button>
                        <Button
                          size="sm"
                          variant="ghost"
                          aria-label={`删除${item.label}`}
                          data-testid={`theme-delete-${item.key}`}
                          disabled={deleteMutation.isPending}
                          onClick={() => deleteMutation.mutate(item.key)}
                        >
                          <Trash2 size={11} />
                        </Button>
                      </li>
                    );
                  })}
              </ul>
            ) : (
              <p className="px-1 py-1 text-[11px] text-muted">
                暂无自定义主题。点击内置主题右侧的复制按钮即可基于它创建副本。
              </p>
            )}
          </div>
        </div>

        <div className="space-y-3 rounded-lg border border-border bg-white p-3">
          {selected && (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-[13px] font-semibold">{selected.label}</span>
                <Badge tone={isBuiltin ? "success" : "warning"}>
                  {isBuiltin ? "内置主题 · 只读" : "自定义主题"}
                </Badge>
                {assignments?.default_theme === selected.key && (
                  <Badge tone="success">全局默认</Badge>
                )}
                <span className="text-[10px] text-muted">key: {selected.key}</span>
                {selected.base_theme && (
                  <span className="text-[10px] text-muted">
                    基础：{themeLabel(selected.base_theme)}
                  </span>
                )}
              </div>

              {isBuiltin && (
                <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-1.5 text-[11px] text-amber-800">
                  内置主题不能被直接覆盖或删除。请点击「复制当前主题」或左侧副本按钮创建自定义主题后再修改。
                </p>
              )}

              <div className="grid gap-2 sm:grid-cols-2">
                <label className="block">
                  <span className="mb-1 block text-[11px] text-slate-500">主题名称</span>
                  <Input
                    aria-label="主题名称"
                    data-testid="theme-name-input"
                    disabled={isBuiltin}
                    value={draftLabel}
                    onChange={(e) => setDraftLabel(e.target.value)}
                    maxLength={40}
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-[11px] text-slate-500">主题说明</span>
                  <Input
                    aria-label="主题说明"
                    disabled={isBuiltin}
                    value={draftDescription}
                    onChange={(e) => setDraftDescription(e.target.value)}
                    maxLength={200}
                  />
                </label>
              </div>

              <label className="flex items-center gap-1.5 text-[11px] text-muted">
                <Checkbox
                  aria-label="显示高级品牌选项"
                  checked={showAdvanced}
                  onChange={(e) => setShowAdvanced(e.target.checked)}
                />
                显示高级品牌选项（提示块/代码块风格、关注引导文案）
              </label>

              <div className="space-y-3">
                {groups.map((group) => {
                  const tokens = tokensByGroup.get(group.key) ?? [];
                  if (!tokens.length) return null;
                  return (
                    <fieldset
                      key={group.key}
                      className="rounded-md border border-border bg-muted-bg/20 p-2.5"
                    >
                      <legend className="px-1 text-[11px] font-semibold text-slate-600">
                        {group.label}
                      </legend>
                      <div className="grid gap-2.5 sm:grid-cols-2">
                        {tokens.map((token) => (
                          <TokenEditor
                            key={token.key}
                            spec={token}
                            value={draftTokens[token.key] ?? token.default ?? ""}
                            disabled={isBuiltin}
                            onChange={(next) => updateToken(token.key, next)}
                          />
                        ))}
                      </div>
                    </fieldset>
                  );
                })}
              </div>

              <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
                <Button
                  size="sm"
                  data-testid="theme-save-button"
                  onClick={() => saveMutation.mutate()}
                  disabled={!canEdit || saveMutation.isPending}
                >
                  <Save size={13} />
                  {saveMutation.isPending ? "保存中..." : "保存"}
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  data-testid="theme-rename-button"
                  onClick={() => renameMutation.mutate()}
                  disabled={!canEdit || renameMutation.isPending}
                >
                  <Check size={13} /> 重命名
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() =>
                    duplicateMutation.mutate({
                      key: selected.key,
                      label: `${draftLabel || selected.label} 副本`,
                    })
                  }
                  disabled={duplicateMutation.isPending}
                >
                  <Copy size={13} /> 复制
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  data-testid="theme-restore-button"
                  onClick={() => restoreMutation.mutate(selected.key)}
                  disabled={restoreMutation.isPending}
                >
                  <RotateCcw size={13} /> 恢复内置样式
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  data-testid="theme-default-button"
                  onClick={() => defaultMutation.mutate(selected.key)}
                  disabled={defaultMutation.isPending}
                >
                  <Star size={13} /> 设为默认主题
                </Button>
                {!isBuiltin && (
                  <Button
                    size="sm"
                    variant="ghost"
                    className="text-rose-600"
                    data-testid="theme-delete-button"
                    onClick={() => deleteMutation.mutate(selected.key)}
                    disabled={deleteMutation.isPending}
                  >
                    <Trash2 size={13} /> 删除自定义主题
                  </Button>
                )}
              </div>

              <div className="rounded-md border border-border bg-muted-bg/20 p-2.5">
                <div className="mb-2 flex items-center justify-between text-[11px] font-semibold text-slate-600">
                  <span>实时预览（公众号内联样式 + 示例文章）</span>
                  {preview.isFetching && <span className="text-muted">更新中…</span>}
                </div>
                {preview.isError ? (
                  <div
                    data-testid="theme-preview-error"
                    className="rounded border border-rose-200 bg-rose-50 px-2 py-1.5 text-[11px] text-rose-700"
                  >
                    预览失败：{errorMessage(preview.error)}
                  </div>
                ) : preview.data ? (
                  <RenderDocumentFrame
                    html={preview.data.preview_html}
                    platform="wechat"
                    viewport="mobile"
                    title="排版主题实时预览"
                    testId="theme-studio-preview"
                  />
                ) : (
                  <div className="flex items-center gap-2 py-4 text-[11px] text-muted">
                    <Spinner /> 正在渲染主题预览…
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      </div>

      <div className="rounded-lg border border-border bg-white p-3">
        <div className="mb-2 text-[12px] font-semibold">主题作用域（优先级：单篇 &gt; 文章类型 &gt; 平台 &gt; 全局）</div>
        <p className="mb-2 text-[11px] leading-relaxed text-muted">
          全局默认主题用于所有文章；平台专属（如公众号）与文章类型专属覆盖全局；
          单篇文章可在编辑器/发布中心临时选择主题（不改默认配置），也可以在此按文章 ID 固定。
        </p>
        <div className="grid gap-2 sm:grid-cols-4">
          <label className="block">
            <span className="mb-1 block text-[11px] text-slate-500">作用域</span>
            <Select
              aria-label="主题作用域"
              value={scope}
              onChange={(e) => {
                const next = e.target.value as typeof scope;
                setScope(next);
                if (next === "platform") setScopeTarget("wechat");
                else if (next === "article_type") setScopeTarget("technical");
                else setScopeTarget("");
                setScopeTheme("");
              }}
            >
              <option value="global">全局默认</option>
              <option value="platform">平台专属（公众号等）</option>
              <option value="article_type">文章类型专属</option>
              <option value="article">单篇文章</option>
            </Select>
          </label>
          <label className="block">
            <span className="mb-1 block text-[11px] text-slate-500">目标</span>
            {scope === "global" ? (
              <Input aria-label="作用域目标" value="全局" disabled />
            ) : scope === "platform" ? (
              <Select
                aria-label="作用域目标"
                value={scopeTarget}
                onChange={(e) => setScopeTarget(e.target.value)}
              >
                {PLATFORM_OPTIONS.map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </Select>
            ) : scope === "article_type" ? (
              <Select
                aria-label="作用域目标"
                value={scopeTarget}
                onChange={(e) => setScopeTarget(e.target.value)}
              >
                {ARTICLE_TYPES.map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </Select>
            ) : (
              <Input
                aria-label="作用域目标"
                placeholder="输入文章 ID"
                value={scopeTarget}
                onChange={(e) => setScopeTarget(e.target.value)}
              />
            )}
          </label>
          <label className="block">
            <span className="mb-1 block text-[11px] text-slate-500">专属主题</span>
            <Select
              aria-label="作用域主题"
              value={scopeTheme}
              onChange={(e) => setScopeTheme(e.target.value)}
            >
              <option value="">跟随上层 / 清除</option>
              {themes.map((item) => (
                <option key={item.key} value={item.key}>
                  {item.label}
                  {item.builtin === false ? "（自定义）" : ""}
                </option>
              ))}
            </Select>
          </label>
          <div className="flex items-end">
            <Button
              size="sm"
              data-testid="theme-scope-save"
              onClick={() => scopeMutation.mutate()}
              disabled={
                scopeMutation.isPending || (scope !== "global" && !scopeTarget.trim())
              }
            >
              保存作用域
            </Button>
          </div>
        </div>

        <div className="mt-3 space-y-1 text-[11px] text-slate-600" data-testid="theme-assignments">
          <div>
            当前全局默认：<span className="font-medium">{themeLabel(assignments?.default_theme ?? "default")}</span>
          </div>
          <div>
            平台专属：
            {Object.entries(assignments?.platform_overrides ?? {}).length
              ? Object.entries(assignments?.platform_overrides ?? {})
                  .map(([target, key]) => `${target} → ${themeLabel(key)}`)
                  .join("；")
              : "无"}
          </div>
          <div>
            文章类型专属：
            {Object.entries(assignments?.article_type_overrides ?? {}).length
              ? Object.entries(assignments?.article_type_overrides ?? {})
                  .map(([target, key]) => `${target} → ${themeLabel(key)}`)
                  .join("；")
              : "无"}
          </div>
          <div>
            单篇固定：
            {Object.entries(assignments?.article_overrides ?? {}).length
              ? Object.entries(assignments?.article_overrides ?? {})
                  .map(([target, key]) => `${target} → ${themeLabel(key)}`)
                  .join("；")
              : "无"}
          </div>
        </div>
      </div>
    </div>
  );
}
