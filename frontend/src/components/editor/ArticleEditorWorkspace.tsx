import { type EditorView } from "@codemirror/view";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  ClipboardCheck,
  Columns2,
  Eye,
  FileCheck2,
  Heading,
  History,
  PenLine,
  Save,
  Sparkles,
  UploadCloud,
  WandSparkles,
} from "lucide-react";
import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
} from "react";

import { DeAIPanel } from "@/components/deai/DeAIPanel";
import { QualityPanel } from "@/components/quality/QualityPanel";
import { EditorToolbar } from "@/components/editor/EditorToolbar";
import { FinalDraftPanel } from "@/components/editor/FinalDraftPanel";
import {
  ParagraphAssistPanel,
  SelectionQuickBar,
} from "@/components/editor/ParagraphAssistPanel";
import { TitleCandidatesPanel } from "@/components/editor/TitleCandidatesPanel";
import { VersionHistoryPanel } from "@/components/editor/VersionHistoryPanel";
import { MarkdownPreview } from "@/components/markdown/MarkdownPreview";
import { Button } from "@/components/ui/Button";
import { Card, Spinner } from "@/components/ui/Card";
import { DiffViewer } from "@/components/ui/DiffViewer";
import { Drawer, SegmentedTabs } from "@/components/ui/Drawer";
import { Checkbox, Input, Select, Textarea } from "@/components/ui/Input";
import {
  createMarkdownEditor,
  type EditorCommands,
  type EditorSelectionInfo,
  setEditorDoc,
} from "@/editor/codemirror";
import { api, ApiError } from "@/lib/api";
import { computeLineDiff, computeTextMetrics } from "@/lib/diffUtils";
import type {
  ArticleDetail,
  ParagraphAction,
  TitleCandidate,
} from "@/lib/types";
import { cn, formatTime } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

export type AssistDrawerTab =
  | "titles"
  | "paragraph"
  | "deai"
  | "quality"
  | "versions"
  | "final"
  | "full_ai"
  | null;

export interface ArticleEditorHandle {
  insertImageMarkdown: (url: string, alt?: string) => void;
  scrollToSection: (headingTitle: string) => void;
  openDrawer: (tab: Exclude<AssistDrawerTab, null>) => void;
}

interface ConflictState {
  remote: ArticleDetail;
  reason: string;
}

type FullAiMode = "create" | "polish" | "continue";

export const ArticleEditorWorkspace = forwardRef<
  ArticleEditorHandle,
  {
    articleId: string;
    runId?: string | null;
    sourceId?: string | null;
    initialTitleCandidates?: TitleCandidate[];
    embedded?: boolean;
    headerLeft?: React.ReactNode;
  }
