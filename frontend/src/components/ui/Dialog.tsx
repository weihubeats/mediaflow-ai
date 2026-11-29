import * as React from "react";

export function Dialog({
  open,
  onClose,
  title,
  children,
  width = "28rem",
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  children: React.ReactNode;
  width?: string;
}) {
  if (!open) return null;
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/30"
      onClick={onClose}
      role="presentation"
    >
      <div
        className="rounded-lg border border-border bg-white shadow-lg"
        style={{ width }}
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-label={title}
      >
        <div className="border-b border-border px-4 py-3 text-sm font-semibold">{title}</div>
        <div className="px-4 py-3">{children}</div>
      </div>
    </div>
  );
}

export function ConfirmDialog({
  open,
  onClose,
  onConfirm,
  title,
  message,
  confirmLabel = "确认",
}: {
  open: boolean;
  onClose: () => void;
  onConfirm: () => void;
  title: string;
  message: string;
  confirmLabel?: string;
}) {
  return (
    <Dialog open={open} onClose={onClose} title={title}>
      <div className="text-[13px] text-muted">{message}</div>
      <div className="mt-4 flex justify-end gap-2">
        <button
          className="h-8 rounded-md border border-border px-3 text-[13px] hover:bg-muted-bg cursor-pointer"
          onClick={onClose}
        >
          取消
        </button>
        <button
          className="h-8 rounded-md bg-danger px-3 text-[13px] text-white hover:opacity-90 cursor-pointer"
          onClick={() => {
            onConfirm();
            onClose();
          }}
        >
          {confirmLabel}
        </button>
      </div>
    </Dialog>
  );
}
