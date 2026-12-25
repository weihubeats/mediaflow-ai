#!/usr/bin/env bash
# 共享配置：被 start/stop/restart/status 引用
# shellcheck shell=bash

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="$REPO_ROOT/backend"
FRONTEND_DIR="$REPO_ROOT/frontend"
VENV_DIR="$BACKEND_DIR/.venv"

# 与后端 config.py 对齐的默认值
DATA_HOME="${MEDIAFLOW_DATA_HOME:-$HOME/.mediaflow}"
HOST="${MEDIAFLOW_HOST:-127.0.0.1}"
PORT="${MEDIAFLOW_PORT:-8200}"
BASE_URL="http://${HOST}:${PORT}"
PID_FILE="$DATA_HOME/run/backend.pid"
OUT_LOG="$DATA_HOME/logs/backend.out"

PYTHON_MIN="3.12"
NODE_MIN="18"

log() { echo "[mediaflow] $*"; }
err() { echo "[mediaflow] $*" >&2; }

find_python() {
    for candidate in python3.13 python3.12 "$HOME/.local/share/uv/python/cpython-3.12-macos-aarch64-none/bin/python3.12" /opt/homebrew/bin/python3.12 /usr/local/bin/python3.12; do
        if command -v "$candidate" >/dev/null 2>&1; then
            echo "$candidate"
            return 0
        fi
    done
    # 兜底：检查 python3 的版本
    if command -v python3 >/dev/null 2>&1; then
        if python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
            echo "python3"
            return 0
        fi
    fi
    return 1
}

version_ge() {  # version_ge 3.12 3.12
    [ "$(printf '%s\n' "$@" | sort -V | head -n1)" = "$1" ]
}

port_in_use() {
    lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1
}

pid_alive() {
    [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE" 2>/dev/null)" 2>/dev/null
}

health_ok() {
    curl -sf --max-time 3 "$BASE_URL/api/v1/health" >/dev/null 2>&1
}

ensure_dirs() {
    mkdir -p "$DATA_HOME/run" "$DATA_HOME/logs"
}

ensure_venv() {
    if [ ! -x "$VENV_DIR/bin/python" ]; then
        local py
        py="$(find_python)" || { err "未找到 Python >= ${PYTHON_MIN}，请先安装（如 brew install python@3.12）"; exit 1; }
        log "创建虚拟环境（${py}）…"
        "$py" -m venv "$VENV_DIR" 2>/dev/null || {
            # venv 内建 pip 引导失败时退回 uv（无需 pip）
            command -v uv >/dev/null 2>&1 || { err "venv 创建失败且未安装 uv"; exit 1; }
            uv venv "$VENV_DIR" --python "$py"
        }
    fi
    if [ ! -x "$VENV_DIR/bin/mediaflow" ] && ! "$VENV_DIR/bin/python" -c 'import mediaflow' >/dev/null 2>&1; then
        log "安装后端依赖…"
        if command -v uv >/dev/null 2>&1; then
            uv pip install -q -p "$VENV_DIR/bin/python" -e "$BACKEND_DIR"
        else
            "$VENV_DIR/bin/pip" install -q -e "$BACKEND_DIR" \
                || { err "pip 安装失败，建议安装 uv（brew install uv）后重试"; exit 1; }
        fi
    fi
}

# 前端源码/配置是否比 dist/index.html 新（或产物不存在）→ 需要重建
frontend_stale() {
    [ -f "$FRONTEND_DIR/dist/index.html" ] || return 0
    local newer
    newer="$(find "$FRONTEND_DIR/src" \
        "$FRONTEND_DIR/index.html" \
        "$FRONTEND_DIR/package.json" \
        "$FRONTEND_DIR/vite.config.ts" \
        "$FRONTEND_DIR/tsconfig.json" \
        -newer "$FRONTEND_DIR/dist/index.html" -print 2>/dev/null | head -n 1)"
    [ -n "$newer" ]
}

# build_frontend [--force]：产物不存在、源码有更新或显式 --force 时才构建
build_frontend() {
    local force="${1:-}"
    if [ "$force" != "--force" ] && ! frontend_stale; then
        return 0
    fi
    if ! command -v npm >/dev/null 2>&1; then
        err "前端需要构建但未安装 Node.js/npm（需 Node >= ${NODE_MIN}）"
        err "安装 Node 后重试，或仅使用 API：$BASE_URL/api/v1/health"
        return 1
    fi
    if [ ! -d "$FRONTEND_DIR/node_modules" ]; then
        log "安装前端依赖…"
        (cd "$FRONTEND_DIR" && (npm install --no-fund --no-audit || npm install --no-fund --no-audit --cache /tmp/npm-cache-mediaflow) >/dev/null 2>&1) || return 1
    fi
    mkdir -p "$DATA_HOME/logs"
    local build_log="$DATA_HOME/logs/frontend_build.log"
    log "构建前端产物（tsc + vite build）…"
    if (cd "$FRONTEND_DIR" && npm run build) >"$build_log" 2>&1; then
        return 0
    fi
    err "前端构建失败，日志尾部（完整日志：$build_log）："
    tail -30 "$build_log" >&2
    return 1
}
