import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle, EmptyState, Spinner } from "@/components/ui/Card";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import { AuthorStyleLearningPanel } from "@/components/settings/AuthorStyleLearningPanel";
import type {
  StyleCompareResult,
  StyleReferenceData,
  StyleRuleData,
} from "@/lib/types";
import { cn } from "@/lib/utils";

const STATUS_LABEL: Record<string, string> = {
  proposed: "待审核",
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

function RuleCard({
  rule,
  onSaved,
}: {
  rule: StyleRuleData;
  onSaved: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [ruleText, setRuleText] = useState(rule.rule);
  useEffect(() => {
    setRuleText(rule.rule);
  }, [rule.rule]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    try {
      await fn();
      onSaved();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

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
          置信度 {Math.round((rule.confidence || 0) * 100)}%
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
        <div className="mt-2 whitespace-pre-wrap text-[12.5px]">{rule.rule}</div>
      )}
      <div className="mt-1 text-[11px] text-muted">
        {rule.description || rule.evidence}
      </div>

      {error && <div className="mt-1 text-[11px] text-danger">{error}</div>}

      <div className="mt-2 flex flex-wrap gap-1.5">
        {editing ? (
          <>
            <Button
              size="sm"
              disabled={busy || !ruleText.trim()}
              onClick={() =>
                run(async () => {
                  await api.updateStyleRule(rule.id, { rule: ruleText.trim() });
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
                setRuleText(rule.rule);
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
            onClick={() => run(() => api.approveStyleRule(rule.id))}
          >
            批准生效
          </Button>
        )}
        {rule.status !== "disabled" && (
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => run(() => api.disableStyleRule(rule.id))}
          >
            禁用
          </Button>
        )}
        <Button
          size="sm"
          variant="outline"
          disabled={busy}
          onClick={() => run(() => api.deleteStyleRule(rule.id))}
        >
          <Trash2 className="h-3.5 w-3.5" />
          删除
        </Button>
      </div>
    </div>
  );
}

function ReferenceDetail({
  reference,
  onChanged,
}: {
  reference: StyleReferenceData;
  onChanged: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [compareContent, setCompareContent] = useState("");
  const [compareArticleId, setCompareArticleId] = useState("");
  const [comparison, setComparison] = useState<StyleCompareResult | null>(null);

  useEffect(() => {
    setCompareContent("");
    setCompareArticleId("");
    setComparison(null);
    setError("");
  }, [reference.id]);

  const rules = reference.rules ?? [];
  const features = reference.features;

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    try {
      await fn();
      onChanged();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-3">
      <Card>
        <CardHeader className="flex flex-row items-center justify-between gap-2">
          <div>
            <CardTitle className="text-[13px]">{reference.title || "未命名范文"}</CardTitle>
            <div className="mt-0.5 text-[11px] text-muted">
              {reference.platform || "未指定平台"} · {reference.char_count} 字 ·{" "}
              {reference.enabled ? "启用中" : "已停用"} · 规则 {reference.rule_counts?.total ?? rules.length} 条
            </div>
          </div>
          <div className="flex flex-wrap gap-1.5">
            <Button
              size="sm"
              disabled={busy}
              onClick={() => run(() => api.analyzeStyleReference(reference.id))}
            >
              {busy ? "分析中…" : "重新提取风格"}
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              onClick={() =>
                run(() =>
                  api.updateStyleReference(reference.id, { enabled: !reference.enabled }),
                )
              }
            >
              {reference.enabled ? "停用范文" : "启用范文"}
            </Button>
          </div>
        </CardHeader>
        <CardContent className="space-y-2">
          {error && <div className="text-[12px] text-danger">{error}</div>}
          <div className="grid gap-2 text-[12px] sm:grid-cols-2">
            <div className="rounded-md bg-slate-50 p-2">
              <div className="font-medium">结构化特征</div>
              <div className="mt-1 space-y-0.5 text-muted">
                <div>自称：{features?.self_reference || "—"}</div>
                <div>句长：{features?.sentence_length || "—"}</div>
                <div>段落：{features?.paragraph_habit || "—"}</div>
                <div>观点：{features?.opinion_expression || "—"}</div>
                <div>口语化：{features?.colloquial_level || "—"}</div>
                <div>Emoji：{features?.emoji_usage || "—"}</div>
                <div>标题：{features?.title_habit || "—"}</div>
                <div>
                  常用词：
                  {(features?.common_vocabulary || []).join("、") || "—"}
                </div>
              </div>
            </div>
            <div className="rounded-md bg-slate-50 p-2">
              <div className="font-medium">风格规则（人工批准后才注入 Prompt）</div>
              <div className="mt-1 text-muted">
                范文原文仅用于离线特征提取，不会整篇粘贴进 Prompt。
              </div>
              <div className="mt-1 text-muted">
                开场：{features?.opening_pattern || "—"}
              </div>
              <div className="text-muted">结尾：{features?.ending_pattern || "—"}</div>
            </div>
          </div>
        </CardContent>
      </Card>

      <div className="space-y-2">
        <div className="text-[12px] font-medium">风格规则提案 / 生效规则</div>
        {rules.length === 0 ? (
          <EmptyState title="暂无规则" hint="点击「重新提取风格」生成结构化规则提案。" />
        ) : (
          <div className="grid gap-2">
            {rules.map((rule) => (
              <RuleCard key={rule.id} rule={rule} onSaved={onChanged} />
            ))}
          </div>
        )}
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="text-[13px]">范文与生成文章对比</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2">
          <div className="grid gap-2 sm:grid-cols-[1fr_160px]">
            <Textarea
              className="min-h-20"
              placeholder="粘贴生成文章正文，或填写下面的文章 ID"
              value={compareContent}
              onChange={(e) => setCompareContent(e.target.value)}
            />
            <Input
              placeholder="文章 ID（可选）"
              value={compareArticleId}
              onChange={(e) => setCompareArticleId(e.target.value)}
            />
          </div>
          <Button
            size="sm"
            variant="outline"
            disabled={busy || (!compareContent.trim() && !compareArticleId.trim())}
            onClick={() =>
              run(async () => {
                const result = await api.compareStyleReference(reference.id, {
                  content: compareContent.trim() ? compareContent : undefined,
                  article_id: compareArticleId.trim() || undefined,
                });
                setComparison(result);
              })
            }
          >
            开始对比
          </Button>
          {comparison && (
            <div className="space-y-1 rounded-md bg-slate-50 p-2 text-[12px]">
              <div>
                风格匹配度：{Math.round(comparison.summary.style_match_score * 100)}% · 匹配{" "}
                {comparison.summary.matched_dimensions}/
                {comparison.summary.total_text_dimensions} 个维度
              </div>
              {comparison.differences.map((item) => (
                <div key={item.metric} className="text-muted">
                  <span className="font-medium text-foreground">{item.label}：</span>
                  {item.message}
                </div>
              ))}
              <div className="text-[11px] text-muted">{comparison.note}</div>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

export function StyleLearningPanel() {
  const queryClient = useQueryClient();
  const refsQuery = useQuery({
    queryKey: ["style-references"],
    queryFn: () => api.listStyleReferences(),
  });
  const [selectedId, setSelectedId] = useState<string>("");
  const references = useMemo(() => refsQuery.data?.items ?? [], [refsQuery.data]);
  const selected = references.find((item) => item.id === selectedId) ?? null;

  const detailQuery = useQuery({
    queryKey: ["style-reference", selectedId],
    queryFn: () => api.getStyleReference(selectedId),
    enabled: Boolean(selectedId),
  });
  const detail = detailQuery.data ?? selected;

  const [title, setTitle] = useState("");
  const [platform, setPlatform] = useState("wechat");
  const [source, setSource] = useState("manual");
  const [content, setContent] = useState("");
  const [error, setError] = useState("");

  const invalidate = async () => {
    await queryClient.invalidateQueries({ queryKey: ["style-references"] });
    if (selectedId) {
      await queryClient.invalidateQueries({ queryKey: ["style-reference", selectedId] });
    }
  };

  const createMutation = useMutation({
    mutationFn: () =>
      api.createStyleReference({
        title: title.trim() || "未命名范文",
        platform,
        source,
        content,
      }),
    onSuccess: async (created) => {
      setTitle("");
      setContent("");
      setError("");
      await queryClient.invalidateQueries({ queryKey: ["style-references"] });
      setSelectedId(created.id);
    },
    onError: (err) => setError(errorText(err)),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => api.deleteStyleReference(id),
    onSuccess: async (_result, id) => {
      if (selectedId === id) setSelectedId("");
      await queryClient.invalidateQueries({ queryKey: ["style-references"] });
    },
    onError: (err) => setError(errorText(err)),
  });

  return (
    <div className="space-y-4">
      <div className="rounded-lg border border-border bg-slate-50 p-3 text-[12px] text-muted">
        <div className="font-medium text-foreground">风格优先级（冲突不会静默覆盖）</div>
        <div className="mt-1">
          事实约束 &gt; 用户显式创作指令 &gt; 用户作者风格 &gt; 平台表达规范 &gt; 文章类型默认表达建议
        </div>
        <div className="mt-1">
          导入范文后只提取结构化风格特征并生成规则提案；必须人工批准后才会作为作者侧补充规则进入 Prompt，范文原文不会直接塞进每次 Prompt。
        </div>
      </div>

      <AuthorStyleLearningPanel />

      <div className="grid gap-4 lg:grid-cols-[300px_1fr]">
        <div className="space-y-3">
          <Card>
            <CardHeader>
              <CardTitle className="text-[13px]">导入范文参考</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2">
              <Input
                placeholder="范文标题"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
              />
              <div className="grid grid-cols-2 gap-2">
                <Select value={platform} onChange={(e) => setPlatform(e.target.value)}>
                  <option value="wechat">微信公众号</option>
                  <option value="x">Twitter / X</option>
                  <option value="markdown_blog">Markdown 博客</option>
                  <option value="generic">通用</option>
                </Select>
                <Select value={source} onChange={(e) => setSource(e.target.value)}>
                  <option value="manual">粘贴导入</option>
                  <option value="wechat">公众号文章</option>
                  <option value="url">链接抓取</option>
                </Select>
              </div>
              <Textarea
                className="min-h-32"
                placeholder="粘贴一篇你认可的公众号/博客文章正文（只用于提取风格特征）"
                value={content}
                onChange={(e) => setContent(e.target.value)}
              />
              {error && <div className="text-[12px] text-danger">{error}</div>}
              <Button
                size="sm"
                disabled={createMutation.isPending || content.trim().length < 50}
                onClick={() => createMutation.mutate()}
              >
                {createMutation.isPending ? "导入中…" : "导入并提取特征"}
              </Button>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="text-[13px]">参考范文列表</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2">
              {refsQuery.isLoading ? (
                <Spinner />
              ) : references.length === 0 ? (
                <div className="text-[12px] text-muted">尚未导入范文</div>
              ) : (
                references.map((item) => (
                  <div
                    key={item.id}
                    className={cn(
                      "cursor-pointer rounded-md border p-2 text-[12px] transition-colors",
                      selectedId === item.id
                        ? "border-primary bg-primary/5"
                        : "border-border hover:border-primary/40",
                    )}
                    onClick={() => setSelectedId(item.id)}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-medium">
                        {item.title || "未命名范文"}
                      </span>
                      <button
                        type="button"
                        className="text-muted hover:text-danger"
                        onClick={(e) => {
                          e.stopPropagation();
                          deleteMutation.mutate(item.id);
                        }}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                    <div className="mt-0.5 text-[11px] text-muted">
                      {item.platform} · {item.char_count} 字 ·{" "}
                      {item.enabled ? "启用" : "停用"} · 待审 {item.rule_counts?.proposed ?? 0}
                    </div>
                  </div>
                ))
              )}
            </CardContent>
          </Card>
        </div>

        <div>
          {detailQuery.isLoading && selectedId ? (
            <Spinner />
          ) : detail ? (
            <ReferenceDetail reference={detail} onChanged={invalidate} />
          ) : (
            <EmptyState
              title="选择或导入一篇范文"
              hint="提取结构化作者特征，审核规则提案，并可与生成文章做风格对比。"
            />
          )}
        </div>
      </div>
    </div>
  );
}
