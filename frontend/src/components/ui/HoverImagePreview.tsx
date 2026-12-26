import { Download, Maximize2, Minimize2, Pin, PinOff, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { Button } from "@/components/ui/Button";
import { downloadImageFile } from "@/lib/download";

const HEADER_HEIGHT = 44;
const FOOTER_HEIGHT = 28;
const VIEWPORT_MARGIN = 20;

interface PreviewSize {
  width: number;
  stageHeight: number;
  left: number;
  top: number;
}

function computePreviewSize(
  viewportWidth: number,
  viewportHeight: number,
  ratio: number | null,
  actualSize: boolean,
  natural: { width: number; height: number } | null,
): PreviewSize {
  const maxStageWidth = Math.max(240, viewportWidth - VIEWPORT_MARGIN * 2);
  const maxStageHeight = Math.max(
    180,
    viewportHeight - VIEWPORT_MARGIN * 2 - HEADER_HEIGHT - FOOTER_HEIGHT,
  );

  let stageWidth: number;
  let stageHeight: number;

  if (actualSize && natural) {
    stageWidth = Math.min(maxStageWidth, natural.width);
    stageHeight = Math.min(maxStageHeight, natural.height);
  } else {
    const safeRatio = ratio && ratio > 0 ? ratio : 1;
    stageWidth = Math.min(maxStageWidth, maxStageHeight * safeRatio);
    stageHeight = stageWidth / safeRatio;
    if (stageHeight > maxStageHeight) {
      stageHeight = maxStageHeight;
      stageWidth = stageHeight * safeRatio;
    }
  }

  stageWidth = Math.max(160, Math.round(stageWidth));
  stageHeight = Math.max(120, Math.round(stageHeight));
  const totalHeight = stageHeight + HEADER_HEIGHT + FOOTER_HEIGHT;

  return {
    width: stageWidth,
    stageHeight,
    left: Math.max(VIEWPORT_MARGIN, Math.round((viewportWidth - stageWidth) / 2)),
    top: Math.max(VIEWPORT_MARGIN, Math.round((viewportHeight - totalHeight) / 2)),
  };
}

const darkToolbarButton = "text-slate-200 hover:bg-white/10 hover:text-white";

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

/** 悬停即按原图比例居中放大查看；点击缩略图可固定，支持 1:1 / 适应窗口与下载原图。 */
export function HoverImagePreview({
  src,
  alt = "",
  filename,
  width,
  height,
  downloadable = true,
  pinOnClick = true,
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
  pinOnClick?: boolean;
  onDownloadError?: (message: string) => void;
  className?: string;
  children: React.ReactNode;
}) {
  const openTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const closeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [open, setOpen] = useState(false);
  const [pinned, setPinned] = useState(false);
  const [actualSize, setActualSize] = useState(false);
  const [natural, setNatural] = useState<{ width: number; height: number } | null>(null);
  const [viewport, setViewport] = useState({ width: 1024, height: 768 });

  const clearTimers = useCallback(() => {
    if (openTimer.current) clearTimeout(openTimer.current);
    if (closeTimer.current) clearTimeout(closeTimer.current);
    openTimer.current = null;
    closeTimer.current = null;
  }, []);

  const closeNow = useCallback(() => {
    clearTimers();
    setPinned(false);
    setOpen(false);
    setActualSize(false);
  }, [clearTimers]);

  const scheduleClose = useCallback(
    (delayMs: number) => {
      if (pinned) return;
      clearTimers();
      closeTimer.current = setTimeout(() => {
        setOpen(false);
        setActualSize(false);
      }, delayMs);
    },
    [pinned, clearTimers],
  );

  const openHover = useCallback(() => {
    if (!src || pinned || typeof window === "undefined") return;
    clearTimers();
    // 短暂防抖：快速划过网格时不闪弹；停留即放大
    openTimer.current = setTimeout(() => {
      setViewport({ width: window.innerWidth, height: window.innerHeight });
      setOpen(true);
    }, 100);
  }, [src, pinned, clearTimers]);

  useEffect(() => {
    if (width && height) setNatural({ width, height });
    else setNatural(null);
  }, [src, width, height]);

  useEffect(() => {
    if (!open) return;
    const onResize = () => setViewport({ width: window.innerWidth, height: window.innerHeight });
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") closeNow();
    };
    window.addEventListener("resize", onResize);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("resize", onResize);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [open, closeNow]);

  useEffect(() => clearTimers, [clearTimers]);

  const ratio = natural && natural.height > 0 ? natural.width / natural.height : null;
  const size = computePreviewSize(viewport.width, viewport.height, ratio, actualSize, natural);
  const dimensionText = natural ? `${natural.width}×${natural.height}` : "";
  const titleText = [filename || alt || "原图预览", dimensionText].filter(Boolean).join(" · ");

  return (
    <div
      data-testid="hover-image-trigger"
      className={className}
      onMouseEnter={openHover}
      onMouseLeave={() => scheduleClose(320)}
      onClick={(event) => {
        if (!src || !pinOnClick) return;
        event.stopPropagation();
        clearTimers();
        if (pinned) {
          closeNow();
        } else {
          setViewport({ width: window.innerWidth, height: window.innerHeight });
          setPinned(true);
          setOpen(true);
        }
      }}
      title={pinOnClick ? "悬停预览原图，点击固定" : undefined}
    >
      {children}
      {open &&
        typeof document !== "undefined" &&
        createPortal(
          <div className="fixed inset-0 z-[100]" onClick={(event) => event.stopPropagation()}>
            <div
              className={
                pinned
                  ? "absolute inset-0 bg-slate-950/55 backdrop-blur-[2px]"
                  : "pointer-events-none absolute inset-0 bg-slate-950/35 backdrop-blur-[1px]"
              }
              onClick={closeNow}
            />
            <div
              role="dialog"
              aria-label="原图预览"
              data-testid="hover-image-preview"
              style={{ left: size.left, top: size.top, width: size.width }}
              className="absolute flex flex-col overflow-hidden rounded-xl border border-white/15 bg-neutral-900 text-white shadow-[0_24px_80px_rgba(2,6,23,0.45)]"
              onMouseEnter={clearTimers}
              onMouseLeave={() => scheduleClose(160)}
            >
              <div className="flex h-11 shrink-0 items-center justify-between gap-2 border-b border-white/10 px-3">
                <span className="truncate text-[12px] text-slate-100" title={titleText}>
                  {titleText}
                </span>
                <div className="flex shrink-0 items-center gap-0.5">
                  <Button
                    size="sm"
                    variant="ghost"
                    className={darkToolbarButton}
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
                      className={darkToolbarButton}
                    />
                  )}
                  <Button
                    size="sm"
                    variant="ghost"
                    className={darkToolbarButton}
                    title={pinned ? "取消固定" : "固定预览"}
                    aria-label={pinned ? "取消固定" : "固定预览"}
                    onClick={() => setPinned((prev) => !prev)}
                  >
                    {pinned ? <PinOff size={13} /> : <Pin size={13} />}
                  </Button>
                  <Button
                    size="icon"
                    variant="ghost"
                    className={`${darkToolbarButton} h-7 w-7`}
                    aria-label="关闭预览"
                    onClick={closeNow}
                  >
                    <X size={13} />
                  </Button>
                </div>
              </div>
              <div
                style={{ height: size.stageHeight }}
                className={
                  actualSize
                    ? "overflow-auto bg-[#0d1017]"
                    : "flex items-center justify-center overflow-hidden bg-[#0d1017]"
                }
              >
                <img
                  src={src}
                  alt={alt || filename || "原图预览"}
                  data-testid="hover-image-preview-img"
                  onLoad={(event) => {
                    const img = event.currentTarget;
                    if (img.naturalWidth && img.naturalHeight) {
                      setNatural({ width: img.naturalWidth, height: img.naturalHeight });
                    }
                  }}
                  style={
                    actualSize
                      ? { maxWidth: "none", maxHeight: "none" }
                      : { maxWidth: "100%", maxHeight: "100%" }
                  }
                  className={actualSize ? "block" : "object-contain"}
                />
              </div>
              <div className="flex h-7 shrink-0 items-center justify-center border-t border-white/10 bg-neutral-900 text-[10px] text-slate-400">
                {pinned
                  ? "已固定 · 点击空白处或按 Esc 关闭"
                  : pinOnClick
                    ? "点击图片可固定预览 · Esc 关闭"
                    : "悬停预览 · Esc 关闭"}
              </div>
            </div>
          </div>,
          document.body,
        )}
    </div>
  );
}
