import { create } from "zustand";

export interface ToastItem {
  id: string;
  tone: "success" | "danger" | "warning" | "info";
  title: string;
  description?: string;
}

interface UiState {
  sidebarOpen: boolean;
  toggleSidebar: () => void;

  /** 任务详情页三栏折叠偏好（持久化到 localStorage，刷新不丢失） */
  runLeftOpen: boolean;
  runCenterOpen: boolean;
  toggleRunLeft: () => void;
  toggleRunCenter: () => void;

  /** 最近查看的任务详情 ID（切换页面后可一键回到最近任务） */
  lastActiveRunId: string | null;
  setLastActiveRunId: (runId: string | null) => void;

  /** 编辑器自动保存偏好 */
  autoSaveEnabled: boolean;
  setAutoSaveEnabled: (enabled: boolean) => void;

  /** 全局轻量通知（替代弹窗提示） */
  toasts: ToastItem[];
  pushToast: (toast: Omit<ToastItem, "id">, durationMs?: number) => string;
  dismissToast: (id: string) => void;
}

function readStorageBool(key: string, fallback: boolean): boolean {
  try {
    const raw = window.localStorage?.getItem(key);
    if (raw === "true") return true;
    if (raw === "false") return false;
  } catch {
    // ignore storage errors in tests / restricted environments
  }
  return fallback;
}

function readStorageStr(key: string): string | null {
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
    // ignore
  }
}

let toastSeq = 0;

/** 全局 UI 状态（Zustand）：界面偏好与全局轻量通知。 */
export const useUiStore = create<UiState>((set) => ({
  sidebarOpen: readStorageBool("mf.sidebarOpen", true),
  toggleSidebar: () =>
    set((state) => {
      const next = !state.sidebarOpen;
      writeStorage("mf.sidebarOpen", String(next));
      return { sidebarOpen: next };
    }),

  runLeftOpen: readStorageBool("mf.runLeftOpen", true),
  runCenterOpen: readStorageBool("mf.runCenterOpen", true),
  toggleRunLeft: () =>
    set((state) => {
      const next = !state.runLeftOpen;
      writeStorage("mf.runLeftOpen", String(next));
      return { runLeftOpen: next };
    }),
  toggleRunCenter: () =>
    set((state) => {
      const next = !state.runCenterOpen;
      writeStorage("mf.runCenterOpen", String(next));
      return { runCenterOpen: next };
    }),

  lastActiveRunId: readStorageStr("mf.lastActiveRunId"),
  setLastActiveRunId: (runId) => {
    writeStorage("mf.lastActiveRunId", runId);
    set({ lastActiveRunId: runId });
  },

  autoSaveEnabled: readStorageBool("mf.autoSaveEnabled", true),
  setAutoSaveEnabled: (enabled) => {
    writeStorage("mf.autoSaveEnabled", String(enabled));
    set({ autoSaveEnabled: enabled });
  },

  toasts: [],
  pushToast: (toast, durationMs = 3800) => {
    toastSeq += 1;
    const id = `toast-${Date.now()}-${toastSeq}`;
    set((state) => ({ toasts: [...state.toasts.slice(-4), { ...toast, id }] }));
    if (durationMs > 0) {
      setTimeout(() => {
        set((state) => ({ toasts: state.toasts.filter((item) => item.id !== id) }));
      }, durationMs);
    }
    return id;
  },
  dismissToast: (id) =>
    set((state) => ({ toasts: state.toasts.filter((item) => item.id !== id) })),
}));
