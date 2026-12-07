import { CheckCircle2, Info, TriangleAlert, X, XCircle } from "lucide-react";

import { cn } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

const TONE_STYLES = {
  success: {
    border: "border-success/30 bg-white",
    icon: CheckCircle2,
    iconClass: "text-success",
  },
  danger: {
    border: "border-danger/30 bg-white",
    icon: XCircle,
    iconClass: "text-danger",
  },
  warning: {
    border: "border-warning/30 bg-white",
    icon: TriangleAlert,
    iconClass: "text-warning",
  },
  info: {
    border: "border-info/30 bg-white",
    icon: Info,
    iconClass: "text-info",
  },
};

export function ToastViewport() {
  const toasts = useUiStore((s) => s.toasts);
  const dismiss = useUiStore((s) => s.dismissToast);

  if (toasts.length === 0) return null;

  return (
    <div
      className="pointer-events-none fixed right-4 bottom-4 z-50 flex w-84 max-w-[calc(100vw-2rem)] flex-col gap-2"
      aria-live="polite"
    >
      {toasts.map((item) => {
        const cfg = TONE_STYLES[item.tone];
        const Icon = cfg.icon;
        return (
          <div
            key={item.id}
            className={cn(
              "pointer-events-auto flex items-start gap-2.5 rounded-lg border px-3.5 py-2.5 shadow-md transition-all",
              cfg.border,
            )}
          >
            <Icon size={16} className={cn("mt-0.5 shrink-0", cfg.iconClass)} />
            <div className="min-w-0 flex-1">
              <div className="text-[13px] font-medium text-foreground">{item.title}</div>
              {item.description && (
                <div className="mt-0.5 text-[11px] leading-relaxed text-muted">
                  {item.description}
                </div>
              )}
            </div>
            <button
              type="button"
              onClick={() => dismiss(item.id)}
              aria-label="关闭通知"
              className="cursor-pointer rounded p-0.5 text-muted hover:bg-muted-bg hover:text-foreground"
            >
              <X size={13} />
            </button>
          </div>
        );
      })}
    </div>
  );
}
