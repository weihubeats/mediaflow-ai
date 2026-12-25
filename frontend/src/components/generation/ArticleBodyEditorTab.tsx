import { useMemo, useRef, useState, useEffect } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Eye,
  GitCompareArrows,
  ListTree,
  PenLine,
  Save,
} from "lucide-react";

import { MarkdownPreview } from "@/components/markdown/MarkdownPreview";
import { Badge } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Textarea } from "@/components/ui/Input";
import { DiffViewer } from "@/components/ui/DiffViewer";
import { computeLineDiff, computeTextMetrics } from "@/lib/diffUtils";
import type { ValidationIssueItem } from "@/lib/types";
import { cn, formatTime } from "@/lib/utils";
import type { EditorIssueFocus } from "./workbenchTypes";

type ViewMode = "split" | "edit" | "preview";

function saveStateTone(saveState: string): "success" | "warning" | "danger" | "info" {
  if (saveState.includes("失败") || saveState.includes("冲突")) return "danger";
  if (saveState.includes("未保存") || saveState.includes("编辑中")) return "warning";
  if (saveState.includes("保存中")) return "info";
  return "success";
}

function severityTone(severity?: string): "danger" | "warning" | "info" | "muted" {
  if (severity === "blocker") return "danger";
  if (severity === "warning") return "warning";
  if (severity === "suggestion") return "info";
  return "muted";
}

