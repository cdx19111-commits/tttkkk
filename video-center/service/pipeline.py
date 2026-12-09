"""任务编排：prepare -> script -> tts -> posters -> render。

视频服务只负责各阶段的真实处理；阶段顺序由 n8n 工作流调用触发。
每个阶段都把结果写回 SQLite，失败时记录可读原因，前端可重试。
"""
from __future__ import annotations

import json
import shutil
import threading
import traceback
from pathlib import Path

import httpx
from PIL import Image

from . import config, facts as facts_lib, gallery, poster, render, script_gen, store, subs, tts

_STAGE_ORDER = ["prepare", "script", "tts", "posters", "render"]
_STAGE_PROGRESS = {"prepare": 12, "script": 26, "tts": 46, "posters": 66, "render": 86}
_ACTIVE_CREATE_LOCK = threading.Lock()


def _job_dir(job_id: str) -> Path:
    path = config.JOBS_DIR / job_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def _read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _preview_image(source: Path, target: Path, width: int = 540) -> None:
    with Image.open(source) as image:
        image = image.convert("RGB")
        image.thumbnail((width, width * 2), Image.LANCZOS)
        image.save(target, "JPEG", quality=82, optimize=True)


def _pick_image(model: dict) -> dict:
    images = model.get("images") or []
    if not images:
        raise gallery.GalleryError(f"型号「{model['model']}」没有可用白底图")
    preference = ["蓝", "紫", "金", "橙", "粉", "绿", "银", "白", "灰", "黑"]
    for keyword in preference:
        for image in images:
            if keyword in (image.get("color") or ""):
                return image
    return images[0]


def _load_payload(job: dict) -> dict:
    return job.get("payload") or {}


def _set_status(job_id: str, stage: str, message: str = "") -> None:
    store.update_job(job_id, status="running", stage=stage, progress=_STAGE_PROGRESS.get(stage, 0),
                     error=message)


def _stage_guard(job: dict, stage: str) -> dict | None:
    if job["status"] in {"completed", "failed"}:
        return {"ok": True, "job_id": job["id"], "skipped": True, "reason": f"任务已 {job['status']}"}
    current = job.get("stage") or "queued"
    if current in _STAGE_ORDER and stage in _STAGE_ORDER:
        if _STAGE_ORDER.index(stage) > _STAGE_ORDER.index(current) + 1:
            return {"ok": False, "job_id": job["id"], "error": f"阶段顺序异常：当前 {current}，请求 {stage}"}
    return None


def prepare(job_id: str) -> dict:
    job = store.get_job(job_id)
    if not job:
        return {"ok": False, "error": "任务不存在"}
    guard = _stage_guard(job, "prepare")
    if guard:
        return guard
    _set_status(job_id, "prepare", "读取图库型号、参数和白底图")
    try:
        job_dir = _job_dir(job_id)
        model_a = gallery.get_model(job["model_a_id"])
        model_b = gallery.get_model(job["model_b_id"])
        if model_a["model_id"] == model_b["model_id"]:
            raise gallery.GalleryError("请选择两款不同型号")
        image_a = _pick_image(model_a)
        image_b = _pick_image(model_b)
        path_a = job_dir / "model_a.jpg"
        path_b = job_dir / "model_b.jpg"
        shutil.copyfile(gallery.download_image(image_a["id"]), path_a)
        shutil.copyfile(gallery.download_image(image_b["id"]), path_b)
        image_a = dict(image_a, path=str(path_a), sha256=gallery.image_sha256(path_a))
        image_b = dict(image_b, path=str(path_b), sha256=gallery.image_sha256(path_b))
        facts = facts_lib.build_facts(model_a, model_b, image_a, image_b)
        _save_json(job_dir / "facts.json", facts)

        def mutate(payload):
            payload["facts"] = facts
            payload["script"] = None
            payload["timing"] = None
            payload["artifacts"] = {}
            payload["warnings"] = []
        store.mutate_payload(job_id, mutate)
        store.update_job(job_id, status="running", stage="prepare",
                         progress=_STAGE_PROGRESS["prepare"], error="")
        return {"ok": True, "job_id": job_id, "stage": "prepare", "model_a": model_a["model"],
                "model_b": model_b["model"], "image_a": image_a["id"], "image_b": image_b["id"]}
    except Exception as exc:
        message = f"素材准备失败：{exc}"
        store.mark_failed(job_id, message, "prepare")
        return {"ok": False, "job_id": job_id, "stage": "prepare", "error": message}


