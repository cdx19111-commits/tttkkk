"""视频创作中心 API。

浏览器只和这个服务交互；n8n 通过 /internal/stages/* 串起真实处理阶段。
图库数据通过只读接口获取，视频服务不连接图库数据库。
"""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import config, gallery, pipeline, store

app = FastAPI(title="视频创作中心", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


class JobCreate(BaseModel):
    model_a_id: str = Field(min_length=1, max_length=64)
    model_b_id: str = Field(min_length=1, max_length=64)
    template: str = Field(default="param-compare", max_length=32)


class InternalJob(BaseModel):
    job_id: str = Field(min_length=1, max_length=80)


@app.on_event("startup")
def startup() -> None:
    pipeline.init()


@app.get("/healthz")
def healthz() -> dict:
    return {
        "ok": True,
        "service": "video-center",
        "version": "0.1.0",
        "gallery_base": config.GALLERY_BASE_URL,
        "n8n_webhook": config.N8N_WEBHOOK_URL,
        "jobs_db": str(config.JOBS_DB),
    }


def _clean_model(model: dict) -> dict:
    keys = ["model_id", "model", "brand", "product_category", "launch_time", "colors",
            "params", "images", "image_count", "param_count"]
    return {key: model.get(key) for key in keys}


@app.get("/api/models")
def search_models(q: str = "", limit: int = 20) -> dict:
    try:
        models = gallery.search_models(q, limit)
    except gallery.GalleryError as exc:
        raise HTTPException(502, str(exc)) from exc
    items = []
    for model in models:
        params = model.get("params") or {}
        items.append({
            **_clean_model(model),
            "thumb": (model.get("images") or [{}])[0].get("url", ""),
            "preview": {
                "屏幕尺寸": params.get("屏幕尺寸", ""),
                "电池容量": params.get("电池容量", ""),
                "重量": params.get("重量", ""),
                "CPU型号": params.get("CPU型号", ""),
            },
        })
    return {"total": len(items), "items": items}


@app.get("/api/models/{model_id}")
def model_detail(model_id: str) -> dict:
    try:
        model = gallery.get_model(model_id)
    except gallery.GalleryError as exc:
        raise HTTPException(404, str(exc)) from exc
    return _clean_model(model)


@app.get("/api/images/{image_id}")
def model_image(image_id: str, w: int = Query(default=0, ge=0, le=1200)):
    try:
        path = gallery.download_image(image_id, width=w)
    except gallery.GalleryError as exc:
        raise HTTPException(404, str(exc)) from exc
    return FileResponse(path, media_type="image/jpeg",
                        headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/jobs")
def list_jobs(limit: int = 20) -> dict:
    jobs = store.list_jobs(limit)
    return {"items": [pipeline.job_summary(job) for job in jobs]}


@app.post("/api/jobs")
def create_job(payload: JobCreate) -> dict:
    try:
        job = pipeline.create_job(payload.model_a_id, payload.model_b_id,
                                  {"template": payload.template})
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except gallery.GalleryError as exc:
        raise HTTPException(502, str(exc)) from exc
    return _public_job(job)


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(404, "任务不存在")
    return _public_job(job)


def _public_job(job: dict) -> dict:
    detail = pipeline.job_detail(job)
    facts = copy.deepcopy(detail.get("facts") or {})
    for key in ("image_a", "image_b"):
        if isinstance(facts.get(key), dict):
            facts[key].pop("path", None)
    detail["facts"] = facts
    timing = copy.deepcopy(detail.get("timing") or {})
    timing.pop("voice_wav", None)
    detail["timing"] = timing
    return detail


@app.post("/api/jobs/{job_id}/regenerate")
def regenerate(job_id: str) -> dict:
    try:
        job = pipeline.regenerate(job_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except gallery.GalleryError as exc:
        raise HTTPException(502, str(exc)) from exc
    return _public_job(job)


@app.post("/internal/stages/{stage}")
def run_stage(stage: str, payload: InternalJob) -> dict:
    if stage not in {"prepare", "script", "tts", "posters", "render"}:
        raise HTTPException(404, "未知阶段")
    return pipeline.run_stage(stage, payload.job_id)


@app.post("/internal/jobs/{job_id}/fail")
async def mark_failed(job_id: str, request: Request) -> dict:
    body = {}
    try:
        body = await request.json()
    except Exception:
        pass
    message = str(body.get("error") or "n8n 工作流失败")[:1500]
    store.mark_failed(job_id, message, body.get("stage") or "n8n")
    return {"ok": True, "job_id": job_id}


def _safe_job_file(job_id: str, name: str) -> Path:
    if "/" in name or "\\" in name or name.startswith("."):
        raise HTTPException(404, "文件不存在")
    job_dir = (config.JOBS_DIR / job_id).resolve()
    target = (job_dir / name).resolve()
    try:
        target.relative_to(job_dir)
    except ValueError:
        raise HTTPException(404, "文件不存在")
    allowed = name == "final.mp4" or name.startswith("poster_") or name.startswith("model_") \
        or name in {"voice.wav", "bgm.wav", "facts.json", "script.json", "timing.json"}
    if not allowed or not target.is_file():
        raise HTTPException(404, "文件不存在")
    return target


@app.get("/api/jobs/{job_id}/file/{name}")
def job_file(job_id: str, name: str):
    path = _safe_job_file(job_id, name)
    media = "video/mp4" if name.endswith(".mp4") else (
        "image/png" if name.endswith(".png") else "image/jpeg")
    headers = {"Cache-Control": "no-store"}
    return FileResponse(path, media_type=media, headers=headers)


@app.get("/api/jobs/{job_id}/download")
def download(job_id: str):
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(404, "任务不存在")
    target = _safe_job_file(job_id, "final.mp4")
    name = f"视频创作_{job['model_a_name']}_vs_{job['model_b_name']}_{job_id}.mp4"
    return FileResponse(target, media_type="video/mp4", filename=name,
                        headers={"Cache-Control": "no-store"})


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code,
                        headers={"Access-Control-Allow-Origin": "*"})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("service.app:app", host="0.0.0.0", port=int(os.getenv("VIDEO_PORT", "8091")),
                reload=False)
