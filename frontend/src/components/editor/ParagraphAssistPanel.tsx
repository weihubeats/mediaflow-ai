import { useMutation } from "@tanstack/react-query";
import {
  BookOpenCheck,
  Check,
  Minimize2,
  PenLine,
  RefreshCw,
  Sparkles,
  Volume2,
  WandSparkles,
  X,
  ZoomIn,
} from "lucide-react";
import { useState } from "react";

import { Badge, Spinner } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { DiffViewer } from "@/components/ui/DiffViewer";
import { Input, Select } from "@/components/ui/Input";
import type { EditorSelectionInfo } from "@/editor/codemirror";
import { api, ApiError } from "@/lib/api";
import { computeLineDiff } from "@/lib/diffUtils";
import type { ParagraphAction, ParagraphAssistResult } from "@/lib/types";
import { truncate } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

export const PARAGRAPH_ACTION_ITEMS: Array<{
  key: ParagraphAction;
  label: string;
  desc: string;
  icon: typeof Sparkles;
}> = [
  { key: "polish", label: "润色", desc: "顺畅语句，保留事实", icon: Sparkles },
  { key: "deai", label: "去 AI 味", desc: "消除套话排比腔", icon: WandSparkles },
  { key: "expand", label: "扩写", desc: "展开推理与细节", icon: ZoomIn },
  { key: "condense", label: "精简", desc: "提炼结论删冗余", icon: Minimize2 },
  { key: "rewrite", label: "改写", desc: "换角度重组表达", icon: RefreshCw },
  { key: "explain", label: "技术解释", desc: "通俗拆解工程原理", icon: PenLine },
  { key: "add_case", label: "补充案例", desc: "严格基于可靠素材", icon: BookOpenCheck },
  { key: "tone", label: "调整语气", desc: "切换口吻与节奏", icon: Volume2 },
];

const TONE_OPTIONS = [
  "务实克制（工程师一线的平实口吻）",
  "通俗口语（像跟同事当面聊技术）",
  "严谨专业（适合架构文档与技术评测）",
  "犀利直接（开门见山给结论与判断）",
];

