import { Download, Maximize2, Minimize2, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { Button } from "@/components/ui/Button";
import { downloadImageFile } from "@/lib/download";

interface PreviewBox {
  left: number;
  top: number;
  width: number;
  maxHeight: number;
}

export function ImageDownloadButton({
  src,
  filename,
  onError,
  compact = false,
  className,
}: {
  src: string;
  filename?: string;
  onError?: (message: string) => void;
  compact?: boolean;
  className?: string;
}) {
  const [busy, setBusy] = useState(false);
  return (
    <Button
      variant="ghost"
      size={compact ? "sm" : "icon"}
      className={className}
      disabled={busy || !src}
      title="下载原图"
      aria-label="下载原图"
      onClick={(event) => {
        event.stopPropagation();
        setBusy(true);
        void downloadImageFile(src, filename)
          .catch((err) => onError?.(err instanceof Error ? err.message : String(err)))
          .finally(() => setBusy(false));
      }}
    >
      <Download size={13} />
      {compact && <span className="text-[11px]">下载</span>}
    </Button>
  );
}

/** 鼠标悬停即放大查看原图（1:1 / 适应窗口切换），支持直接下载原图。 */
export function HoverImagePreview({
  src,
  alt = "",
  filename,
  width,
  height,
  downloadable = true,
  onDownloadError,
  className,
  children,
}: {
  src: string;
  alt?: string;
  filename?: string;
  width?: number | null;
  height?: number | null;
  downloadable?: boolean;
  onDownloadError?: (message: string) => void;
  className?: string;
  children: React.ReactNode;
}) {
  const triggerRef = useRef<HTMLDivElement>(null);
  const openTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const closeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [box, setBox] = useState<PreviewBox | null>(null);
  const [actualSize, setActualSize] = useState(false);

  const clearTimers = useCallback(() => {
    if (openTimer.current) clearTimeout(openTimer.current);
    if (closeTimer.current) clearTimeout(closeTimer.current);
    openTimer.current = null;
    closeTimer.current = null;
  }, []);

  const close = useCallback(() => {
    clearTimers();
    closeTimer.current = setTimeout(() => setBox(null), 140);
  }, [clearTimers]);

  const open = useCallback(() => {
    if (!src || typeof window === "undefined") return;
    clearTimers();
    // 短暂防抖：快速划过网格时不闪弹；停留即实时放大
    openTimer.current = setTimeout(() => {
      const rect = triggerRef.current?.getBoundingClientRect();
      if (!rect) return;
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      const widthPx = Math.min(vw - 32, Math.max(480, Math.min(960, rect.width * 3.5)));
      let left = rect.right + 12;
      if (left + widthPx > vw - 16) left = rect.left - widthPx - 12;
      if (left < 16) left = Math.max(16, (vw - widthPx) / 2);
      const top = Math.max(16, Math.min(vh - 160, rect.top - 36));
      setBox({ left, top, width: widthPx, maxHeight: Math.max(220, vh - top - 16) });
    }, 100);
  }, [src, clearTimers]);

  useEffect(() => clearTimers, [clearTimers]);
  useEffect(() => {
    if (!box) setActualSize(false);
  }, [box]);

  return (
    <div
      ref={triggerRef}
      data-testid="hover-image-trigger"
      className={className}
      onMouseEnter={open}
      onMouseLeave={close}
    >
      {children}
      {box &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            role="dialog"
            aria-label="原图预览"
            data-testid="hover-image-preview"
            style={{
              left: box.left,
              top: box.top,
              width: box.width,
              maxHeight: box.maxHeight,
            }}
            className="fixed z-[100] flex flex-col overflow-hidden rounded-lg border border-border bg-white shadow-2xl"
            onMouseEnter={clearTimers}
            onMouseLeave={close}
          >
            <div className="flex items-center justify-between gap-2 border-b border-border px-2.5 py-1.5">
              <span className="truncate text-[11px] text-muted" title={filename || alt}>
                {filename || alt || "原图预览"}
                {width && height ? ` · ${width}×${height}` : ""}
              </span>
              <div className="flex shrink-0 items-center gap-1">
                <Button
                  size="sm"
                  variant="ghost"
                  title={actualSize ? "适应窗口" : "按 1:1 原图尺寸查看"}
                  onClick={() => setActualSize((prev) => !prev)}
                >
                  {actualSize ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
                  <span className="text-[11px]">{actualSize ? "适应" : "1:1"}</span>
                </Button>
                {downloadable && (
                  <ImageDownloadButton
                    src={src}
                    filename={filename}
                    onError={onDownloadError}
                    compact
                  />
                )}
                <Button
                  size="icon"
                  variant="ghost"
                  aria-label="关闭预览"
                  onClick={() => setBox(null)}
                >
                  <X size={13} />
                </Button>
              </div>
            </div>
            <div
              className={
                actualSize
                  ? "overflow-auto bg-muted-bg"
                  : "flex items-center justify-center overflow-hidden bg-muted-bg"
              }
            >
              <img
                src={src}
                alt={alt || filename || "原图预览"}
                data-testid="hover-image-preview-img"
                style={actualSize ? { maxWidth: "none", maxHeight: "none" } : undefined}
                className={
                  actualSize
                    ? "block"
                    : "max-h-[calc(100vh-180px)] max-w-full object-contain"
                }
              />
            </div>
          </div>,
          document.body,
        )}
    </div>
  );
}
