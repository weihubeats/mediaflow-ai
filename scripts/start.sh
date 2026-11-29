#!/usr/bin/env bash
# 启动 MediaFlow AI（后端 + 前端静态托管，唯一入口）
# 用法：scripts/start.sh [--foreground]
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/common.sh

ensure_dirs

if pid_alive && health_ok; then
    log "已在运行：${BASE_URL}（PID $(cat "$PID_FILE")）"
    exit 0
fi

if port_in_use; then
    err "端口 $PORT 被其他进程占用："
    lsof -nP -iTCP:"$PORT" -sTCP:LISTEN || true
    err "换端口：MEDIAFLOW_PORT=8201 $0"
    exit 1
fi

ensure_venv
build_frontend || log "（跳过前端，仅提供 API）"

PYTHON="$VENV_DIR/bin/python"

if [ "${1:-}" = "--foreground" ]; then
    log "前台启动：${BASE_URL}（Ctrl-C 停止）"
    exec "$PYTHON" -m mediaflow
fi

log "启动后端…"
nohup "$PYTHON" -m mediaflow >>"$OUT_LOG" 2>&1 &
echo $! >"$PID_FILE"

# 健康检查轮询（最多 30 秒）
for _ in $(seq 1 60); do
    if health_ok; then
        log "已就绪：$BASE_URL"
        log "数据目录：$DATA_HOME"
        exit 0
    fi
    if ! kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
        err "进程退出，日志尾部："
        tail -20 "$OUT_LOG" >&2
        exit 1
    fi
    sleep 0.5
done

err "健康检查超时（30s），日志尾部："
tail -20 "$OUT_LOG" >&2
# 清理本次拉起的进程，避免留下孤儿占用端口
kill "$(cat "$PID_FILE")" 2>/dev/null || true
rm -f "$PID_FILE"
exit 1
