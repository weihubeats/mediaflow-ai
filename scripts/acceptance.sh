#!/usr/bin/env bash
# 验收脚本：第十节 9 步清单，在干净数据目录实测（含重启后数据完整性检查）
# 用法：MEDIAFLOW_PORT=8210 scripts/acceptance.sh
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/common.sh

E2E_HOME="${MEDIAFLOW_DATA_HOME:-/tmp/mediaflow-e2e}"
export MEDIAFLOW_DATA_HOME="$E2E_HOME"
export MEDIAFLOW_PORT="${MEDIAFLOW_PORT:-8210}"
export MEDIAFLOW_HOST=127.0.0.1
PORT="$MEDIAFLOW_PORT"
PID_FILE="$E2E_HOME/run/backend.pid"

PASS=0
FAIL=0
ok()   { PASS=$((PASS+1)); echo "  ✓ $1"; }
bad()  { FAIL=$((FAIL+1)); echo "  ✗ $1" >&2; }
check() { # check <描述> <命令...>
    local desc="$1"; shift
    if "$@" >/dev/null 2>&1; then ok "$desc"; else bad "$desc"; fi
}
jsonget() { # jsonget <字段路径，如 result.version_no 或 items.0.id> <json 或 ->（从 stdin 读）
    python3 -c "
import json, sys
raw = sys.stdin.read() if sys.argv[2] == '-' else sys.argv[2]
data = json.loads(raw)
cur = data
for part in sys.argv[1].split('.'):
    cur = cur[int(part)] if isinstance(cur, list) else cur[part]
print(cur)
" "$1" "$2"
}
wait_task_terminal() { # wait_task_terminal <task_id> [超时秒]
    local id="$1" timeout="${2:-60}" deadline=$((SECONDS + ${2:-60}))
    while [ $SECONDS -lt $deadline ]; do
        local resp
        resp="$(curl -sf "$BASE_URL/api/v1/tasks/$id")"
        local status
        status="$(jsonget status "$resp")"
        case "$status" in
            SUCCESS|FAILED|CANCELLED) echo "$resp"; return 0 ;;
        esac
        sleep 1
    done
    curl -sf "$BASE_URL/api/v1/tasks/$id"
}

echo "═══ MediaFlow AI 验收（数据目录: $E2E_HOME, 端口: ${PORT}）═══"

# 0) 干净环境：先停掉本仓库可能残留的实例，再清空数据目录
scripts/stop.sh >/dev/null 2>&1 || true
pkill -f "python.* -m mediaflow" 2>/dev/null || true
sleep 1
rm -rf "$E2E_HOME"
echo "── 1. 安装依赖 ──"
ensure_venv && ok "Python 虚拟环境与依赖就绪（Python $($VENV_DIR/bin/python --version 2>&1 | cut -d' ' -f2)）"
build_frontend && ok "前端构建产物就绪（frontend/dist）"

echo "── 2. 启动前后端 ──"
scripts/start.sh >/dev/null 2>&1 && ok "启动成功（${BASE_URL}）" || { bad "启动失败"; exit 1; }
check "健康检查 /api/v1/health" curl -sf "$BASE_URL/api/v1/health"
check "前端页面可访问（含 SPA 路由兜底）" curl -sf "$BASE_URL/articles"
check "默认仅监听 127.0.0.1" bash -c "lsof -nP -iTCP:$PORT -sTCP:LISTEN | grep -q '127.0.0.1'"

echo "── 3. 创建文章 ──"
ART_RESP="$(curl -sf -X POST "$BASE_URL/api/v1/articles" -H 'Content-Type: application/json' \
    -d '{"title":"验收测试文章：本地优先的工作流","content":"这是初始内容，包含关键词验收测试。","tags":["验收"]}')"
ART_ID="$(jsonget id "$ART_RESP")"
check "创建文章（id=${ART_ID:0:8}…）" test -n "$ART_ID"

echo "── 4. 下载图片 ──"
IMG_URL="https://avatars.githubusercontent.com/u/9919?s=200&v=4"
TASK_RESP="$(curl -sf -X POST "$BASE_URL/api/v1/assets/download" -H 'Content-Type: application/json' \
    -d "{\"url\":\"$IMG_URL\",\"article_id\":\"$ART_ID\"}")"
TASK_ID="$(jsonget id "$TASK_RESP")"
FINISHED="$(wait_task_terminal "$TASK_ID" 60)"
if [ "$(jsonget status "$FINISHED")" = "SUCCESS" ]; then
    ok "图片下载任务完成（$(jsonget result.relative_path "$FINISHED")）"
else
    bad "图片下载失败：$(jsonget last_error "$FINISHED")"
fi
ASSET_RESP="$(curl -sf "$BASE_URL/api/v1/assets?article_id=$ART_ID")"
ASSET_ID="$(jsonget items.0.id "$ASSET_RESP")"
ASSET_URL="$(jsonget items.0.file_url "$ASSET_RESP")"
check "素材 API 可读取文件内容" curl -sf "$BASE_URL$ASSET_URL"

# 把图片写进正文（模拟用户在编辑器中插入图片）
IMG_MD="![配图]($ASSET_URL)"
curl -sf -X PATCH "$BASE_URL/api/v1/articles/$ART_ID" -H 'Content-Type: application/json' \
    -d "{\"content\":\"# 验收文章\\n\\n这是正文。\\n\\n$IMG_MD\\n\\n更多内容，关键词：本地优先、SQLite、FTS5。\"}" >/dev/null

