import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { History, ImagePlus, Save, Sparkles, UploadCloud, WandSparkles } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { type EditorView } from "@codemirror/view";
import { Link, useParams } from "react-router-dom";

import { DeAIPanel } from "@/components/deai/DeAIPanel";
import { MarkdownPreview } from "@/components/markdown/MarkdownPreview";
import { Badge, Card, CardContent, CardHeader, CardTitle, Spinner } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { createMarkdownEditor, setEditorDoc } from "@/editor/codemirror";
import { api, ApiError } from "@/lib/api";
import { formatTime } from "@/lib/utils";

type AiMode = "create" | "polish" | "continue";

const MODE_LABELS: Record<AiMode, string> = {
  create: "创作（按指令从头写）",
  polish: "润色（改写现有正文）",
  continue: "续写（接着正文继续）",
};

export function ArticleEditorPage() {
  const { id = "" } = useParams();
  const queryClient = useQueryClient();

  const article = useQuery({ queryKey: ["article", id], queryFn: () => api.getArticle(id) });
  const versions = useQuery({ queryKey: ["versions", id], queryFn: () => api.listVersions(id) });

  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [dirty, setDirty] = useState(false);
  const [saveMsg, setSaveMsg] = useState<string | null>(null);
  const [aiOpen, setAiOpen] = useState(false);
  const [aiMode, setAiMode] = useState<AiMode>("polish");
  const [instruction, setInstruction] = useState("");
  const [aiTask, setAiTask] = useState<{ progress: number; message: string | null; status: string } | null>(null);
  const [imageUrl, setImageUrl] = useState("");
  const [insertMsg, setInsertMsg] = useState<string | null>(null);
  const [exportMsg, setExportMsg] = useState<string | null>(null);
  const [versionOpen, setVersionOpen] = useState(false);
  const [versionNote, setVersionNote] = useState("");
  const [deaiOpen, setDeaiOpen] = useState(false);

  const editorRef = useRef<EditorView | null>(null);
  const editorHost = useRef<HTMLDivElement | null>(null);
  const insertRef = useRef<(text: string) => void>(() => {});

  // 卸载时销毁 CodeMirror 实例
  useEffect(() => {
    return () => {
      editorRef.current?.destroy();
      editorRef.current = null;
    };
  }, []);

  // 文章加载完成后初始化 CodeMirror（加载期 DOM 尚未挂载，不能在 mount 时创建）
  useEffect(() => {
    if (article.isPending || article.isError || !article.data) return;
    if (!editorHost.current || editorRef.current) return;
    editorRef.current = createMarkdownEditor(
      editorHost.current,
      article.data.content,
      (value) => {
        setContent(value);
        setDirty(true);
      },
      (register) => {
        insertRef.current = register;
      },
    );
    setTitle(article.data.title);
    setContent(article.data.content);
  }, [article.data, article.isPending, article.isError]);

  // 服务端数据变化（AI 生成 / 恢复版本后）且本地无未保存修改时同步编辑器
  useEffect(() => {
    if (article.data && !dirty && editorRef.current) {
      setTitle(article.data.title);
      setContent(article.data.content);
      setEditorDoc(editorRef.current, article.data.content);
    }
  }, [article.data, dirty]);

  const saveMutation = useMutation({
    mutationFn: () => api.updateArticle(id, { title, content }),
    onSuccess: () => {
      setDirty(false);
      setSaveMsg(`已保存 ${formatTime(new Date().toISOString())}`);
      queryClient.invalidateQueries({ queryKey: ["article", id] });
      queryClient.invalidateQueries({ queryKey: ["articles"] });
    },
    onError: (error) => setSaveMsg(`保存失败：${(error as ApiError).message}`),
  });

  const versionMutation = useMutation({
    mutationFn: () => api.saveVersion(id, versionNote || undefined),
    onSuccess: () => {
      setVersionOpen(false);
      setVersionNote("");
      queryClient.invalidateQueries({ queryKey: ["versions", id] });
      queryClient.invalidateQueries({ queryKey: ["article", id] });
    },
  });

  const restoreMutation = useMutation({
    mutationFn: (versionNo: number) => api.restoreVersion(id, versionNo),
    onSuccess: (restored) => {
      setDirty(false);
      queryClient.invalidateQueries({ queryKey: ["versions", id] });
      queryClient.invalidateQueries({ queryKey: ["article", id] });
      setTitle(restored.title);
      setContent(restored.content);
      if (editorRef.current) setEditorDoc(editorRef.current, restored.content);
    },
  });

  // AI 生成：发起任务并轮询
  const aiMutation = useMutation({
    mutationFn: async () => {
      // 先保存当前内容，避免 AI 在旧快照上工作
      await api.updateArticle(id, { title, content });
      setDirty(false);
      const task = await api.aiGenerate({ article_id: id, instruction, mode: aiMode });
      return api.waitTask(task.id, {
        intervalMs: 1200,
        onTick: (t) =>
          setAiTask({ progress: t.progress, message: t.progress_message, status: t.status }),
      });
    },
    onSuccess: (task) => {
      if (task.status === "SUCCESS") {
        setAiTask({ progress: 100, message: "完成", status: "SUCCESS" });
        queryClient.invalidateQueries({ queryKey: ["article", id] });
        queryClient.invalidateQueries({ queryKey: ["versions", id] });
        queryClient.invalidateQueries({ queryKey: ["articles"] });
        // 拉取生成后的正文刷新编辑器
        api.getArticle(id).then((fresh) => {
          setDirty(false);
          setTitle(fresh.title);
          setContent(fresh.content);
          if (editorRef.current) setEditorDoc(editorRef.current, fresh.content);
        });
      } else {
        setAiTask({ progress: task.progress, message: task.last_error, status: task.status });
      }
    },
    onError: (error) => setAiTask({ progress: 0, message: (error as ApiError).message, status: "FAILED" }),
  });

  // 插入图片：下载任务完成后把相对 URL 写入光标处
  const insertImageMutation = useMutation({
    mutationFn: async (url: string) => {
      const task = await api.downloadAsset(url, id);
      return api.waitTask(task.id, { timeoutMs: 120_000, intervalMs: 1000 });
    },
    onSuccess: async (task) => {
      if (task.status !== "SUCCESS") {
        setInsertMsg(`下载失败：${task.last_error ?? task.status}`);
        return;
      }
      const assetId = String((task.result as { asset_id?: string })?.asset_id ?? "");
      const assets = await api.listAssets({ limit: 200 });
      const asset = assets.items.find((a) => a.id === assetId);
      if (!asset) {
        setInsertMsg("下载成功但未找到素材记录");
        return;
      }
      insertRef.current(`\n![${asset.filename}](${asset.file_url})\n`);
      setInsertMsg(`已插入图片（${asset.format} ${asset.width}x${asset.height}）`);
      setImageUrl("");
      queryClient.invalidateQueries({ queryKey: ["assets"] });
    },
    onError: (error) => setInsertMsg(`下载失败：${(error as ApiError).message}`),
  });

  const exportMutation = useMutation({
    mutationFn: () => api.publish(id),
    onSuccess: (result) => {
      setExportMsg(`已导出：${result.location}（含 ${result.images_copied} 张图）`);
    },
    onError: (error) => setExportMsg(`导出失败：${(error as ApiError).message}`),
  });

  if (article.isPending) {
    return (
      <div className="flex justify-center py-24">
        <Spinner />
      </div>
    );
  }
  if (article.isError) {
    return <div className="p-6 text-sm text-danger">文章加载失败：{(article.error as ApiError).message}</div>;
  }

  const aiRunning = aiTask?.status === "RUNNING" || aiTask?.status === "PENDING";

  return (
    <div className="mx-auto flex h-full max-w-6xl flex-col p-6">
      <div className="mb-3 flex items-center gap-3">
        <Link to="/articles" className="text-xs text-muted">
          ← 返回列表
        </Link>
        <span className="text-xs text-muted">
          版本 v{article.data.current_version_no} · {dirty ? "有未保存修改" : "已同步"}
        </span>
        {saveMsg && <span className="text-xs text-success">{saveMsg}</span>}
      </div>

      <Input
        className="mb-3 !h-10 !text-base font-semibold"
        value={title}
        onChange={(e) => {
          setTitle(e.target.value);
          setDirty(true);
        }}
        placeholder="文章标题"
        aria-label="文章标题"
      />

      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Button onClick={() => saveMutation.mutate()} disabled={saveMutation.isPending}>
          <Save size={14} /> 保存
        </Button>
        <Button variant="outline" onClick={() => setVersionOpen(true)}>
          <History size={14} /> 存版本
        </Button>
        <Button variant="outline" onClick={() => setAiOpen(true)} disabled={aiRunning}>
          <Sparkles size={14} /> AI 生成
        </Button>
        <Button variant="outline" onClick={() => setDeaiOpen(true)}>
          <WandSparkles size={14} /> 去 AI 味
        </Button>
        <Button variant="outline" onClick={() => exportMutation.mutate()} disabled={exportMutation.isPending}>
          <UploadCloud size={14} /> 导出 Markdown
        </Button>
        <div className="flex flex-1 items-center gap-1.5">
          <Input
            className="max-w-72"
            placeholder="图片 URL，下载后插入光标处"
            value={imageUrl}
            onChange={(e) => setImageUrl(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && imageUrl.trim()) {
                insertImageMutation.mutate(imageUrl.trim());
              }
            }}
          />
          <Button
            variant="outline"
            disabled={!imageUrl.trim() || insertImageMutation.isPending}
            onClick={() => insertImageMutation.mutate(imageUrl.trim())}
          >
            <ImagePlus size={14} /> 下载并插入
          </Button>
        </div>
      </div>

      {(insertMsg || exportMsg || aiTask?.message) && (
        <div className="mb-3 text-xs text-muted">
          {insertMsg && <div>{insertMsg}</div>}
          {exportMsg && <div>{exportMsg}</div>}
        </div>
      )}

      <div className="grid min-h-0 flex-1 grid-cols-2 gap-3">
        <Card className="flex min-h-80 flex-col overflow-hidden">
          <CardHeader className="py-2">
            <CardTitle>正文（Markdown）</CardTitle>
          </CardHeader>
          <div ref={editorHost} className="min-h-0 flex-1 overflow-hidden [&_.cm-editor]:h-full" />
        </Card>
        <Card className="flex min-h-80 flex-col overflow-hidden">
          <CardHeader className="py-2">
            <CardTitle>预览</CardTitle>
          </CardHeader>
          <CardContent className="min-h-0 flex-1 overflow-y-auto">
            <MarkdownPreview content={content} />
          </CardContent>
        </Card>
      </div>

      {/* 版本抽屉 */}
      <Dialog open={versionOpen} onClose={() => setVersionOpen(false)} title="版本历史">
        <div className="mb-3 flex gap-1.5">
          <Input
            placeholder="版本备注（可选）"
            value={versionNote}
            onChange={(e) => setVersionNote(e.target.value)}
          />
          <Button onClick={() => versionMutation.mutate()} disabled={versionMutation.isPending}>
            存当前为版本
          </Button>
        </div>
        <ul className="max-h-72 overflow-y-auto">
          {versions.data?.map((version) => (
            <li
              key={version.version_no}
              className="flex items-center justify-between border-b border-border py-2 last:border-0"
            >
              <div>
                <div className="text-[13px] font-medium">
                  v{version.version_no}{" "}
                  <Badge tone={version.source === "ai" ? "primary" : version.source === "restore" ? "warning" : "muted"}>
                    {version.source}
                  </Badge>
                </div>
                <div className="text-xs text-muted">
                  {formatTime(version.created_at)}
                  {version.note ? ` · ${version.note}` : ""}
                </div>
              </div>
              <Button
                variant="outline"
                size="sm"
                onClick={() => restoreMutation.mutate(version.version_no)}
                disabled={restoreMutation.isPending}
              >
                恢复
              </Button>
            </li>
          ))}
        </ul>
      </Dialog>

      {/* 去 AI 味面板 */}
      <Dialog open={deaiOpen} onClose={() => setDeaiOpen(false)} title="去 AI 味" width="44rem">
        <DeAIPanel
          articleId={id}
          onApplied={() => {
            // 应用后刷新正文到编辑器
            api.getArticle(id).then((fresh) => {
              setDirty(false);
              setTitle(fresh.title);
              setContent(fresh.content);
              if (editorRef.current) setEditorDoc(editorRef.current, fresh.content);
            });
          }}
        />
      </Dialog>

      {/* AI 面板 */}
      <Dialog open={aiOpen} onClose={() => !aiRunning && setAiOpen(false)} title="AI 生成">
        <label className="mb-1 block text-xs text-muted" htmlFor="ai-mode">
          生成模式
        </label>
        <Select
          id="ai-mode"
          className="mb-3"
          value={aiMode}
          onChange={(e) => setAiMode(e.target.value as AiMode)}
          disabled={aiRunning}
        >
          {Object.entries(MODE_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </Select>
        <label className="mb-1 block text-xs text-muted" htmlFor="ai-instruction">
          写作要求
        </label>
        <Textarea
          id="ai-instruction"
          className="mb-3 min-h-24"
          placeholder="例如：围绕「本地优先工具」写一段 300 字的开头，口吻自然，给出三个理由。"
          value={instruction}
          onChange={(e) => setInstruction(e.target.value)}
          disabled={aiRunning}
        />
        {aiTask && (
          <div className="mb-3 text-xs text-muted">
            <div className="mb-1 flex items-center gap-2">
              {aiRunning && <Spinner className="h-3 w-3" />}
              <span>
                {aiTask.status === "SUCCESS"
                  ? `生成完成，已存为 v${versions.data?.[0]?.version_no ?? "?"} 并自动保存版本`
                  : `${aiTask.status} · ${aiTask.message ?? ""}`}
              </span>
            </div>
            <div className="h-1 w-full overflow-hidden rounded bg-muted-bg">
              <div className="h-full bg-primary" style={{ width: `${aiTask.progress}%` }} />
            </div>
          </div>
        )}
        <div className="flex justify-end gap-2">
          {aiRunning ? (
            <Button variant="outline" onClick={() => setAiOpen(false)}>
              后台运行（稍后回来）
            </Button>
          ) : (
            <>
              <Button variant="outline" onClick={() => setAiOpen(false)}>
                关闭
              </Button>
              <Button
                disabled={!instruction.trim()}
                onClick={() => {
                  setAiTask({ progress: 0, message: "提交中…", status: "PENDING" });
                  aiMutation.mutate();
                }}
              >
                <Sparkles size={14} /> 开始生成
              </Button>
            </>
          )}
        </div>
      </Dialog>
    </div>
  );
}
