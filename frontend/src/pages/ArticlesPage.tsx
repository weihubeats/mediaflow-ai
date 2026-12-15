import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Search, Send, Trash2, WandSparkles } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { Badge, Card, CardContent, EmptyState, Spinner } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/Dialog";
import { Input, Select } from "@/components/ui/Input";
import { api } from "@/lib/api";
import { formatTime } from "@/lib/utils";

const STATUS_META: Record<string, { label: string; tone: "muted" | "success" | "info"; className?: string }> = {
  draft: { label: "草稿", tone: "muted", className: "border border-slate-300/70 bg-slate-100 text-slate-700" },
  published: { label: "已发布", tone: "success", className: "border border-green-200 bg-green-50 text-green-700" },
  archived: { label: "归档", tone: "info", className: "border border-blue-200 bg-blue-50 text-blue-700" },
};

export function ArticlesPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [q, setQ] = useState("");
  const [searchInput, setSearchInput] = useState("");
  const [status, setStatus] = useState("");
  const [deleteId, setDeleteId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const articles = useQuery({
    queryKey: ["articles", { q, status }],
    queryFn: () => api.listArticles({ q: q || undefined, status: status || undefined, limit: 100 }),
  });

  const createMutation = useMutation({
    mutationFn: () => api.createArticle({ title: `未命名文章 ${new Date().toLocaleString("zh-CN")}` }),
    onSuccess: (article) => {
      queryClient.invalidateQueries({ queryKey: ["articles"] });
      navigate(`/articles/${article.id}`);
    },
    onSettled: () => setCreating(false),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => api.deleteArticle(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["articles"] }),
  });

  const doSearch = () => setQ(searchInput.trim());

  return (
    <div className="mx-auto max-w-5xl p-6">
      <div className="mb-4 flex items-center justify-between">
        <div>
          <h1 className="text-xl font-bold">文章管理</h1>
          <p className="mt-0.5 text-xs text-muted">
            管理本地全量文章草稿、已发布内容与版本记录，支持 FTS5 中文全文检索
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Link to="/studio">
            <Button variant="outline">
              <WandSparkles size={14} /> AI 创作中心
            </Button>
          </Link>
          <Button disabled={creating} onClick={() => { setCreating(true); createMutation.mutate(); }}>
            <Plus size={14} /> 新建空白文章
          </Button>
        </div>
      </div>

      <div className="mb-4 flex gap-2">
        <div className="flex flex-1 gap-1.5">
          <Input
            placeholder="全文搜索标题 / 正文 / 标签（FTS5）"
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && doSearch()}
          />
          <Button variant="outline" onClick={doSearch}>
            <Search size={14} /> 搜索
          </Button>
          {q && (
            <Button variant="ghost" onClick={() => { setSearchInput(""); setQ(""); }}>
              清除
            </Button>
          )}
        </div>
        <Select
          className="w-32"
          value={status}
          onChange={(e) => setStatus(e.target.value)}
          aria-label="按状态筛选"
        >
          <option value="">全部状态</option>
          <option value="draft">草稿</option>
          <option value="published">已发布</option>
          <option value="archived">归档</option>
        </Select>
      </div>

      {articles.isPending ? (
        <div className="flex justify-center py-16">
          <Spinner />
        </div>
      ) : articles.data?.items.length ? (
        <Card className="overflow-hidden">
          <CardContent className="p-0">
            <div className="overflow-x-auto">
            <table className="w-full min-w-[640px] border-collapse text-sm">
              <thead>
                <tr className="border-b border-border bg-slate-50 text-left text-xs text-slate-600">
                  <th className="px-4 py-2.5 font-semibold">标题</th>
                  <th className="w-px whitespace-nowrap px-4 py-2.5 font-semibold">状态</th>
                  <th className="w-px whitespace-nowrap px-4 py-2.5 font-semibold">版本</th>
                  <th className="w-px whitespace-nowrap px-4 py-2.5 font-semibold">更新时间</th>
                  <th className="w-px px-4 py-2.5" />
                </tr>
              </thead>
              <tbody>
                {articles.data.items.map((article) => {
                  const statusMeta = STATUS_META[article.status] ?? {
                    label: article.status,
                    tone: "muted" as const,
                    className: "border border-slate-300/70 bg-slate-100 text-slate-700",
                  };
                  return (
                    <tr key={article.id} className="border-b border-border last:border-0 hover:bg-slate-50/80">
                      <td className="w-full px-4 py-3">
                        <Link
                          to={`/articles/${article.id}`}
                          title={article.title}
                          className="line-clamp-2 break-words text-[14px] font-medium leading-snug text-foreground transition-colors hover:text-primary hover:underline"
                        >
                          {article.title}
                        </Link>
                      </td>
                      <td className="w-px whitespace-nowrap px-4 py-3">
                        <Badge tone={statusMeta.tone} className={statusMeta.className}>
                          {statusMeta.label}
                        </Badge>
                      </td>
                      <td className="w-px whitespace-nowrap px-4 py-3 tabular-nums text-slate-600">
                        v{article.current_version_no}
                      </td>
                      <td className="w-px whitespace-nowrap px-4 py-3 tabular-nums text-slate-600">
                        {formatTime(article.updated_at)}
                      </td>
                      <td className="w-px whitespace-nowrap px-4 py-3">
                        <div className="flex items-center justify-end gap-1">
                          <Link to={`/publish?article_id=${article.id}`}>
                            <Button variant="ghost" size="icon" aria-label="前往发布中心" title="前往发布中心">
                              <Send size={13} className="text-muted" />
                            </Button>
                          </Link>
                          <Button
                            variant="ghost"
                            size="icon"
                            aria-label="删除文章"
                            onClick={() => setDeleteId(article.id)}
                          >
                            <Trash2 size={14} className="text-danger" />
                          </Button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            </div>
          </CardContent>
        </Card>
      ) : (
        <EmptyState title={q ? "没有匹配的文章" : "还没有文章"} hint="点击右上角「新建文章」开始创作" />
      )}

      <ConfirmDialog
        open={deleteId !== null}
        onClose={() => setDeleteId(null)}
        onConfirm={() => deleteId && deleteMutation.mutate(deleteId)}
        title="删除文章"
        message="文章及其版本将一并删除，已下载的素材文件会保留。确定删除？"
        confirmLabel="删除"
      />
    </div>
  );
}
