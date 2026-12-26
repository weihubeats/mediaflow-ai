import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bold,
  Code2,
  Heading1,
  Heading2,
  Heading3,
  ImagePlus,
  Info,
  Italic,
  Link2,
  MessageSquare,
  Quote,
  ShieldAlert,
  TrendingUp,
  TriangleAlert,
  Upload,
} from "lucide-react";
import { useState } from "react";

import { Spinner } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { HoverImagePreview, ImageDownloadButton } from "@/components/ui/HoverImagePreview";
import { Input, Select } from "@/components/ui/Input";
import type { EditorCommands } from "@/editor/codemirror";
import { api, ApiError } from "@/lib/api";
import { BLOCK_TYPES, type BlockVariant } from "@/lib/blocks";
import { useUiStore } from "@/stores/ui";

const CODE_LANGS = ["python", "typescript", "bash", "sql", "json", "go", "rust", "markdown"];

const BLOCK_ICONS: Record<BlockVariant, React.ReactNode> = {
  important: <TriangleAlert size={14} />,
  opinion: <MessageSquare size={14} />,
  info: <Info size={14} />,
  warning: <ShieldAlert size={14} />,
  takeaway: <TrendingUp size={14} />,
};

function BlockIcon({ variant }: { variant: BlockVariant }) {
  return BLOCK_ICONS[variant];
}

