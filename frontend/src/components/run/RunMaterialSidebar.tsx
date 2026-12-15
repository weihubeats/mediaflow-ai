import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CloudDownload,
  Cpu,
  ExternalLink,
  FileCode2,
  FolderTree,
  ImagePlus,
  Lightbulb,
  Link2,
} from "lucide-react";
import { useState } from "react";

import { MarkdownPreview } from "@/components/markdown/MarkdownPreview";
import { Button } from "@/components/ui/Button";
import { Badge, Spinner } from "@/components/ui/Card";
import { SegmentedTabs } from "@/components/ui/Drawer";
import { api } from "@/lib/api";
import type { GenerationRunItem, RunSourceSummary } from "@/lib/types";
import { truncate } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

type LeftSubTab = "overview" | "raw" | "images" | "repo";

/** 任务详情页左栏：原始素材、来源信息、图片素材、仓库文件结构、技术栈、核心观点。 */
export function RunMaterialSidebar({
  run,
  onInsertImage,
}: {
  run: GenerationRunItem;
  onInsertImage?: (url: string, alt?: string) => void;
}) {
  const queryClient = useQueryClient();
  const pushToast = useUiStore((s) => s.pushToast);
  const sources: RunSourceSummary[] = run.sources ?? [];
  const [activeSourceIdx, setActiveSourceIdx] = useState(0);
  const [subTab, setSubTab] = useState<LeftSubTab>("overview");

  const activeSource = sources[activeSourceIdx] ?? sources[0] ?? null;

  const repoAnalysis = useQuery({
    queryKey: ["source-analysis", activeSource?.id ?? "none"],
    queryFn: () => api.getSourceAnalysis(activeSource!.id),
    enabled: Boolean(activeSource?.id && activeSource.has_analysis),
    retry: false,
  });

  const sourceAssets = useQuery({
    queryKey: ["assets", { source_id: activeSource?.id ?? "none" }],
    queryFn: () => api.listAssets({ source_id: activeSource!.id, limit: 100 }),
    enabled: Boolean(activeSource?.id),
  });

  const downloadImg = useMutation({
    mutationFn: async (url: string) => {
      const task = await api.downloadAsset(url, run.article_id ?? null);
      return api.waitTask(task.id, { timeoutMs: 90_000, intervalMs: 900 });
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["assets"] });
      pushToast({ tone: "success", title: "图片已下载入库，可点击插入正文" });
    },
  });

  const understand = (run.stage_outputs?.understand ?? {}) as {
    summary?: string;
    key_points?: string[];
    key_data?: Array<{ value?: string; context?: string }>;
    key_entities?: string[];
    technical_details?: string[];
  };
  const facts = (run.stage_outputs?.fact_extraction ?? {}) as {
    facts?: Array<{ fact?: string; source_ref?: string }>;
  };

  const techStackSection = repoAnalysis.data?.sections.find(
    (s) => s.key === "technology_stack",
  );
  const dirSection = repoAnalysis.data?.sections.find(
    (s) => s.key === "directory_structure",
  );
  const extractedImages = repoAnalysis.data?.extracted_images ?? [];
  const assetList = sourceAssets.data?.items ?? [];
  const assetByUrl = new Map(assetList.map((a) => [a.url, a.file_url]));

  return (
    <div className="flex h-full min-h-0 flex-col bg-white">
      {/* 多来源切换条 */}
      {sources.length > 1 && (
        <div className="flex gap-1 overflow-x-auto border-b border-border bg-muted-bg/40 px-2.5 py-1.5">
          {sources.map((src, idx) => (
            <button
              key={src.id}
              type="button"
              onClick={() => setActiveSourceIdx(idx)}
              className={`shrink-0 cursor-pointer rounded px-2 py-0.5 text-[11px] font-medium ${
                idx === activeSourceIdx
                  ? "bg-primary text-white"
                  : "bg-white text-muted hover:text-foreground"
              }`}
            >
              来源 {idx + 1}: {truncate(src.title || src.source_type, 16)}
            </button>
          ))}
        </div>
      )}

      {/* 左栏子视图切换 */}
      <div className="border-b border-border px-2 py-1.5">
        <SegmentedTabs
          className="w-full justify-between"
          value={subTab}
          onChange={setSubTab}
          options={[
            { value: "overview", label: "概览" },
            { value: "raw", label: "原文" },
            {
              value: "images",
              label: "图片",
              badge: extractedImages.length || assetList.length || undefined,
            },
            {
              value: "repo",
              label: "仓库",
              badge: repoAnalysis.data?.sampling.files.length || undefined,
            },
          ]}
        />
      </div>

      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-3 text-xs">
        {/* 1. 来源信息 + 核心观点 + 技术栈 */}
        {subTab === "overview" && (
          <>
            {/* 来源信息 */}
            <section>
              <div className="mb-1.5 flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold text-muted">
                  <Link2 size={12} className="text-primary" /> 来源信息
                </span>
                {activeSource && <Badge tone="info">{activeSource.source_type}</Badge>}
              </div>
              <div className="rounded-lg bg-muted-bg/35 p-2.5">
                {activeSource ? (
                  <div className="space-y-1 text-[11.5px]">
                    <div className="text-[12px] leading-snug font-semibold text-foreground">
                      {activeSource.title || activeSource.url}
                    </div>
                    {activeSource.author && (
                      <div className="text-[11px] text-muted">作者：{activeSource.author}</div>
                    )}
                    {activeSource.url && (
                      <a
                        href={activeSource.url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex max-w-full items-center gap-1 text-[11px] text-primary hover:underline"
                      >
                        <span className="truncate">{activeSource.url}</span>
                        <ExternalLink size={11} className="shrink-0" />
                      </a>
                    )}
                    {activeSource.description && (
                      <p className="line-clamp-3 text-[11px] leading-relaxed text-muted">
                        {activeSource.description}
                      </p>
                    )}
                  </div>
                ) : run.manual_source ? (
                  <div className="text-[11.5px] text-muted">
                    手动输入素材：《{run.manual_source.title}》（
                    {run.manual_source.content.length} 字）
                  </div>
                ) : (
                  <div className="text-[11.5px] text-muted">文章驱动素材</div>
                )}
              </div>
            </section>

            {/* 核心观点与提取事实 */}
            <section>
              <div className="mb-1.5 flex items-center gap-1.5 text-[11px] font-semibold text-muted">
                <Lightbulb size={12} className="text-warning" /> 核心观点
              </div>
              {understand.summary ? (
                <div className="space-y-2">
                  <p className="text-[11.5px] leading-relaxed text-muted">{understand.summary}</p>
                  {understand.key_points && understand.key_points.length > 0 && (
                    <ul className="list-disc space-y-1 rounded-lg bg-muted-bg/35 py-2 pr-2.5 pl-6 text-[11.5px] text-foreground/90">
                      {understand.key_points.map((pt, i) => (
                        <li key={i}>{pt}</li>
                      ))}
                    </ul>
                  )}
                  {understand.key_data && understand.key_data.length > 0 && (
                    <div className="flex flex-wrap gap-1">
                      {understand.key_data.map((d, i) => (
                        <Badge key={i} tone="success" title={d.context}>
                          {d.value}
                        </Badge>
                      ))}
                    </div>
                  )}
                  {facts.facts && facts.facts.length > 0 && (
                    <details className="group rounded-lg border border-border bg-white">
                      <summary className="flex cursor-pointer list-none items-center justify-between px-2.5 py-1.5 text-[11px] text-muted hover:text-foreground">
                        <span>已核验可引用事实</span>
                        <span className="rounded-full bg-muted-bg px-1.5 text-[10px] tabular-nums">
                          {facts.facts.length}
                        </span>
                      </summary>
                      <ul className="space-y-1 border-t border-border/60 p-2.5 text-[11px] text-muted">
                        {facts.facts.map((f, i) => (
                          <li key={i}>• {f.fact}</li>
                        ))}
                      </ul>
                    </details>
                  )}
                </div>
              ) : (
                <div className="rounded-lg border border-dashed border-border py-5 text-center text-[11px] text-muted">
                  等待「AI 理解素材」阶段产出核心观点…
                </div>
              )}
            </section>

            {/* 技术栈 */}
            <section>
              <div className="mb-1.5 flex items-center gap-1.5 text-[11px] font-semibold text-muted">
                <Cpu size={12} className="text-info" /> 技术栈与关键实体
              </div>
              <div className="space-y-2">
                {understand.key_entities && understand.key_entities.length > 0 && (
                  <div className="flex flex-wrap gap-1">
                    {understand.key_entities.map((ent, i) => (
                      <Badge key={i} tone="info">
                        {ent}
                      </Badge>
                    ))}
                  </div>
                )}
                {understand.technical_details && understand.technical_details.length > 0 && (
                  <ul className="list-disc space-y-1 pl-4 text-[11px] leading-relaxed text-muted">
                    {understand.technical_details.map((td, i) => (
                      <li key={i}>{td}</li>
                    ))}
                  </ul>
                )}
                {techStackSection && (
                  <details className="group rounded-lg border border-border bg-white">
                    <summary className="cursor-pointer list-none px-2.5 py-1.5 text-[11px] text-muted hover:text-foreground">
                      仓库技术栈分析
                    </summary>
                    <pre className="border-t border-border/60 p-2.5 text-[11px] leading-relaxed whitespace-pre-wrap text-muted">
                      {techStackSection.content}
                    </pre>
                  </details>
                )}
                {!techStackSection &&
                  !understand.key_entities?.length &&
                  !understand.technical_details?.length && (
                    <div className="text-[11px] text-muted">暂无独立技术栈标注</div>
                  )}
              </div>
            </section>
          </>
        )}

        {/* 2. 原始素材全文 */}
        {subTab === "raw" && (
          <div className="rounded-lg border border-border bg-white p-2.5">
            <div className="mb-2 font-semibold text-foreground">原始素材内容</div>
            {activeSource ? (
              <div className="max-h-[36rem] overflow-y-auto text-xs">
                <MarkdownPreview
                  content={activeSource.markdown_content || activeSource.content || "（无正文）"}
                />
              </div>
            ) : run.manual_source ? (
              <pre className="whitespace-pre-wrap font-mono text-[11.5px] leading-relaxed text-foreground">
                {run.manual_source.content}
              </pre>
            ) : (
              <div className="py-6 text-center text-muted">无原始素材记录</div>
            )}
          </div>
        )}

        {/* 3. 图片素材 */}
        {subTab === "images" && (
          <div className="space-y-2">
            {extractedImages.length === 0 && assetList.length === 0 ? (
              <div className="rounded-lg border border-dashed border-border p-6 text-center text-muted">
                当前来源未提取到配图素材
              </div>
            ) : (
              <>
                {assetList.map((asset) => (
                  <div
                    key={asset.id}
                    className="overflow-hidden rounded-lg border border-border bg-white"
                  >
                    <div className="flex h-28 items-center justify-center bg-muted-bg/40">
                      <img
                        src={asset.file_url}
                        alt={asset.filename}
                        className="max-h-full max-w-full object-contain"
                      />
                    </div>
                    <div className="flex items-center justify-between px-2.5 py-1.5">
                      <span className="truncate text-[11px] text-muted">{asset.filename}</span>
                      {onInsertImage && (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => onInsertImage(asset.file_url, asset.filename)}
                        >
                          <ImagePlus size={11} /> 插入正文
                        </Button>
                      )}
                    </div>
                  </div>
                ))}

                {extractedImages
                  .filter((img) => !assetByUrl.has(img.url))
                  .map((img) => (
                    <div
                      key={img.url}
                      className="flex items-center justify-between gap-2 rounded-lg border border-border bg-white p-2"
                    >
                      <span className="truncate text-[11px] text-muted">
                        {img.alt || img.source_path || img.url}
                      </span>
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={downloadImg.isPending}
                        onClick={() => downloadImg.mutate(img.url)}
                      >
                        {downloadImg.isPending ? (
                          <Spinner className="h-3 w-3" />
                        ) : (
                          <CloudDownload size={11} />
                        )}
                        入库
                      </Button>
                    </div>
                  ))}
              </>
            )}
          </div>
        )}

        {/* 4. 仓库文件结构与源码采样 */}
        {subTab === "repo" && (
          <div className="space-y-2.5">
            {repoAnalysis.isPending ? (
              <div className="flex justify-center py-8">
                <Spinner />
              </div>
            ) : repoAnalysis.data ? (
              <>
                {dirSection && (
                  <div className="rounded-lg border border-border bg-white p-2.5">
                    <div className="mb-1.5 flex items-center gap-1 font-semibold">
                      <FolderTree size={13} className="text-primary" /> 仓库目录结构
                    </div>
                    <pre className="max-h-56 overflow-y-auto whitespace-pre-wrap rounded bg-muted-bg/40 p-2 font-mono text-[10.5px] leading-relaxed">
                      {dirSection.content}
                    </pre>
                  </div>
                )}
                <div className="rounded-lg border border-border bg-white p-2.5">
                  <div className="mb-1.5 flex items-center gap-1 font-semibold">
                    <FileCode2 size={13} className="text-primary" /> 核心采样文件（
                    {repoAnalysis.data.sampling.files.length}）
                  </div>
                  <ul className="space-y-1">
                    {repoAnalysis.data.sampling.files.map((f) => (
                      <li
                        key={f.path}
                        className="flex items-center justify-between gap-1 rounded bg-muted-bg/35 px-2 py-1 text-[11px]"
                      >
                        <span className="truncate font-mono text-foreground">{f.path}</span>
                        <span className="shrink-0 text-[10px] text-muted">{f.chars} 字</span>
                      </li>
                    ))}
                  </ul>
                </div>
              </>
            ) : (
              <div className="rounded-lg border border-dashed border-border p-6 text-center text-muted">
                仅 GitHub 仓库来源包含目录结构与文件采样分析报告
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