>(function ArticleEditorWorkspace(
  {
    articleId,
    runId = null,
    sourceId = null,
    initialTitleCandidates = [],
    embedded = false,
    headerLeft,
  },
  ref,
) {
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);
  const autoSaveEnabled = useUiStore((s) => s.autoSaveEnabled);
  const setAutoSaveEnabled = useUiStore((s) => s.setAutoSaveEnabled);

  const articleQuery = useQuery({
    queryKey: ["article", articleId],
    queryFn: () => api.getArticle(articleId),
    enabled: Boolean(articleId),
  });

  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [dirty, setDirty] = useState(false);
  const [saveStateText, setSaveStateText] = useState<string>("已同步");
  const [viewMode, setViewMode] = useState<"split" | "edit" | "preview">("split");
  const [drawerTab, setDrawerTab] = useState<AssistDrawerTab>(null);
  const [selection, setSelection] = useState<EditorSelectionInfo | null>(null);
  const [conflict, setConflict] = useState<ConflictState | null>(null);
  const [showConflictDiff, setShowConflictDiff] = useState(false);

  // 全文 AI 辅助（非阻塞抽屉）
  const [fullAiMode, setFullAiMode] = useState<FullAiMode>("polish");
  const [fullAiInstruction, setFullAiInstruction] = useState("");
  const [fullAiStatus, setFullAiStatus] = useState<{
    progress: number;
    message: string | null;
    status: string;
  } | null>(null);

  const editorRef = useRef<EditorView | null>(null);
  const editorHost = useRef<HTMLDivElement | null>(null);
  const commandsRef = useRef<EditorCommands | null>(null);

  // 实时可变引用：确保异步回调（AI 完成 / 定时轮询）读取最新未保存状态，绝不误覆盖用户编辑
  const dirtyRef = useRef(false);
  const titleRef = useRef("");
  const contentRef = useRef("");
  const syncedUpdatedAtRef = useRef<string | null>(null);
  const initializedArticleIdRef = useRef<string | null>(null);

  useEffect(() => {
    dirtyRef.current = dirty;
  }, [dirty]);
  useEffect(() => {
    titleRef.current = title;
  }, [title]);
  useEffect(() => {
    contentRef.current = content;
  }, [content]);

  useImperativeHandle(
    ref,
    () => ({
      insertImageMarkdown: (url: string, alt?: string) => {
        commandsRef.current?.insertImage(url, alt);
      },
      scrollToSection: (headingTitle: string) => {
        commandsRef.current?.scrollToHeading(headingTitle);
      },
      openDrawer: (tab) => setDrawerTab(tab),
    }),
    [],
  );

  // 销毁旧编辑器（切换 articleId 或卸载时）
  useEffect(() => {
    return () => {
      editorRef.current?.destroy();
      editorRef.current = null;
      commandsRef.current = null;
      initializedArticleIdRef.current = null;
    };
  }, [articleId]);

  // 初次装载文章后挂载 CodeMirror
  useEffect(() => {
    const data = articleQuery.data;
    if (!data || !editorHost.current) return;
    if (editorRef.current && initializedArticleIdRef.current === data.id) return;

    editorRef.current?.destroy();
    editorRef.current = createMarkdownEditor(
      editorHost.current,
      data.content,
      (nextVal) => {
        setContent(nextVal);
        contentRef.current = nextVal;
        setDirty(true);
        dirtyRef.current = true;
      },
      undefined,
      {
        onSelectionChange: (sel) => setSelection(sel),
        onReadyCommands: (cmds) => {
          commandsRef.current = cmds;
        },
      },
    );
    initializedArticleIdRef.current = data.id;
    syncedUpdatedAtRef.current = data.updated_at;
    setTitle(data.title);
    setContent(data.content);
    setDirty(false);
    dirtyRef.current = false;
    setConflict(null);
    setSaveStateText(`已同步 v${data.current_version_no}`);
  }, [articleQuery.data, viewMode]);

  // 服务端数据刷新保护：
  // 1) 若本地无未保存编辑 -> 安全同步到编辑器；
  // 2) 若本地有未保存编辑且服务端内容发生变化 -> 绝不覆盖！进入冲突保护横幅。
  useEffect(() => {
    const data = articleQuery.data;
    if (!data || initializedArticleIdRef.current !== data.id) return;
    if (data.updated_at === syncedUpdatedAtRef.current) return;

    if (!dirtyRef.current) {
      syncedUpdatedAtRef.current = data.updated_at;
      setTitle(data.title);
      setContent(data.content);
      if (editorRef.current) setEditorDoc(editorRef.current, data.content);
      setSaveStateText(`已同步服务端更新 v${data.current_version_no}`);
    } else if (data.content !== contentRef.current || data.title !== titleRef.current) {
      setConflict({
        remote: data,
        reason: "检测到服务端文章已更新（如 AI 管线生成或其他标签页修改），已拦截自动覆盖以保护你未保存的编辑内容。",
      });
    }
  }, [articleQuery.data]);

  const applySyncedArticle = useCallback(
    (fresh: ArticleDetail, label?: string) => {
      syncedUpdatedAtRef.current = fresh.updated_at;
      setDirty(false);
      dirtyRef.current = false;
      setConflict(null);
      setTitle(fresh.title);
      setContent(fresh.content);
      if (editorRef.current) setEditorDoc(editorRef.current, fresh.content);
      setSaveStateText(label ?? `已同步 v${fresh.current_version_no}`);
      queryClient.setQueryData(["article", articleId], fresh);
      queryClient.invalidateQueries({ queryKey: ["articles"] });
      queryClient.invalidateQueries({ queryKey: ["final-preview", articleId] });
    },
    [articleId, queryClient],
  );

  const performSave = useCallback(
    async (opts?: { forceOverwrite?: boolean; silent?: boolean }): Promise<ArticleDetail> => {
      const safeTitle = titleRef.current.trim() || "未命名文章";
      const payload = {
        title: safeTitle,
        content: contentRef.current,
        ...(opts?.forceOverwrite || !syncedUpdatedAtRef.current
          ? {}
          : { expected_updated_at: syncedUpdatedAtRef.current }),
      };
      try {
        const updated = await api.updateArticle(articleId, payload);
        syncedUpdatedAtRef.current = updated.updated_at;
        setDirty(false);
        dirtyRef.current = false;
        setConflict(null);
        const ts = formatTime(new Date().toISOString()).split(" ")[1] ?? "";
        setSaveStateText(opts?.silent ? `自动保存 ${ts}` : `已保存 ${ts}`);
        queryClient.setQueryData(["article", articleId], updated);
        queryClient.invalidateQueries({ queryKey: ["articles"] });
        return updated;
      } catch (err) {
        const apiErr = err as ApiError;
        if (apiErr.status === 409 || apiErr.code === "conflict") {
          const remote = await api.getArticle(articleId);
          setConflict({
            remote,
            reason: apiErr.message || "并发修改冲突：服务端内容已变更，请选择保留方式。",
          });
          setSaveStateText("存在并发冲突");
        } else {
          setSaveStateText(`保存失败：${apiErr.message}`);
          if (!opts?.silent) {
            pushToast({ tone: "danger", title: "保存失败", description: apiErr.message });
          }
        }
        throw err;
      }
    },
    [articleId, pushToast, queryClient],
  );

  const manualSave = useMutation({
    mutationFn: () => performSave({ silent: false }),
  });

  // 防抖自动保存（2.2s 无输入自动保存，遇冲突暂停）
  useEffect(() => {
    if (!autoSaveEnabled || !dirty || conflict) return;
    const timer = window.setTimeout(() => {
      setSaveStateText("自动保存中…");
      performSave({ silent: true }).catch(() => {
        // 冲突或错误已在 performSave 内处理
      });
    }, 2200);
    return () => window.clearTimeout(timer);
  }, [autoSaveEnabled, dirty, title, content, conflict, performSave]);

  // 键盘 Cmd/Ctrl + S 保存快捷键
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        manualSave.mutate();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [manualSave]);

  // 冲突解决：保留本地修改（先给服务端现状存快照，再强推本地内容）
  const resolveKeepLocal = useMutation({
    mutationFn: async () => {
      await api.saveVersion(articleId, "并发冲突前保留服务端快照");
      return performSave({ forceOverwrite: true, silent: false });
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["versions", articleId] });
      pushToast({
        tone: "success",
        title: "已保留你的本地编辑",
        description: "原服务端版本已自动备份到历史版本，无任何数据丢失",
      });
    },
  });

  // 冲突解决：采用服务端新内容（如果本地有差异，先把本地内容写入新版本再切回服务端内容）
  const resolveAdoptRemote = useMutation({
    mutationFn: async () => {
      if (!conflict) return null;
      const remoteSnap = conflict.remote;
      // 先把用户未保存草稿强制落盘存一个手动备份版本，再恢复为服务端最新内容
      await api.updateArticle(articleId, {
        title: titleRef.current.trim() || remoteSnap.title,
        content: contentRef.current,
      });
      await api.saveVersion(articleId, "采用服务端新内容前自动备份本地草稿");
      return api.updateArticle(articleId, {
        title: remoteSnap.title,
        content: remoteSnap.content,
      });
    },
    onSuccess: (fresh) => {
      if (fresh) {
        applySyncedArticle(fresh, "已采用最新生成内容");
        queryClient.invalidateQueries({ queryKey: ["versions", articleId] });
        pushToast({
          tone: "info",
          title: "已切换至服务端最新内容",
          description: "你的本地编辑已自动备份至「历史版本」，可随时找回",
        });
      }
    },
  });

  // 全文 AI 任务（发起前自动落盘，完成时检查 dirtyRef 防止覆盖）
  const fullAiMutation = useMutation({
    mutationFn: async () => {
      if (dirtyRef.current) await performSave({ silent: true });
      const task = await api.aiGenerate({
        article_id: articleId,
        instruction: fullAiInstruction,
        mode: fullAiMode,
      });
      return api.waitTask(task.id, {
        intervalMs: 1000,
        onTick: (t) =>
          setFullAiStatus({
            progress: t.progress,
            message: t.progress_message,
            status: t.status,
          }),
      });
    },
    onSuccess: async (task) => {
      if (task.status === "SUCCESS") {
        setFullAiStatus({ progress: 100, message: "生成完成", status: "SUCCESS" });
        queryClient.invalidateQueries({ queryKey: ["versions", articleId] });
        const fresh = await api.getArticle(articleId);
        if (dirtyRef.current) {
          setConflict({
            remote: fresh,
            reason: "全文 AI 生成已完成，但你在等待期间编辑了正文！请核对后再决定是否采用。",
          });
          pushToast({
            tone: "warning",
            title: "AI 生成完成（已保护未保存编辑）",
            description: "请在顶部保护横幅中选择采用方式",
          });
        } else {
          applySyncedArticle(fresh, `AI 生成已同步 v${fresh.current_version_no}`);
          pushToast({ tone: "success", title: "AI 生成完成并已保存新版本" });
        }
      } else {
        setFullAiStatus({
          progress: task.progress,
          message: task.last_error,
          status: task.status,
        });
      }
    },
    onError: (err) =>
      setFullAiStatus({
        progress: 0,
        message: (err as ApiError).message,
        status: "FAILED",
      }),
  });

  const exportMarkdown = useMutation({
    mutationFn: async () => {
      if (dirtyRef.current) await performSave({ silent: true });
      return api.publish(articleId, { platform: "markdown" });
    },
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ["exports"] });
      pushToast({
        tone: "success",
        title: "已导出本地 Markdown 包",
        description: `${res.location}（含 ${res.images_copied} 张本地图片）`,
      });
    },
    onError: (err) =>
      pushToast({ tone: "danger", title: "导出失败", description: (err as ApiError).message }),
  });

  const metrics = useMemo(() => computeTextMetrics(content), [content]);

  if (articleQuery.isPending) {
    return (
      <div className="flex h-64 items-center justify-center">
        <Spinner />
      </div>
    );
  }

  if (articleQuery.isError || !articleQuery.data) {
    return (
      <div className="rounded-md bg-danger-bg p-4 text-sm text-danger">
        文章加载失败：{((articleQuery.error as ApiError) ?? new Error("未知错误")).message}
      </div>
    );
  }

  const aiRunning = fullAiStatus?.status === "RUNNING" || fullAiStatus?.status === "PENDING";

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* 顶栏：保存状态 + 字数 + 视图切换 + 工具分组 + 确认终稿 */}
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5 border-b border-border bg-white px-3 py-1.5">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          {headerLeft}
          <span
            className={cn(
              "inline-flex items-center gap-1.5 text-[11.5px] font-medium",
              conflict ? "text-danger" : dirty ? "text-warning" : "text-success",
            )}
          >
            <span
              className={cn(
                "h-1.5 w-1.5 rounded-full",
                conflict ? "bg-danger" : dirty ? "bg-warning" : "bg-success",
              )}
            />
            {conflict ? "冲突保护中" : dirty ? "未保存修改" : saveStateText}
          </span>
          <span className="text-[11px] text-muted">
            {metrics.wordCount} 字 · {metrics.paragraphs} 段 · 约 {metrics.readingMinutes} 分钟
          </span>
          <label className="inline-flex cursor-pointer items-center gap-1 text-[11px] text-muted">
            <Checkbox
              checked={autoSaveEnabled}
              onChange={(e) => setAutoSaveEnabled(e.target.checked)}
            />
            自动保存
          </label>
        </div>

        <div className="flex flex-wrap items-center gap-1">
          <SegmentedTabs
            value={viewMode}
            onChange={setViewMode}
            options={[
              { value: "edit", label: "编辑" },
              { value: "split", label: "分屏" },
              { value: "preview", label: "预览" },
            ]}
          />
          <Button
            size="sm"
            variant="ghost"
            className="h-7 px-2"
            title="保存 (⌘S)"
            aria-label="保存"
            onClick={() => manualSave.mutate()}
            disabled={manualSave.isPending}
          >
            <Save size={13} />
            <span className="hidden xl:inline">保存</span>
          </Button>

          <span className="mx-0.5 h-4 w-px bg-border" />

          <div className="flex items-center gap-0.5 rounded-lg border border-border bg-muted-bg/40 p-0.5">
            <Button
              size="sm"
              variant="ghost"
              title="标题候选与评分"
              className={cn(
                "h-7 px-2 text-[11.5px]",
                drawerTab === "titles" && "bg-white text-primary shadow-xs",
              )}
              onClick={() => setDrawerTab((t) => (t === "titles" ? null : "titles"))}
            >
              <Heading size={13} /> 标题
            </Button>
            <Button
              size="sm"
              variant="ghost"
              title="AI 辅助写作（段落精修 & 全文指令）"
              className={cn(
                "h-7 px-2 text-[11.5px]",
                drawerTab === "paragraph" && "bg-white text-primary shadow-xs",
              )}
              onClick={() => setDrawerTab((t) => (t === "paragraph" ? null : "paragraph"))}
            >
              <Sparkles size={13} /> AI 辅助
            </Button>
            <Button
              size="sm"
              variant="ghost"
              title="去 AI 味引擎"
              className={cn(
                "h-7 px-2 text-[11.5px]",
                drawerTab === "deai" && "bg-white text-primary shadow-xs",
              )}
              onClick={() => setDrawerTab((t) => (t === "deai" ? null : "deai"))}
            >
              <WandSparkles size={13} /> 去 AI 味
            </Button>
            <Button
              size="sm"
              variant="ghost"
              title="深度文章质量评估（十维度评分 / 选择性修订 / 一键修复）"
              className={cn(
                "h-7 px-2 text-[11.5px]",
                drawerTab === "quality" && "bg-white text-primary shadow-xs",
              )}
              onClick={() => setDrawerTab((t) => (t === "quality" ? null : "quality"))}
            >
              <ClipboardCheck size={13} /> 质量评估
            </Button>
            <Button
              size="sm"
              variant="ghost"
              title="历史版本与版本 Diff"
              className={cn(
                "h-7 px-2 text-[11.5px]",
                drawerTab === "versions" && "bg-white text-primary shadow-xs",
              )}
              onClick={() => setDrawerTab((t) => (t === "versions" ? null : "versions"))}
            >
              <History size={13} /> 版本
            </Button>
          </div>

          {!embedded && (
            <Button
              size="sm"
              variant="ghost"
              className="h-7 px-2 text-[11.5px]"
              onClick={() => exportMarkdown.mutate()}
              disabled={exportMarkdown.isPending}
            >
              <UploadCloud size={13} /> 导出
            </Button>
          )}
          <Button
            size="sm"
            className="h-7"
            onClick={() => setDrawerTab((t) => (t === "final" ? null : "final"))}
          >
            <FileCheck2 size={13} /> 确认终稿
          </Button>
        </div>
      </div>

      {/* 并发冲突与防覆盖横幅（非模态） */}
      {conflict && (
        <div className="border-b border-warning/40 bg-warning-bg/70 px-4 py-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-xs text-foreground">
              <AlertTriangle size={15} className="shrink-0 text-warning" />
              <span>{conflict.reason}</span>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <Button
                size="sm"
                variant="outline"
                onClick={() => setShowConflictDiff((v) => !v)}
              >
                {showConflictDiff ? "收起差异对照" : "查看差异 Diff"}
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={() => resolveAdoptRemote.mutate()}
                disabled={resolveAdoptRemote.isPending}
              >
                采用服务端新内容（先备份本地）
              </Button>
              <Button
                size="sm"
                onClick={() => resolveKeepLocal.mutate()}
                disabled={resolveKeepLocal.isPending}
              >
                <CheckCircle2 size={12} /> 保留我的编辑
              </Button>
            </div>
          </div>
          {showConflictDiff && (
            <div className="mt-2 rounded-md bg-white p-2.5">
              <DiffViewer
                segments={computeLineDiff(content, conflict.remote.content)}
                leftLabel="我的本地未保存内容"
                rightLabel={`服务端最新内容 (v${conflict.remote.current_version_no})`}
                maxHeight="16rem"
              />
            </div>
          )}
        </div>
      )}

      {/* 标题输入栏 */}
      <div className="border-b border-border bg-white px-3 py-1.5">
        <Input
          className="!h-8 border-transparent bg-transparent px-1 !text-[15px] font-semibold focus:border-transparent focus:bg-transparent"
          value={title}
          onChange={(e) => {
            setTitle(e.target.value);
            titleRef.current = e.target.value;
            setDirty(true);
            dirtyRef.current = true;
          }}
          placeholder="输入文章标题，或点击右上角「标题」由 AI 生成评分方案…"
          aria-label="文章标题"
        />
      </div>

      {/* 主体：CodeMirror 分屏编辑 + 实时预览 */}
      <div
        className={`grid min-h-0 flex-1 gap-0 bg-white ${
          viewMode === "split" ? "grid-cols-1 lg:grid-cols-2" : "grid-cols-1"
        }`}
      >
        {viewMode !== "preview" && (
          <div className="flex min-h-72 flex-col overflow-hidden border-r border-border">
            <EditorToolbar
              articleId={articleId}
              sourceId={sourceId}
              getCommands={() => commandsRef.current}
            />
            <SelectionQuickBar
              selection={selection}
              onPickAction={(_action: ParagraphAction) => {
                setDrawerTab("paragraph");
              }}
            />
            <div
              ref={editorHost}
              className="min-h-0 flex-1 overflow-y-auto [&_.cm-editor]:h-full"
            />
          </div>
        )}

        {viewMode !== "edit" && (
          <div className="flex min-h-72 flex-col overflow-hidden bg-background/40">
            <div className="flex items-center justify-between border-b border-border bg-white px-3.5 py-1 text-[11px] text-muted">
              <span className="inline-flex items-center gap-1.5 font-medium">
                {viewMode === "split" ? <Columns2 size={12} /> : <Eye size={12} />}
                实时预览
              </span>
              <span>{metrics.headings} 个章节</span>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto px-6 py-4">
              {title.trim() && (
                <h1 className="mb-4 border-b border-border pb-2 text-xl font-bold text-foreground">
                  {title}
                </h1>
              )}
              <MarkdownPreview content={content} />
            </div>
          </div>
        )}
      </div>

      {/* 右侧统一非模态侧滑工作抽屉（替代零散 Dialog） */}
      <Drawer
        open={drawerTab !== null}
        onClose={() => setDrawerTab(null)}
        width={drawerTab === "quality" ? "44rem" : "38rem"}
        title={
          drawerTab === "titles"
            ? "标题候选与评分"
            : drawerTab === "paragraph"
              ? "AI 辅助写作（段落精修 & 全文指令）"
              : drawerTab === "deai"
                ? "去 AI 味引擎（双栏 / 行内逐段 Diff）"
                : drawerTab === "quality"
                  ? "文章质量评估（十维度 · 确定性 + AI 审阅）"
                  : drawerTab === "versions"
                    ? "历史版本与版本 Diff"
                    : drawerTab === "final"
                      ? "确认终稿与风格进化"
                      : "AI 辅助"
        }
        subtitle={
          drawerTab === "paragraph"
            ? "选中编辑器任意段落即可局部改写；原文保留，支持一键接受或拒绝"
            : drawerTab === "deai"
              ? "FactSnapshot 事实守卫保护，支持逐段接受与一键回滚"
              : drawerTab === "quality"
                ? "问题可点击定位；支持选择性修订、一键修复、修订前后 Diff 与事实保护校验"
                : undefined
        }
      >
        {drawerTab === "titles" && (
          <TitleCandidatesPanel
            runId={runId}
            articleId={articleId}
            initialCandidates={initialTitleCandidates}
            currentTitle={title}
            onSelectTitle={(picked) => {
              setTitle(picked);
              titleRef.current = picked;
              queryClient.invalidateQueries({ queryKey: ["article", articleId] });
            }}
          />
        )}

        {drawerTab === "paragraph" && (
          <div className="space-y-4">
            <ParagraphAssistPanel
              articleId={articleId}
              sourceId={sourceId}
              selection={selection}
              onAcceptReplace={(from, to, revisedText) => {
                commandsRef.current?.replaceRange(from, to, revisedText);
              }}
            />

            <details className="rounded-lg border border-border bg-muted-bg/25 p-3">
              <summary className="flex cursor-pointer items-center gap-1.5 text-xs font-semibold text-foreground">
                <PenLine size={13} className="text-primary" />
                全文级 AI 指令生成 / 续写（异步后台任务）
              </summary>
              <div className="mt-2.5 space-y-2">
                <Select
                  value={fullAiMode}
                  onChange={(e) => setFullAiMode(e.target.value as FullAiMode)}
                  disabled={aiRunning}
                >
                  <option value="polish">全文润色（保持结构与事实）</option>
                  <option value="continue">全文续写（在末尾继续展开）</option>
                  <option value="create">按指令重写初稿（自动保存旧版本）</option>
                </Select>
                <Textarea
                  className="min-h-20 bg-white"
                  placeholder="输入全文写作/续写要求…"
                  value={fullAiInstruction}
                  onChange={(e) => setFullAiInstruction(e.target.value)}
                  disabled={aiRunning}
                />
                {fullAiStatus && (
                  <div className="text-xs text-muted">
                    <div className="mb-1 flex items-center justify-between">
                      <span>
                        {fullAiStatus.status} · {fullAiStatus.message ?? ""}
                      </span>
                      <span>{Math.round(fullAiStatus.progress)}%</span>
                    </div>
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted-bg">
                      <div
                        className="h-full bg-primary transition-all"
                        style={{ width: `${fullAiStatus.progress}%` }}
                      />
                    </div>
                  </div>
                )}
                <Button
                  size="sm"
                  disabled={!fullAiInstruction.trim() || aiRunning}
                  onClick={() => {
                    setFullAiStatus({ progress: 5, message: "任务排队中…", status: "PENDING" });
                    fullAiMutation.mutate();
                  }}
                >
                  <Sparkles size={13} /> 执行全文 AI 任务
                </Button>
              </div>
            </details>
          </div>
        )}

        {drawerTab === "deai" && (
          <DeAIPanel
            articleId={articleId}
            hasUnsavedEdits={dirty}
            onEnsureSaved={async () => {
              await performSave({ silent: true });
            }}
            onApplied={async () => {
              const fresh = await api.getArticle(articleId);
              applySyncedArticle(fresh, `去 AI 味已应用 v${fresh.current_version_no}`);
            }}
          />
        )}

        {drawerTab === "quality" && (
          <QualityPanel
            articleId={articleId}
            hasUnsavedEdits={dirty}
            onEnsureSaved={async () => {
              await performSave({ silent: true });
            }}
            onApplied={async () => {
              const fresh = await api.getArticle(articleId);
              applySyncedArticle(fresh, `质量修订已应用 v${fresh.current_version_no}`);
            }}
            onLocate={(issue) => {
              if (!issue.excerpt) return;
              setViewMode((mode) => (mode === "preview" ? "split" : mode));
              commandsRef.current?.scrollToText(issue.excerpt);
            }}
          />
        )}

        {drawerTab === "versions" && (
          <VersionHistoryPanel
            articleId={articleId}
            currentContent={content}
            hasUnsavedEdits={dirty}
            onEnsureSaved={async () => {
              await performSave({ silent: true });
            }}
            onRestored={(restored) => {
              applySyncedArticle(
                { ...(articleQuery.data as ArticleDetail), ...restored },
                `已恢复历史版本`,
              );
            }}
          />
        )}

        {drawerTab === "final" && (
          <FinalDraftPanel
            articleId={articleId}
            hasUnsavedEdits={dirty}
            onEnsureSaved={async () => {
              await performSave({ silent: true });
            }}
            onOpenDeai={() => setDrawerTab("deai")}
            onOpenTitles={() => setDrawerTab("titles")}
            onConfirmed={async () => {
              const fresh = await api.getArticle(articleId);
              applySyncedArticle(fresh, `终稿已确认 v${fresh.current_version_no}`);
            }}
          />
        )}
      </Drawer>

      {/* 隐藏式 Card 引用保活以对齐样式 */}
      <Card className="hidden" />
    </div>
  );
});
