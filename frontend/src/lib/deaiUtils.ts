/** 去 AI 味面板的纯函数工具（可单测）。 */

import type { DiffSegment } from "@/lib/types";

/** 找出 diff 中的修改段索引（非 equal）。 */
export function changedSegmentIndexes(diff: DiffSegment[] | null): number[] {
  if (!diff) return [];
  return diff.map((seg, index) => (seg.op !== "equal" ? index : -1)).filter((i) => i >= 0);
}

/** 分段 op → 展示色调。 */
export function segmentTone(op: DiffSegment["op"]): string {
  switch (op) {
    case "replace":
      return "bg-warning-bg/60";
    case "insert":
      return "bg-success-bg/60";
    case "delete":
      return "bg-danger-bg/60";
    default:
      return "";
  }
}

/** 问题严重度 → 中文标签。 */
export function severityLabel(severity: number): string {
  switch (severity) {
    case 3:
      return "强烈建议";
    case 2:
      return "建议";
    default:
      return "提示";
  }
}

/** 状态 → 中文标签。 */
export function passStatusLabel(status: string): string {
  const map: Record<string, string> = {
    ANALYZED: "已检测（未修改）",
    REWRITTEN: "已修订（待接受）",
    APPLIED: "已应用",
    UNDONE: "已撤销",
    REJECTED: "已拒绝",
    FAILED: "事实保护拦截",
  };
  return map[status] ?? status;
}
