import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, History, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle, EmptyState, Spinner } from "@/components/ui/Card";
import { Textarea } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import type { LearnedStyleRuleData, StyleLearningSampleData } from "@/lib/types";
import { cn, formatTime } from "@/lib/utils";

const STATUS_LABEL: Record<string, string> = {
  proposed: "待确认",
  approved: "已生效",
  disabled: "已禁用",
};

const STATUS_TONE: Record<string, string> = {
  proposed: "bg-amber-50 text-amber-700 border-amber-200",
  approved: "bg-emerald-50 text-emerald-700 border-emerald-200",
  disabled: "bg-slate-100 text-slate-500 border-slate-200",
};

function errorText(error: unknown): string {
  return error instanceof ApiError ? error.message : String(error);
}

function LearnedRuleCard({
  rule,
  onChanged,
}: {
  rule: LearnedStyleRuleData;
  onChanged: () => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const [ruleText, setRuleText] = useState(rule.learned_rule);
  const [expanded, setExpanded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    setRuleText(rule.learned_rule);
  }, [rule.learned_rule]);

  const detailQuery = useQuery({
    queryKey: ["learned-style-rule", rule.id],
    queryFn: () => api.getLearnedStyleRule(rule.id),
    enabled: expanded,
  });

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    try {
      await fn();
      await onChanged();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const detail = detailQuery.data;

  return (
    <div className="rounded-lg border border-border bg-white p-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-600">
          {rule.label || rule.field}
        </span>
        <span
          className={cn(
            "rounded border px-1.5 py-0.5 text-[11px]",
            STATUS_TONE[rule.status] ?? STATUS_TONE.proposed,
          )}
        >
          {STATUS_LABEL[rule.status] ?? rule.status}
        </span>
        <span className="text-[11px] text-muted">
          置信度 {Math.round((rule.confidence || 0) * 100)}% · {rule.sample_count} 篇样本
          {rule.article_type ? ` · ${rule.article_type}` : " · 全局"}
          {rule.manually_edited ? " · 已手改" : ""}
        </span>
      </div>

      {editing ? (
        <Textarea
          className="mt-2 min-h-16 text-[12px]"
          value={ruleText}
          onChange={(e) => setRuleText(e.target.value)}
        />
      ) : (
        <div className="mt-2 whitespace-pre-wrap text-[12.5px]">{rule.learned_rule}</div>
      )}
      <div className="mt-1 text-[11px] text-muted">{rule.evidence || rule.description}</div>

      {error && <div className="mt-1 text-[11px] text-danger">{error}</div>}

      <div className="mt-2 flex flex-wrap gap-1.5">
        {editing ? (
          <>
            <Button
              size="sm"
              disabled={busy || !ruleText.trim()}
              onClick={() =>
                run(async () => {
                  await api.updateLearnedStyleRule(rule.id, { learned_rule: ruleText.trim() });
                  setEditing(false);
                })
              }
            >
              保存修改
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              onClick={() => {
                setEditing(false);
                setRuleText(rule.learned_rule);
              }}
            >
              取消
            </Button>
          </>
        ) : (
          <Button size="sm" variant="outline" onClick={() => setEditing(true)}>
            手动调整
          </Button>
        )}
        {rule.status !== "approved" && (
          <Button
            size="sm"
            disabled={busy}
            onClick={() => run(() => api.approveLearnedStyleRule(rule.id))}
          >
            确认生效
          </Button>
        )}
        {rule.status !== "disabled" && (
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => run(() => api.disableLearnedStyleRule(rule.id))}
          >
            禁用
          </Button>
        )}
        <Button
          size="sm"
          variant="outline"
          disabled={busy}
          onClick={() => setExpanded((value) => !value)}
        >
          <History className="h-3.5 w-3.5" />
          {expanded ? "收起来源与版本" : "来源样本与版本"}
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={busy}
          onClick={() => run(() => api.deleteLearnedStyleRule(rule.id))}
        >
          <Trash2 className="h-3.5 w-3.5" />
          删除
        </Button>
      </div>

      {expanded && (
        <div className="mt-2 space-y-2 rounded-md bg-slate-50 p-2 text-[11.5px]">
          {detailQuery.isLoading ? (
            <Spinner />
          ) : (
            <>
              <div>
                <div className="font-medium">来源样本（{detail?.source_sample_details?.length ?? 0}）</div>
                <div className="mt-1 space-y-1 text-muted">
                  {(detail?.source_sample_details ?? []).map((sample: StyleLearningSampleData) => (
                    <div key={sample.id} className="rounded border border-border bg-white p-1.5">
                      <div className="font-medium text-foreground">
                        {sample.final_title || sample.id}
                      </div>
                      <div>
                        {sample.article_type || "未指定类型"} · {sample.platform || "未指定平台"} ·{" "}
                        {sample.diff?.summary || "已记录差异"}
                      </div>
                    </div>
                  ))}
                  {!detail?.source_sample_details?.length && <div>暂无来源样本</div>}
                </div>
              </div>
              <div>
                <div className="font-medium">版本变化（{detail?.versions?.length ?? 0}）</div>
                <div className="mt-1 space-y-0.5 text-muted">
                  {(detail?.versions ?? []).map((version) => (
                    <div key={version.id}>
                      v{version.version} · {version.action} ·{" "}
                      {version.status ? `${version.status} · ` : ""}
                      {formatTime(version.created_at)}
                      {version.note ? ` · ${version.note}` : ""}
                    </div>
                  ))}
                </div>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}

export function AuthorStyleLearningPanel() {
  const queryClient = useQueryClient();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const samplesQuery = useQuery({
    queryKey: ["style-learning-samples"],
    queryFn: () => api.listStyleLearningSamples(),
  });
  const rulesQuery = useQuery({
    queryKey: ["learned-style-rules"],
    queryFn: () => api.listLearnedStyleRules(),
  });

  const invalidate = async () => {
    await queryClient.invalidateQueries({ queryKey: ["style-learning-samples"] });
    await queryClient.invalidateQueries({ queryKey: ["learned-style-rules"] });
  };

  const confirmMutation = useMutation({
    mutationFn: (id: string) => api.confirmStyleLearningSample(id),
    onSuccess: async () => {
      setError("");
      await invalidate();
    },
    onError: (err) => setError(errorText(err)),
  });

  const deleteSampleMutation = useMutation({
    mutationFn: (id: string) => api.deleteStyleLearningSample(id),
    onSuccess: async () => {
      setError("");
      await invalidate();
    },
    onError: (err) => setError(errorText(err)),
  });

  const analyze = async () => {
    setBusy(true);
    setError("");
    try {
      await api.analyzeStyleLearning();
      await invalidate();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const samples = samplesQuery.data?.items ?? [];
  const rules = rulesQuery.data?.items ?? [];

  return (
    <div className="space-y-3">
      <div className="rounded-lg border border-border bg-slate-50 p-3 text-[12px] text-muted">
        <div className="font-medium text-foreground">基于人工终稿的作者风格学习</div>
        <div className="mt-1">
          只有用户明确确认的终稿才作为高权重学习样本；至少 2 篇一致才会形成稳定规则，单篇特殊写法与文章主题词不会直接成为长期风格。
          学习规则需人工确认后才进入写作上下文，且本次显式指令始终优先于自动学习规则。
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-[12px] font-medium">
          人工终稿样本（{samples.length}）与学习规则（{rules.length}）
        </div>
        <Button size="sm" variant="outline" disabled={busy} onClick={analyze}>
          {busy ? "分析中…" : "重新分析已确认样本"}
        </Button>
      </div>
      {error && <div className="text-[12px] text-danger">{error}</div>}

      <div className="grid gap-3 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="text-[13px]">风格学习样本</CardTitle>
          </CardHeader>
          <CardContent className="space-y-2">
            {samplesQuery.isLoading ? (
              <Spinner />
            ) : samples.length === 0 ? (
              <EmptyState
                title="暂无终稿样本"
                hint="在文章版本历史中保存「已确认终稿」，系统会记录 AI 原稿与人工终稿差异。"
              />
            ) : (
              samples.map((sample) => (
                <div key={sample.id} className="rounded-lg border border-border bg-white p-2 text-[12px]">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="truncate font-medium">
                      {sample.final_title || sample.id}
                    </span>
                    <span
                      className={cn(
                        "rounded border px-1.5 py-0.5 text-[11px]",
                        sample.confirmed
                          ? STATUS_TONE.approved
                          : STATUS_TONE.proposed,
                      )}
                    >
                      {sample.confirmed ? "已确认样本" : "待确认"}
                    </span>
                  </div>
                  <div className="mt-0.5 text-[11px] text-muted">
                    {sample.article_type || "未指定类型"} · {sample.platform || "未指定平台"} ·{" "}
                    {sample.diff?.summary || "已记录差异"}
                    {sample.run_id ? ` · Run ${sample.run_id.slice(0, 8)}` : ""}
                  </div>
                  <div className="mt-1.5 flex gap-1.5">
                    {!sample.confirmed && (
                      <Button
                        size="sm"
                        disabled={confirmMutation.isPending}
                        onClick={() => confirmMutation.mutate(sample.id)}
                      >
                        <CheckCircle2 className="h-3.5 w-3.5" />
                        确认作为风格样本
                      </Button>
                    )}
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={deleteSampleMutation.isPending}
                      onClick={() => deleteSampleMutation.mutate(sample.id)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      删除
                    </Button>
                  </div>
                </div>
              ))
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-[13px]">作者风格学习规则</CardTitle>
          </CardHeader>
          <CardContent className="space-y-2">
            {rulesQuery.isLoading ? (
              <Spinner />
            ) : rules.length === 0 ? (
              <EmptyState
                title="暂无学习规则"
                hint="确认至少 2 篇风格一致的终稿样本后，系统会自动提出候选规则。"
              />
            ) : (
              rules.map((rule) => (
                <LearnedRuleCard key={rule.id} rule={rule} onChanged={invalidate} />
              ))
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
