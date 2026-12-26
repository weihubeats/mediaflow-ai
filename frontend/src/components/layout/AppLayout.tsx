import { useQuery } from "@tanstack/react-query";
import {
  Code2,
  Compass,
  FileText,
  FolderKanban,
  Images,
  LayoutDashboard,
  ListChecks,
  PanelLeftClose,
  PanelLeftOpen,
  Send,
  Settings,
  Sparkles,
  WandSparkles,
} from "lucide-react";
import { Link, NavLink, Outlet } from "react-router-dom";

import { ToastViewport } from "@/components/ui/ToastViewport";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

export const NAV_ITEMS = [
  { to: "/", label: "工作台", icon: LayoutDashboard, end: true },
  { to: "/articles", label: "文章管理", icon: FileText },
  { to: "/briefs", label: "指令出稿", icon: Sparkles },
  { to: "/studio", label: "创作中心", icon: WandSparkles },
  { to: "/sources", label: "素材中心", icon: FolderKanban },
  { to: "/trending", label: "热点探索", icon: Compass },
  { to: "/assets", label: "图片资产", icon: Images },
  { to: "/publish", label: "发布中心", icon: Send },
  { to: "/prompts", label: "Prompt 管理", icon: Code2 },
  { to: "/settings", label: "设置", icon: Settings },
];

export function AppLayout() {
  const sidebarOpen = useUiStore((s) => s.sidebarOpen);
  const toggle = useUiStore((s) => s.toggleSidebar);
  const lastActiveRunId = useUiStore((s) => s.lastActiveRunId);

  const info = useQuery({
    queryKey: ["system", "nav-pulse"],
    queryFn: api.systemInfo,
    refetchInterval: 8000,
  });
  const activeTaskCount =
    (info.data?.tasks_by_status?.RUNNING ?? 0) + (info.data?.tasks_by_status?.PENDING ?? 0);

  return (
    <div className="flex h-full bg-background">
      <aside
        className={cn(
          "flex shrink-0 flex-col border-r border-border bg-white transition-all",
          sidebarOpen ? "w-52" : "w-14",
        )}
      >
        <div className="flex h-12 items-center justify-between border-b border-border px-3">
          <Link
            to="/"
            className={cn(
              "flex items-center gap-2 font-bold text-primary",
              !sidebarOpen && "hidden",
            )}
          >
            <span className="inline-flex h-6 w-6 items-center justify-center rounded-md bg-primary text-xs text-white">
              M
            </span>
            <span className="text-sm tracking-tight text-foreground">MediaFlow AI</span>
          </Link>
          <button
            type="button"
            className="cursor-pointer rounded-md p-1.5 text-muted hover:bg-muted-bg hover:text-foreground"
            onClick={toggle}
            aria-label="切换侧边栏"
            title={sidebarOpen ? "收起导航栏" : "展开导航栏"}
          >
            {sidebarOpen ? <PanelLeftClose size={15} /> : <PanelLeftOpen size={15} />}
          </button>
        </div>

        <nav className="flex flex-col gap-0.5 p-2" aria-label="主导航">
          {NAV_ITEMS.map(({ to, label, icon: Icon, end }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              title={!sidebarOpen ? label : undefined}
              className={({ isActive }) =>
                cn(
                  "flex h-8.5 items-center gap-2.5 rounded-md px-2.5 text-[13px] font-medium transition-colors",
                  isActive
                    ? "bg-primary text-primary-fg shadow-2xs"
                    : "text-foreground hover:bg-muted-bg",
                )
              }
            >
              <Icon size={15} className="shrink-0" />
              <span className={cn("truncate", !sidebarOpen && "hidden")}>{label}</span>
            </NavLink>
          ))}
        </nav>

        <div className="mt-auto space-y-1.5 border-t border-border p-2.5 text-[11px]">
          {lastActiveRunId && sidebarOpen && (
            <Link
              to={`/studio/runs/${lastActiveRunId}`}
              className="flex items-center justify-between rounded-md bg-primary/[0.06] px-2.5 py-1.5 text-primary hover:bg-primary/10"
            >
              <span className="truncate font-medium">最近创作任务</span>
              <span>继续 →</span>
            </Link>
          )}
          <Link
            to="/tasks"
            title="查看后台任务队列"
            className="flex items-center justify-between rounded-md px-2 py-1.5 text-muted hover:bg-muted-bg hover:text-foreground"
          >
            <span className="inline-flex items-center gap-1.5">
              <ListChecks size={14} className="shrink-0" />
              <span className={cn(!sidebarOpen && "hidden")}>后台队列</span>
            </span>
            {activeTaskCount > 0 && (
              <span className="rounded-full bg-warning-bg px-1.5 py-0 text-[10px] font-semibold text-warning">
                {activeTaskCount}
              </span>
            )}
          </Link>
          <div className={cn("px-2 text-[10.5px] text-muted/75", !sidebarOpen && "hidden")}>
            本地优先 · 数据不出机器
          </div>
        </div>
      </aside>

      <main className="min-w-0 flex-1 overflow-y-auto">
        <Outlet />
      </main>

      <ToastViewport />
    </div>
  );
}
