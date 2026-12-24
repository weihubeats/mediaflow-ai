import type { ReactNode } from "react";

import { Badge, Card, CardContent, CardHeader, CardTitle } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import type {
  ArticleDetail,
  FinalArticleData,
  GenerationJobDetail,
  ValidationReportData,
} from "@/lib/types";
import { resolveWordMode } from "@/components/generation/WordModeField";
import { cn, formatDuration } from "@/lib/utils";
import type { RunWorkbenchTab } from "./workbenchTypes";

const ARTICLE_TYPE_LABELS: Record<string, string> = {
  project_recommendation: "技术项目推荐",
  tutorial: "教程",
  deep_analysis: "深度分析",
  hot_take: "热点观点",
  opinion_commentary: "观点评论",
  product_experience: "产品体验",
  technical_explainer: "技术原理解释",
  product_comparison: "产品对比",
  tech_analysis: "技术分析",
  deep_review: "深度解读",
  news_brief: "资讯简报",
};

const PLATFORM_LABELS: Record<string, string> = {
  wechat: "微信公众号",
  zhihu: "知乎",
  x: "X / Twitter",
  twitter: "X / Twitter",
  wordpress: "WordPress",
  xiaohongshu: "小红书",
  local_markdown: "本地 Markdown",
  generic: "通用",
};

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function countTextWords(content: string): number {
  const text = content || "";
  const cjk = text.match(/[\u4e00-\u9fff\u3400-\u4dbf]/g)?.length ?? 0;
  const nonCjk = text.replace(/[\u4e00-\u9fff\u3400-\u4dbf]/g, " ");
  const words = nonCjk.split(/[^A-Za-z0-9_'-]+/).filter(Boolean).length;
  return cjk + words;
}

function validationTone(status?: string): "success" | "warning" | "danger" | "muted" {
  if (status === "PASSED" || status === "PASS") return "success";
  if (status === "WARNING" || status === "WARN") return "warning";
  if (status === "BLOCKED" || status === "FAIL") return "danger";
  return "muted";
}

function findTitle(job: GenerationJobDetail, articleDetail?: ArticleDetail | null): string {
  const finalArticle = job.final_article as FinalArticleData | null;
  if (finalArticle?.title) return finalArticle.title;
  if (articleDetail?.title) return articleDetail.title;
  const selected = job.title_set?.candidates?.find(
    (item) => item.id === job.title_set?.selected_candidate_id,
  );
  if (selected?.title) return selected.title;
  const recommended = job.title_set?.candidates?.find(
    (item) => item.id === job.title_set?.recommended_candidate_id,
  );
  return recommended?.title ?? "";
}

function findActualWords(job: GenerationJobDetail, articleDetail?: ArticleDetail | null): number {
  const finalArticle = job.final_article as FinalArticleData | null;
  if (typeof finalArticle?.word_count === "number" && finalArticle.word_count > 0) {
    return finalArticle.word_count;
  }
  if (articleDetail?.content) return countTextWords(articleDetail.content);
  return 0;
}

function findGenerationVersion(
  job: GenerationJobDetail,
  articleDetail?: ArticleDetail | null,
): string {
  if (articleDetail) return `文章 v${articleDetail.current_version_no}`;
  const record = job as unknown as Record<string, unknown>;
  const version =
    record.article_version_no ??
    record.current_version_no ??
    asRecord(asRecord(job.artifacts).publishing).version_no;
  if (typeof version === "number" && version > 0) return `文章 v${version}`;
  const selectedId = job.final_article?.title_candidate_id || job.title_set?.selected_candidate_id;
  if (selectedId) return `候选 ${selectedId}`;
  return job.article_id ? `文章 ${job.article_id}` : "—";
}

export function RunOverviewTab({
  job,
  validation,
  articleDetail,
  onOpenTab,
  stageProgress,
  stageDetail,
}: {
  job: GenerationJobDetail;
  validation: ValidationReportData | null;
  articleDetail?: ArticleDetail | null;
  onOpenTab: (tab: RunWorkbenchTab) => void;
  stageProgress: ReactNode;
  stageDetail: ReactNode;
}) {
  const finalArticle = job.final_article as FinalArticleData | null;
  const qualityStatus =
    validation?.status ?? finalArticle?.gate_status ?? "未校验";
  const qualityTone = validationTone(qualityStatus);
  const title = findTitle(job, articleDetail);
  const actualWords = findActualWords(job, articleDetail);
  const wordMode = resolveWordMode(job.config);
  const articleTypeLabel = ARTICLE_TYPE_LABELS[job.article_type] ?? job.article_type;
  const platformLabel = PLATFORM_LABELS[job.platform] ?? job.platform;
  const duration =
    typeof job.total_duration_ms === "number" && job.total_duration_ms > 0
      ? formatDuration(job.total_duration_ms)
      : "—";
  const modelText = job.model
    ? `${job.model}${job.provider_name ? ` · ${job.provider_name}` : ""}`
    : job.provider_name || "—";
  const versionText = findGenerationVersion(job, articleDetail);
  const contentHash =
    validation?.content_hash ||
    finalArticle?.content_hash ||
    String(asRecord(asRecord(job.artifacts).final_quality_gate).content_hash || "");

  const metrics: Array<{
    label: string;
    value: ReactNode;
    hint?: string;
    tone?: "success" | "warning" | "danger" | "muted" | "info";
  }> = [
    {
      label: "最终标题",
      value: title || "尚未生成标题",
      hint: job.title_set?.selected_candidate_id
        ? `已选候选 ${job.title_set.selected_candidate_id}`
        : undefined,
    },
    {
      label: "文章类型",
      value: articleTypeLabel,
      hint: articleTypeLabel !== job.article_type ? job.article_type : undefined,
    },
    {
      label: "发布平台",
      value: platformLabel,
      hint: platformLabel !== job.platform ? job.platform : undefined,
    },
    {
      label: wordMode === "free" ? "实际字数（自由写作）" : "目标字数 / 实际字数",
      value:
        wordMode === "free"
          ? `${actualWords || "—"} 字`
          : `${job.target_words ?? "—"} 字 / ${actualWords || "—"} 字`,
      hint:
        wordMode === "free"
          ? "未启用字数约束：篇幅由内容决定"
          : actualWords && job.target_words
            ? actualWords >= job.target_words
              ? `已超目标 ${actualWords - job.target_words} 字`
              : `距目标还差 ${job.target_words - actualWords} 字`
            : undefined,
    },
    {
      label: "质量状态",
      value: (
        <Badge tone={qualityTone}>{qualityStatus}</Badge>
      ),
      hint:
        validation?.publishable === false
          ? "不可直接发布"
          : validation?.requires_confirmation
            ? "需人工确认后发布"
            : validation?.publishable
              ? "可发布"
              : undefined,
    },
    {
      label: "使用模型",
      value: modelText,
      hint: job.config_snapshot?.mode ? `配置模式 ${job.config_snapshot.mode}` : undefined,
    },
    {
      label: "总耗时",
      value: duration,
      hint:
        job.total_input_tokens + job.total_output_tokens > 0
          ? `Tokens ${job.total_input_tokens} / ${job.total_output_tokens}`
          : undefined,
    },
    {
      label: "生成版本",
      value: versionText,
      hint: contentHash ? `内容指纹 ${contentHash.slice(0, 12)}` : undefined,
    },
  ];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <div className="text-sm font-semibold text-foreground">终稿与发布概览</div>
          <div className="mt-0.5 text-[11.5px] text-muted">
            终稿状态、发布信息与关键产物集中核对；标题与正文在各自工作区独立维护。
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Button size="sm" variant="outline" onClick={() => onOpenTab("titles")}>
            前往标题管理
          </Button>
          <Button size="sm" variant="outline" onClick={() => onOpenTab("editor")}>
            进入正文编辑
          </Button>
          <Button size="sm" variant="outline" onClick={() => onOpenTab("quality")}>
            查看质量诊断
          </Button>
        </div>
      </div>

      {qualityStatus === "BLOCKED" ? (
        <div className="rounded-md border border-danger/30 bg-danger-bg/50 px-3 py-2">
          <div className="text-[12px] font-semibold text-danger">
            质量门禁未通过：这篇草稿不能直接发布
          </div>
          <div className="mt-1 text-[11.5px] text-foreground">
            {validation?.blockers?.length
              ? `阻断 ${validation.blockers.length} 项：${validation.blockers
                  .slice(0, 3)
                  .map((item) => item.message)
                  .join("；")}`
              : "存在阻断级质量问题（结构错位、重复标题、事实不匹配等），请先修复或重新生成。"}
          </div>
          <Button
            size="sm"
            variant="outline"
            className="mt-2"
            onClick={() => onOpenTab("quality")}
          >
            处理阻断项
          </Button>
        </div>
      ) : null}

      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        {metrics.map((metric) => {
          const displayLabel =
            metric.label === "最终标题" && metric.value === "最终标题"
              ? "终稿标题"
              : metric.label;
          return (
            <Card key={metric.label}>
              <CardContent className="p-3">
                <div className="text-[11px] font-medium text-muted">{displayLabel}</div>
                <div
                  className={cn(
                    "mt-1 text-[13px] font-semibold leading-snug text-foreground",
                    metric.label === "最终标题" && "line-clamp-2",
                  )}
                >
                  {metric.value}
                </div>
                {metric.hint ? (
                  <div className="mt-1 truncate text-[10.5px] text-muted">{metric.hint}</div>
                ) : null}
              </CardContent>
            </Card>
          );
        })}
      </div>

      {validation?.summary ? (
        <div className="rounded-md border border-border bg-muted-bg/20 px-3 py-2 text-xs text-foreground">
          <span className="mr-1.5 font-medium text-muted">质量摘要：</span>
          {validation.summary}
        </div>
      ) : null}

      {stageProgress}

      {stageDetail}

      {job.style ? (
        <Card>
          <CardHeader className="py-2.5">
            <CardTitle className="text-xs">风格与生效快照</CardTitle>
          </CardHeader>
          <CardContent className="space-y-1.5 p-3 text-[11.5px] text-muted">
            <div>
              生效文章类型：
              <span className="text-foreground">
                {job.style.resolution?.article_type_label ||
                  job.style.article_type ||
                  job.article_type}
              </span>
            </div>
            {job.style.resolution?.summary ? (
              <div>风格解析：{job.style.resolution.summary}</div>
            ) : null}
            {job.style.resolution?.learned_rules?.length ? (
              <div className="flex flex-wrap gap-1">
                {job.style.resolution.learned_rules.map((rule, index) => (
                  <Badge key={`${rule}-${index}`} tone="muted">
                    {rule}
                  </Badge>
                ))}
              </div>
            ) : null}
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}
