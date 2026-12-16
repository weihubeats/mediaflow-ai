import { create } from "zustand";

export type PreviewViewport = "desktop" | "mobile";

interface RenderPrefsState {
  /** null 表示跟随默认主题（作者品牌 default_theme → 目录默认） */
  theme: string | null;
  editorPlatform: string;
  previewViewport: PreviewViewport;
  setTheme: (theme: string | null) => void;
  resetTheme: () => void;
  setEditorPlatform: (platform: string) => void;
  setPreviewViewport: (viewport: PreviewViewport) => void;
  activateWechatReading: () => void;
}

function readStorage(key: string): string | null {
  try {
    return window.localStorage?.getItem(key) ?? null;
  } catch {
    return null;
  }
}

function writeStorage(key: string, value: string | null): void {
  try {
    if (value === null) window.localStorage?.removeItem(key);
    else window.localStorage?.setItem(key, value);
  } catch {
    // ignore storage errors in tests / restricted environments
  }
}

function readViewport(): PreviewViewport {
  return readStorage("mf.render.viewport") === "mobile" ? "mobile" : "desktop";
}

/** 预览渲染偏好（主题 / 目标平台 / 桌面或窄屏）：编辑器和发布中心共享，不写入文章正文。 */
export const useRenderStore = create<RenderPrefsState>((set) => ({
  theme: readStorage("mf.render.theme") || null,
  editorPlatform: readStorage("mf.render.platform") || "generic",
  previewViewport: readViewport(),
  setTheme: (theme) => {
    writeStorage("mf.render.theme", theme);
    set({ theme });
  },
  resetTheme: () => {
    writeStorage("mf.render.theme", null);
    set({ theme: null });
  },
  setEditorPlatform: (editorPlatform) => {
    writeStorage("mf.render.platform", editorPlatform);
    set({ editorPlatform });
  },
  setPreviewViewport: (previewViewport) => {
    writeStorage("mf.render.viewport", previewViewport);
    set({ previewViewport });
  },
  activateWechatReading: () => {
    writeStorage("mf.render.platform", "wechat");
    writeStorage("mf.render.viewport", "mobile");
    set({ editorPlatform: "wechat", previewViewport: "mobile" });
  },
}));
