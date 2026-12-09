# 视频创作中心 V0.1（本地可运行版）

图库管理平台里的独立功能模块：选两款真实手机，读取图库真实参数与 A 级白底图，自动生成 40~50 秒、1080×1920 竖屏对比视频。视频处理是独立 Python 服务，n8n 负责阶段编排，图库只读接口提供数据。

> 当前状态：本地开发与验收完成；**生产环境未改动、未发布**。上线需要另行确认。

## 本地入口

| 服务 | 地址 | 说明 |
|---|---|---|
| 图库（当前前端快照 + 视频创作） | http://127.0.0.1:18090/#video-center | 与生产当前前端同一套外壳/模块版本，额外加入“视频创作” |
| n8n | http://127.0.0.1:5678 | 工作流“视频创作中心 V0.1” |
| 视频服务 API | http://127.0.0.1:8091/healthz | FastAPI + FFmpeg |
| 视频服务文档 | http://127.0.0.1:8091/docs | Swagger |

## 目录

```
video-center/
├── service/                 # 视频处理服务（FastAPI + FFmpeg + Pillow）
├── devshell/                # 本地验收外壳（当前生产前端快照 + 只读 API 代理）
├── n8n/                     # 可导入的 n8n 工作流 JSON
├── run/                     # 本地启动/停止脚本
├── docs/                    # 技术说明、验收记录
├── runtime/                 # 运行时任务、缓存、当前前端快照（不进 Git）
└── deliverables/            # 两条成片和四图（交付物）
```

前端模块源码在 `frontend-modules/video-center/versions/0.1.0`；本地验收快照中的副本在
`video-center/runtime/current-frontend/frontend-modules/video-center`。

## 一键启动（本机）

前置：Docker/colima 可用、FFmpeg + ffprobe 已安装、项目 `.venv` 已装 fastapi/httpx/pillow/numpy/edge-tts。

```bash
cd /Users/a161959/projects/图库管理平台
video-center/run/start.sh
```

脚本会：
1. 检查 Docker；未运行则提示先 `colima start`（不擅自启停别的项目）。
2. 启动/复用 `gallery-n8n` 容器（5678），导入并激活 `video-center/n8n/video_center_v0.1.json`（已存在则跳过）。
3. 启动视频服务（8091）。
4. 启动当前前端快照 + 视频创作模块（18090）。

停止：

```bash
video-center/run/stop.sh
```

不删除任务、视频和 n8n 卷；不会动生产服务器。

## 当前前端快照

`video-center/runtime/current-frontend` 是从生产 `47.95.20.94:18090` 的当前前端复制的快照：

- 外壳 `index.html/app.js/app.css` 与生产一致（V0.3.4）；
- 模块版本：white-gallery 1.0.4、asset-platform 1.1.16、coverage 1.3.1、
  douyin-main 1.0.31、param-compare 2.8.2、gallery-agent 1.0.0、system-doc 1.0.1；
- 额外加入 video-center 0.1.0，导航顺序 35，位于“图库 Agent”之后；
- `devshell` 只把 GET/HEAD 代理到生产只读接口，POST 仅放行参数对比 summary；
  **不向生产写库、不调用生产写接口**。

刷新快照（生产前端更新后）：

```bash
video-center/run/sync-current-frontend.sh
```

## 工作流

n8n 工作流节点：

```
Webhook（/webhook/video-center-create）
  → 1 准备素材（POST /internal/stages/prepare）
  → 2 生成讲解稿（POST /internal/stages/script）
  → 3 生成配音字幕（POST /internal/stages/tts）
  → 4 生成四张图（POST /internal/stages/posters）
  → 5 合成视频（POST /internal/stages/render）
  → 读取任务结果 → IF completed → 完成 / 失败并报错
```

JSON：`video-center/n8n/video_center_v0.1.json`。容器内通过
`http://host.docker.internal:8091` 访问本机视频服务；生产部署时改成独立服务地址。

## 数据与安全边界

- 商品参数只来自图库只读接口 `/api/v1/coverage-module/model-asset-table`；
  不连接图库数据库、不复制生产库。
- 缺失参数显示为缺失/不展示，不补写、不推断。
- LLM 只负责讲解稿；输出要经过“数字必须能在事实表中找到 + 禁用词”校验，
  不通过会压缩改写重试，仍不通过才用参数模板兜底（任务里会记录原因）。
- 价格、销量、手感、发热、信号、续航实测等图库未提供的信息不得进入成片。
- 视频服务与图库核心服务解耦；任务文件在本地 `runtime/jobs/<id>/`。

## 生产部署（未执行，需确认）

1. 图库前端：把 `frontend-modules/video-center/versions/0.1.0` 与 `current` 指针复制到生产
   `/opt/gallery-mvp/frontend-modules/video-center/`；生产模块清单由网关扫描目录生成，
   会自动出现“视频创作”。建议先备份原清单/目录。
2. 视频服务：独立容器（Python + FFmpeg + 中文字体），挂载任务卷；不与图库共享数据库。
3. 网关：为 `/api/v1/video-center/*` 增加只读/任务代理，或在视频服务前放同源反向代理；
   模块默认生产 API 前缀是 `/api/v1/video-center`。
4. n8n：独立容器，导入 JSON，把 `host.docker.internal` 改成视频服务容器名，激活工作流。
5. 发布后按项目规范做真实登录态验收；生产写库/发布需用户明确确认。

## 已知限制

- 本机 n8n 首次访问需要设置 owner（已设置可直接用；换卷后需重新设置）。
- edge-tts 偶尔被服务端限流/断连，代码会重试并退回 macOS `say`；退回时任务里会记录 warning。
- 视频画面以四张信息图为主，动效为缓慢横移 + 淡入淡出，不是逐帧动画。
- 本地 `devshell` 只用于验收，不是生产网关；生产接入见上节。
- `图库 Agent` 是生产现有 iframe 模块（`https://47.95.20.94/product-model-agent/`），
  本次只恢复其入口，未改其实现；本机/证书环境可能导致 iframe 打不开，与视频中心无关。