export function ArticleBodyEditorTab({
  articleId,
  title,
  content,
  baseline,
  dirty,
  saveState,
  saving,
  savingVersion,
  autoSaveEnabled,
  onToggleAutoSave,
  onChangeContent,
  onSave,
  onSaveVersion,
  onOpenTitles,
  onOpenQuality,
  qualityIssues,
  focusIssue,
  onLocateIssue,
  versionNo,
  loading,
}: {
  articleId?: string | null;
  title: string;
  content: string;
  baseline: string;
  dirty: boolean;
  saveState: string;
  saving: boolean;
  savingVersion?: boolean;
  autoSaveEnabled: boolean;
  onToggleAutoSave: (enabled: boolean) => void;
  onChangeContent: (content: string) => void;
  onSave: () => void;
  onSaveVersion?: () => void;
  onOpenTitles: () => void;
  onOpenQuality: () => void;
  qualityIssues: ValidationIssueItem[];
  focusIssue?: EditorIssueFocus | null;
  onLocateIssue?: (issue: ValidationIssueItem) => void;
  versionNo?: number | null;
  loading?: boolean;
}) {
  const [viewMode, setViewMode] = useState<ViewMode>("split");
  const [locatedMessage, setLocatedMessage] = useState<string | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const handledFocusNonceRef = useRef<number | null>(null);

  const metrics = useMemo(() => computeTextMetrics(content), [content]);
  const baselineMetrics = useMemo(() => computeTextMetrics(baseline), [baseline]);
  const diffSegments = useMemo(
    () => computeLineDiff(baseline, content),
    [baseline, content],
  );

  const chapters = useMemo(() => {
    const lines = content.split("\n");
    const result: Array<{ title: string; level: number; line: number; offset: number }> = [];
    let offset = 0;
    lines.forEach((line, index) => {
      const match = /^(#{1,6})\s+(.+?)\s*$/.exec(line.trim());
      if (match) {
        result.push({
          title: match[2],
          level: match[1].length,
          line: index + 1,
          offset,
        });
      }
      offset += line.length + 1;
    });
    return result;
  }, [content]);

  useEffect(() => {
    if (!focusIssue || handledFocusNonceRef.current === focusIssue.nonce) return;
    if (!content.trim()) return;
    handledFocusNonceRef.current = focusIssue.nonce;
    const issue = focusIssue.issue;
    const excerpt = (issue.excerpt || "").trim();
    const location = (issue.location || "").trim();
    let foundAt = -1;
    let matchLength = 0;
    if (excerpt) {
      foundAt = content.indexOf(excerpt);
      matchLength = excerpt.length;
    }
    if (foundAt < 0 && location) {
      const lineMatch = /^(?:line|paragraph)[-:\s]*(\d+)$/i.exec(location);
      const sectionMatch = /^(?:heading|section)[-:\s]*(\d+)$/i.exec(location);
      const lines = content.split("\n");
      if (lineMatch) {
        const lineNo = Math.max(1, Number(lineMatch[1]));
        let offset = 0;
        for (let idx = 0; idx < Math.min(lines.length, lineNo - 1); idx++) {
          offset += lines[idx].length + 1;
        }
        foundAt = offset;
        matchLength = lines[lineNo - 1]?.length ?? 0;
      } else if (sectionMatch) {
        const sectionNo = Math.max(1, Number(sectionMatch[1]));
        const headingLines = lines
          .map((line, idx) => ({ line, idx }))
          .filter((item) => /^#{1,6}\s+/.test(item.line.trim()));
        const target = headingLines[Math.min(sectionNo - 1, headingLines.length - 1)];
        if (target) {
          let offset = 0;
          for (let idx = 0; idx < target.idx; idx++) offset += lines[idx].length + 1;
          foundAt = offset;
          matchLength = target.line.length;
        }
      } else {
        foundAt = content.indexOf(location);
        matchLength = foundAt >= 0 ? location.length : 0;
      }
    }
    const textarea = textareaRef.current;
    if (foundAt >= 0 && textarea) {
      textarea.focus();
      textarea.setSelectionRange(foundAt, foundAt + Math.max(1, matchLength));
      const line = content.slice(0, foundAt).split("\n").length;
      textarea.scrollTop = Math.max(0, (line - 2) * 22);
      setLocatedMessage(`已定位到正文第 ${line} 行：${issue.message || issue.code || "质量问题"}`);
    } else {
      setLocatedMessage(
        `已记录定位目标，但未能在当前正文中精确匹配${location ? `「${location}」` : "问题片段"}，请按建议手动核对。`,
      );
    }
  }, [focusIssue, content]);

  const scrollToHeading = (offset: number, line: number) => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    textarea.focus();
    textarea.setSelectionRange(offset, Math.min(content.length, offset + 10));
    textarea.scrollTop = Math.max(0, (line - 2) * 22);
    textarea.scrollIntoView?.({ block: "center", behavior: "smooth" });
  };

  return (
    <div className="space-y-4" data-testid="body-editor-panel">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="text-sm font-semibold text-foreground">Markdown 正文工作区</div>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs">
            <span className="text-muted">文章标题（独立管理）：</span>
            <span className="font-semibold text-foreground">{title || "尚未设置标题"}</span>
            <Button size="sm" variant="outline" onClick={onOpenTitles}>
              前往标题管理
            </Button>
          </div>
          <div className="mt-1 text-[11px] text-muted">
            正文仅保存 Markdown 内容，不会修改标题；标题选择、编辑与版本记录在「标题管理」中完成。
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Button
            size="sm"
            variant={autoSaveEnabled ? "subtle" : "outline"}
            onClick={() => onToggleAutoSave(!autoSaveEnabled)}
          >
            {autoSaveEnabled ? "自动保存：开启" : "自动保存：关闭"}
          </Button>
          <span className="text-[10.5px] text-muted">自动保存状态</span>
          <Badge tone={saveStateTone(saveState)}>{saveState}</Badge>
          <Button
            size="sm"
            onClick={onSave}
            disabled={!articleId || saving || loading}
            title={articleId ? "保存正文（不保存标题）" : "当前 Run 尚未关联文章"}
          >
            <Save size={13} /> {saving ? "保存中…" : "保存正文"}
          </Button>
          {onSaveVersion ? (
            <Button
              size="sm"
              variant="outline"
              onClick={onSaveVersion}
              disabled={!articleId || savingVersion || loading}
            >
              {savingVersion ? "保存版本中…" : "存为版本"}
            </Button>
          ) : null}
        </div>
      </div>

      {!articleId ? (
        <div className="flex items-start gap-2 rounded-md border border-warning/40 bg-warning-bg/40 px-3 py-2 text-[11.5px] text-warning">
          <AlertTriangle size={14} className="mt-0.5 shrink-0" />
          当前 Run 尚未关联可落库文章，正文仅支持本地预览，无法保存。
        </div>
      ) : null}

      {loading ? (
        <div className="rounded-md border border-border bg-muted-bg/20 px-3 py-2 text-xs text-muted">
          正在加载文章正文…
        </div>
      ) : null}

      {locatedMessage ? (
        <div className="rounded-md border border-info/30 bg-info-bg/40 px-3 py-2 text-[11.5px] text-info">
          {locatedMessage}
        </div>
      ) : null}

      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-muted-bg/20 p-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <Button
            size="sm"
            variant={viewMode === "split" ? "default" : "outline"}
            onClick={() => setViewMode("split")}
          >
            <GitCompareArrows size={13} /> 并排编辑
          </Button>
          <Button
            size="sm"
            variant={viewMode === "edit" ? "default" : "outline"}
            onClick={() => setViewMode("edit")}
          >
            <PenLine size={13} /> 仅编辑
          </Button>
          <Button
            size="sm"
            variant={viewMode === "preview" ? "default" : "outline"}
            onClick={() => setViewMode("preview")}
          >
            <Eye size={13} /> 仅预览
          </Button>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted">
          <span>当前 {metrics.wordCount} 字</span>
          <span>段落 {metrics.paragraphs}</span>
          <span>标题 {metrics.headings}</span>
          {versionNo ? <span>文章 v{versionNo}</span> : null}
          {dirty ? <Badge tone="warning">有未保存修改</Badge> : <Badge tone="success">已同步</Badge>}
        </div>
      </div>

      <div className="grid gap-3 lg:grid-cols-[11rem_minmax(0,1fr)]">
        <nav
          aria-label="章节导航"
          className="rounded-lg border border-border bg-white p-2.5 text-[11.5px]"
        >
          <div className="mb-2 flex items-center gap-1.5 font-semibold text-foreground">
            <ListTree size={13} /> 章节导航
          </div>
          {chapters.length > 0 ? (
            <div className="max-h-72 space-y-0.5 overflow-y-auto">
              {chapters.map((chapter, index) => (
                <button
                  key={`${chapter.line}-${index}`}
                  type="button"
                  onClick={() => scrollToHeading(chapter.offset, chapter.line)}
                  className="block w-full cursor-pointer truncate rounded px-1.5 py-1 text-left text-muted hover:bg-muted-bg hover:text-primary"
                  style={{ paddingLeft: `${(chapter.level - 1) * 8 + 6}px` }}
                  title={chapter.title}
                >
                  {chapter.title}
                </button>
              ))}
            </div>
          ) : (
            <div className="text-[11px] text-muted">尚未识别到 Markdown 标题</div>
          )}
        </nav>

        <div
          className={cn(
            "grid min-w-0 gap-3",
            viewMode === "split" && "lg:grid-cols-2",
          )}
        >
          {viewMode !== "preview" ? (
            <section className="min-w-0 rounded-lg border border-border bg-white p-2.5">
              <div className="mb-1.5 flex items-center justify-between text-[11.5px]">
                <span className="font-semibold text-foreground">Markdown 编辑</span>
                <span className="text-[10.5px] text-muted">
                  {baselineMetrics.wordCount} 字 → {metrics.wordCount} 字
                </span>
              </div>
              <Textarea
                ref={textareaRef}
                aria-label="Markdown 正文编辑器"
                value={content}
                onChange={(event) => onChangeContent(event.target.value)}
                spellCheck={false}
                className="min-h-[26rem] resize-y font-mono text-[12px] leading-relaxed"
                placeholder="在此编辑 Markdown 正文…"
              />
            </section>
          ) : null}
          {viewMode !== "edit" ? (
            <section className="min-w-0 rounded-lg border border-border bg-white p-2.5">
              <div className="mb-1.5 flex items-center justify-between text-[11.5px]">
                <span className="font-semibold text-foreground">实时预览</span>
                <span className="text-[10.5px] text-muted">随正文输入实时更新</span>
              </div>
              <div className="max-h-[26rem] overflow-y-auto rounded border border-border bg-white p-3">
                <MarkdownPreview content={content} branded />
              </div>
            </section>
          ) : null}
        </div>
      </div>

      <section className="rounded-lg border border-border bg-white p-3">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-1.5 font-semibold text-foreground">
            <GitCompareArrows size={13} /> 编辑前后 Diff
          </div>
          <span className="text-[10.5px] text-muted">
            对比上次保存正文与当前编辑内容
          </span>
        </div>
        <DiffViewer
          segments={diffSegments}
          leftLabel="修改前正文"
          rightLabel="当前编辑正文"
          maxHeight="18rem"
        />
      </section>

      <section className="rounded-lg border border-border bg-white p-3">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-1.5 font-semibold text-foreground">
            {qualityIssues.length ? (
              <AlertTriangle size={13} className="text-warning" />
            ) : (
              <CheckCircle2 size={13} className="text-success" />
            )}
            质量检查结果（{qualityIssues.length}）
          </div>
          <Button size="sm" variant="outline" onClick={onOpenQuality}>
            查看全部质量问题
          </Button>
        </div>
        {qualityIssues.length === 0 ? (
          <div className="text-[11.5px] text-muted">当前正文未发现质量问题</div>
        ) : (
          <ul className="space-y-1.5">
            {qualityIssues.slice(0, 6).map((issue, index) => (
              <li
                key={issue.issue_id || `${issue.code}-${index}`}
                className="flex flex-wrap items-start justify-between gap-2 rounded-md border border-border bg-muted-bg/20 px-2.5 py-1.5 text-[11.5px]"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Badge tone={severityTone(issue.severity)}>{issue.severity}</Badge>
                    <span className="font-mono text-[10.5px] text-muted">{issue.code}</span>
                    {issue.location ? (
                      <span className="text-[10.5px] text-muted">@{issue.location}</span>
                    ) : null}
                  </div>
                  <div className="mt-0.5 text-foreground">{issue.message}</div>
                  {issue.fix_suggestion ? (
                    <div className="mt-0.5 text-[10.5px] text-muted">
                      修复建议：{issue.fix_suggestion}
                    </div>
                  ) : null}
                </div>
                {onLocateIssue ? (
                  <Button size="sm" variant="ghost" onClick={() => onLocateIssue(issue)}>
                    定位正文
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </section>

      {dirty ? (
        <div className="text-[10.5px] text-muted">
          上次同步 {formatTime(new Date().toISOString())}；自动保存开启时会按停顿自动提交正文修改。
        </div>
      ) : null}
    </div>
  );
}
