import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  CircleAlert,
  FileCheck2,
  Sparkles,
  XCircle,
} from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { Badge, Spinner } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { DiffViewer } from "@/components/ui/DiffViewer";
import { Input, Select } from "@/components/ui/Input";
import { api, ApiError } from "@/lib/api";
import type { StyleProposalItem } from "@/lib/types";
import { useUiStore } from "@/stores/ui";

const PLATFORM_OPTIONS = [
  { value: "wechat", label: "微信公众号" },
  { value: "blog", label: "技术博客" },
  { value: "zhihu", label: "知乎专栏" },
  { value: "juejin", label: "掘金社区" },
  { value: "x", label: "X / Twitter 推文串" },
  { value: "generic", label: "通用平台" },
];

const ARTICLE_TYPE_OPTIONS = [
  { value: "project_recommendation", label: "技术项目推荐" },
  { value: "tutorial", label: "技术教程" },
  { value: "deep_analysis", label: "技术深度分析" },
  { value: "hot_take", label: "行业热点解读" },
  { value: "opinion_commentary", label: "个人观点评论" },
  { value: "product_experience", label: "产品体验分享" },
  { value: "technical_explainer", label: "技术原理解释" },
  { value: "product_comparison", label: "产品/竞品对比" },
  { value: "", label: "通用文章" },
];

