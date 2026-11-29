#!/usr/bin/env bash
# 查看 MediaFlow AI 运行状态
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/common.sh

STATUS="stopped"
PID="-"
if pid_alive; then
    PID="$(cat "$PID_FILE")"
    if health_ok; then
        STATUS="running (healthy)"
    else
        STATUS="running (health check failed)"
    fi
elif port_in_use; then
    STATUS="port $PORT in use by another process"
fi

echo "MediaFlow AI"
echo "  状态:     $STATUS"
echo "  PID:      $PID"
echo "  地址:     $BASE_URL"
echo "  数据目录: $DATA_HOME"

if health_ok; then
    # 展示版本与关键统计
    curl -sf --max-time 3 "$BASE_URL/api/v1/health" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(f"  版本:     {d[\"version\"]}")' 2>/dev/null || true
    curl -sf --max-time 3 "$BASE_URL/api/v1/system/info" | python3 -c '
import json, sys
d = json.load(sys.stdin)
c = d["counts"]
print(f"  文章:     {c[\"articles\"]}  素材: {c[\"assets\"]}  热点: {c[\"topics\"]}")
print(f"  任务:     {d[\"tasks_by_status\"] or \"{}\"}")' 2>/dev/null || true
fi
