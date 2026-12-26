import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/Card";
import { Textarea } from "@/components/ui/Input";
import { api } from "@/lib/api";
import type { BriefData, BriefDefaultsData, ParsedBriefData } from "@/lib/types";
import { useUiStore } from "@/stores/ui";

const STATUS_LABELS: Record<string, string> = {
  draft: "待确认",
  queued: "排队中",
  running: "出稿中",
  succeeded: "已完成",
  failed: "失败",
};

async function writeRichClipboard(html: string, plain: string): Promise<boolean> {
  try {
    if (navigator.clipboard && typeof ClipboardItem !== "undefined") {
      await navigator.clipboard.write([
        new ClipboardItem({
          "text/html": new Blob([html], { type: "text/html" }),
          "text/plain": new Blob([plain], { type: "text/plain" }),
        }),
      ]);
      return true;
    }
  } catch {
    // 继续走 execCommand 兜底
  }
  try {
    const holder = document.createElement("div");
    holder.setAttribute("contenteditable", "true");
    holder.style.position = "fixed";
    holder.style.left = "-9999px";
    holder.style.top = "0";
    holder.innerHTML = html;
    document.body.appendChild(holder);
    const range = document.createRange();
    range.selectNodeContents(holder);
    const selection = window.getSelection();
    selection?.removeAllRanges();
    selection?.addRange(range);
    const ok = document.execCommand("copy");
    selection?.removeAllRanges();
    document.body.removeChild(holder);
    return ok;
  } catch {
    return false;
  }
}

