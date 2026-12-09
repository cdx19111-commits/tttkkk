#!/usr/bin/env bash
# 停止本地视频中心进程；保留任务、视频、n8n 卷，不操作生产
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VC="$ROOT/video-center"

for name in service devshell; do
  pidfile="$VC/runtime/${name}.pid"
  if [ -f "$pidfile" ]; then
    pid="$(cat "$pidfile")"
    if kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
      echo "已停止 ${name}（pid ${pid}）"
    fi
    rm -f "$pidfile"
  fi
done

if docker ps --format '{{.Names}}' | grep -qx gallery-n8n; then
  docker stop gallery-n8n >/dev/null
  echo "已停止 n8n 容器（数据卷保留）"
fi

echo "任务与成片保留在 video-center/runtime/jobs/；未修改生产环境。"
