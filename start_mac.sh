#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
echo ">>> 启动智铣工坊 (macOS)..."

(cd "$ROOT_DIR/backend" && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000) &
BACK_PID=$!

cleanup() {
  echo ">>> 正在停止前后端服务..."
  kill "$BACK_PID" 2>/dev/null || true
}
trap cleanup EXIT

cd "$ROOT_DIR/frontend"
pnpm dev
