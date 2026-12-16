import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  FileCheck2,
  FileSearch,
  FlaskConical,
  GitMerge,
  History,
  Plus,
  Sparkles,
  ThumbsUp,
  Trash2,
  XCircle,
} from "lucide-react";
import { useState } from "react";

import {
  Badge,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  Spinner,
} from "@/components/ui/Card";
import { BrandLearningPanel } from "@/components/style/BrandLearningPanel";
import { StyleComparePanel } from "@/components/style/StyleComparePanel";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/Dialog";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import { formatTime } from "@/lib/utils";
import type {
  FinalDraftItem,
  StyleABComparison,
  StyleABTestItem,
  StyleArticleRuleUsage,
  StyleCategory,
  StyleConflict,
  StyleProfile,
  StyleRuleExample,
  StyleRuleItem,
  StyleRuleHit,
} from "@/lib/types";

const CATEGORY_LABELS: Record<string, string> = {
  LANGUAGE: "语言表达",
  STRUCTURE: "文章结构",
  CONTENT: "内容偏好",
  TITLE: "标题风格",
  FORMATTING: "排版偏好",
  PLATFORM: "平台偏好",
};

const SOURCE_LABELS: Record<string, string> = {
  manual: "手动",
  final_draft: "终稿学习",
  compare_feedback: "对比反馈",
  evolution: "自动进化",
  imported_article: "范文导入",
};

const PLATFORM_LABELS: Record<string, string> = {
  "": "全平台",
  generic: "通用",
  wechat: "公众号",
  x: "X",
  blog: "博客",
};

/** Prompt 02：作者示例片段的用途标签（与后端 EXAMPLE_SECTIONS 对齐）。 */
const AUTHOR_SAMPLE_LABELS: Record<string, string> = {
  opening: "开头示例",
  opinion: "观点表达示例",
  ending: "结尾示例",
  related: "主题相关示例",
};

const METRIC_LABELS: Record<string, string> = {
  paragraphs: "段落数",
  avg_paragraph_len: "平均段长（字）",
  headings: "小标题数",
  question_heading_ratio: "问句小标题占比",
  opening_type: "开头类型",
  ending_hollow: "空洞结尾",
  list_items: "列表项",
  sentences: "句子数",
  avg_sentence_len: "平均句长（字）",
  short_sentence_ratio: "短句占比",
  question_sentence_ratio: "问句占比",
  mechanical_phrases: "机械/套话表达",
  first_person: "第一人称",
  uncertainty: "不确定措辞",
  judgment: "个人判断标记",
  chars: "字数",
  numbers: "数字/参数",
  inline_code: "行内代码",
  code_blocks: "代码块",
  info_density: "信息密度（每千字信息单元）",
  title_question: "疑问标题",
};

const DIMENSION_KEYS: Array<{
  key: keyof Pick<
    StyleABComparison,
    "structure" | "sentence" | "language" | "information_density" | "title"
  >;
  fallback: string;
}> = [
  { key: "structure", fallback: "结构差异" },
  { key: "sentence", fallback: "句式差异" },
  { key: "language", fallback: "语言表达" },
  { key: "information_density", fallback: "信息密度" },
  { key: "title", fallback: "标题风格" },
];

function formatMetricValue(value: number | string | boolean | undefined): string {
  if (value === undefined) return "-";
  if (typeof value === "boolean") return value ? "是" : "否";
  if (typeof value === "string") {
    if (value === "question") return "问句";
    if (value === "data") return "数据";
    if (value === "statement") return "陈述";
    if (value === "none") return "无";
    return value;
  }
  return String(value);
}

function formatDelta(value: number): string {
  if (value === 0) return "0";
  return value > 0 ? `+${value}` : String(value);
}

function exampleText(example: StyleRuleExample): string {
  const title = example.article_title || example.title;
  const body =
    example.excerpt || example.note || example.before || example.after || example.topic || "";
  const platform = example.platform && example.platform !== "generic"
    ? `（${PLATFORM_LABELS[example.platform] ?? example.platform}）`
    : "";
  if (title && body) return `《${title}》${platform}：${body}`;
  if (title) return `《${title}》${platform}`;
  return body || "（无摘要）";
}