async function writeTextClipboard(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

export function BriefComposePage() {
  const pushToast = useUiStore((s) => s.pushToast);
  const [raw, setRaw] = useState("");
  const [parsed, setParsed] = useState<ParsedBriefData | null>(null);
  const [briefId, setBriefId] = useState<string | null>(null);
  const [data, setData] = useState<BriefData | null>(null);
  const [busy, setBusy] = useState(false);
  const [polling, setPolling] = useState(false);
  const [selectedTitle, setSelectedTitle] = useState("");
  const [defaults, setDefaults] = useState<BriefDefaultsData | null>(null);
  const [anchorBusy, setAnchorBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api
      .getBriefDefaults()
      .then((next) => {
        if (!cancelled) setDefaults(next);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!briefId || !polling) return;
    let cancelled = false;
    const timer = window.setInterval(async () => {
      try {
        const next = await api.getBrief(briefId);
        if (cancelled) return;
        setData(next);
        if (next.status === "succeeded" || next.status === "failed") {
          setPolling(false);
          if (next.status === "succeeded") {
            setSelectedTitle(next.result.title || "");
            pushToast({ tone: "success", title: "文章已生成，可直接复制发布" });
          } else {
            pushToast({
              tone: "danger",
              title: "出稿失败",
              description: next.error_message || "请检查素材后重试",
            });
          }
        }
      } catch (err) {
        if (!cancelled) {
          setPolling(false);
          pushToast({
            tone: "danger",
            title: "查询出稿状态失败",
            description: err instanceof Error ? err.message : String(err),
          });
        }
      }
    }, 800);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [briefId, polling, pushToast]);

  const handleParse = async () => {
    if (!raw.trim()) {
      pushToast({ tone: "warning", title: "请先粘贴指令或素材" });
      return;
    }
    setBusy(true);
    try {
      const result = await api.parseBrief(raw);
      if (!result.intent.title_count_explicit && defaults) {
        result.intent.title_count = defaults.title_count;
      }
      setParsed(result);
      pushToast({ tone: "success", title: "已解析素材与参考范文" });
    } catch (err) {
      pushToast({
        tone: "danger",
        title: "解析失败",
        description: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusy(false);
    }
  };

  const handleStart = async (useParsed: boolean) => {
    if (!raw.trim()) {
      pushToast({ tone: "warning", title: "请先粘贴指令或素材" });
      return;
    }
    setBusy(true);
    try {
      let created: BriefData;
      if (useParsed && parsed) {
        created = await api.createBrief(raw, false);
        created = await api.startBrief(created.id, parsed);
      } else {
        created = await api.createBrief(raw, true);
      }
      setBriefId(created.id);
      setData(created);
      setPolling(true);
      pushToast({ tone: "info", title: "已提交出稿任务" });
    } catch (err) {
      pushToast({
        tone: "danger",
        title: "提交失败",
        description: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setBusy(false);
    }
  };

  const handleSaveDefaultAnchor = async (url: string) => {
    if (!url) return;
    setAnchorBusy(true);
    try {
      const next = await api.saveBriefDefaults({ style_reference_url: url });
      setDefaults(next);
      pushToast({ tone: "success", title: "已设为默认风格锚", description: "以后不贴范文也会套用该文风" });
    } catch (err) {
      pushToast({
        tone: "danger",
        title: "设置默认风格锚失败",
        description: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setAnchorBusy(false);
    }
  };

  const handleClearDefaultAnchor = async () => {
    setAnchorBusy(true);
    try {
      const next = await api.saveBriefDefaults({ clear_style_anchor: true });
      setDefaults(next);
      pushToast({ tone: "info", title: "已清除默认风格锚" });
    } catch (err) {
      pushToast({
        tone: "danger",
        title: "清除失败",
        description: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setAnchorBusy(false);
    }
  };

  const copyWechatHtml = async () => {
    const result = data?.result;
    if (!result?.article_id) return;
    try {
      const latest = await api.getArticle(result.article_id);
      const guard = result.copy_guard;
      let html = result.wechat_html;
      let plain = result.plain_text;
      const stale =
        guard.article_version_no !== latest.current_version_no ||
        (Boolean(guard.article_updated_at) && guard.article_updated_at !== latest.updated_at);
      if (stale) {
        const fresh = await api.previewPublish({ article_id: latest.id, platform: "wechat" });
        const stillStale =
          fresh.article_version_no !== latest.current_version_no ||
          (Boolean(fresh.article_updated_at) && fresh.article_updated_at !== latest.updated_at);
        if (stillStale) {
          pushToast({
            tone: "danger",
            title: "版本核对未通过",
            description: "文章已在别处更新，请刷新后重新复制，避免粘贴旧版本",
          });
          return;
        }
        html = fresh.html || fresh.platform_html || "";
        plain = fresh.text || "";
      }
      if (!html) {
        pushToast({ tone: "danger", title: "没有可复制的公众号 HTML" });
        return;
      }
      const ok = await writeRichClipboard(html, plain);
      pushToast(
        ok
          ? { tone: "success", title: "公众号 HTML 已复制", description: "可直接粘贴到微信编辑器" }
          : { tone: "danger", title: "复制失败", description: "请手动选中预览内容复制" },
      );
    } catch (err) {
      pushToast({
        tone: "danger",
        title: "复制前版本校验失败",
        description: err instanceof Error ? err.message : String(err),
      });
    }
  };

  const result = data?.status === "succeeded" ? data.result : null;
  const warnings = [...new Set([...(data?.warnings ?? []), ...(result?.warnings ?? [])])];

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-4 p-6">
      <div>
        <h1 className="text-lg font-semibold">指令出稿</h1>
        <p className="mt-1 text-xs text-muted-foreground">
          粘贴一段包含素材、链接与参考范文的指令，自动拆解素材、核实时效、锚定文风，输出公众号文章、标题组与可直接复制的排版 HTML。
        </p>
      </div>

      <Card>
        <CardContent className="flex flex-wrap items-center gap-2 py-3 text-xs">
          <span className="font-medium">默认风格锚：</span>
          {defaults?.has_style_anchor ? (
            <>
              <span className="text-muted-foreground">
                {defaults.style_title || "公众号参考范文"}（默认标题数 {defaults.title_count}）
              </span>
              <Button
                variant="subtle"
                size="sm"
                onClick={handleClearDefaultAnchor}
                disabled={anchorBusy}
              >
                清除默认
              </Button>
            </>
          ) : (
            <span className="text-muted-foreground">未设置，可在解析出参考范文后点「设为默认」复用</span>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex items-center justify-between">
          <CardTitle>输入指令</CardTitle>
          <span className="text-xs text-muted-foreground">
            支持 @long-text、&lt;long_text_quote&gt;、公众号范文链接与自由粘贴
          </span>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <Textarea
            value={raw}
            onChange={(e) => setRaw(e.target.value)}
            rows={10}
            placeholder="例如：我现在需要发布一篇微信公众号文章……（粘贴 Sam McCandlish 推文、马斯克评论、GitHub 链接与参考文章链接），文章写完并给我几个吸引人的标题，文章需要可以直接复制到公众号发布"
          />
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="outline" onClick={handleParse} disabled={busy}>
              解析素材
            </Button>
            <Button onClick={() => handleStart(false)} disabled={busy}>
              一键出稿
            </Button>
            {parsed && (
              <Button variant="subtle" onClick={() => handleStart(true)} disabled={busy}>
                按解析结果出稿
              </Button>
            )}
            {data && (
              <span className="ml-auto text-xs text-muted-foreground">
                状态：{STATUS_LABELS[data.status] ?? data.status}
              </span>
            )}
          </div>
        </CardContent>
      </Card>

      {parsed && (
        <Card>
          <CardHeader>
            <CardTitle>解析结果（可核对后再出稿）</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-3 text-xs">
            <div className="flex flex-wrap gap-4 text-muted-foreground">
              <span>平台：{parsed.intent.platform}</span>
              <span>文章类型：{parsed.intent.article_type}</span>
              <span>标题数：{parsed.intent.title_count}</span>
              <span>素材：{parsed.materials.length} 条</span>
            </div>
            <div className="grid gap-2 md:grid-cols-2">
              {parsed.materials.map((item, index) => (
                <div key={`${item.kind}-${index}`} className="rounded border border-border p-2">
                  <div className="font-medium">
                    {item.label} · {item.kind === "url" ? "链接" : "文本"}
                  </div>
                  <div className="mt-1 break-all text-muted-foreground">
                    {item.kind === "url" ? item.url : `${item.content.slice(0, 140)}…`}
                  </div>
                </div>
              ))}
            </div>
            {parsed.style_reference && (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-border p-2">
                <div>
                  参考范文（只学结构与节奏）：
                  <span className="break-all text-muted-foreground">
                    {parsed.style_reference.url}
                  </span>
                </div>
                <Button
                  variant="subtle"
                  size="sm"
                  onClick={() => handleSaveDefaultAnchor(parsed.style_reference?.url ?? "")}
                  disabled={anchorBusy}
                >
                  设为默认风格锚
                </Button>
              </div>
            )}
            {!parsed.style_reference && defaults?.has_style_anchor && (
              <div className="text-muted-foreground">
                本次未附范文，将自动套用默认风格锚：{defaults.style_title || "公众号参考范文"}
              </div>
            )}
            {parsed.warnings.length > 0 && (
              <ul className="list-disc pl-5 text-warning">
                {parsed.warnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      )}

      {warnings.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>素材与时效核验提示</CardTitle>
          </CardHeader>
          <CardContent>
            <ul className="list-disc space-y-1 pl-5 text-xs text-muted-foreground">
              {warnings.map((w, i) => (
                <li key={i}>{w}</li>
              ))}
            </ul>
          </CardContent>
        </Card>
      )}

      {data?.status === "failed" && (
        <Card>
          <CardContent className="text-sm text-danger">出稿失败：{data.error_message}</CardContent>
        </Card>
      )}

      {result && (
        <div className="grid gap-4 lg:grid-cols-[320px_1fr]">
          <Card>
            <CardHeader>
              <CardTitle>标题候选</CardTitle>
            </CardHeader>
            <CardContent className="flex flex-col gap-2">
              {result.titles.length === 0 ? (
                <p className="text-xs text-muted-foreground">暂无标题候选，可打开文章编辑页重新生成</p>
              ) : (
                result.titles.map((item, idx) => {
                  const active = selectedTitle === item.title;
                  return (
                    <button
                      key={item.id || idx}
                      type="button"
                      onClick={() => setSelectedTitle(item.title)}
                      className={`rounded border p-2 text-left text-xs transition-colors ${
                        active ? "border-primary bg-muted-bg" : "border-border hover:bg-muted-bg"
                      }`}
                    >
                      <div className="font-medium">
                        {item.title}
                        {item.recommended && (
                          <span className="ml-1 rounded bg-primary/10 px-1 py-0.5 text-[10px] text-primary">
                            推荐
                          </span>
                        )}
                      </div>
                      {item.explanation && (
                        <div className="mt-1 text-muted-foreground">{item.explanation}</div>
                      )}
                    </button>
                  );
                })
              )}
              {selectedTitle && (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={async () => {
                    const ok = await writeTextClipboard(selectedTitle);
                    pushToast(
                      ok
                        ? { tone: "success", title: "标题已复制" }
                        : { tone: "danger", title: "复制失败" },
                    );
                  }}
                >
                  复制所选标题
                </Button>
              )}
              {result.article_id && (
                <div className="mt-2 flex flex-col gap-1.5 border-t border-border pt-2 text-xs">
                  <Button variant="default" onClick={copyWechatHtml}>
                    复制公众号 HTML
                  </Button>
                  <Button
                    variant="outline"
                    onClick={async () => {
                      const ok = await writeTextClipboard(result.markdown);
                      pushToast(ok ? { tone: "success", title: "Markdown 已复制" } : { tone: "danger", title: "复制失败" });
                    }}
                  >
                    复制 Markdown
                  </Button>
                  <Link className="text-primary hover:underline" to={`/articles/${result.article_id}`}>
                    打开文章编辑器
                  </Link>
                  <Link className="text-primary hover:underline" to="/publish">
                    前往发布中心
                  </Link>
                </div>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="flex items-center justify-between">
              <CardTitle>公众号阅读效果</CardTitle>
              <span className="text-xs text-muted-foreground">{selectedTitle}</span>
            </CardHeader>
            <CardContent>
              <iframe
                title="公众号排版预览"
                className="h-[760px] w-full rounded border border-border bg-white"
                srcDoc={result.preview_html || result.wechat_html}
              />
            </CardContent>
          </Card>
        </div>
      )}
    </div>
  );
}
