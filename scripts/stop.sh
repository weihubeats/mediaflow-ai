#!/usr/bin/env bash
# 停止 MediaFlow AI
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/common.sh

ensure_dirs

if ! pid_alive; then
    # 兜底：按命令行匹配（手动启动过、无 pidfile 的情况）
    PIDS="$(pgrep -f 'python.*-m mediaflow' 2>/dev/null || true)"
    if [ -n "$PIDS" ]; then
        log "发现无 pidfile 的进程：${PIDS}，正在停止…"
        echo "$PIDS" | xargs kill 2>/dev/null || true
        sleep 1
        echo "$PIDS" | xargs kill -9 2>/dev/null || true
    fi
    log "未在运行"
    exit 0
fi

PID="$(cat "$PID_FILE")"
log "停止 PID ${PID}…"
kill "$PID" 2>/dev/null || true

# 优雅等待（最多 15 秒）
for _ in $(seq 1 30); do
    if ! kill -0 "$PID" 2>/dev/null; then
        rm -f "$PID_FILE"
        log "已停止"
        exit 0
    fi
    sleep 0.5
done

log "超时，强制结束…"
kill -9 "$PID" 2>/dev/null || true
rm -f "$PID_FILE"
log "已强制停止"
