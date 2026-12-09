"""视频创作中心运行配置。

设计原则：所有外部依赖都可通过环境变量覆盖；本地开发默认读取图库生产
只读接口和本机 n8n，生产部署时只改环境变量，不改代码。
"""
from __future__ import annotations

import os
from pathlib import Path

SERVICE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = SERVICE_DIR.parent
REPO_ROOT = PROJECT_DIR.parent
RUNTIME_DIR = Path(os.getenv("VIDEO_RUNTIME_DIR", str(PROJECT_DIR / "runtime")))
JOBS_DIR = RUNTIME_DIR / "jobs"
CACHE_DIR = RUNTIME_DIR / "cache"
DATA_DIR = Path(os.getenv("VIDEO_DATA_DIR", str(PROJECT_DIR / "data")))
JOBS_DB = Path(os.getenv("VIDEO_JOBS_DB", str(RUNTIME_DIR / "jobs.db")))

# 图库只读数据源。本地默认访问团队服务器；部署到图库服务器时改成容器内地址。
GALLERY_BASE_URL = os.getenv("GALLERY_BASE_URL", "http://47.95.20.94:18090").rstrip("/")
GALLERY_TIMEOUT = float(os.getenv("GALLERY_TIMEOUT", "30"))

# n8n Webhook：视频服务只负责建任务，真正的分阶段编排在 n8n 里。
N8N_WEBHOOK_URL = os.getenv(
    "N8N_VIDEO_WEBHOOK",
    "http://127.0.0.1:5678/webhook/video-center-create",
)
N8N_TIMEOUT = float(os.getenv("N8N_TIMEOUT", "15"))

# 兼容本地/容器两种部署方式的对外地址，仅用于给前端拼图片/视频地址。
PUBLIC_BASE_URL = os.getenv("VIDEO_PUBLIC_BASE_URL", "http://127.0.0.1:8091").rstrip("/")

FFMPEG = os.getenv("FFMPEG_BIN", "ffmpeg")
FFPROBE = os.getenv("FFPROBE_BIN", "ffprobe")
EDGE_TTS = os.getenv("EDGE_TTS_BIN", str(REPO_ROOT / ".venv" / "bin" / "edge-tts"))
TTS_VOICE = os.getenv("VIDEO_TTS_VOICE", "zh-CN-XiaoxiaoNeural")
TTS_RATE = os.getenv("VIDEO_TTS_RATE", "+6%")

# 海报尺寸用 1440x2560 渲染，最终成片压到 1080x1920；这样镜头缓慢推近时文字仍清晰。
POSTER_W, POSTER_H = 1440, 2560
VIDEO_W, VIDEO_H = 1080, 1920
FPS = 30

# 字体：优先明确路径，生产 Linux 可通过环境变量指向 Noto Sans CJK。
FONT_BOLD_CANDIDATES = [
    os.getenv("VIDEO_FONT_BOLD", ""),
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
]
FONT_REGULAR_CANDIDATES = [
    os.getenv("VIDEO_FONT_REGULAR", ""),
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
]

BRAND_COLORS = {
    "小米": ("#FF7A1A", "#FFB25E"),
    "vivo": ("#4D7CFE", "#7FA2FF"),
    "OPPO": ("#12A879", "#5ED3A8"),
    "苹果": ("#8E9AAB", "#C9D2E0"),
    "华为": ("#D93B3B", "#FF8A8A"),
}


def _load_env_file() -> dict[str, str]:
    """读取项目已有的 VLM/LLM 凭据文件，不打印、不落盘。"""
    values: dict[str, str] = {}
    for name in (".env.vlm", ".env"):
        path = REPO_ROOT / name
        if not path.is_file():
            continue
        try:
            for raw in path.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                values.setdefault(key.strip(), val.strip().strip('"').strip("'"))
        except OSError:
            continue
    return values


_ENV_FILE = _load_env_file()


def env(name: str, default: str = "") -> str:
    return os.getenv(name) or _ENV_FILE.get(name) or default


def llm_config() -> dict[str, str]:
    """复用现有 DeepSeek 配置；默认走本机监控代理，避免绕过既有用量记录。"""
    return {
        "base_url": env("DEEPSEEK_BASE_URL", "http://127.0.0.1:8787").rstrip("/"),
        "api_key": env("DEEPSEEK_API_KEY", ""),
        "model": env("VIDEO_LLM_MODEL", "deepseek-chat"),
    }


def ensure_dirs() -> None:
    for path in (RUNTIME_DIR, JOBS_DIR, CACHE_DIR, DATA_DIR, JOBS_DB.parent):
        path.mkdir(parents=True, exist_ok=True)
