import { useState } from "react";

import { Badge } from "@/components/ui/Card";
import { SegmentedTabs } from "@/components/ui/Drawer";
import type { DiffSegment } from "@/lib/types";
import { cn } from "@/lib/utils";

/** 通用双栏 / 行内 Diff 视图（用于版本对比、并发冲突对比、终稿与初稿对比）。 */
export function DiffViewer({
  segments,
  leftLabel = "原始文本",
  rightLabel = "修订文本",
  defaultMode = "split",
  collapseEqual = true,
  maxHeight = "26rem",
}: {
  segments: DiffSegment[];
  leftLabel?: string;
  rightLabel?: string;
  defaultMode?: "split" | "inline";
  collapseEqual?: boolean;
  maxHeight?: string;
}) {
  const [mode, setMode] = useState<"split" | "inline">(defaultMode);
  const [showAllEqual, setShowAllEqual] = useState(!collapseEqual);

  const changedCount = segments.filter((s) => s.op !== "equal").length;

  if (segments.length === 0) {
    return (
      <div className="rounded-md border border-border bg-muted-bg/40 p-4 text-center text-xs text-muted">
        暂无差异数据
      </div>
    );
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-xs text-muted">
          <Badge tone={changedCount > 0 ? "warning" : "success"}>
            {changedCount > 0 ? `${changedCount} 处变更` : "内容一致"}
          </Badge>
          {collapseEqual && (
            <button
              type="button"
              onClick={() => setShowAllEqual((v) => !v)}
              className="cursor-pointer text-[11px] text-primary hover:underline"
            >
              {showAllEqual ? "折叠未改动段落" : "展开全部上下文"}
            </button>
          )}
        </div>
        <SegmentedTabs
          value={mode}
          onChange={setMode}
          options={[
            { value: "split", label: "双栏对照" },
            { value: "inline", label: "行内 Diff" },
          ]}
        />
      </div>

      {mode === "split" && (
        <div className="grid grid-cols-2 gap-2 text-[11px] font-medium text-muted">
          <div className="rounded bg-muted-bg px-2.5 py-1">{leftLabel}</div>
          <div className="rounded bg-muted-bg px-2.5 py-1">{rightLabel}</div>
        </div>
      )}

      <div
        className="space-y-1.5 overflow-y-auto rounded-md border border-border bg-muted-bg/20 p-2"
        style={{ maxHeight }}
      >
        {segments.map((seg, index) => {
          if (seg.op === "equal") {
            const text = seg.before.join("\n");
            if (!text.trim()) return null;
            if (!showAllEqual && seg.before.length > 4) {
              const head = seg.before.slice(0, 2).join("\n");
              const tail = seg.before.slice(-1).join("\n");
              return (
                <div
                  key={index}
                  className="rounded bg-white/80 px-2.5 py-1.5 font-mono text-[11px] text-muted"
                >
                  <div className="whitespace-pre-wrap">{head}</div>
                  <div className="my-0.5 text-[10px] text-muted/60">
                    ··· 省略 {seg.before.length - 3} 行未改动内容 ···
                  </div>
                  <div className="whitespace-pre-wrap">{tail}</div>
                </div>
              );
            }
            return mode === "split" ? (
              <div key={index} className="grid grid-cols-2 gap-2">
                <pre className="whitespace-pre-wrap rounded bg-white px-2.5 py-1.5 font-mono text-[11px] text-muted">
                  {text}
                </pre>
                <pre className="whitespace-pre-wrap rounded bg-white px-2.5 py-1.5 font-mono text-[11px] text-muted">
                  {text}
                </pre>
              </div>
            ) : (
              <pre
                key={index}
                className="whitespace-pre-wrap rounded bg-white px-2.5 py-1.5 font-mono text-[11px] text-muted"
              >
                {text}
              </pre>
            );
          }

          const beforeStr = seg.before.join("\n");
          const afterStr = seg.after.join("\n");

          if (mode === "split") {
            return (
              <div key={index} className="grid grid-cols-2 gap-2">
                <pre
                  className={cn(
                    "whitespace-pre-wrap rounded border px-2.5 py-1.5 font-mono text-[11px] leading-relaxed",
                    seg.op === "insert"
                      ? "border-dashed border-border bg-muted-bg/40 text-muted/50"
                      : "border-danger/30 bg-danger-bg/60 text-danger",
                  )}
                >
                  {seg.op === "insert" ? "（新增段落）" : beforeStr || "（空行）"}
                </pre>
                <pre
                  className={cn(
                    "whitespace-pre-wrap rounded border px-2.5 py-1.5 font-mono text-[11px] leading-relaxed",
                    seg.op === "delete"
                      ? "border-dashed border-border bg-muted-bg/40 text-muted/50"
                      : "border-success/30 bg-success-bg/60 text-success",
                  )}
                >
                  {seg.op === "delete" ? "（已删除）" : afterStr || "（空行）"}
                </pre>
              </div>
            );
          }

          return (
            <div key={index} className="rounded border border-border bg-white p-2 font-mono text-[11px]">
              {seg.op !== "insert" && (
                <pre className="whitespace-pre-wrap rounded bg-danger-bg/60 px-2 py-1 text-danger line-through decoration-danger/40">
                  - {beforeStr}
                </pre>
              )}
              {seg.op !== "delete" && (
                <pre className="mt-1 whitespace-pre-wrap rounded bg-success-bg/60 px-2 py-1 text-success">
                  + {afterStr}
                </pre>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