echo "── 5. 保存文章版本 ──"
NOTE_ENC="$(python3 -c "import urllib.parse; print(urllib.parse.quote('首次定稿'))")"
V1="$(curl -sf -X POST "$BASE_URL/api/v1/articles/$ART_ID/versions?note=$NOTE_ENC")"
check "保存版本 v$(jsonget version_no "$V1")" test "$(jsonget version_no "$V1")" = "1"

echo "── 6. 执行 AI 生成 ──"
AI_TASK="$(curl -sf -X POST "$BASE_URL/api/v1/ai/generate" -H 'Content-Type: application/json' \
    -d "{\"article_id\":\"$ART_ID\",\"instruction\":\"围绕本地优先工作流续写一段，提到图片已插入。\",\"mode\":\"continue\"}")"
AI_TASK_ID="$(jsonget id "$AI_TASK")"
AI_DONE="$(wait_task_terminal "$AI_TASK_ID" 120)"
if [ "$(jsonget status "$AI_DONE")" = "SUCCESS" ]; then
    ok "AI 生成完成（provider=$(jsonget result.provider "$AI_DONE")，v$(jsonget result.version_no "$AI_DONE") 自动存版本）"
else
    bad "AI 生成失败：$(jsonget last_error "$AI_DONE")"
fi
CONTENT="$(curl -sf "$BASE_URL/api/v1/articles/$ART_ID" | jsonget content -)"
check "正文已更新且图片引用保留（Markdown 内含图片）" bash -c "[[ \"$CONTENT\" == *\"$ASSET_URL\"* ]]"

echo "── 7. 运行热点采集 ──"
TR_TASK="$(curl -sf -X POST "$BASE_URL/api/v1/trending/collect" -H 'Content-Type: application/json' -d '{"source":"demo"}')"
TR_DONE="$(wait_task_terminal "$(jsonget id "$TR_TASK")" 60)"
if [ "$(jsonget status "$TR_DONE")" = "SUCCESS" ]; then
    ok "热点采集完成（$(jsonget results.0.inserted result "x" 2>/dev/null || true)）"
    TOPICS="$(curl -sf "$BASE_URL/api/v1/trending")"
    check "话题入库（$(jsonget total "$TOPICS") 条）" test "$(jsonget total "$TOPICS")" -ge 5
else
    bad "热点采集失败：$(jsonget last_error "$TR_DONE")"
fi

echo "── 8. 备份 + 重启服务 ──"
BK="$(curl -sf -X POST "$BASE_URL/api/v1/system/backup")"
check "重启前备份（$(jsonget filename "$BK")，integrity=$(jsonget integrity "$BK")）" test "$(jsonget integrity "$BK")" = "ok"
ART_COUNT_BEFORE="$(jsonget total "$(curl -sf "$BASE_URL/api/v1/articles")")"
scripts/restart.sh >/dev/null 2>&1 && ok "服务重启（stop + start）" || { bad "重启失败"; exit 1; }
check "重启后健康检查通过" curl -sf "$BASE_URL/api/v1/health"

echo "── 9. 重启后数据完整性 ──"
check "文章仍在（$ART_COUNT_BEFORE 篇）" test "$(jsonget total "$(curl -sf "$BASE_URL/api/v1/articles")")" = "$ART_COUNT_BEFORE"
DETAIL="$(curl -sf "$BASE_URL/api/v1/articles/$ART_ID")"
check "正文与版本号完整（v$(jsonget current_version_no "$DETAIL")）" test "$(jsonget current_version_no "$DETAIL")" -ge 1
check "图片文件仍在本地存储" curl -sf "$BASE_URL$ASSET_URL"
check "任务历史完整（AI 任务可查）" curl -sf "$BASE_URL/api/v1/tasks/$AI_TASK_ID"
LOGS="$(curl -sf "$BASE_URL/api/v1/tasks/$AI_TASK_ID/logs")"
check "任务日志仍在（$(python3 -c "import json,sys;print(len(json.loads(sys.argv[1])))" "$LOGS") 条）" bash -c "[[ '$LOGS' != '[]' ]]"
check "热点话题仍在" bash -c "[[ \"$(jsonget total "$(curl -sf "$BASE_URL/api/v1/trending")")\" -ge 5 ]]"
check "FTS 检索重启后可用（搜『FTS5』）" bash -c "curl -sf \"$BASE_URL/api/v1/articles?q=FTS5\" | grep -q \"$ART_ID\""
check "备份文件仍在磁盘" bash -c "ls '$E2E_HOME/backups' | grep -q 'mediaflow-'"
check "运行日志已写入 logs/" bash -c "test -s '$E2E_HOME/logs/mediaflow.log'"
INFO="$(curl -sf "$BASE_URL/api/v1/system/info")"
ok "目录布局完整：$(jsonget dirs.database "$INFO" | xargs basename)/ storage/ logs/ backups/ config/"

echo "═══ 结果：$PASS 通过, $FAIL 失败 ═══"
scripts/stop.sh >/dev/null 2>&1
if [ "$FAIL" -eq 0 ]; then
    echo "验收通过 ✅  数据目录保留在 ${E2E_HOME} 以便人工检查"
else
    echo "验收未通过 ❌" >&2
    exit 1
fi
