#!/usr/bin/env bash
# 生产启动包装：复用 gallery 容器已有的 DeepSeek 配置，不把密钥写入文件。
set -euo pipefail
while IFS= read -r line; do
  case "$line" in
    DEEPSEEK_API_KEY=*|DEEPSEEK_BASE_URL=*|DEEPSEEK_MODEL=*)
      export "${line?}"
      ;;
  esac
done < <(docker inspect gallery-mvp-gallery-1 --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null || true)

export VIDEO_LLM_MODEL="${DEEPSEEK_MODEL:-deepseek-chat}"
export GALLERY_BASE_URL="http://127.0.0.1:18090"
export N8N_VIDEO_WEBHOOK="http://127.0.0.1:5678/webhook/video-center-create"
export VIDEO_PUBLIC_BASE_URL="http://47.95.20.94/video-center-api"
export VIDEO_RUNTIME_DIR="/opt/gallery-video-center/runtime"
export FFMPEG_BIN="/usr/bin/ffmpeg"
export FFPROBE_BIN="/usr/bin/ffprobe"
export EDGE_TTS_BIN="/opt/gallery-video-center/.venv/bin/edge-tts"
export VIDEO_FONT_BOLD="/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
export VIDEO_FONT_REGULAR="/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
cd /opt/gallery-video-center
exec .venv/bin/uvicorn service.app:app --host 0.0.0.0 --port 8091
