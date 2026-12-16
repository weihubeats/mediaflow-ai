import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  Edit3,
  History,
  RotateCcw,
  Save,
  ShieldCheck,
  Sparkles,
  ThumbsDown,
  UserRound,
  XCircle,
} from "lucide-react";
import { useEffect, useState } from "react";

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
import { Input, Select, Textarea } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import {
  AUTHOR_BRAND_THEMES,
  normalizeAuthorBrand,
} from "@/lib/authorBrand";
import { formatTime } from "@/lib/utils";
import type {
  AuthorBrandSettings,
  BrandProposalItem,
  BrandRevision,
} from "@/lib/types";

const KIND_LABELS: Record<string, string> = {
  opening: "固定开头",
  self_intro: "作者自我介绍",
  signature: "作者签名",
  ending: "固定结尾",
  title_style: "标题风格",
  heading_style: "小标题风格",
  visual_habit: "视觉排版习惯",
  theme_preference: "主题偏好",
};

const THEME_LABELS: Record<string, string> = {
  default: "默认",
  clean: "清爽",
  serif: "衬线",
  magazine: "杂志",
  minimal: "极简",
};

const REVISION_ACTION_LABELS: Record<string, string> = {
  baseline: "初始版本",
  manual_update: "手动修改",
  approve_proposal: "采纳建议",
  restore: "恢复历史版本",
};

function FieldLabel({
  label,
  field,
  manualFields,
}: {
  label: string;
  field: string;
  manualFields: string[];
}) {
  return (
    <span className="mb-1 flex items-center gap-1.5 text-[12px] font-medium">
      {label}
      {manualFields.includes(field) && (
        <Badge tone="info" className="!px-1.5 !py-0 text-[10px]">
          手动配置优先
        </Badge>
      )}
    </span>
  );
}

