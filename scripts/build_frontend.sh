#!/usr/bin/env bash
# 重新构建前端产物（frontend/dist），供 start.sh/restart.sh 的静态托管使用
# 用法：scripts/build_frontend.sh [--force]
#   默认：产物不存在或源码比产物新时才构建
#   --force：无论是否过期都强制构建（改前端后手动刷新用）
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/common.sh

if [ "${1:-}" != "--force" ] && ! frontend_stale; then
    log "前端产物已是最新：$FRONTEND_DIR/dist"
    exit 0
fi

build_frontend --force
log "前端构建完成：$FRONTEND_DIR/dist"
log "提示：运行中的服务需执行 scripts/restart.sh 才会加载新产物"