function RuleItem({
  rule,
  showActions = true,
  proposalId,
}: {
  rule: StyleRuleItem;
  showActions?: boolean;
  proposalId?: string;
}) {
  const queryClient = useQueryClient();
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [contraNote, setContraNote] = useState("");
  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["style"] });
  };

  const update = useMutation({
    mutationFn: (patch: { enabled?: boolean; weight?: number }) =>
      api.updateStyleRule(rule.id, patch),
    onSuccess: invalidate,
  });
  const remove = useMutation({
    mutationFn: () => api.deleteStyleRule(rule.id),
    onSuccess: invalidate,
  });
  const approve = useMutation({
    mutationFn: () => api.approveProposal(proposalId ?? ""),
    onSuccess: invalidate,
  });
  const reject = useMutation({
    mutationFn: () => api.rejectProposal(proposalId ?? ""),
    onSuccess: invalidate,
  });
  const merge = useMutation({
    mutationFn: () => api.mergeStyleRules(rule.conflict_with ?? "", rule.id),
    onSuccess: invalidate,
  });
  const contradiction = useMutation({
    mutationFn: (note: string) => api.recordRuleContradiction(rule.id, { note }),
    onSuccess: () => {
      setContraNote("");
      invalidate();
    },
  });

  const supporting = rule.supporting_examples ?? [];
  const contradicting = rule.contradicting_examples ?? [];
  const lowConfidence = rule.enabled && rule.injectable === false;

  return (
    <div className="rounded-md border border-border px-3 py-2">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge tone="info">{CATEGORY_LABELS[rule.category] ?? rule.category}</Badge>
        <Badge tone={rule.enabled ? "success" : "muted"}>
          {rule.enabled ? "启用" : "停用"}
        </Badge>
        {lowConfidence && <Badge tone="warning">低置信度 · 不自动注入</Badge>}
        {rule.platform && rule.platform !== "generic" && (
          <Badge tone="primary">{PLATFORM_LABELS[rule.platform] ?? rule.platform}</Badge>
        )}
        <span className="text-[13px]">{rule.rule}</span>
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-muted">
        <span>置信度 {rule.confidence.toFixed(2)}</span>
        <span>权重 {rule.weight.toFixed(1)}</span>
        <span>证据 {rule.evidence_count} 篇</span>
        <span>{SOURCE_LABELS[rule.source] ?? rule.source}</span>
        {rule.last_confirmed_at && <span>最近确认 {formatTime(rule.last_confirmed_at)}</span>}
        {rule.platform !== "generic" && rule.platform !== "" && (
          <span>{PLATFORM_LABELS[rule.platform] ?? rule.platform}</span>
        )}
      </div>
      {rule.conflict_with && (
        <div className="mt-1 flex items-center gap-1.5 rounded bg-warning-bg px-2 py-1 text-[11px] text-warning">
          <AlertTriangle size={12} />
          与另一条规则疑似冲突
          {rule.conflict_with && (
            <Button size="sm" variant="outline" onClick={() => merge.mutate()} disabled={merge.isPending}>
              <GitMerge size={11} /> 合并到这条
            </Button>
          )}
        </div>
      )}
      {showActions && (
        <div className="mt-1.5 flex flex-wrap gap-1.5">
          {proposalId ? (
            <>
              <Button size="sm" onClick={() => approve.mutate()} disabled={approve.isPending}>
                <CheckCircle2 size={12} /> 采纳
              </Button>
              <Button size="sm" variant="outline" onClick={() => reject.mutate()} disabled={reject.isPending}>
                <XCircle size={12} /> 拒绝
              </Button>
            </>
          ) : (
            <>
              <Button
                size="sm"
                variant="outline"
                onClick={() => update.mutate({ enabled: !rule.enabled })}
              >
                {rule.enabled ? "停用" : "启用"}
              </Button>
              <Button size="sm" variant="subtle" onClick={() => update.mutate({ weight: Math.min(3, rule.weight + 0.5) })}>
                权重 +0.5
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setExpanded((prev) => !prev)}>
                {expanded ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
                证据（支持 {supporting.length} / 反例 {contradicting.length}）
              </Button>
              <Button
                size="sm"
                variant="ghost"
                aria-label="删除规则"
                onClick={() => setConfirmDelete(true)}
              >
                <Trash2 size={12} className="text-danger" />
              </Button>
            </>
          )}
        </div>
      )}
      {!proposalId && expanded && (
        <div className="mt-2 space-y-1.5 rounded bg-muted/20 px-2.5 py-2 text-[11px]">
          <div>
            <span className="font-medium">支持示例（{supporting.length}）</span>
            {supporting.length ? (
              <ul className="mt-0.5 space-y-0.5 text-muted">
                {supporting.slice(-5).map((example, index) => (
                  <li key={index}>· {exampleText(example)}</li>
                ))}
              </ul>
            ) : (
              <span className="ml-1 text-muted">暂无</span>
            )}
          </div>
          <div>
            <span className="font-medium text-warning">反例（{contradicting.length}）</span>
            {contradicting.length ? (
              <ul className="mt-0.5 space-y-0.5 text-muted">
                {contradicting.slice(-5).map((example, index) => (
                  <li key={index}>· {exampleText(example)}</li>
                ))}
              </ul>
            ) : (
              <span className="ml-1 text-muted">暂无</span>
            )}
          </div>
          <div className="flex gap-1.5 pt-0.5">
            <Input
              className="h-7 flex-1 text-[11px]"
              placeholder="记录一条反例（说明为何不适用），会降低置信度"
              value={contraNote}
              onChange={(e) => setContraNote(e.target.value)}
              aria-label="反例说明"
            />
            <Button
              size="sm"
              variant="outline"
              disabled={!contraNote.trim() || contradiction.isPending}
              onClick={() => contradiction.mutate(contraNote.trim())}
            >
              添加反例
            </Button>
          </div>
        </div>
      )}
      <ConfirmDialog
        open={confirmDelete}
        onClose={() => setConfirmDelete(false)}
        onConfirm={() => remove.mutate()}
        title="删除风格规则"
        message="删除后不可恢复（证据仍在历史终稿里，可重新学习）。"
        confirmLabel="删除"
      />
    </div>
  );
}

function ProfileDimensions({ data }: { data: StyleProfile }) {
  const dimensions = data.dimensions ? Object.values(data.dimensions) : [];
  if (!dimensions.length) return null;
  return (
    <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
      {dimensions.map((dimension) => (
        <div key={dimension.key} className="rounded-md border border-border p-2.5">
          <div className="flex items-center justify-between">
            <span className="text-[13px] font-medium">{dimension.label}</span>
            <Badge tone="muted">规则 {dimension.rule_count}</Badge>
          </div>
          {dimension.items.length ? (
            <ul className="mt-1.5 space-y-1">
              {dimension.items.map((item, index) => (
                <li key={index} className="text-[12px] leading-snug">
                  <div className="flex items-start gap-1.5">
                    <Badge tone={item.source === "rule" ? "info" : "muted"}>
                      {item.source === "rule" ? "规则" : "终稿"}
                    </Badge>
                    <span>{item.text}</span>
                  </div>
                  <div className="ml-10 text-[10px] text-muted/80">依据：{item.evidence}</div>
                </li>
              ))}
            </ul>
          ) : (
            <div className="mt-1 text-[11px] text-muted">暂无足够证据（需要终稿或启用规则）</div>
          )}
        </div>
      ))}
    </div>
  );
}

