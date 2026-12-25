#!/usr/bin/env bash
# 一键重启 MediaFlow AI（停后端 → 重建前端 → 启后端）
# 用法：scripts/restart.sh [--force]
#   --force：强制重建前端产物（调试时改了任意前端文件都建议带此参数）
set -euo pipefail
cd "$(dirname "$0")/.."
scripts/stop.sh
scripts/start.sh "$@"
