#!/usr/bin/env bash
# 从生产当前前端同步模块快照，并加入 video-center。
# 只读取生产文件，不向生产写入；视频中心模块源码来自本仓库 frontend-modules/video-center。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VC="$ROOT/video-center"
SNAP="$VC/runtime/current-frontend"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "同步生产前端模块到临时目录..."
scp -q -r gallery-target:/opt/gallery-mvp/frontend-modules "$TMP/frontend-modules"
rm -rf "$TMP/frontend-modules/.release-events"
rm -rf "$TMP/frontend-modules/video-center"
cp -R "$ROOT/frontend-modules/video-center" "$TMP/frontend-modules/video-center"

echo "生成当前模块清单（生产清单 + video-center）..."
"$ROOT/.venv/bin/python" - "$TMP/frontend-modules" <<'PY'
import json, sys, urllib.request
from pathlib import Path
root = Path(sys.argv[1])
prod = json.load(urllib.request.urlopen(
    "http://47.95.20.94:18090/frontend-modules/manifest.json", timeout=30))
mods = prod["modules"]
if not any(m.get("id") == "video-center" for m in mods):
    mods.append({
        "id": "video-center", "title": "视频创作中心",
        "subtitle": "选两款手机，自动生成参数对比讲解视频",
        "nav_label": "视频创作", "icon": "▶", "order": 35, "nav_group": "",
        "html_url": "/frontend-modules/video-center/0.1.0/index.html",
        "script_url": "/frontend-modules/video-center/0.1.0/module.js",
        "style_url": "/frontend-modules/video-center/0.1.0/module.css",
    })
mods.sort(key=lambda m: (m.get("order", 100), m["id"]))
(root / "manifest.json").write_text(json.dumps({"modules": mods}, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
print("modules:", [(m["id"], m["order"]) for m in mods])
PY

mkdir -p "$SNAP"
rm -rf "$SNAP/frontend-modules.new"
mv "$TMP/frontend-modules" "$SNAP/frontend-modules.new"
rm -rf "$SNAP/frontend-modules"
mv "$SNAP/frontend-modules.new" "$SNAP/frontend-modules"
if [ ! -d "$SNAP/static" ]; then
  cp -R "$ROOT/app/static" "$SNAP/static"
fi
echo "完成：$SNAP"
echo "若生产前端外壳也变了，请用生产 / 或 /static/* 覆盖 $SNAP/static。"
