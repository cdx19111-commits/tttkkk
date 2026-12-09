"""图库只读客户端。

视频创作中心不复制生产数据库，只通过图库既有只读接口取型号、参数和白底图。
生产接口当前是 GET 只读能力；视频服务自身不向图库写任何数据。
"""
from __future__ import annotations

import hashlib
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from . import config


class GalleryError(RuntimeError):
    pass


_CACHE: dict[str, tuple[float, Any]] = {}
_CACHE_LOCK = threading.Lock()
_CACHE_TTL = 300


def _cache_get(key: str):
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit and time.time() - hit[0] < _CACHE_TTL:
            return hit[1]
        if hit:
            _CACHE.pop(key, None)
    return None


def _cache_put(key: str, value):
    with _CACHE_LOCK:
        _CACHE[key] = (time.time(), value)


def _client() -> httpx.Client:
    return httpx.Client(base_url=config.GALLERY_BASE_URL, timeout=config.GALLERY_TIMEOUT,
                        trust_env=False, follow_redirects=True)


def _get_json(path: str, params: dict | None = None) -> dict:
    try:
        with _client() as client:
            response = client.get(path, params=params)
            response.raise_for_status()
            payload = response.json()
    except httpx.HTTPStatusError as exc:
        raise GalleryError(f"图库接口返回 {exc.response.status_code}") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise GalleryError(f"图库接口不可达：{type(exc).__name__}") from exc
    if not isinstance(payload, dict):
        raise GalleryError("图库接口返回格式异常")
    return payload


def _image_proxy_url(image_id: str) -> str:
    return f"{config.PUBLIC_BASE_URL}/api/images/{image_id}"


def _compact_params(params: list[dict]) -> dict[str, str]:
    return {str(item.get("name")): str(item.get("value")) for item in (params or [])
            if item.get("name") and item.get("value") is not None}


def normalize_model(row: dict) -> dict:
    """把图库 asset-table 的一行整理成视频中心使用的结构。"""
    params = _compact_params(row.get("model_params") or [])
    images = []
    for image in (row.get("images") or []):
        image_id = image.get("id")
        if not image_id:
            continue
        images.append({
            "id": image_id,
            "color": image.get("color") or "",
            "url": _image_proxy_url(image_id),
            "gallery_url": image.get("file_url") or f"/api/v1/images/{image_id}/file",
        })
    return {
        "model_id": str(row.get("model_id") or ""),
        "model": row.get("model") or "",
        "brand": row.get("brand") or "",
        "product_category": row.get("category") or "手机",
        "launch_time": row.get("launch_time") or "",
        "colors": row.get("colors") or [],
        "params": params,
        "images": images,
        "image_count": len(images),
        "param_count": len(params),
    }


def _fetch_model(model_id: str) -> dict | None:
    payload = _get_json("/api/v1/coverage-module/model-asset-table", {
        "model_id": str(model_id), "limit": 1, "category": "phone",
    })
    items = payload.get("items") or []
    return normalize_model(items[0]) if items else None


def get_model(model_id: str) -> dict:
    key = f"model:{model_id}"
    cached = _cache_get(key)
    if cached is not None:
        return cached
    model = _fetch_model(model_id)
    if not model:
        raise GalleryError(f"图库中没有型号 {model_id}")
    if not model["images"]:
        raise GalleryError(f"型号「{model['model']}」暂无 A 级白底图，无法生成视频")
    if not model["params"]:
        raise GalleryError(f"型号「{model['model']}」暂无参数数据，无法生成视频")
    _cache_put(key, model)
    return model


def search_models(query: str = "", limit: int = 20) -> list[dict]:
    query = (query or "").strip()
    limit = max(1, min(int(limit or 20), 50))
    key = f"search:{query}:{limit}"
    cached = _cache_get(key)
    if cached is not None:
        return cached
    payload = _get_json("/api/v1/coverage-module/model-asset-table", {
        "q": query, "limit": limit, "category": "phone",
    })
    models = [normalize_model(item) for item in (payload.get("items") or [])]
    _cache_put(key, models)
    return models


def download_image(image_id: str, width: int = 0) -> Path:
    """下载白底图到本地缓存；同一图片只取一次，后续直接读缓存。"""
    safe_id = "".join(ch for ch in str(image_id) if ch.isalnum() or ch in "_-")
    if not safe_id:
        raise GalleryError("图片 ID 无效")
    target = config.CACHE_DIR / "images" / f"{safe_id}{('_w%d' % width) if width else ''}.jpg"
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and target.stat().st_size > 1024:
        return target
    url = f"{config.GALLERY_BASE_URL}/api/v1/images/{safe_id}/file"
    try:
        with httpx.Client(timeout=config.GALLERY_TIMEOUT, trust_env=False,
                          follow_redirects=True) as client:
            response = client.get(url)
            response.raise_for_status()
            content = response.content
    except httpx.HTTPError as exc:
        raise GalleryError(f"白底图下载失败：{type(exc).__name__}") from exc
    if len(content) < 1024:
        raise GalleryError("白底图内容异常")
    target.write_bytes(content)
    if width:
        try:
            from PIL import Image
            with Image.open(target) as image:
                image = image.convert("RGB")
                image.thumbnail((width, width))
                image.save(target, "JPEG", quality=88)
        except Exception:
            target.unlink(missing_ok=True)
            raise GalleryError("白底图缩略图生成失败")
    return target


def image_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
