import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  FileCheck2,
  GitMerge,
  History,
  Plus,
  Sparkles,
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
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/Dialog";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import { formatTime } from "@/lib/utils";
import type {
  FinalDraftItem,
  StyleCategory,
  StyleRuleItem,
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

  return (
    <div className="rounded-md border border-border px-3 py-2">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge tone="info">{CATEGORY_LABELS[rule.category] ?? rule.category}</Badge>
        <Badge tone={rule.enabled ? "success" : "muted"}>
          {rule.enabled ? "启用" : "停用"}
        </Badge>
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
        <div className="mt-1.5 flex gap-1.5">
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
          <CardTitle>个人写作画像</CardTitle>
        </CardHeader>
        <CardContent>
          {!data || data.total_rules === 0 ? (
            <EmptyState
              title="还没有风格规则"
              hint="在文章编辑器确认终稿，或导入范文，系统会提炼你的写作偏好"
            />
          ) : (
            <>
              <div className="mb-2 flex gap-3 text-[13px]">
                <span>
                  生效规则 <b>{data.enabled_rules}</b> / {data.total_rules}
                </span>
                <span className="text-muted">
                  平台：{data.platforms.map((p) => PLATFORM_LABELS[p] ?? p).join("、")}
                </span>
              </div>
              <div className="space-y-1.5">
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
          <CardTitle>风格试写（普通 vs 应用个人风格）</CardTitle>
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
                <Badge tone="muted">普通生成</Badge>
                <p className="mt-1.5 text-[12px] leading-relaxed">{test.data.plain}</p>
              </div>
              <div className="rounded-md border border-primary p-2.5">
                <Badge tone="primary">应用个人风格</Badge>
                <p className="mt-1.5 text-[12px] leading-relaxed">{test.data.styled}</p>
              </div>
            </div>
          )}
          {test.data && <div className="text-[10px] text-muted/70">{test.data.disclaimer}</div>}
          {test.isError && (
            <div className="text-xs text-danger">{(test.error as ApiError).message}</div>
          )}
        </CardContent>
      </Card>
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
              <div key={index} className="rounded-md border border-warning/50 p-2 text-[12px]">
                <div className="flex items-center justify-between">
                  <span>{conflict.rule_a.rule}</span>
                  <Badge tone="warning">相似度 {conflict.similarity}</Badge>
                </div>
                <div className="mt-0.5 text-muted">{conflict.rule_b.rule}</div>
              </div>
            ))}
            <p className="text-[11px] text-muted">
              相似规则可能互相冲突：点击规则里的「合并」可把证据并入保留方。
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
            <RuleItem
              key={proposal.id}
              rule={{
                ...proposal,
                evidence_count: proposal.evidence.length,
                weight: 1,
                enabled: true,
                conflict_with: null,
                updated_at: proposal.created_at,
              }}
              proposalId={proposal.id}
            />
          ))
        ) : (
          <EmptyState
            title="没有待审核提案"
            hint="在文章编辑器点击「确认终稿」，系统会自动分析你的修改偏好"
          />
        )}
        {proposals.data?.length ? (
          <p className="text-[11px] text-muted">
            提案只有你采纳后才会生效；同一修改模式在多篇终稿重复出现时置信度会自动提升。
          </p>
        ) : null}
      </CardContent>
    </Card>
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

type TabKey = "overview" | "rules" | "proposals" | "drafts" | "evolution" | "import";

const TABS: Array<{ key: TabKey; label: string }> = [
  { key: "overview", label: "概览" },
  { key: "rules", label: "规则" },
  { key: "proposals", label: "待审核" },
  { key: "drafts", label: "历史终稿" },
  { key: "evolution", label: "进化记录" },
  { key: "import", label: "范文导入" },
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
      {tab === "drafts" && <FinalDraftsTab />}
      {tab === "evolution" && <EvolutionTab />}
      {tab === "import" && <ImportTab />}
    </div>
  );
}