export function EditorToolbar({
  articleId,
  sourceId,
  getCommands,
}: {
  articleId: string;
  sourceId?: string | null;
  getCommands: () => EditorCommands | null;
}) {
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);
  const [activePopover, setActivePopover] = useState<"image" | "link" | "code" | null>(null);

  const [imgUrl, setImgUrl] = useState("");
  const [imgAlt, setImgAlt] = useState("");
  const [linkUrl, setLinkUrl] = useState("");
  const [linkLabel, setLinkLabel] = useState("");
  const [codeLang, setCodeLang] = useState("python");

  const assets = useQuery({
    queryKey: ["assets", { toolbar: true, articleId, sourceId }],
    queryFn: () => api.listAssets({ limit: 40 }),
    enabled: activePopover === "image",
  });

  const downloadAndInsert = useMutation({
    mutationFn: async (targetUrl: string) => {
      const task = await api.downloadAsset(targetUrl, articleId);
      const finished = await api.waitTask(task.id, { timeoutMs: 120_000, intervalMs: 900 });
      if (finished.status !== "SUCCESS") {
        throw new Error(finished.last_error ?? `下载状态 ${finished.status}`);
      }
      const assetId = String((finished.result as { asset_id?: string })?.asset_id ?? "");
      const list = await api.listAssets({ limit: 200 });
      const found = list.items.find((a) => a.id === assetId);
      if (!found) throw new Error("图片已下载但未找到资产记录");
      return found;
    },
    onSuccess: (asset) => {
      getCommands()?.insertImage(asset.file_url, imgAlt.trim() || asset.filename);
      setImgUrl("");
      setImgAlt("");
      setActivePopover(null);
      queryClient.invalidateQueries({ queryKey: ["assets"] });
      pushToast({
        tone: "success",
        title: "图片已本地化并插入正文",
        description: `${asset.relative_path} (${asset.width ?? "?"}×${asset.height ?? "?"})`,
      });
    },
    onError: (err) =>
      pushToast({
        tone: "danger",
        title: "图片下载失败",
        description: (err as ApiError).message || (err as Error).message,
      }),
  });

  const toggle = (name: "image" | "link" | "code") =>
    setActivePopover((prev) => (prev === name ? null : name));

  return (
    <div className="border-b border-border bg-white">
      <div className="flex flex-wrap items-center gap-0.5 px-2 py-1">
        <IconBtn title="一级标题" onClick={() => getCommands()?.insertHeading(1)}>
          <Heading1 size={14} />
        </IconBtn>
        <IconBtn title="二级标题" onClick={() => getCommands()?.insertHeading(2)}>
          <Heading2 size={14} />
        </IconBtn>
        <IconBtn title="三级标题" onClick={() => getCommands()?.insertHeading(3)}>
          <Heading3 size={14} />
        </IconBtn>
        <span className="mx-1 h-4 w-px bg-border" />
        <IconBtn title="加粗" onClick={() => getCommands()?.wrapSelection("**", "**", "重点文字")}>
          <Bold size={14} />
        </IconBtn>
        <IconBtn title="斜体" onClick={() => getCommands()?.wrapSelection("*", "*", "强调文字")}>
          <Italic size={14} />
        </IconBtn>
        <IconBtn title="引用块" onClick={() => getCommands()?.insertQuote()}>
          <Quote size={14} />
        </IconBtn>
        <span className="mx-1 h-4 w-px bg-border" />
        {BLOCK_TYPES.map((def) => (
          <IconBtn
            key={def.variant}
            title={def.label}
            testId={`insert-block-${def.variant}`}
            onClick={() => getCommands()?.insertBlock(def.variant)}
          >
            <BlockIcon variant={def.variant} />
          </IconBtn>
        ))}
        <span className="mx-1 h-4 w-px bg-border" />
        <IconBtn title="插入代码块" active={activePopover === "code"} onClick={() => toggle("code")}>
          <Code2 size={14} />
        </IconBtn>
        <IconBtn title="插入链接" active={activePopover === "link"} onClick={() => toggle("link")}>
          <Link2 size={14} />
        </IconBtn>
        <IconBtn title="插入图片" active={activePopover === "image"} onClick={() => toggle("image")}>
          <ImagePlus size={14} />
        </IconBtn>
      </div>

      {/* 行内展开条：代码块 */}
      {activePopover === "code" && (
        <div className="flex flex-wrap items-center gap-2 border-t border-border bg-white px-3 py-2">
          <span className="text-xs text-muted">代码语言：</span>
          <Select
            className="w-36"
            value={codeLang}
            onChange={(e) => setCodeLang(e.target.value)}
            aria-label="代码块语言"
          >
            {CODE_LANGS.map((lang) => (
              <option key={lang} value={lang}>
                {lang}
              </option>
            ))}
          </Select>
          <Button
            size="sm"
            onClick={() => {
              getCommands()?.insertCodeBlock(codeLang);
              setActivePopover(null);
            }}
          >
            插入代码块
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setActivePopover(null)}>
            收起
          </Button>
        </div>
      )}

      {/* 行内展开条：插入链接 */}
      {activePopover === "link" && (
        <div className="flex flex-wrap items-center gap-2 border-t border-border bg-white px-3 py-2">
          <Input
            className="w-44"
            placeholder="链接显示文字（可留空用选区）"
            value={linkLabel}
            onChange={(e) => setLinkLabel(e.target.value)}
          />
          <Input
            className="min-w-52 flex-1"
            placeholder="https://example.com"
            value={linkUrl}
            onChange={(e) => setLinkUrl(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && linkUrl.trim()) {
                getCommands()?.insertLink(linkUrl, linkLabel);
                setLinkUrl("");
                setLinkLabel("");
                setActivePopover(null);
              }
            }}
          />
          <Button
            size="sm"
            disabled={!linkUrl.trim()}
            onClick={() => {
              getCommands()?.insertLink(linkUrl, linkLabel);
              setLinkUrl("");
              setLinkLabel("");
              setActivePopover(null);
            }}
          >
            插入链接
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setActivePopover(null)}>
            收起
          </Button>
        </div>
      )}

      {/* 行内展开条：插入图片（远程下载入库 + 已入库资产直选） */}
      {activePopover === "image" && (
        <div className="space-y-2 border-t border-border bg-white px-3 py-2.5">
          <div className="flex flex-wrap items-center gap-1.5">
            <Input
              className="w-36"
              placeholder="图片说明 alt（可选）"
              value={imgAlt}
              onChange={(e) => setImgAlt(e.target.value)}
            />
            <Input
              className="min-w-52 flex-1"
              placeholder="粘贴远程图片 URL，自动下载到本地资产库后插入光标处"
              value={imgUrl}
              onChange={(e) => setImgUrl(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && imgUrl.trim()) {
                  downloadAndInsert.mutate(imgUrl.trim());
                }
              }}
            />
            <Button
              size="sm"
              disabled={!imgUrl.trim() || downloadAndInsert.isPending}
              onClick={() => downloadAndInsert.mutate(imgUrl.trim())}
            >
              {downloadAndInsert.isPending ? (
                <Spinner className="h-3.5 w-3.5 border-white border-t-transparent" />
              ) : (
                <Upload size={12} />
              )}
              下载并插入
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setActivePopover(null)}>
              收起
            </Button>
          </div>

          {assets.data && assets.data.items.length > 0 && (
            <div>
              <div className="mb-1 text-[11px] text-muted">
                或点击已本地化图片资产直接插入（共 {assets.data.items.length} 张）：
              </div>
              <div className="flex gap-2 overflow-x-auto pb-1">
                {assets.data.items.slice(0, 12).map((asset) => (
                  <div
                    key={asset.id}
                    className="group relative flex w-24 shrink-0 flex-col overflow-hidden rounded border border-border bg-muted-bg/40 hover:border-primary"
                  >
                    <ImageDownloadButton
                      src={asset.file_url}
                      filename={asset.filename}
                      className="absolute right-0.5 top-0.5 z-10 h-6 w-6 rounded bg-white/90"
                    />
                    <button
                      type="button"
                      onClick={() => {
                        getCommands()?.insertImage(
                          asset.file_url,
                          imgAlt.trim() || asset.filename,
                        );
                        setActivePopover(null);
                      }}
                      className="flex cursor-pointer flex-col text-left"
                      title={`插入 ${asset.relative_path}`}
                    >
                      <HoverImagePreview
                        src={asset.file_url}
                        alt={asset.filename}
                        filename={asset.filename}
                        width={asset.width}
                        height={asset.height}
                        pinOnClick={false}
                        className="flex h-14 w-full items-center justify-center bg-white"
                      >
                        <img
                          src={asset.file_url}
                          alt={asset.filename}
                          className="max-h-full max-w-full object-contain"
                        />
                      </HoverImagePreview>
                      <span className="truncate px-1 py-0.5 text-[10px] text-muted group-hover:text-primary">
                        {asset.filename}
                      </span>
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function IconBtn({
  title,
  active,
  testId,
  onClick,
  children,
}: {
  title: string;
  active?: boolean;
  testId?: string;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      title={title}
      aria-label={title}
      data-testid={testId}
      aria-pressed={active}
      onClick={onClick}
      className={`inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded transition-colors ${
        active ? "bg-primary/10 text-primary" : "text-foreground hover:bg-muted-bg"
      }`}
    >
      {children}
    </button>
  );
}
