import {
  FileText,
  Globe,
  Images,
  LayoutDashboard,
  ListChecks,
  Settings,
  TrendingUp,
  WandSparkles,
  Palette,
} from "lucide-react";
import { NavLink, Outlet } from "react-router-dom";

import { cn } from "@/lib/utils";
import { useUiStore } from "@/stores/ui";

const NAV_ITEMS = [
  { to: "/", label: "仪表盘", icon: LayoutDashboard, end: true },
  { to: "/articles", label: "文章", icon: FileText },
  { to: "/assets", label: "素材", icon: Images },
  { to: "/sources", label: "采集", icon: Globe },
  { to: "/studio", label: "创作", icon: WandSparkles },
  { to: "/style", label: "风格", icon: Palette },
  { to: "/trending", label: "热点", icon: TrendingUp },
  { to: "/tasks", label: "任务", icon: ListChecks },
  { to: "/settings", label: "设置", icon: Settings },
];

export function AppLayout() {
  const sidebarOpen = useUiStore((s) => s.sidebarOpen);
  const toggle = useUiStore((s) => s.toggleSidebar);

  return (
    <div className="flex h-full">
      <aside
        className={cn(
          "flex flex-col border-r border-border bg-white transition-all",
          sidebarOpen ? "w-48" : "w-14",
        )}
      >
        <div className="flex h-12 items-center gap-2 border-b border-border px-3">
          <button
            className="text-base font-bold text-primary cursor-pointer select-none"
            onClick={toggle}
            aria-label="切换侧边栏"
          >
            <span className={cn(sidebarOpen && "hidden")}>M</span>
          </button>
          <span className={cn("font-bold text-primary", !sidebarOpen && "hidden")}>
            MediaFlow AI
          </span>
        </div>
        <nav className="flex flex-col gap-0.5 p-2">
          {NAV_ITEMS.map(({ to, label, icon: Icon, end }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              className={({ isActive }) =>
                cn(
                  "flex h-8 items-center gap-2 rounded-md px-2.5 text-[13px] transition-colors",
                  isActive
                    ? "bg-primary text-primary-fg"
                    : "text-foreground hover:bg-muted-bg",
                )
              }
            >
              <Icon size={15} className="shrink-0" />
              <span className={cn(!sidebarOpen && "hidden")}>{label}</span>
            </NavLink>
          ))}
        </nav>
        <div className="mt-auto p-3 text-[11px] text-muted">
          <span className={cn(!sidebarOpen && "hidden")}>本地优先 · 数据不出机器</span>
        </div>
      </aside>
      <main className="min-w-0 flex-1 overflow-y-auto">
        <Outlet />
      </main>
    </div>
  );
}
