import { X } from "lucide-react";
import * as React from "react";

import { cn } from "@/lib/utils";

/** 非模态/轻量侧滑工作抽屉：避免把复杂操作塞进居中 Dialog，保留正文视线。 */
export function Drawer({
  open,
  onClose,
  title,
  subtitle,
  width = "32rem",
  children,
  headerExtra,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  width?: string;
  children: React.ReactNode;
  headerExtra?: React.ReactNode;
}) {
  if (!open) return null;

  return (
    <div className="fixed inset-y-0 right-0 z-40 flex max-w-full">
      <div
        className="flex h-full flex-col border-l border-border bg-white shadow-xl"
        style={{ width, maxWidth: "92vw" }}
        role="region"
        aria-label={title}
      >
        <div className="flex items-center justify-between gap-2 border-b border-border bg-muted-bg/40 px-4 py-3">
          <div className="min-w-0">
            <div className="truncate text-sm font-semibold text-foreground">{title}</div>
            {subtitle && <div className="truncate text-[11px] text-muted">{subtitle}</div>}
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            {headerExtra}
            <button
              type="button"
              onClick={onClose}
              aria-label="收起面板"
              className="cursor-pointer rounded-md p-1 text-muted hover:bg-muted-bg hover:text-foreground"
            >
              <X size={15} />
            </button>
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto p-4">{children}</div>
      </div>
    </div>
  );
}

export function SegmentedTabs<T extends string>({
  value,
  onChange,
  options,
  className,
}: {
  value: T;
  onChange: (next: T) => void;
  options: Array<{ value: T; label: string; badge?: number | string }>;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "inline-flex flex-wrap items-center gap-0.5 rounded-lg border border-border bg-muted-bg/70 p-0.5",
        className,
      )}
      role="tablist"
    >
      {options.map((opt) => {
        const active = opt.value === value;
        return (
          <button
            key={opt.value}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange(opt.value)}
            className={cn(
              "inline-flex cursor-pointer items-center gap-1 rounded-md px-2.5 py-1 text-[12px] font-medium transition-all",
              active
                ? "bg-white text-primary shadow-xs"
                : "text-muted hover:text-foreground",
            )}
          >
            <span>{opt.label}</span>
            {opt.badge !== undefined && opt.badge !== 0 && (
              <span
                className={cn(
                  "rounded-full px-1.5 py-0 text-[10px]",
                  active ? "bg-primary/10 text-primary" : "bg-border text-muted",
                )}
              >
                {opt.badge}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}
