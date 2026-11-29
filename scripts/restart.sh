#!/usr/bin/env bash
# 重启 MediaFlow AI
set -euo pipefail
cd "$(dirname "$0")/.."
scripts/stop.sh
scripts/start.sh
