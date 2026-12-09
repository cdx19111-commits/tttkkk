# 视频创作中心 生产部署（2026-12-09）

生产服务器：`47.95.20.94`（团队阿里云 ECS，4C8G）。
代码提交：`1dbbbc4ee8dc7deb69e5534179e9e9f55505cd01`（视频服务代码；前端模块基准 `6f32c77`）。
**未改生产数据库、未删除/隐藏图库图片。**

## 服务组成

| 组件 | 位置/端口 | 说明 |
|---|---|---|
| 视频服务 | systemd `gallery-video-center`，监听 `0.0.0.0:8091` | `/opt/gallery-video-center`，venv + FFmpeg 4.4.2 + Noto CJK |
| nginx API 反代 | `http://47.95.20.94/video-center-api/` → `127.0.0.1:8091/` | `/etc/nginx/snippets/video-center-api.conf` |
| n8n | Docker `gallery-n8n`，`127.0.0.1:5678` | 镜像 `n8nio/n8n:latest`（`docker.1panel.live` 镜像，digest `sha256:20463bad8ef47097b348600b0fdad221b45776ef355e490b4c12af74ced90e2d`） |
| 前端模块 | `/opt/gallery-mvp/frontend-modules/video-center/0.1.0` | 由网关模块清单动态发现，无需重启网关 |

n8n UI 只绑本机，访问方式：

```bash
ssh -L 5678:127.0.0.1:5678 gallery-target
# 本机浏览器打开 http://127.0.0.1:5678
```

## 安装/更新

```bash
# 1. 视频服务代码（从 GitHub 提交归档解压）
#    代码目录：/opt/gallery-video-center/{service,docs,n8n,run,deploy}
#    安装依赖：python3 -m venv .venv && pip install fastapi uvicorn httpx pillow numpy edge-tts
sudo cp deploy/production/run-production.sh /opt/gallery-video-center/
sudo cp deploy/production/gallery-video-center.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now gallery-video-center

# 2. nginx
sudo cp deploy/production/video-center-api.conf /etc/nginx/snippets/
# 在 /etc/nginx/sites-available/pricecalc 的 server{} 内加：
#   include /etc/nginx/snippets/video-center-api.conf;
sudo nginx -t && sudo systemctl reload nginx

# 3. n8n（首次）
sudo mkdir -p /opt/gallery-n8n && sudo chown -R 1000:1000 /opt/gallery-n8n
docker run -d --name gallery-n8n --restart unless-stopped \
  -p 127.0.0.1:5678:5678 --add-host=host.docker.internal:host-gateway \
  -v /opt/gallery-n8n:/home/node/.n8n \
  -e N8N_SECURE_COOKIE=false -e GENERIC_TIMEZONE=Asia/Shanghai -e TZ=Asia/Shanghai \
  n8nio/n8n:latest
docker cp video_center_v0.1.json gallery-n8n:/tmp/
docker exec -u node gallery-n8n n8n import:workflow --input=/tmp/video_center_v0.1.json
WF=$(docker exec -u node gallery-n8n n8n list:workflow --onlyId | head -1)
docker exec -u node gallery-n8n n8n update:workflow --id=$WF --active=true
docker restart gallery-n8n

# 4. 前端模块
sudo mkdir -p /opt/gallery-mvp/frontend-modules/video-center
sudo cp -a frontend-modules/video-center/. /opt/gallery-mvp/frontend-modules/video-center/
```

## 配置来源

- `DEEPSEEK_API_KEY/BASE_URL/MODEL` 由 `run-production.sh` 在启动时从
  `gallery-mvp-gallery-1` 容器环境读取，不写入仓库/交付文件。
- TTS：edge-tts（服务器实测可用）；无 key。
- 字体：`/usr/share/fonts/opentype/noto/NotoSansCJK-{Regular,Bold}.ttc`。

## 回滚

- nginx：恢复 `/opt/gallery-mvp/backup/video-center-20261209/nginx-pricecalc.bak`，`nginx -t && systemctl reload nginx`。
- 视频服务：`systemctl stop gallery-video-center`；代码备份在
  `/opt/gallery-mvp/backup/video-center-20261209/`。
- 前端模块：删除/恢复 `/opt/gallery-mvp/frontend-modules/video-center`（备份同上）。
- n8n：`docker stop gallery-n8n`；数据卷 `/opt/gallery-n8n` 保留。

## 未做

- 未改图库生产数据库，未做生产写库。
- 未把 n8n 暴露到公网；仅 SSH 隧道访问。