function ProposalCard({ proposal }: { proposal: BrandProposalItem }) {
  const queryClient = useQueryClient();
  const invalidate = () => queryClient.invalidateQueries({ queryKey: ["style", "brand"] });
  const [editing, setEditing] = useState(false);
  const [editValue, setEditValue] = useState(proposal.value);
  const [expanded, setExpanded] = useState(false);

  const approve = useMutation({
    mutationFn: () => api.approveBrandProposal(proposal.id),
    onSuccess: invalidate,
  });
  const reject = useMutation({
    mutationFn: () => api.rejectBrandProposal(proposal.id),
    onSuccess: invalidate,
  });
  const disable = useMutation({
    mutationFn: () => api.disableBrandProposal(proposal.id),
    onSuccess: invalidate,
  });
  const edit = useMutation({
    mutationFn: () => api.updateBrandProposal(proposal.id, { value: editValue.trim() }),
    onSuccess: () => {
      setEditing(false);
      invalidate();
    },
  });
  const error = (approve.error || reject.error || disable.error || edit.error) as ApiError | null;

  return (
    <div
      data-testid={`brand-proposal-${proposal.id}`}
      className="rounded-lg border border-border bg-white p-3"
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge tone="primary">{KIND_LABELS[proposal.kind] ?? proposal.kind}</Badge>
        <span className="text-[12px] font-medium">{proposal.description}</span>
        {proposal.temporary && <Badge tone="warning">临时/一次性表达</Badge>}
        {proposal.suggestion_only && <Badge tone="warning">低置信度 · 仅建议</Badge>}
        {proposal.edited && <Badge tone="info">已手动修改</Badge>}
        {proposal.manual_conflict && (
          <Badge tone="warning">与手动配置冲突 · 手动配置优先</Badge>
        )}
        {proposal.manual_override && !proposal.manual_conflict && (
          <Badge tone="muted">字段为手动配置</Badge>
        )}
      </div>

      <div className="mt-2 rounded-md bg-muted/20 px-2.5 py-2 text-[12px]">
        {editing ? (
          <div className="space-y-1.5">
            <Textarea
              aria-label="修改建议内容"
              className="min-h-16 text-[12px]"
              value={editValue}
              onChange={(event) => setEditValue(event.target.value)}
            />
            <div className="flex gap-1.5">
              <Button
                size="sm"
                disabled={!editValue.trim() || edit.isPending}
                onClick={() => edit.mutate()}
              >
                <Save size={12} /> 保存修改
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  setEditing(false);
                  setEditValue(proposal.value);
                }}
              >
                取消
              </Button>
            </div>
          </div>
        ) : (
          <div className="whitespace-pre-wrap leading-relaxed">{proposal.value}</div>
        )}
      </div>

      {proposal.excerpt && !editing && (
        <div className="mt-1.5 text-[11px] text-muted">
          原始片段：{proposal.excerpt}
        </div>
      )}

      <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted">
        <span>置信度 {proposal.confidence.toFixed(2)}</span>
        <span>出现 {proposal.occurrences} 篇</span>
        <span>适用平台：{proposal.platform_label || "全平台"}</span>
        <span>适用文章类型：{proposal.article_type_label || "全类型"}</span>
        <span>{proposal.suggested_action}</span>
      </div>

      {proposal.sample_articles.length > 0 && (
        <div className="mt-1.5 text-[11px]">
          <button
            type="button"
            className="text-primary hover:underline"
            onClick={() => setExpanded((prev) => !prev)}
          >
            {expanded ? "收起" : "查看"}样本文章（{proposal.sample_articles.length}）
          </button>
          {expanded && (
            <ul className="mt-1 space-y-1 rounded bg-muted/20 px-2 py-1.5 text-muted">
              {proposal.sample_articles.slice(0, 6).map((sample, index) => (
                <li key={index}>
                  <span className="font-medium text-foreground">
                    《{sample.article_title || "未命名文章"}》
                  </span>
                  <span className="ml-1">
                    {sample.platform || "generic"}
                    {sample.article_type ? ` · ${sample.article_type}` : ""}
                  </span>
                  {sample.excerpt && <div className="mt-0.5">“{sample.excerpt}”</div>}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <div className="mt-2 flex flex-wrap gap-1.5">
        <Button size="sm" disabled={approve.isPending} onClick={() => approve.mutate()}>
          <CheckCircle2 size={12} /> 采纳
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={reject.isPending}
          onClick={() => reject.mutate()}
        >
          <XCircle size={12} /> 拒绝
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={editing}
          onClick={() => {
            setEditValue(proposal.value);
            setEditing(true);
          }}
        >
          <Edit3 size={12} /> 手动修改
        </Button>
        <Button
          size="sm"
          variant="ghost"
          disabled={disable.isPending}
          onClick={() => disable.mutate()}
        >
          <ThumbsDown size={12} /> 禁用
        </Button>
      </div>
      {error && <div className="mt-1 text-[11px] text-danger">{error.message}</div>}
    </div>
  );
}

function RevisionRow({ revision }: { revision: BrandRevision }) {
  const queryClient = useQueryClient();
  const restore = useMutation({
    mutationFn: () => api.restoreBrandRevision(revision.id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["style", "brand"] });
      queryClient.invalidateQueries({ queryKey: ["branding"] });
    },
  });
  return (
    <div className="flex flex-wrap items-center gap-1.5 rounded-md border border-border px-3 py-2 text-[12px]">
      <Badge tone={revision.action === "restore" ? "info" : "muted"}>
        {REVISION_ACTION_LABELS[revision.action] ?? revision.action}
      </Badge>
      <span className="font-medium">{revision.summary}</span>
      <span className="text-[11px] text-muted">{formatTime(revision.created_at)}</span>
      {revision.fields.length > 0 && (
        <span className="text-[11px] text-muted">字段：{revision.fields.join("、")}</span>
      )}
      <Button
        size="sm"
        variant="ghost"
        className="ml-auto"
        disabled={restore.isPending}
        onClick={() => restore.mutate()}
      >
        <RotateCcw size={12} /> 恢复此版本
      </Button>
    </div>
  );
}

export function BrandLearningPanel() {
  const queryClient = useQueryClient();
  const themesQuery = useQuery({
    queryKey: ["themes"],
    queryFn: api.getThemes,
    retry: false,
  });
  const themeOptions = themesQuery.data?.themes?.length
    ? themesQuery.data.themes.map((item) => ({ key: item.key, label: item.label }))
    : AUTHOR_BRAND_THEMES.map((key) => ({ key, label: THEME_LABELS[key] ?? key }));
  const overview = useQuery({
    queryKey: ["style", "brand", "overview"],
    queryFn: api.brandOverview,
  });
  const proposals = useQuery({
    queryKey: ["style", "brand", "proposals"],
    queryFn: () => api.brandProposals("PENDING"),
    refetchInterval: 8000,
  });
  const runs = useQuery({
    queryKey: ["style", "brand", "runs"],
    queryFn: () => api.brandRuns(20),
  });
  const revisions = useQuery({
    queryKey: ["style", "brand", "revisions"],
    queryFn: () => api.brandRevisions(20),
  });

  const serverConfig = overview.data?.config;
  const [form, setForm] = useState<AuthorBrandSettings | null>(null);
  const [dirty, setDirty] = useState(false);
  const [savedMessage, setSavedMessage] = useState("");

  useEffect(() => {
    if (serverConfig && !dirty) {
      setForm(normalizeAuthorBrand(serverConfig));
    }
  }, [serverConfig, dirty]);

  const save = useMutation({
    mutationFn: (next: AuthorBrandSettings) => {
      const { _meta, ...payload } = normalizeAuthorBrand(next);
      return api.updateBranding(payload as unknown as Record<string, unknown>);
    },
    onSuccess: () => {
      setDirty(false);
      setSavedMessage("作者品牌配置已保存（手动配置优先）");
      queryClient.invalidateQueries({ queryKey: ["style", "brand"] });
      queryClient.invalidateQueries({ queryKey: ["branding"] });
    },
  });
  const learn = useMutation({
    mutationFn: () => api.learnBrand({ reanalyze_history: true }),
    onSuccess: (result) => {
      setSavedMessage(
        `已分析 ${result.articles_analyzed} 篇历史终稿：新增 ${result.proposals_created} 条建议，` +
          `更新 ${result.proposals_updated} 条，跳过 ${result.proposals_skipped} 条`,
      );
      queryClient.invalidateQueries({ queryKey: ["style", "brand"] });
    },
  });

  if (overview.isPending) return <Spinner />;
  if (overview.isError) {
    return (
      <div className="text-xs text-danger">
        {(overview.error as ApiError).message}
      </div>
    );
  }
  const data = overview.data;
  const value = form ?? normalizeAuthorBrand(data.config);
  const manualFields = data.manual_fields ?? [];

  const set = <K extends keyof AuthorBrandSettings>(
    key: K,
    nextValue: AuthorBrandSettings[K],
  ) => {
    setForm({ ...value, [key]: nextValue });
    setDirty(true);
    setSavedMessage("");
  };

  return (
    <div className="space-y-3">
      <Card>
        <CardHeader className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1.5">
            <UserRound size={15} className="text-primary" />
            <CardTitle>作者品牌与写作习惯</CardTitle>
          </div>
          <div className="flex flex-wrap gap-1.5">
            <Button
              size="sm"
              variant="outline"
              disabled={learn.isPending}
              onClick={() => learn.mutate()}
            >
              <History size={13} /> 重新分析历史终稿
            </Button>
            <Button
              size="sm"
              disabled={!dirty || save.isPending}
              onClick={() => save.mutate(value)}
            >
              <Save size={13} /> 保存品牌配置
            </Button>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          <p className="text-[11px] leading-relaxed text-muted">
            终稿确认后系统会自动识别固定开头/结尾/签名与视觉排版习惯，只生成待审核建议，
            不会未经确认修改配置；手动修改的字段标记为「手动配置优先」。
          </p>
          {savedMessage && (
            <div className="rounded bg-success-bg px-2.5 py-1.5 text-[12px] text-success">
              {savedMessage}
            </div>
          )}
          {(save.error || learn.error) && (
            <div className="rounded bg-danger-bg px-2.5 py-1.5 text-[12px] text-danger">
              {((save.error || learn.error) as ApiError).message}
            </div>
          )}

          {/* 作者身份 */}
          <div className="rounded-lg border border-border bg-white p-3">
            <div className="mb-2 flex items-center gap-1.5 text-[13px] font-semibold">
              <ShieldCheck size={14} className="text-primary" /> 作者身份
            </div>
            <div className="grid gap-2.5 sm:grid-cols-2">
              <label className="block">
                <FieldLabel label="作者名称" field="author_name" manualFields={manualFields} />
                <Input
                  aria-label="品牌作者名称"
                  value={value.author_name}
                  onChange={(event) => set("author_name", event.target.value)}
                  placeholder="例如：阿伟"
                />
              </label>
              <label className="block">
                <FieldLabel label="作者签名" field="author_signature" manualFields={manualFields} />
                <Input
                  aria-label="品牌作者签名"
                  value={value.author_signature}
                  onChange={(event) => set("author_signature", event.target.value)}
                  placeholder="例如：专注后端架构与数据库"
                />
              </label>
              <label className="block sm:col-span-2">
                <FieldLabel label="作者简介 / 自我介绍" field="author_bio" manualFields={manualFields} />
                <Textarea
                  aria-label="品牌作者简介"
                  className="min-h-14 text-[12px]"
                  value={value.author_bio}
                  onChange={(event) => set("author_bio", event.target.value)}
                  placeholder="从终稿学到的自我介绍会作为建议出现在下方"
                />
              </label>
              <label className="block">
                <FieldLabel label="作者定位" field="author_positioning" manualFields={manualFields} />
                <Input
                  aria-label="品牌作者定位"
                  value={value.author_positioning}
                  onChange={(event) => set("author_positioning", event.target.value)}
                />
              </label>
              <label className="block">
                <FieldLabel label="主要创作领域" field="author_domains" manualFields={manualFields} />
                <Input
                  aria-label="品牌创作领域"
                  value={value.author_domains}
                  onChange={(event) => set("author_domains", event.target.value)}
                />
              </label>
              <label className="block sm:col-span-2">
                <FieldLabel label="目标读者" field="target_readers" manualFields={manualFields} />
                <Input
                  aria-label="品牌目标读者"
                  value={value.target_readers}
                  onChange={(event) => set("target_readers", event.target.value)}
                />
              </label>
            </div>
          </div>

          {/* 开头/结尾/签名模板与主题偏好 */}
          <div className="rounded-lg border border-border bg-white p-3">
            <div className="mb-2 text-[13px] font-semibold">固定开头 / 结尾 / 签名与主题偏好</div>
            <div className="space-y-2.5">
              <label className="flex items-center gap-1.5 text-[12px]">
                <input
                  type="checkbox"
                  aria-label="启用品牌固定开头"
                  checked={value.opening_enabled}
                  onChange={(event) => set("opening_enabled", event.target.checked)}
                />
                启用固定开头
              </label>
              <label className="block">
                <FieldLabel label="固定开头模板" field="opening_template" manualFields={manualFields} />
                <Textarea
                  aria-label="品牌固定开头模板"
                  className="min-h-14 text-[12px]"
                  value={value.opening_template}
                  onChange={(event) => set("opening_template", event.target.value)}
                />
              </label>
              <label className="flex items-center gap-1.5 text-[12px]">
                <input
                  type="checkbox"
                  aria-label="启用品牌固定结尾"
                  checked={value.ending_enabled}
                  onChange={(event) => set("ending_enabled", event.target.checked)}
                />
                启用固定结尾
              </label>
              <label className="block">
                <FieldLabel label="固定结尾模板" field="ending_template" manualFields={manualFields} />
                <Textarea
                  aria-label="品牌固定结尾模板"
                  className="min-h-14 text-[12px]"
                  value={value.ending_template}
                  onChange={(event) => set("ending_template", event.target.value)}
                />
              </label>
              <label className="flex items-center gap-1.5 text-[12px]">
                <input
                  type="checkbox"
                  aria-label="启用品牌签名"
                  checked={value.signature_enabled}
                  onChange={(event) => set("signature_enabled", event.target.checked)}
                />
                启用作者签名
              </label>
              <label className="block">
                <FieldLabel label="签名模板" field="signature_template" manualFields={manualFields} />
                <Input
                  aria-label="品牌签名模板"
                  value={value.signature_template}
                  onChange={(event) => set("signature_template", event.target.value)}
                />
              </label>
              <label className="block">
                <FieldLabel label="主题偏好" field="default_theme" manualFields={manualFields} />
                <Select
                  aria-label="品牌主题偏好"
                  value={value.default_theme}
                  onChange={(event) => set("default_theme", event.target.value)}
                >
                  {themeOptions.map((theme) => (
                    <option key={theme.key} value={theme.key}>
                      {theme.label}
                    </option>
                  ))}
                </Select>
              </label>
            </div>
          </div>

          {/* 排版习惯 */}
          <div className="rounded-lg border border-border bg-white p-3">
            <div className="mb-2 text-[13px] font-semibold">排版与写作习惯</div>
            <div className="grid gap-2.5 sm:grid-cols-2">
              <label className="block">
                <FieldLabel label="开头习惯" field="opening_habit" manualFields={manualFields} />
                <Input
                  aria-label="品牌开头习惯"
                  value={value.opening_habit}
                  onChange={(event) => set("opening_habit", event.target.value)}
                />
              </label>
              <label className="block">
                <FieldLabel label="结尾习惯" field="ending_habit" manualFields={manualFields} />
                <Input
                  aria-label="品牌结尾习惯"
                  value={value.ending_habit}
                  onChange={(event) => set("ending_habit", event.target.value)}
                />
              </label>
              <label className="block">
                <FieldLabel label="正文组织习惯" field="body_organization" manualFields={manualFields} />
                <Input
                  aria-label="品牌正文组织习惯"
                  value={value.body_organization}
                  onChange={(event) => set("body_organization", event.target.value)}
                />
              </label>
              <label className="block">
                <FieldLabel label="标题偏好" field="title_preference" manualFields={manualFields} />
                <Input
                  aria-label="品牌标题偏好"
                  value={value.title_preference}
                  onChange={(event) => set("title_preference", event.target.value)}
                />
              </label>
              <label className="block">
                <FieldLabel label="小标题风格" field="heading_style" manualFields={manualFields} />
                <Input
                  aria-label="品牌小标题风格"
                  value={value.heading_style}
                  onChange={(event) => set("heading_style", event.target.value)}
                />
              </label>
              <label className="block">
                <FieldLabel label="段落长度" field="paragraph_length" manualFields={manualFields} />
                <Input
                  aria-label="品牌段落长度"
                  value={value.paragraph_length}
                  onChange={(event) => set("paragraph_length", event.target.value)}
                />
              </label>
              <label className="block">
                <FieldLabel label="强调方式" field="emphasis_style" manualFields={manualFields} />
                <Input
                  aria-label="品牌强调方式"
                  value={value.emphasis_style}
                  onChange={(event) => set("emphasis_style", event.target.value)}
                />
              </label>
            </div>
            <label className="mt-2.5 block">
              <FieldLabel label="视觉排版习惯（终稿 Diff 学习）" field="visual_habits" manualFields={manualFields} />
              <Textarea
                aria-label="品牌视觉排版习惯"
                className="min-h-14 text-[12px]"
                value={value.visual_habits ?? ""}
                onChange={(event) => set("visual_habits", event.target.value)}
                placeholder="采纳视觉排版建议后自动追加，分号分隔"
              />
            </label>
            {data.visual_habits.length > 0 && (
              <div className="mt-1.5 flex flex-wrap gap-1">
                {data.visual_habits.map((habit) => (
                  <Badge key={habit} tone="info">
                    {habit}
                  </Badge>
                ))}
              </div>
            )}
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex items-center gap-1.5">
          <CheckCircle2 size={14} className="text-primary" />
          <CardTitle>待审核风格建议（{proposals.data?.length ?? 0}）</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          {proposals.data?.length ? (
            proposals.data.map((proposal) => (
              <ProposalCard key={proposal.id} proposal={proposal} />
            ))
          ) : (
            <EmptyState
              title="没有待审核的作者品牌建议"
              hint="确认终稿后会自动识别固定开头/结尾、签名、标题风格与视觉排版习惯；也可以点击上方「重新分析历史终稿」"
            />
          )}
          <p className="text-[11px] text-muted">
            建议只有你采纳后才会写入配置；低置信度或临时表达只作建议，不会自动启用；
            拒绝或禁用的建议不会在后续学习中重复创建。
          </p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex items-center gap-1.5">
          <Sparkles size={14} className="text-primary" />
          <CardTitle>历史学习记录（{runs.data?.length ?? 0}）</CardTitle>
        </CardHeader>
        <CardContent className="space-y-1.5">
          {runs.data?.length ? (
            runs.data.map((run) => (
              <div key={run.id} className="rounded-md border border-border px-3 py-2 text-[12px]">
                <div className="flex flex-wrap items-center gap-1.5">
                  <Badge tone={run.trigger === "final_draft" ? "info" : "primary"}>
                    {run.trigger === "final_draft" ? "终稿确认自动学习" : "手动重新分析"}
                  </Badge>
                  <span>
                    分析 {run.articles_analyzed} 篇 · 新增建议 {run.proposals_created} · 更新{" "}
                    {run.proposals_updated} · 跳过 {run.proposals_skipped}
                  </span>
                  <span className="ml-auto text-[11px] text-muted">
                    {formatTime(run.created_at)}
                  </span>
                </div>
                {run.highlights.length > 0 && (
                  <ul className="mt-1 space-y-0.5 text-[11px] text-muted">
                    {run.highlights.slice(0, 4).map((item, index) => (
                      <li key={index}>
                        · {KIND_LABELS[item.kind] ?? item.kind}：{item.value}（置信度{" "}
                        {item.confidence.toFixed(2)}，出现 {item.occurrences} 篇
                        {item.temporary ? "，临时表达" : ""}
                        {item.low_confidence ? "，仅建议" : ""}）
                        {item.sample_titles.length > 0
                          ? ` · 样本：${item.sample_titles.join("、")}`
                          : ""}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ))
          ) : (
            <EmptyState title="还没有学习记录" />
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex items-center gap-1.5">
          <History size={14} className="text-primary" />
          <CardTitle>历史版本（{revisions.data?.length ?? 0}）</CardTitle>
        </CardHeader>
        <CardContent className="space-y-1.5">
          {revisions.data?.length ? (
            revisions.data.map((revision) => (
              <RevisionRow key={revision.id} revision={revision} />
            ))
          ) : (
            <EmptyState
              title="还没有历史版本"
              hint="保存配置或采纳建议后会自动记录版本，可随时恢复"
            />
          )}
        </CardContent>
      </Card>
    </div>
  );
}