def make_script(job_id: str) -> dict:
    job = store.get_job(job_id)
    if not job:
        return {"ok": False, "error": "任务不存在"}
    guard = _stage_guard(job, "script")
    if guard:
        return guard
    payload = _load_payload(job)
    facts = payload.get("facts")
    if not facts:
        return {"ok": False, "job_id": job_id, "error": "缺少素材事实，请先执行 prepare"}
    _set_status(job_id, "script", "调用 LLM 生成分镜与讲解稿")
    try:
        script = script_gen.generate_script(facts)
        _save_json(_job_dir(job_id) / "script.json", script)

        def mutate(data):
            data["script"] = script
            data.setdefault("warnings", []).extend(script.get("warnings") or [])
        store.mutate_payload(job_id, mutate)
        return {"ok": True, "job_id": job_id, "stage": "script", "source": script.get("source"),
                "title": script.get("title")}
    except Exception as exc:
        message = f"讲解稿生成失败：{exc}"
        store.mark_failed(job_id, message, "script")
        return {"ok": False, "job_id": job_id, "stage": "script", "error": message}


def make_tts(job_id: str) -> dict:
    job = store.get_job(job_id)
    if not job:
        return {"ok": False, "error": "任务不存在"}
    guard = _stage_guard(job, "tts")
    if guard:
        return guard
    payload = _load_payload(job)
    script = payload.get("script")
    if not script:
        return {"ok": False, "job_id": job_id, "error": "缺少讲解稿，请先执行 script"}
    _set_status(job_id, "tts", "生成配音与同步字幕")
    try:
        timing = tts.synthesize(_job_dir(job_id), script["scenes"])
        _save_json(_job_dir(job_id) / "timing.json", timing)

        def mutate(data):
            data["timing"] = timing
            data.setdefault("warnings", []).extend(timing.get("warnings") or [])
        store.mutate_payload(job_id, mutate)
        return {"ok": True, "job_id": job_id, "stage": "tts",
                "duration": timing["total_duration"], "rate": timing["rate"]}
    except Exception as exc:
        message = f"配音生成失败：{exc}"
        store.mark_failed(job_id, message, "tts")
        return {"ok": False, "job_id": job_id, "stage": "tts", "error": message}


def make_posters(job_id: str) -> dict:
    job = store.get_job(job_id)
    if not job:
        return {"ok": False, "error": "任务不存在"}
    guard = _stage_guard(job, "posters")
    if guard:
        return guard
    payload = _load_payload(job)
    facts = payload.get("facts")
    script = payload.get("script")
    if not facts or not script:
        return {"ok": False, "job_id": job_id, "error": "缺少事实或讲解稿，无法生成海报"}
    _set_status(job_id, "posters", "生成四张业务图片")
    try:
        paths = poster.generate_posters(_job_dir(job_id), facts, script)
        artifacts = {}
        for path in paths:
            preview = path.with_name(path.stem + "_preview.jpg")
            _preview_image(path, preview)
            artifacts[path.stem] = path.name
            artifacts[path.stem + "_preview"] = preview.name

        def mutate(data):
            data.setdefault("artifacts", {}).update(artifacts)
        store.mutate_payload(job_id, mutate)
        return {"ok": True, "job_id": job_id, "stage": "posters", "posters": list(artifacts.values())}
    except Exception as exc:
        message = f"业务图片生成失败：{exc}"
        store.mark_failed(job_id, message, "posters")
        return {"ok": False, "job_id": job_id, "stage": "posters", "error": message}


def make_render(job_id: str) -> dict:
    job = store.get_job(job_id)
    if not job:
        return {"ok": False, "error": "任务不存在"}
    guard = _stage_guard(job, "render")
    if guard:
        return guard
    payload = _load_payload(job)
    timing = payload.get("timing")
    artifacts = payload.get("artifacts") or {}
    if not timing:
        return {"ok": False, "job_id": job_id, "error": "缺少配音时间轴，请先执行 tts"}
    posters = []
    for key in ("poster_1_cover", "poster_2_params", "poster_3_diff", "poster_4_guide"):
        name = artifacts.get(key)
        if not name:
            return {"ok": False, "job_id": job_id, "error": "缺少海报，请先执行 posters"}
        posters.append(_job_dir(job_id) / name)
    _set_status(job_id, "render", "合成动效、转场、配音、字幕与背景音乐")
    try:
        job_dir = _job_dir(job_id)
        subs.render_subtitles(job_dir, timing["subtitles"])
        out = render.render(job_dir, posters, timing)
        check = _read_json(job_dir / "render_check.json", {}) or {}
        result = {
            "video": out.name,
            "duration": check.get("duration"),
            "width": check.get("width"),
            "height": check.get("height"),
            "size_bytes": check.get("size_bytes"),
        }

        def mutate(data):
            data.setdefault("artifacts", {})["final"] = out.name
            data["result"] = result
        store.mutate_payload(job_id, mutate)
        store.update_job(job_id, status="completed", stage="done", progress=100, error="")
        return {"ok": True, "job_id": job_id, "stage": "render", "result": result}
    except Exception as exc:
        message = f"视频合成失败：{exc}"
        store.mark_failed(job_id, message, "render")
        return {"ok": False, "job_id": job_id, "stage": "render", "error": message}


