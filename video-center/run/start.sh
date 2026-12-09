#!/usr/bin/env bash
# 启动本地视频创作中心：n8n + 视频服务 + 当前前端快照（含 video-center）
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VC="$ROOT/video-center"
PY="$ROOT/.venv/bin/python"

need() {
  command -v "$1" >/dev/null 2>&1 || { echo "缺少命令：$1" >&2; exit 1; }
}

need ffmpeg
need ffprobe
need docker
need "$PY"

if ! docker info >/dev/null 2>&1; then
  echo "Docker 未运行。请先执行：colima start --cpu 4 --memory 6 --disk 60" >&2
  exit 1
fi

# 1) n8n
if ! docker image inspect n8nio/n8n:latest >/dev/null 2>&1; then
  echo "[1/3] 拉取 n8n 镜像（使用 daocloud 镜像源）..."
  docker pull docker.m.daocloud.io/n8nio/n8n:latest
  docker tag docker.m.daocloud.io/n8nio/n8n:latest n8nio/n8n:latest
fi
if docker ps -a --format '{{.Names}}' | grep -qx gallery-n8n; then
  docker start gallery-n8n >/dev/null 2>&1 || true
else
  echo "[1/3] 创建 n8n 容器（5678）..."
  docker run -d --name gallery-n8n --restart unless-stopped \
    -p 5678:5678 \
    -v gallery_n8n_data:/home/node/.n8n \
    -e N8N_SECURE_COOKIE=false \
    -e GENERIC_TIMEZONE=Asia/Shanghai \
    -e TZ=Asia/Shanghai \
    -e N8N_DIAGNOSTICS_ENABLED=false \
    -e N8N_VERSION_NOTIFICATIONS_ENABLED=false \
    --add-host=host.docker.internal:host-gateway \
    n8nio/n8n:latest >/dev/null
fi

for _ in $(seq 1 30); do
  curl -sf -m 2 http://127.0.0.1:5678/healthz >/dev/null 2>&1 && break
  sleep 2
done
if ! curl -sf -m 3 http://127.0.0.1:5678/healthz >/dev/null 2>&1; then
  echo "n8n 未就绪，查看：docker logs gallery-n8n --tail 50" >&2
  exit 1
fi

# 工作流不存在则导入并激活
if ! docker exec -u node gallery-n8n n8n list:workflow 2>/dev/null | grep -q "视频创作中心"; then
  echo "[1/3] 导入 n8n 工作流..."
  docker cp "$VC/n8n/video_center_v0.1.json" gallery-n8n:/tmp/video_center_v0.1.json >/dev/null
  docker exec -u node gallery-n8n n8n import:workflow --input=/tmp/video_center_v0.1.json >/dev/null
  WF_ID="$(docker exec -u node gallery-n8n n8n list:workflow --onlyId 2>/dev/null | head -1 | tr -d '\r')"
  if [ -n "$WF_ID" ]; then
    docker exec -u node gallery-n8n n8n update:workflow --id="$WF_ID" --active=true >/dev/null 2>&1 || true
    docker restart gallery-n8n >/dev/null
    for _ in $(seq 1 30); do
      curl -sf -m 2 http://127.0.0.1:5678/healthz >/dev/null 2>&1 && break
      sleep 2
    done
  fi
fi

# 2) 视频服务
echo "[2/3] 启动视频服务（8091）..."
if [ -f "$VC/runtime/service.pid" ] && kill -0 "$(cat "$VC/runtime/service.pid")" 2>/dev/null; then
  kill "$(cat "$VC/runtime/service.pid")" 2>/dev/null || true
  sleep 1
fi
# 兜底：pid 文件过期时按端口清理旧实例
for pid in $(lsof -tiTCP:8091 -sTCP:LISTEN 2>/dev/null || true); do
  kill "$pid" 2>/dev/null || true
done
sleep 1
(
  cd "$VC"
  nohup "$ROOT/.venv/bin/uvicorn" service.app:app --host 0.0.0.0 --port 8091 \
    > runtime/service.log 2>&1 < /dev/null &
  echo $! > runtime/service.pid
)
for _ in $(seq 1 20); do
  curl -sf -m 2 http://127.0.0.1:8091/healthz >/dev/null 2>&1 && break
  sleep 1
done
curl -sf -m 3 http://127.0.0.1:8091/healthz >/dev/null || {
  echo "视频服务未就绪，查看 video-center/runtime/service.log" >&2; exit 1; }

# 3) 当前前端快照 + devshell
echo "[3/3] 启动图库当前前端快照（18090）..."
if [ ! -f "$VC/runtime/current-frontend/frontend-modules/manifest.json" ]; then
  echo "缺少当前前端快照，请先运行 video-center/run/sync-current-frontend.sh" >&2
  exit 1
fi
if [ -f "$VC/runtime/devshell.pid" ] && kill -0 "$(cat "$VC/runtime/devshell.pid")" 2>/dev/null; then
  kill "$(cat "$VC/runtime/devshell.pid")" 2>/dev/null || true
  sleep 1
fi
for pid in $(lsof -tiTCP:18090 -sTCP:LISTEN 2>/dev/null || true); do
  kill "$pid" 2>/dev/null || true
done
sleep 1
(
  cd "$VC/devshell"
  nohup "$ROOT/.venv/bin/python" server.py > ../runtime/devshell.log 2>&1 < /dev/null &
  echo $! > ../runtime/devshell.pid
)
for _ in $(seq 1 20); do
  curl -sf -m 2 http://127.0.0.1:18090/healthz >/dev/null 2>&1 && break
  sleep 1
done
curl -sf -m 3 http://127.0.0.1:18090/healthz >/dev/null || {
  echo "图库外壳未就绪，查看 video-center/runtime/devshell.log" >&2; exit 1; }

cat <<EOF

已启动：
  图库（当前前端 + 视频创作）  http://127.0.0.1:18090/#video-center
  n8n                          http://127.0.0.1:5678
  视频服务                     http://127.0.0.1:8091/healthz
  视频服务 Swagger             http://127.0.0.1:8091/docs

n8n 首次访问需要设置 owner；本机已设置过则直接打开工作流。
停止：video-center/run/stop.sh（不会删除任务和视频）
EOF