export function FinalDraftPanel({
  articleId,
  hasUnsavedEdits,
  onEnsureSaved,
  onOpenDeai,
  onOpenTitles,
  onConfirmed,
}: {
  articleId: string;
  hasUnsavedEdits: boolean;
  onEnsureSaved: () => Promise<void>;
  onOpenDeai?: () => void;
  onOpenTitles?: () => void;
  onConfirmed?: () => void;
}) {
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);
  const [platform, setPlatform] = useState("wechat");
  const [articleType, setArticleType] = useState("project_recommendation");
  const [note, setNote] = useState("");
  const [confirmResult, setConfirmResult] = useState<{
    versionNo: number;
    proposalsCreated: number;
  } | null>(null);

  const preview = useQuery({
    queryKey: ["final-preview", articleId],
    queryFn: async () => {
      if (hasUnsavedEdits) await onEnsureSaved();
      return api.previewFinalDraft(articleId);
    },
    enabled: Boolean(articleId),
  });

  useEffect(() => {
    if (preview.data) {
      if (preview.data.platform && preview.data.platform !== "generic") {
        setPlatform(preview.data.platform);
      }
      if (preview.data.article_type) {
        setArticleType(preview.data.article_type);
      }
    }
  }, [preview.data]);

  const proposals = useQuery({
    queryKey: ["style", "proposals"],
    queryFn: () => api.styleProposals("PENDING"),
  });

  const confirmMutation = useMutation({
    mutationFn: async () => {
      if (hasUnsavedEdits) await onEnsureSaved();
      return api.confirmFinalDraft({
        article_id: articleId,
        platform,
        article_type: articleType,
        note: note.trim(),
      });
    },
    onSuccess: (res) => {
      setConfirmResult({
        versionNo: res.draft.version_no,
        proposalsCreated: res.proposals_created,
      });
      queryClient.invalidateQueries({ queryKey: ["final-preview", articleId] });
      queryClient.invalidateQueries({ queryKey: ["article", articleId] });
      queryClient.invalidateQueries({ queryKey: ["versions", articleId] });
      queryClient.invalidateQueries({ queryKey: ["style"] });
      onConfirmed?.();
      pushToast({
        tone: "success",
        title: `终稿已确认（快照 v${res.draft.version_no}）`,
        description:
          res.proposals_created > 0
            ? `已自动分析修改偏好，生成 ${res.proposals_created} 条待审核风格规则提案`
            : "终稿快照已归入个人原创语料库",
      });
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "确认终稿失败", description: (err as ApiError).message }),
  });

  const decideProposal = useMutation({
    mutationFn: async ({ id, action }: { id: string; action: "approve" | "reject" }): Promise<unknown> =>
      action === "approve" ? api.approveProposal(id) : api.rejectProposal(id),
    onSuccess: (_res, vars) => {
      queryClient.invalidateQueries({ queryKey: ["style"] });
      pushToast({
        tone: "success",
        title: vars.action === "approve" ? "已采纳为个人风格规则" : "已拒绝该提案",
      });
    },
  });

  if (preview.isPending) {
    return (
      <div className="flex justify-center py-10">
        <Spinner />
      </div>
    );
  }

  if (preview.isError || !preview.data) {
    return (
      <div className="rounded-md bg-danger-bg p-3 text-xs text-danger">
        加载终稿检查单失败：{((preview.error as ApiError) ?? new Error("未知错误")).message}
      </div>
    );
  }

  const data = preview.data;
  const articleProposals: StyleProposalItem[] = (proposals.data ?? []).slice(0, 6);

  return (
    <div className="space-y-3.5">
      {/* 终稿确认前五项核对清单 */}
      <div className="rounded-lg border border-border bg-muted-bg/30 p-3">
        <div className="mb-2 text-xs font-semibold text-foreground">终稿确认前状态核对</div>
        <div className="grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
          <div className="flex items-center justify-between rounded-md border border-border bg-white px-2.5 py-2">
            <span className="text-muted">当前文章版本</span>
            <span className="font-semibold">
              v{data.current_version_no}（{data.word_count} 字）
            </span>
          </div>

          <div className="flex items-center justify-between rounded-md border border-border bg-white px-2.5 py-2">
            <span className="text-muted">AI 初稿基准</span>
            {data.ai_draft_version_no ? (
              <Badge tone="primary">v{data.ai_draft_version_no}</Badge>
            ) : (
              <Badge tone="muted">纯人工撰写（无 AI 初稿）</Badge>
            )}
          </div>

          <div className="flex items-center justify-between rounded-md border border-border bg-white px-2.5 py-2">
            <span className="text-muted">是否已去 AI 味</span>
            <div className="flex items-center gap-1.5">
              {data.deai_applied ? (
                <span className="inline-flex items-center gap-1 font-medium text-success">
                  <CheckCircle2 size={13} /> 已完成
                </span>
              ) : (
                <>
                  <span className="inline-flex items-center gap-1 text-warning">
                    <CircleAlert size={13} /> 未执行
                  </span>
                  {onOpenDeai && (
                    <button
                      type="button"
                      onClick={onOpenDeai}
                      className="cursor-pointer text-[11px] text-primary hover:underline"
                    >
                      去处理
                    </button>
                  )}
                </>
              )}
            </div>
          </div>

          <div className="flex items-center justify-between rounded-md border border-border bg-white px-2.5 py-2">
            <span className="text-muted">是否已选择标题</span>
            <div className="flex items-center gap-1.5">
              {data.title_selected ? (
                <span className="inline-flex items-center gap-1 font-medium text-success">
                  <CheckCircle2 size={13} /> 已确认标题
                </span>
              ) : (
                <>
                  <span className="inline-flex items-center gap-1 text-warning">
                    <CircleAlert size={13} /> 默认未命名
                  </span>
                  {onOpenTitles && (
                    <button
                      type="button"
                      onClick={onOpenTitles}
                      className="cursor-pointer text-[11px] text-primary hover:underline"
                    >
                      去选标题
                    </button>
                  )}
                </>
              )}
            </div>
          </div>
        </div>

        <div className="mt-2 rounded-md border border-border bg-white px-2.5 py-2 text-xs">
          <span className="text-muted">终稿标题：</span>
          <span className="font-semibold text-foreground">{data.title}</span>
        </div>
      </div>

      {/* AI 初稿 vs 用户最终修改对照 */}
      <div className="space-y-2 rounded-lg border border-border bg-white p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-xs font-semibold">
            {data.ai_draft_version_no
              ? `AI 初稿（v${data.ai_draft_version_no}）vs 用户最终修改对照`
              : "当前终稿正文预览"}
          </span>
          {data.similarity_ratio !== null && data.ai_draft_version_no && (
            <span className="text-[11px] text-muted">
              与初稿相似度 {(data.similarity_ratio * 100).toFixed(0)}%
              {data.chapter_reorg ? " · 含章节重组" : ""}
            </span>
          )}
        </div>

        {data.ai_draft_version_no ? (
          <DiffViewer
            segments={data.diff_segments}
            leftLabel={`AI 初稿 (v${data.ai_draft_version_no})`}
            rightLabel="用户最终修改"
            defaultMode="split"
            maxHeight="18rem"
          />
        ) : (
          <pre className="max-h-48 overflow-y-auto whitespace-pre-wrap rounded bg-muted-bg/40 p-2.5 font-mono text-[11.5px] text-foreground">
            {data.content || "（正文为空）"}
          </pre>
        )}
      </div>

      {/* 归档配置与确认按钮 */}
      <div className="space-y-2.5 rounded-lg border border-border bg-white p-3">
        <div className="grid grid-cols-2 gap-2">
          <div>
            <label className="mb-1 block text-[11px] text-muted">目标平台（用于隔离风格画像）</label>
            <Select value={platform} onChange={(e) => setPlatform(e.target.value)}>
              {PLATFORM_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </Select>
          </div>
          <div>
            <label className="mb-1 block text-[11px] text-muted">文章类型</label>
            <Select value={articleType} onChange={(e) => setArticleType(e.target.value)}>
              {ARTICLE_TYPE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </Select>
          </div>
        </div>
        <Input
          placeholder="终稿备注（可选，如：精简了开头套话，补充了基准测试结论）"
          value={note}
          onChange={(e) => setNote(e.target.value)}
        />

        <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
          <span className="text-[11px] text-muted">
            确认后将保存不可变终稿快照、入库原创语料并自动提炼待审核风格规则提案。
          </span>
          <Button
            onClick={() => confirmMutation.mutate()}
            disabled={confirmMutation.isPending || !data.content.trim()}
          >
            {confirmMutation.isPending ? (
              <Spinner className="h-3.5 w-3.5 border-white border-t-transparent" />
            ) : (
              <FileCheck2 size={14} />
            )}
            {data.already_confirmed ? "再次确认新终稿快照" : "确认终稿并学习风格"}
          </Button>
        </div>
      </div>

      {/* 确认后生成的待审核规则提案即席审核 */}
      {(confirmResult || articleProposals.length > 0) && (
        <div className="space-y-2 rounded-lg border border-primary/30 bg-primary/[0.03] p-3">
          <div className="flex items-center justify-between">
            <span className="flex items-center gap-1.5 text-xs font-semibold text-primary">
              <Sparkles size={13} />
              待审核风格规则提案（{proposals.data?.length ?? 0} 条）
            </span>
            <Link to="/style" className="text-[11px] text-primary hover:underline">
              前往个人风格工场 →
            </Link>
          </div>
          {confirmResult && (
            <div className="text-[11.5px] text-muted">
              终稿快照 v{confirmResult.versionNo} 已保存；本次提取新增{" "}
              <strong className="text-foreground">{confirmResult.proposalsCreated}</strong>{" "}
              条待审核提案（需手动采纳后才生效）。
            </div>
          )}
          {articleProposals.map((prop) => (
            <div
              key={prop.id}
              className="flex items-start justify-between gap-2 rounded-md border border-border bg-white px-2.5 py-2 text-xs"
            >
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5">
                  <Badge tone="info">{prop.category}</Badge>
                  <span className="text-[11px] text-muted">置信度 {prop.confidence.toFixed(2)}</span>
                </div>
                <div className="mt-1 font-medium text-foreground">{prop.rule}</div>
              </div>
              <div className="flex shrink-0 gap-1">
                <Button
                  size="sm"
                  onClick={() => decideProposal.mutate({ id: prop.id, action: "approve" })}
                  disabled={decideProposal.isPending}
                >
                  <CheckCircle2 size={11} /> 采纳
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => decideProposal.mutate({ id: prop.id, action: "reject" })}
                  disabled={decideProposal.isPending}
                >
                  <XCircle size={11} /> 拒绝
                </Button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