export function ParagraphAssistPanel({
  articleId,
  sourceId,
  selection,
  onAcceptReplace,
  onDismissResult,
}: {
  articleId?: string | null;
  sourceId?: string | null;
  selection: EditorSelectionInfo | null;
  onAcceptReplace: (from: number, to: number, revisedText: string) => void;
  onDismissResult?: () => void;
}) {
  const pushToast = useUiStore((s) => s.pushToast);
  const [tone, setTone] = useState(TONE_OPTIONS[0]);
  const [extraInstruction, setExtraInstruction] = useState("");
  const [lockedSelection, setLockedSelection] = useState<EditorSelectionInfo | null>(null);
  const [result, setResult] = useState<ParagraphAssistResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const activeSelection = lockedSelection ?? selection;

  const runAction = useMutation({
    mutationFn: async (action: ParagraphAction) => {
      const target = selection ?? lockedSelection;
      if (!target || !target.text.trim()) {
        throw new Error("请先在编辑器中选中需要处理的段落文本");
      }
      setLockedSelection(target);
      return api.aiParagraph({
        selection: target.text,
        action,
        article_id: articleId ?? undefined,
        source_id: sourceId ?? undefined,
        context_before: target.contextBefore,
        context_after: target.contextAfter,
        tone: action === "tone" ? tone : "",
        instruction: extraInstruction,
      });
    },
    onSuccess: (res) => {
      setError(null);
      setResult(res);
    },
    onError: (err) => {
      setResult(null);
      setError((err as ApiError).message || (err as Error).message);
    },
  });

  return (
    <div className="space-y-3">
      {!activeSelection ? (
        <div className="rounded-lg border border-dashed border-border bg-muted-bg/30 p-5 text-center text-xs text-muted">
          在左侧 Markdown 编辑器中用鼠标选中任意段落（≥ 2 个字符），即可执行润色、去 AI 味、扩写、精简、技术解释或基于可靠素材补充案例。
        </div>
      ) : (
        <div className="rounded-lg border border-border bg-muted-bg/30 p-2.5">
          <div className="mb-1 flex items-center justify-between text-[11px] text-muted">
            <span>
              当前选中段落（{activeSelection.text.length} 字符 · 区间 {activeSelection.from}–{activeSelection.to}）
            </span>
            {lockedSelection && !result && (
              <button
                type="button"
                className="cursor-pointer text-primary hover:underline"
                onClick={() => setLockedSelection(null)}
              >
                解锁选区
              </button>
            )}
          </div>
          <pre className="max-h-28 overflow-y-auto whitespace-pre-wrap rounded bg-white p-2 font-mono text-[11.5px] text-foreground">
            {truncate(activeSelection.text, 500)}
          </pre>
        </div>
      )}

      {/* 8 项操作按钮网格 */}
      <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
        {PARAGRAPH_ACTION_ITEMS.map(({ key, label, desc, icon: Icon }) => (
          <button
            key={key}
            type="button"
            disabled={!activeSelection || runAction.isPending}
            onClick={() => runAction.mutate(key)}
            className="flex cursor-pointer flex-col items-start gap-0.5 rounded-md border border-border bg-white px-2.5 py-2 text-left transition-colors hover:border-primary hover:bg-primary/[0.03] disabled:cursor-not-allowed disabled:opacity-50"
          >
            <span className="flex items-center gap-1.5 text-[12.5px] font-semibold text-foreground">
              <Icon size={13} className="text-primary" />
              {label}
            </span>
            <span className="text-[10.5px] text-muted">{desc}</span>
          </button>
        ))}
      </div>

      {/* 语气选择与补充要求 */}
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <div>
          <label className="mb-1 block text-[11px] text-muted">调整语气选项</label>
          <Select value={tone} onChange={(e) => setTone(e.target.value)} disabled={runAction.isPending}>
            {TONE_OPTIONS.map((opt) => (
              <option key={opt} value={opt}>
                {opt}
              </option>
            ))}
          </Select>
        </div>
        <div>
          <label className="mb-1 block text-[11px] text-muted">补充微调指令（可选）</label>
          <Input
            placeholder="例如：保留代码块，改成第一人称体验"
            value={extraInstruction}
            onChange={(e) => setExtraInstruction(e.target.value)}
            disabled={runAction.isPending}
          />
        </div>
      </div>

      {runAction.isPending && (
        <div className="flex items-center gap-2 rounded-md border border-border bg-white px-3 py-2.5 text-xs text-muted">
          <Spinner className="h-3.5 w-3.5" />
          正在生成段落改写建议（原文已锁定保护，不会直接覆盖）…
        </div>
      )}

      {error && (
        <div className="rounded-md bg-danger-bg px-3 py-2 text-xs text-danger">{error}</div>
      )}

      {/* 原文 vs 改写结果对照 + 接受/拒绝 */}
      {result && lockedSelection && (
        <div className="space-y-2.5 rounded-lg border border-primary/40 bg-white p-3 shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge tone="primary">{result.action_label}</Badge>
              <span className="text-xs text-muted">{result.explanation}</span>
            </div>
            <span className="text-[10.5px] text-muted">{result.model}</span>
          </div>

          {result.source_refs.length > 0 && (
            <div className="rounded bg-info-bg/60 px-2.5 py-1 text-[11px] text-info">
              可靠素材依据：{result.source_refs.join("、")}
            </div>
          )}

          <DiffViewer
            segments={computeLineDiff(result.original, result.revised)}
            leftLabel="原始选中段落"
            rightLabel="AI 改写建议"
            defaultMode="split"
            collapseEqual={false}
            maxHeight="18rem"
          />

          <div className="flex justify-end gap-2 pt-1">
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                setResult(null);
                setLockedSelection(null);
                onDismissResult?.();
                pushToast({ tone: "info", title: "已拒绝段落修改，保留原始文本" });
              }}
            >
              <X size={13} /> 拒绝（保留原文）
            </Button>
            <Button
              size="sm"
              onClick={() => {
                onAcceptReplace(lockedSelection.from, lockedSelection.to, result.revised);
                setResult(null);
                setLockedSelection(null);
                onDismissResult?.();
                pushToast({
                  tone: "success",
                  title: `已接受「${result.action_label}」替换`,
                  description: "支持 Cmd/Ctrl+Z 随时撤销",
                });
              }}
            >
              <Check size={13} /> 接受替换
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

/** 紧凑浮动选区快捷工具条（编辑器内选中文字后即刻浮现，无需弹窗）。 */
export function SelectionQuickBar({
  selection,
  onPickAction,
}: {
  selection: EditorSelectionInfo | null;
  onPickAction: (action: ParagraphAction) => void;
}) {
  if (!selection) return null;
  return (
    <div className="flex flex-wrap items-center justify-between gap-1.5 border-b border-primary/25 bg-primary/[0.05] px-3 py-1.5">
      <span className="text-[11px] font-medium text-primary">
        已选中 {selection.text.length} 字：
      </span>
      <div className="flex flex-wrap items-center gap-1">
        {PARAGRAPH_ACTION_ITEMS.map(({ key, label, icon: Icon }) => (
          <button
            key={key}
            type="button"
            onClick={() => onPickAction(key)}
            className="inline-flex cursor-pointer items-center gap-1 rounded border border-border bg-white px-2 py-0.5 text-[11px] font-medium text-foreground shadow-2xs transition-colors hover:border-primary hover:text-primary"
          >
            <Icon size={11} className="text-primary" />
            {label}
          </button>
        ))}
      </div>
    </div>
  );
}