_STAGE_FUNCS = {
    "prepare": prepare,
    "script": make_script,
    "tts": make_tts,
    "posters": make_posters,
    "render": make_render,
}


def run_stage(stage: str, job_id: str) -> dict:
    func = _STAGE_FUNCS.get(stage)
    if not func:
        return {"ok": False, "error": f"未知阶段 {stage}"}
    try:
        return func(job_id)
    except Exception as exc:  # 兜底：任何未捕获异常都要留下可读失败原因
        traceback.print_exc()
        message = f"阶段 {stage} 异常：{exc}"
        store.mark_failed(job_id, message, stage)
        return {"ok": False, "job_id": job_id, "stage": stage, "error": message}


def trigger_n8n(job_id: str) -> bool:
    try:
        with httpx.Client(timeout=config.N8N_TIMEOUT, trust_env=False) as client:
            response = client.post(config.N8N_WEBHOOK_URL, json={"job_id": job_id})
            return 200 <= response.status_code < 300
    except httpx.HTTPError:
        return False


def create_job(model_a_id: str, model_b_id: str, options: dict | None = None) -> dict:
    with _ACTIVE_CREATE_LOCK:
        active = store.active_job()
        if active:
            raise ValueError(f"已有任务在生成（{active['id']}），请等待完成后再生成")
        model_a = gallery.get_model(model_a_id)
        model_b = gallery.get_model(model_b_id)
        if model_a["model_id"] == model_b["model_id"]:
            raise ValueError("请选择两款不同型号")
        job = store.create_job(model_a, model_b, options)
    if not trigger_n8n(job["id"]):
        store.mark_failed(job["id"], "n8n 工作流未响应，任务未启动；请检查 n8n 是否运行、工作流是否激活", "queued")
    return store.get_job(job["id"])


def regenerate(job_id: str) -> dict:
    job = store.get_job(job_id)
    if not job:
        raise ValueError("任务不存在")
    return create_job(job["model_a_id"], job["model_b_id"], {"parent_job_id": job_id})


def job_detail(job: dict) -> dict:
    payload = job.get("payload") or {}
    artifacts = payload.get("artifacts") or {}
    base = f"/api/jobs/{job['id']}/file"
    posters = []
    for key in ("poster_1_cover", "poster_2_params", "poster_3_diff", "poster_4_guide"):
        if artifacts.get(key):
            preview = artifacts.get(key + "_preview")
            posters.append({"key": key, "url": f"{base}/{artifacts[key]}",
                            "preview_url": f"{base}/{preview}" if preview else ""})
    video_url = f"{base}/{artifacts['final']}" if artifacts.get("final") else ""
    return {
        "id": job["id"],
        "created_at": job["created_at"],
        "updated_at": job["updated_at"],
        "model_a_id": job["model_a_id"],
        "model_b_id": job["model_b_id"],
        "model_a": job["model_a_name"],
        "model_b": job["model_b_name"],
        "status": job["status"],
        "stage": job["stage"],
        "progress": job["progress"],
        "error": job["error"],
        "facts": payload.get("facts"),
        "script": payload.get("script"),
        "timing": payload.get("timing"),
        "warnings": payload.get("warnings") or [],
        "artifacts": posters,
        "video_url": video_url,
        "download_url": f"/api/jobs/{job['id']}/download" if video_url else "",
        "result": payload.get("result") or {},
        "options": payload.get("options") or {},
    }


def job_summary(job: dict) -> dict:
    payload = job.get("payload") or {}
    artifacts = payload.get("artifacts") or {}
    facts = payload.get("facts") or {}
    cover = artifacts.get("poster_1_cover_preview") or artifacts.get("poster_1_cover")
    return {
        "id": job["id"],
        "created_at": job["created_at"],
        "status": job["status"],
        "stage": job["stage"],
        "progress": job["progress"],
        "model_a": job["model_a_name"],
        "model_b": job["model_b_name"],
        "error": job["error"],
        "cover_url": f"/api/jobs/{job['id']}/file/{cover}" if cover else "",
        "video_url": f"/api/jobs/{job['id']}/file/{artifacts['final']}" if artifacts.get("final") else "",
        "duration": (payload.get("result") or {}).get("duration"),
        "has_video": bool(artifacts.get("final")),
        "image_a_color": (facts.get("image_a") or {}).get("color", ""),
        "image_b_color": (facts.get("image_b") or {}).get("color", ""),
    }


def init() -> None:
    config.ensure_dirs()
    store.init()