function OverviewTab() {
  const profile = useQuery({ queryKey: ["style", "profile"], queryFn: api.styleProfile });
  const [testTopic, setTestTopic] = useState("");
  const test = useMutation({ mutationFn: () => api.styleTest({ topic: testTopic }) });

  if (profile.isPending) return <Spinner />;
  const data = profile.data;

  return (
    <div className="space-y-3">
      <Card>
        <CardHeader>
          <CardTitle>个人写作画像（基于终稿证据）</CardTitle>
        </CardHeader>
        <CardContent>
          {!data || data.total_rules === 0 ? (
            <EmptyState
              title="还没有风格规则"
              hint="在文章编辑器确认终稿，或导入范文，系统会提炼你的写作偏好"
            />
          ) : (
            <>
              {data.summary && <p className="mb-2 text-[12px] text-muted">{data.summary}</p>}
              <div className="mb-3 flex flex-wrap gap-3 text-[13px]">
                <span>
                  生效规则 <b>{data.enabled_rules}</b> / {data.total_rules}
                </span>
                {data.injectable_rules !== undefined && (
                  <span>
                    可自动注入 <b>{data.injectable_rules}</b>
                  </span>
                )}
                {data.low_confidence_rules !== undefined && data.low_confidence_rules > 0 && (
                  <span className="text-warning">
                    低置信度（不自动注入）{data.low_confidence_rules}
                  </span>
                )}
                {data.evidence && (
                  <span className="text-muted">已确认终稿 {data.evidence.final_drafts} 篇</span>
                )}
                <span className="text-muted">
                  平台：{data.platforms.map((p) => PLATFORM_LABELS[p] ?? p).join("、")}
                </span>
              </div>
              <ProfileDimensions data={data} />
              {data.platform_differences && data.platform_differences.length > 1 && (
                <div className="mt-3 overflow-x-auto">
                  <div className="mb-1 text-[12px] font-medium">平台差异（确定性统计）</div>
                  <table className="w-full text-left text-[11px]">
                    <thead className="text-muted">
                      <tr>
                        <th className="py-1 pr-2">平台</th>
                        <th className="py-1 pr-2">终稿数</th>
                        <th className="py-1 pr-2">平均句长</th>
                        <th className="py-1 pr-2">短句占比</th>
                        <th className="py-1 pr-2">平均段长</th>
                        <th className="py-1 pr-2">问句小标题</th>
                        <th className="py-1 pr-2">每千字代码块</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.platform_differences.map((row) => (
                        <tr key={row.platform} className="border-t border-border">
                          <td className="py-1 pr-2">{row.platform_label}</td>
                          <td className="py-1 pr-2">{row.drafts}</td>
                          <td className="py-1 pr-2">{row.avg_sentence_len}</td>
                          <td className="py-1 pr-2">{Math.round(row.short_sentence_ratio * 100)}%</td>
                          <td className="py-1 pr-2">{row.avg_paragraph_len}</td>
                          <td className="py-1 pr-2">{Math.round(row.question_heading_ratio * 100)}%</td>
                          <td className="py-1 pr-2">{row.code_blocks_per_1000}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              <div className="mt-3 space-y-1.5">
                {Object.entries(data.by_category).map(([category, bucket]) => (
                  <div key={category} className="flex items-center gap-2 text-[12px]">
                    <Badge tone="info">{CATEGORY_LABELS[category] ?? category}</Badge>
                    <span>
                      {bucket.enabled}/{bucket.total} 生效 · 平均置信度 {bucket.avg_confidence.toFixed(2)}
                    </span>
                  </div>
                ))}
              </div>
            </>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>快速试写（普通 vs 应用个人风格）</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          <div className="flex gap-1.5">
            <Input
              placeholder="输入试写主题，如：SQLite 性能调优"
              value={testTopic}
              onChange={(e) => setTestTopic(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && testTopic && test.mutate()}
            />
            <Button disabled={!testTopic.trim() || test.isPending} onClick={() => test.mutate()}>
              <Sparkles size={14} /> 试写
            </Button>
          </div>
          {test.data && (
            <div className="grid grid-cols-2 gap-2">
              <div className="rounded-md border border-border p-2.5">
                <Badge tone="muted">A · 普通生成</Badge>
                <p className="mt-1.5 text-[12px] leading-relaxed">{test.data.plain}</p>
              </div>
              <div className="rounded-md border border-primary p-2.5">
                <Badge tone="primary">B · 应用个人风格</Badge>
                <p className="mt-1.5 text-[12px] leading-relaxed">{test.data.styled}</p>
              </div>
            </div>
          )}
          {test.data?.comparison?.highlights?.length ? (
            <ul className="space-y-0.5 text-[11px] text-muted">
              {test.data.comparison.highlights.map((line, index) => (
                <li key={index}>· {line}</li>
              ))}
            </ul>
          ) : null}
          {test.data?.disclaimer && <div className="text-[10px] text-muted/70">{test.data.disclaimer}</div>}
          {test.isError && (
            <div className="text-xs text-danger">{(test.error as ApiError).message}</div>
          )}
          <p className="text-[11px] text-muted">
            需要完整对比与选择更接近自己的版本？到「A/B 试写」标签页。
          </p>
        </CardContent>
      </Card>
    </div>
  );
}

function ConflictCard({ conflict }: { conflict: StyleConflict }) {
  const queryClient = useQueryClient();
  const invalidate = () => queryClient.invalidateQueries({ queryKey: ["style"] });
  const merge = useMutation({
    mutationFn: ({ keepId, dropId }: { keepId: string; dropId: string }) =>
      api.mergeStyleRules(keepId, dropId),
    onSuccess: invalidate,
  });
  const disable = useMutation({
    mutationFn: (id: string) => api.updateStyleRule(id, { enabled: false }),
    onSuccess: invalidate,
  });
  const isContradiction = conflict.kind === "contradiction";

  return (
    <div
      className={`rounded-md border p-2.5 text-[12px] ${
        isContradiction ? "border-danger/50" : "border-warning/50"
      }`}
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge tone={isContradiction ? "danger" : "warning"}>
          {isContradiction ? "方向冲突" : "语义相近"}
        </Badge>
        <Badge tone="muted">相似度 {conflict.similarity}</Badge>
        {conflict.reason && <span className="text-[11px] text-muted">{conflict.reason}</span>}
      </div>
      <div className="mt-1.5 space-y-1.5">
        <div className="flex flex-wrap items-center justify-between gap-1.5 rounded bg-muted/20 px-2 py-1">
          <span>A：{conflict.rule_a.rule}</span>
          <div className="flex gap-1">
            <Button
              size="sm"
              variant="outline"
              disabled={merge.isPending}
              onClick={() => merge.mutate({ keepId: conflict.rule_a.id, dropId: conflict.rule_b.id })}
            >
              <GitMerge size={11} /> 保留 A 并合并
            </Button>
            <Button
              size="sm"
              variant="ghost"
              disabled={disable.isPending}
              onClick={() => disable.mutate(conflict.rule_a.id)}
            >
              停用 A
            </Button>
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-1.5 rounded bg-muted/20 px-2 py-1">
          <span>B：{conflict.rule_b.rule}</span>
          <div className="flex gap-1">
            <Button
              size="sm"
              variant="outline"
              disabled={merge.isPending}
              onClick={() => merge.mutate({ keepId: conflict.rule_b.id, dropId: conflict.rule_a.id })}
            >
              <GitMerge size={11} /> 保留 B 并合并
            </Button>
            <Button
              size="sm"
              variant="ghost"
              disabled={disable.isPending}
              onClick={() => disable.mutate(conflict.rule_b.id)}
            >
              停用 B
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}

function RulesTab() {
  const queryClient = useQueryClient();
  const rules = useQuery({ queryKey: ["style", "rules"], queryFn: () => api.styleRules() });
  const conflicts = useQuery({ queryKey: ["style", "conflicts"], queryFn: api.styleConflicts });
  const [newRule, setNewRule] = useState("");
  const [newCategory, setNewCategory] = useState<StyleCategory>("LANGUAGE");

  const add = useMutation({
    mutationFn: () => api.addStyleRule({ category: newCategory, rule: newRule }),
    onSuccess: () => {
      setNewRule("");
      queryClient.invalidateQueries({ queryKey: ["style"] });
    },
  });

  return (
    <div className="space-y-3">
      <Card>
        <CardHeader>
          <CardTitle>风格规则（{rules.data?.length ?? 0}）</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          <div className="flex gap-1.5">
            <Select
              className="w-36"
              value={newCategory}
              onChange={(e) => setNewCategory(e.target.value as StyleCategory)}
              aria-label="规则类别"
            >
              {Object.entries(CATEGORY_LABELS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </Select>
            <Input
              className="flex-1"
              placeholder="手动添加规则，如：开头直接给结论"
              value={newRule}
              onChange={(e) => setNewRule(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && newRule.trim() && add.mutate()}
            />
            <Button disabled={!newRule.trim() || add.isPending} onClick={() => add.mutate()}>
              <Plus size={14} /> 添加
            </Button>
          </div>
          {rules.data?.length ? (
            <div className="space-y-1.5">
              {rules.data.map((rule) => (
                <RuleItem key={rule.id} rule={rule} />
              ))}
            </div>
          ) : (
            <EmptyState title="还没有规则" />
          )}
        </CardContent>
      </Card>

      {conflicts.data && conflicts.data.length > 0 && (
        <Card>
          <CardHeader className="flex items-center gap-1.5">
            <AlertTriangle size={14} className="text-warning" />
            <CardTitle>规则冲突（{conflicts.data.length}）</CardTitle>
          </CardHeader>
          <CardContent className="space-y-2">
            {conflicts.data.map((conflict, index) => (
              <ConflictCard key={index} conflict={conflict} />
            ))}
            <p className="text-[11px] text-muted">
              冲突规则可合并（证据并入保留方）、停用或删除；低置信度规则不会自动注入生成上下文。
            </p>
          </CardContent>
        </Card>
      )}
    </div>
  );
}

function ProposalsTab() {
  const proposals = useQuery({
    queryKey: ["style", "proposals"],
    queryFn: () => api.styleProposals("PENDING"),
    refetchInterval: 5000,
  });

  return (
    <Card>
      <CardHeader>
        <CardTitle>待审核规则提案（{proposals.data?.length ?? 0}）</CardTitle>
      </CardHeader>
      <CardContent className="space-y-2">
        {proposals.data?.length ? (
          proposals.data.map((proposal) => (
            <div key={proposal.id} className="space-y-1">
              <RuleItem
                rule={{
                  ...proposal,
                  evidence_count: proposal.occurrences ?? proposal.evidence.length,
                  weight: 1,
                  enabled: true,
                  conflict_with: null,
                  updated_at: proposal.created_at,
                  supporting_examples: proposal.evidence as StyleRuleExample[],
                  contradicting_examples: [],
                  last_confirmed_at: null,
                  injectable: true,
                }}
                proposalId={proposal.id}
              />
              {proposal.evidence.length > 0 && (
                <div className="ml-1 rounded bg-muted/20 px-2 py-1 text-[11px] text-muted">
                  <span>
                    证据 {proposal.evidence.length} 条
                    {proposal.suggested_action ? ` · 建议：${proposal.suggested_action}` : ""}
                  </span>
                  <ul className="mt-0.5 space-y-0.5">
                    {proposal.evidence.slice(0, 3).map((item, index) => (
                      <li key={index}>
                        · {exampleText(item as StyleRuleExample)}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          ))
        ) : (
          <EmptyState
            title="没有待审核提案"
            hint="在文章编辑器点击「确认终稿」，系统会自动分析你的修改偏好"
          />
        )}
        {proposals.data?.length ? (
          <p className="text-[11px] text-muted">
            提案只有你采纳后才会生效；同一修改模式在多篇终稿重复出现时置信度会自动提升；事实修正类编辑不会进入提案。
          </p>
        ) : null}
      </CardContent>
    </Card>
  );
}

function RuleHitsList({ hits }: { hits: StyleRuleHit[] }) {
  if (!hits.length) {
    return <div className="text-[11px] text-muted">本次未注入个人风格规则</div>;
  }
  return (
    <ul className="space-y-1">
      {hits.map((hit, index) => (
        <li key={index} className="flex flex-wrap items-center gap-1.5 text-[12px]">
          <Badge tone={hit.hit ? "success" : "muted"}>{hit.hit ? "命中" : "未命中"}</Badge>
          <Badge tone="info">{CATEGORY_LABELS[hit.category] ?? hit.category}</Badge>
          <span>{hit.rule}</span>
          <span className="text-[11px] text-muted">（{hit.evidence}）</span>
        </li>
      ))}
    </ul>
  );
}

function ABComparisonView({ test }: { test: StyleABTestItem }) {
  const comparison = test.comparison;
  if (!comparison) return null;
  return (
    <div className="space-y-2">
      {comparison.highlights?.length > 0 && (
        <ul className="space-y-0.5 text-[11px] text-muted">
          {comparison.highlights.map((line, index) => (
            <li key={index}>· {line}</li>
          ))}
        </ul>
      )}
      <div className="overflow-x-auto">
        <table className="w-full text-left text-[11px]">
          <thead className="text-muted">
            <tr>
              <th className="py-1 pr-2">维度 / 指标</th>
              <th className="py-1 pr-2">A（无个人风格）</th>
              <th className="py-1 pr-2">B（注入个人风格）</th>
              <th className="py-1 pr-2">变化</th>
            </tr>
          </thead>
          <tbody>
            {DIMENSION_KEYS.map(({ key, fallback }) => {
              const dim = comparison[key];
              const metricKeys = Object.keys(dim.plain);
              return (
                <tr key={key} className="border-t border-border align-top">
                  <td className="py-1 pr-2 font-medium">{dim.label || fallback}</td>
                  <td className="py-1 pr-2">
                    {metricKeys.map((metric) => (
                      <div key={metric}>
                        {METRIC_LABELS[metric] ?? metric}：
                        {formatMetricValue(dim.plain[metric])}
                      </div>
                    ))}
                  </td>
                  <td className="py-1 pr-2">
                    {metricKeys.map((metric) => (
                      <div key={metric}>
                        {METRIC_LABELS[metric] ?? metric}：
                        {formatMetricValue(dim.styled[metric])}
                      </div>
                    ))}
                  </td>
                  <td className="py-1 pr-2">
                    {metricKeys.map((metric) => (
                      <div key={metric}>
                        {METRIC_LABELS[metric] ?? metric}：
                        {dim.delta[metric] !== undefined ? formatDelta(dim.delta[metric]) : "-"}
                      </div>
                    ))}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div>
        <div className="mb-1 text-[12px] font-medium">
          用户偏好规则命中（{comparison.rule_hit_summary?.hit ?? 0}/
          {comparison.rule_hit_summary?.total ?? 0}）
        </div>
        <RuleHitsList hits={comparison.rule_hits ?? test.rule_hits ?? []} />
      </div>
    </div>
  );
}

function ABTestTab() {
  const queryClient = useQueryClient();
  const [topic, setTopic] = useState("");
  const [platform, setPlatform] = useState("generic");
  const [articleType, setArticleType] = useState("");
  const [current, setCurrent] = useState<StyleABTestItem | null>(null);

  const history = useQuery({ queryKey: ["style", "ab"], queryFn: api.styleABHistory });
  const run = useMutation({
    mutationFn: () =>
      api.styleABRun({
        topic: topic.trim(),
        platform,
        article_type: articleType.trim(),
      }),
    onSuccess: (data) => {
      setCurrent(data);
      queryClient.invalidateQueries({ queryKey: ["style", "ab"] });
    },
  });
  const choose = useMutation({
    mutationFn: (choice: "A" | "B") => api.styleABChoose(current?.id ?? "", choice),
    onSuccess: (result) => {
      setCurrent(result.test);
      queryClient.invalidateQueries({ queryKey: ["style"] });
    },
  });

  return (
    <div className="space-y-3">
      <Card>
        <CardHeader>
          <CardTitle>风格 A/B 试写</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          <div className="flex flex-wrap gap-1.5">
            <Input
              className="min-w-60 flex-1"
              placeholder="试写主题，如：SQLite 性能调优"
              value={topic}
              onChange={(e) => setTopic(e.target.value)}
              aria-label="A/B 试写主题"
            />
            <Select
              className="w-28"
              value={platform}
              onChange={(e) => setPlatform(e.target.value)}
              aria-label="A/B 目标平台"
            >
              <option value="generic">通用</option>
              <option value="wechat">公众号</option>
              <option value="x">X</option>
              <option value="blog">博客</option>
            </Select>
            <Input
              className="w-32"
              placeholder="文章类型（可选）"
              value={articleType}
              onChange={(e) => setArticleType(e.target.value)}
              aria-label="A/B 文章类型"
            />
            <Button disabled={!topic.trim() || run.isPending} onClick={() => run.mutate()}>
              <FlaskConical size={14} /> 生成 A/B
            </Button>
          </div>
          {run.isError && (
            <div className="text-xs text-danger">{(run.error as ApiError).message}</div>
          )}
          {run.isPending && <Spinner />}
          {current && (
            <div className="space-y-3">
              {current.warning && (
                <div className="rounded bg-warning-bg px-2 py-1.5 text-[11px] text-warning">
                  {current.warning}
                </div>
              )}
              <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
                <div className="rounded-md border border-border p-2.5">
                  <div className="flex items-center justify-between">
                    <Badge tone="muted">A · 不注入个人风格</Badge>
                    {current.chosen === "A" && <Badge tone="success">已选择</Badge>}
                  </div>
                  <p className="mt-1.5 whitespace-pre-wrap text-[12px] leading-relaxed">
                    {current.plain}
                  </p>
                </div>
                <div className="rounded-md border border-primary p-2.5">
                  <div className="flex items-center justify-between">
                    <Badge tone="primary">B · 注入个人风格</Badge>
                    {current.chosen === "B" && <Badge tone="success">已选择</Badge>}
                  </div>
                  <p className="mt-1.5 whitespace-pre-wrap text-[12px] leading-relaxed">
                    {current.styled}
                  </p>
                </div>
              </div>
              <ABComparisonView test={current} />
              <div className="flex flex-wrap items-center gap-1.5">
                <Button
                  size="sm"
                  variant={current.chosen === "A" ? "default" : "outline"}
                  disabled={Boolean(current.chosen) || choose.isPending}
                  onClick={() => choose.mutate("A")}
                >
                  <ThumbsUp size={12} /> 选择 A 更接近我
                </Button>
                <Button
                  size="sm"
                  variant={current.chosen === "B" ? "default" : "outline"}
                  disabled={Boolean(current.chosen) || choose.isPending}
                  onClick={() => choose.mutate("B")}
                >
                  <ThumbsUp size={12} /> 选择 B 更接近我
                </Button>
                {current.chosen && (
                  <span className="text-[11px] text-muted">
                    已选择版本 {current.chosen}
                    {current.chosen === "B"
                      ? "（命中规则已追加支持证据）"
                      : "（命中规则已记录反例）"}
                  </span>
                )}
                {choose.isError && (
                  <span className="text-[11px] text-danger">
                    {(choose.error as ApiError).message}
                  </span>
                )}
              </div>
              {current.disclaimer && (
                <div className="text-[10px] text-muted/70">{current.disclaimer}</div>
              )}
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>历史 A/B 试写（{history.data?.length ?? 0}）</CardTitle>
        </CardHeader>
        <CardContent className="space-y-1.5">
          {history.data?.length ? (
            history.data.map((item) => (
              <div
                key={item.id}
                className="flex flex-wrap items-center gap-1.5 rounded-md border border-border px-3 py-2 text-[12px]"
              >
                <span className="font-medium">{item.topic}</span>
                <Badge tone="muted">{PLATFORM_LABELS[item.platform] ?? item.platform}</Badge>
                {item.chosen && <Badge tone="success">选择 {item.chosen}</Badge>}
                <span className="text-[11px] text-muted">
                  {formatTime(item.created_at)} · 规则命中 {item.comparison?.rule_hit_summary?.hit ?? 0}/
                  {item.comparison?.rule_hit_summary?.total ?? 0}
                </span>
                <Button
                  size="sm"
                  variant="ghost"
                  className="ml-auto"
                  onClick={() => setCurrent(item)}
                >
                  查看对比
                </Button>
              </div>
            ))
          ) : (
            <EmptyState title="还没有 A/B 试写记录" />
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function ArticleRulesTab() {
  const [articleId, setArticleId] = useState("");
  const articles = useQuery({
    queryKey: ["style", "articles"],
    queryFn: () => api.listArticles({ limit: 50 }),
  });
  const usage = useQuery({
    queryKey: ["style", "article-rules", articleId],
    queryFn: () => api.styleArticleRules(articleId),
    enabled: Boolean(articleId),
  });

  const data: StyleArticleRuleUsage | undefined = usage.data;
  const profile = data?.writing_context?.author_profile ?? {};
  const personality = data?.writing_context?.writing_personality ?? {};
  const preferences = data?.writing_context?.article_preferences ?? {};
  const authorLines = [
    profile.author_name ? `作者：${profile.author_name}` : "",
    profile.author_positioning ? `定位：${profile.author_positioning}` : "",
    profile.target_readers ? `目标读者：${profile.target_readers}` : "",
    personality.tone ? `语气：${personality.tone}` : "",
    personality.first_person_style ? `第一人称：${personality.first_person_style}` : "",
    personality.opinion_style ? `观点表达：${personality.opinion_style}` : "",
    preferences.ending_habit ? `结尾习惯：${preferences.ending_habit}` : "",
  ].filter(Boolean);

  return (
    <div className="space-y-3">
      <Card>
        <CardHeader className="flex items-center gap-1.5">
          <FileSearch size={14} />
          <CardTitle>查看文章使用了哪些风格规则</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          <Select
            value={articleId}
            onChange={(e) => setArticleId(e.target.value)}
            aria-label="选择文章"
          >
            <option value="">选择一篇文章…</option>
            {(articles.data?.items ?? []).map((article) => (
              <option key={article.id} value={article.id}>
                {article.title}
              </option>
            ))}
          </Select>
          {!articleId && (
            <div className="text-[11px] text-muted">选择文章后查看生成时注入的个人风格规则与终稿引用来源。</div>
          )}
          {usage.isPending && articleId && <Spinner />}
          {usage.isError && (
            <div className="text-xs text-danger">{(usage.error as ApiError).message}</div>
          )}
          {data && (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-1.5 text-[12px]">
                <span className="font-medium">《{data.title}》</span>
                <Badge tone="muted">{PLATFORM_LABELS[data.platform] ?? data.platform}</Badge>
                {data.used_style ? (
                  <Badge tone="info">已开启风格注入</Badge>
                ) : (
                  <Badge tone="muted">未开启风格注入</Badge>
                )}
                <span className="text-muted">
                  注入规则 {data.rule_count} 条
                  {data.created_at ? ` · 生成于 ${formatTime(data.created_at)}` : ""}
                </span>
              </div>
              {data.message && <div className="text-[11px] text-muted">{data.message}</div>}
              {data.rules.length > 0 && (
                <div className="space-y-1.5">
                  {data.rules.map((rule) => (
                    <RuleItem key={rule.id} rule={rule} showActions={false} />
                  ))}
                </div>
              )}
              {data.context_sources.length > 0 && (
                <div className="text-[11px] text-muted">
                  参考的终稿片段来源：{data.context_sources.join("、")}
                </div>
              )}
              {data.corpus_samples?.length > 0 && (
                <div className="text-[11px] text-muted">
                  作者示例用途：
                  {data.corpus_samples
                    .map((sample) => `${AUTHOR_SAMPLE_LABELS[sample.section] ?? sample.section}《${sample.title}》`)
                    .join("；")}
                </div>
              )}
              {authorLines.length > 0 && (
                <div className="rounded-md border border-border px-2.5 py-2 text-[11px]">
                  <div className="mb-1 font-medium">生成时的作者身份（快照，不随配置修改变化）</div>
                  {authorLines.map((line) => (
                    <div key={line} className="text-muted">
                      {line}
                    </div>
                  ))}
                </div>
              )}
              {data.style_context && (
                <details className="rounded-md border border-border px-2.5 py-2 text-[11px]">
                  <summary className="cursor-pointer text-muted">查看当时注入的风格上下文</summary>
                  <pre className="mt-1.5 whitespace-pre-wrap text-[11px]">{data.style_context}</pre>
                </details>
              )}
              {Object.keys(data.prompt_versions ?? {}).length > 0 && (
                <div className="text-[11px] text-muted">
                  模板版本：
                  {Object.entries(data.prompt_versions)
                    .map(([stage, info]) => `${stage}@${info.version ?? "?"}`)
                    .join(" · ")}
                </div>
              )}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function FinalDraftsTab() {
  const drafts = useQuery({ queryKey: ["style", "final-drafts"], queryFn: api.listFinalDrafts });
  const [searchQ, setSearchQ] = useState("");
  const search = useQuery({
    queryKey: ["style", "corpus", searchQ],
    queryFn: () => api.corpusSearch(searchQ),
    enabled: searchQ.trim().length > 0,
  });

  return (
    <div className="space-y-3">
      <Card>
        <CardHeader>
          <CardTitle>历史终稿（语料库，{drafts.data?.length ?? 0} 篇）</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          <Input
            placeholder="FTS5 检索历史终稿片段…"
            value={searchQ}
            onChange={(e) => setSearchQ(e.target.value)}
          />
          {search.data && search.data.length > 0 && (
            <div className="space-y-1.5">
              {search.data.map((hit) => (
                <div key={hit.draft_id} className="rounded-md border border-border p-2 text-[12px]">
                  <div className="flex items-center justify-between">
                    <span className="font-medium">{hit.title}</span>
                    <Badge tone="muted">{hit.platform}</Badge>
                  </div>
                  <p className="mt-0.5 text-muted">{hit.snippet}</p>
                </div>
              ))}
            </div>
          )}
          {drafts.data?.length ? (
            <ul className="space-y-1.5">
              {drafts.data.map((draft) => (
                <FinalDraftRow key={draft.id} draft={draft} />
              ))}
            </ul>
          ) : (
            <EmptyState title="还没有确认过终稿" />
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function FinalDraftRow({ draft }: { draft: FinalDraftItem }) {
  const stats = draft.diff_stats ?? {};
  return (
    <li className="rounded-md border border-border px-3 py-2">
      <div className="flex flex-wrap items-center gap-1.5 text-[13px]">
        <span className="font-medium">{draft.title}</span>
        <Badge tone="info">{draft.platform}</Badge>
        {draft.article_type && <Badge tone="muted">{draft.article_type}</Badge>}
      </div>
      <div className="mt-0.5 flex flex-wrap gap-x-3 text-[11px] text-muted">
        <span>{formatTime(draft.confirmed_at)}</span>
        <span>相似度 {draft.similarity_ratio ?? "-"}</span>
        {Object.entries(stats).map(([op, count]) => (
          <span key={op}>
            {op}: {count}
          </span>
        ))}
      </div>
      <p className="mt-0.5 text-[11px] text-muted/80">{draft.content_preview}</p>
    </li>
  );
}

const CHANGE_LABELS: Record<string, string> = {
  proposal_created: "新建提案",
  proposal_boosted: "提案证据累积",
  rule_boosted: "规则置信度提升",
};

function EvolutionTab() {
  const queryClient = useQueryClient();
  const history = useQuery({
    queryKey: ["style", "evolution"],
    queryFn: api.evolutionHistory,
    refetchInterval: 8000,
  });
  const [confirmUndo, setConfirmUndo] = useState<string | null>(null);
  const run = useMutation({
    mutationFn: () => api.runEvolution(5),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["style"] }),
  });
  const undo = useMutation({
    mutationFn: (id: string) => api.undoEvolution(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["style"] }),
  });

  return (
    <Card>
      <CardHeader className="flex items-center justify-between">
        <CardTitle>风格进化记录</CardTitle>
        <Button onClick={() => run.mutate()} disabled={run.isPending}>
          <History size={14} /> 分析最近 5 篇终稿
        </Button>
      </CardHeader>
      <CardContent className="space-y-1.5">
        {run.isError && (
          <div className="rounded bg-danger-bg px-2 py-1.5 text-xs text-danger">
            {(run.error as ApiError).message}
          </div>
        )}
        {history.data?.length ? (
          history.data.map((item) => (
            <div key={item.id} className="rounded-md border border-border px-3 py-2 text-[12px]">
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge tone={item.trigger === "auto" ? "info" : "primary"}>
                  {item.trigger === "auto" ? "自动" : "手动"}
                </Badge>
                {item.undone && <Badge tone="muted">已撤销</Badge>}
                <span>
                  分析 {item.articles_analyzed} 篇 · 新提案 {item.proposals_created} ·
                  提升 {item.rules_boosted} 条规则
                </span>
                {item.trigger === "manual" && !item.undone && (
                  <Button
                    size="sm"
                    variant="ghost"
                    className="ml-auto"
                    onClick={() => setConfirmUndo(item.id)}
                  >
                    撤销
                  </Button>
                )}
              </div>
              <div className="mt-0.5 text-[11px] text-muted">
                {formatTime(item.created_at)} · {item.reason || item.model}
              </div>
              {item.changes && item.changes.length > 0 && (
                <div className="mt-0.5 flex flex-wrap gap-x-2 text-[10px] text-muted/80">
                  {item.changes.slice(0, 8).map((change, index) => (
                    <span key={index}>
                      {CHANGE_LABELS[String(change.type)] ?? String(change.type)}
                    </span>
                  ))}
                  {item.changes.length > 8 && <span>等 {item.changes.length} 项变更</span>}
                </div>
              )}
            </div>
          ))
        ) : (
          <EmptyState title="还没有进化记录" />
        )}
      </CardContent>
      <ConfirmDialog
        open={confirmUndo !== null}
        onClose={() => setConfirmUndo(null)}
        onConfirm={() => confirmUndo && undo.mutate(confirmUndo)}
        title="撤销进化"
        message="将删除本次创建的提案并回滚规则置信度提升；历史终稿不受影响。"
        confirmLabel="撤销"
      />
    </Card>
  );
}

function ImportTab() {
  const queryClient = useQueryClient();
  const [urls, setUrls] = useState("");
  const [markdown, setMarkdown] = useState("");
  const [result, setResult] = useState<string | null>(null);
  const imported = useQuery({ queryKey: ["style", "imported"], queryFn: api.listImported });

  const importMutation = useMutation({
    mutationFn: () =>
      api.importArticles({
        urls: urls.split("\n").map((u) => u.trim()).filter(Boolean),
        markdowns: markdown.trim()
          ? [{ title: "粘贴的范文", content: markdown.trim() }]
          : [],
        platform: "blog",
      }),
    onSuccess: (data) => {
      setResult(
        `已导入 ${data.imported_count} 篇范文，提炼出 ${data.style_rules.length} 条规则提案（待审核）` +
          (data.fetch_errors.length ? `；${data.fetch_errors.length} 个 URL 失败` : ""),
      );
      queryClient.invalidateQueries({ queryKey: ["style"] });
    },
    onError: (err) => setResult(`导入失败：${(err as ApiError).message}`),
  });

  return (
    <div className="space-y-3">
      <Card>
        <CardHeader>
          <CardTitle>范文风格导入</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          <Textarea
            className="min-h-16"
            placeholder="范文 URL（每行一个，复用采集链路抓取）"
            value={urls}
            onChange={(e) => setUrls(e.target.value)}
          />
          <Textarea
            className="min-h-24"
            placeholder="或直接粘贴范文 Markdown…"
            value={markdown}
            onChange={(e) => setMarkdown(e.target.value)}
          />
          <Button
            disabled={(!urls.trim() && !markdown.trim()) || importMutation.isPending}
            onClick={() => importMutation.mutate()}
          >
            <BookOpen size={14} /> 分析范文
          </Button>
          {result && <div className="text-xs text-muted">{result}</div>}
          <p className="text-[11px] text-muted/70">
            范文只用于提炼「写法」，不会进入你的原创语料库；提炼出的规则需在「待审核」里采纳。
          </p>
        </CardContent>
      </Card>

      {imported.data && imported.data.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>已导入范文（{imported.data.length}）</CardTitle>
          </CardHeader>
          <CardContent className="space-y-1.5">
            {imported.data.map((item) => (
              <div key={String(item.id)} className="rounded-md border border-border px-3 py-2 text-[12px]">
                <div className="flex items-center gap-1.5">
                  <FileCheck2 size={12} className="text-muted" />
                  <span className="font-medium">{String(item.title)}</span>
                  <Badge tone="muted">{String(item.usage)}</Badge>
                </div>
                <div className="mt-0.5 text-[11px] text-muted">
                  规则：{((item.style_rules as string[]) ?? []).join("；") || "-"}
                </div>
              </div>
            ))}
          </CardContent>
        </Card>
      )}
    </div>
  );
}

type TabKey =
  | "overview"
  | "rules"
  | "proposals"
  | "ab"
  | "compare"
  | "article"
  | "drafts"
  | "evolution"
  | "import"
  | "brand";

const TABS: Array<{ key: TabKey; label: string }> = [
  { key: "overview", label: "概览" },
  { key: "rules", label: "规则" },
  { key: "proposals", label: "待审核" },
  { key: "ab", label: "A/B 试写" },
  { key: "compare", label: "A/B/C 对比" },
  { key: "article", label: "文章规则" },
  { key: "drafts", label: "历史终稿" },
  { key: "evolution", label: "进化记录" },
  { key: "import", label: "范文导入" },
  { key: "brand", label: "作者品牌" },
];

export function StylePage() {
  const [tab, setTab] = useState<TabKey>("overview");
  const pending = useQuery({
    queryKey: ["style", "proposals"],
    queryFn: () => api.styleProposals("PENDING"),
    refetchInterval: 8000,
  });

  return (
    <div className="mx-auto max-w-5xl p-6">
      <div className="mb-4">
        <h1 className="text-lg font-bold">风格工场</h1>
        <p className="mt-0.5 text-xs text-muted">
          从你的终稿中持续学习个人写作风格，生成时自动注入；所有规则可管理、可追溯
        </p>
      </div>

      <div className="mb-4 flex flex-wrap gap-1.5">
        {TABS.map(({ key, label }) => (
          <Button
            key={key}
            variant={tab === key ? "default" : "outline"}
            onClick={() => setTab(key)}
          >
            {label}
            {key === "proposals" && (pending.data?.length ?? 0) > 0 && (
              <Badge tone="warning" className="ml-1">
                {pending.data?.length}
              </Badge>
            )}
          </Button>
        ))}
      </div>

      {tab === "overview" && <OverviewTab />}
      {tab === "rules" && <RulesTab />}
      {tab === "proposals" && <ProposalsTab />}
      {tab === "ab" && <ABTestTab />}
      {tab === "compare" && <StyleComparePanel />}
      {tab === "article" && <ArticleRulesTab />}
      {tab === "drafts" && <FinalDraftsTab />}
      {tab === "evolution" && <EvolutionTab />}
      {tab === "import" && <ImportTab />}
      {tab === "brand" && <BrandLearningPanel />}
    </div>
  );
}
