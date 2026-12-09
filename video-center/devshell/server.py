"""本地验收外壳：当前生产前端快照 + 视频创作中心模块。

只用于本地开发验收，不部署生产：
- `/`、`/static/*`、`/frontend-modules/*` 来自生产当前前端快照；
- `/api/*` 只读代理到生产图库网关（GET/HEAD），额外允许参数对比的 POST 计算；
- 视频创作中心模块直接访问本机 8091 视频服务，不经过这个代理。

生产正式接入时，只需把 frontend-modules/video-center 加到生产模块清单，
不需要使用这个 devshell。
"""
from __future__ import annotations

import os
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response, StreamingResponse

BASE_DIR = Path(__file__).resolve().parents[1] / "runtime" / "current-frontend"
STATIC_DIR = BASE_DIR / "static"
MODULES_DIR = BASE_DIR / "frontend-modules"
GALLERY = os.getenv("DEV_GALLERY_UPSTREAM", "http://47.95.20.94:18090").rstrip("/")
ALLOWED_POST = {"/api/v1/param-compare/summary"}
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
       "te", "trailers", "transfer-encoding", "upgrade", "host", "content-length"}

app = FastAPI(title="图库本地验收外壳")


@app.get("/healthz")
def healthz():
    return {"ok": True, "shell": "current-frontend-snapshot", "modules": sorted(
        p.name for p in MODULES_DIR.iterdir() if p.is_dir())}


@app.get("/")
def root():
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/login")
@app.get("/login/review")
def login():
    return RedirectResponse("/", status_code=303)


@app.post("/login")
@app.post("/login/review")
def login_post():
    return RedirectResponse("/", status_code=303)


@app.get("/logout")
@app.post("/logout")
def logout():
    return RedirectResponse("/", status_code=303)


@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)


def _safe_file(root: Path, relative: str) -> Path:
    target = (root / relative).resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError:
        raise HTTPException(404, "文件不存在")
    if not target.is_file():
        raise HTTPException(404, "文件不存在")
    return target


@app.get("/static/{filename:path}")
def static_file(filename: str):
    return FileResponse(_safe_file(STATIC_DIR, filename), headers={"Cache-Control": "no-cache"})


@app.get("/frontend-modules/manifest.json")
def manifest():
    return FileResponse(MODULES_DIR / "manifest.json",
                        media_type="application/json", headers={"Cache-Control": "no-cache"})


@app.get("/frontend-modules/{module_id}/{version}/{filename:path}")
def module_file(module_id: str, version: str, filename: str):
    if not module_id.replace("-", "").replace("_", "").isalnum():
        raise HTTPException(404, "模块不存在")
    path = _safe_file(MODULES_DIR / module_id / "versions" / version, filename)
    media = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
             ".css": "text/css; charset=utf-8"}.get(path.suffix, "application/octet-stream")
    return FileResponse(path, media_type=media, headers={"Cache-Control": "no-cache"})


async def _proxy(request: Request, path: str):
    method = request.method.upper()
    if method not in {"GET", "HEAD"} and not (method == "POST" and path in ALLOWED_POST):
        raise HTTPException(405, "本地验收外壳只读；写操作请到生产环境执行")
    url = f"{GALLERY}/{path}"
    if request.url.query:
        url += f"?{request.url.query}"
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP | {"cookie"}}
    client = httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=10.0), trust_env=False)
    body = await request.body() if method == "POST" else None
    try:
        upstream = await client.send(client.build_request(method, url, headers=headers, content=body),
                                     stream=True)
    except httpx.HTTPError as exc:
        await client.aclose()
        raise HTTPException(502, f"图库上游不可达：{type(exc).__name__}") from exc
    response_headers = {k: v for k, v in upstream.headers.items() if k.lower() not in HOP}

    async def stream_body():
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(stream_body(), status_code=upstream.status_code,
                             headers=response_headers, media_type=upstream.headers.get("content-type"))


@app.api_route("/api/{path:path}", methods=["GET", "HEAD", "POST", "OPTIONS"])
async def api_proxy(request: Request, path: str):
    if request.method == "OPTIONS":
        return Response(status_code=204)
    return await _proxy(request, f"api/{path}")


@app.get("/openapi.json")
async def openapi(request: Request):
    return await _proxy(request, "openapi.json")


@app.get("/docs")
async def docs(request: Request):
    return await _proxy(request, "docs")


@app.get("/api-docs")
async def api_docs(request: Request):
    return await _proxy(request, "api-docs")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("DEV_PORT", "18090")))
