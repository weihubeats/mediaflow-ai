import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban, ExternalLink, RotateCcw } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";

import { Badge, Card, CardContent, EmptyState, ProgressBar, Spinner } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { api } from "@/lib/api";
import { formatTime } from "@/lib/utils";
import type { TaskItem } from "@/lib/types";

const STATUS_TONES: Record<string, "muted" | "warning" | "success" | "danger" | "info"> = {
  PENDING: "muted",
  RUNNING: "warning",
  SUCCESS: "success",
  FAILED: "danger",
  CANCELLED: "info",
};

export function TaskStatusBadge({ status }: { status: string }) {
  return <Badge tone={STATUS_TONES[status] ?? "muted"}>{status}</Badge>;
}

function TaskRow({ task }: { task: TaskItem }) {
  const queryClient = useQueryClient();
  const [showLogs, setShowLogs] = useState(false);
  const logs = useQuery({
    queryKey: ["task-logs", task.id],
    queryFn: () => api.getTaskLogs(task.id),
    enabled: showLogs,
    refetchInterval: showLogs ? 2000 : false,
  });

  const cancelMutation = useMutation({
    mutationFn: () => api.cancelTask(task.id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["tasks"] }),
  });
  const retryMutation = useMutation({
    mutationFn: () => api.retryTask(task.id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["tasks"] }),
  });

  const active = task.status === "PENDING" || task.status === "RUNNING";

  return (
    <li className="border-b border-border px-4 py-3 last:border-0">
      <div className="flex items-center justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <TaskStatusBadge status={task.status} />
            <span className="text-[13px] font-medium">{task.type}</span>
            <span className="text-[11px] text-muted">
              {formatTime(task.created_at)} · 第 {task.attempts}/{task.max_attempts} 次
            </span>
          </div>
          {task.progress_message && (
            <div className="mt-0.5 truncate text-xs text-muted">{task.progress_message}</div>
          )}
          {task.last_error && (
            <div className="mt-0.5 truncate text-xs text-danger" title={task.last_error}>
              {task.last_error}
            </div>
          )}
        </div>
        <div className="flex shrink-0 gap-1.5">
          {task.type === "generation_run" &&
            Boolean(task.payload?.job_id ?? task.payload?.run_id) && (
            <Link to={`/studio/runs/${String(task.payload?.job_id ?? task.payload?.run_id)}`}>
              <Button variant="outline" size="sm">
                <ExternalLink size={12} /> 任务详情页
              </Button>
            </Link>
          )}
          {active && (
            <Button variant="outline" size="sm" onClick={() => cancelMutation.mutate()}>
              <Ban size={12} /> 取消
            </Button>
          )}
          {(task.status === "FAILED" || task.status === "CANCELLED") && (
            <Button variant="outline" size="sm" onClick={() => retryMutation.mutate()}>
              <RotateCcw size={12} /> 重试
            </Button>
          )}
          <Button variant="ghost" size="sm" onClick={() => setShowLogs((v) => !v)}>
            {showLogs ? "收起日志" : "日志"}
          </Button>
        </div>
      </div>

      {/* Pipeline 任务不展示估算百分比（阶段进度见任务详情页）；其它任务按真实进度展示 */}
      {task.status === "RUNNING" &&
        task.type !== "generation_run" &&
        task.progress > 1 && <ProgressBar value={task.progress} className="mt-2" />}

      {showLogs && (
        <pre className="mt-2 max-h-48 overflow-y-auto rounded-md bg-muted-bg p-2 text-[11px] leading-relaxed">
          {logs.data?.length
            ? logs.data.map((log) => `${formatTime(log.created_at)} [${log.level}] ${log.message}`).join("\n")
            : "（无日志）"}
        </pre>
      )}
    </li>
  );
}

export function TasksPage() {
  const [status, setStatus] = useState("");
  const tasks = useQuery({
    queryKey: ["tasks", { status }],
    queryFn: () => api.listTasks({ status: status || undefined }),
    refetchInterval: 3000,
  });

  const filters = ["", "PENDING", "RUNNING", "SUCCESS", "FAILED", "CANCELLED"];

  return (
    <div className="mx-auto max-w-5xl p-6">
      <div className="mb-4 flex items-center justify-between">
        <h1 className="text-lg font-bold">任务</h1>
        <span className="text-xs text-muted">SQLite 持久化队列 · 服务重启自动恢复</span>
      </div>

      <div className="mb-4 flex gap-1.5">
        {filters.map((filter) => (
          <Button
            key={filter}
            variant={status === filter ? "default" : "outline"}
            onClick={() => setStatus(filter)}
          >
            {filter === "" ? "全部" : filter}
          </Button>
        ))}
      </div>

      {tasks.isPending ? (
        <div className="flex justify-center py-16">
          <Spinner />
        </div>
      ) : tasks.data?.items.length ? (
        <Card>
          <CardContent className="p-0">
            <ul>
              {tasks.data.items.map((task) => (
                <TaskRow key={task.id} task={task} />
              ))}
            </ul>
          </CardContent>
        </Card>
      ) : (
        <EmptyState title="没有任务" hint="图片下载 / AI 生成 / 热点采集都会在这里显示" />
      )}
    </div>
  );
}
