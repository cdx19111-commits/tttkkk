"""Ordered model parameters shared as a stable read-only data contract."""
from __future__ import annotations
import json
from functools import lru_cache
from pathlib import Path
from fastapi import HTTPException
MODEL_PARAMS_PATH = Path(__file__).resolve().parent / "static" / "model_params.json"


@lru_cache(maxsize=1)
def _read_models(path: Path, stamp: tuple[int, int, int, int]) -> dict:
    models = json.loads(path.read_text(encoding="utf-8"))["models"]
    if not isinstance(models, dict):
        raise ValueError("models must be an object")
    return models


def _models() -> dict:
    try:
        info = MODEL_PARAMS_PATH.stat()
        return _read_models(MODEL_PARAMS_PATH, (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise HTTPException(503, "型号参数数据暂不可用") from exc


def model_param_fields() -> list[str]:
    return list(dict.fromkeys(
        str(pair[0])
        for entry in _models().values() if isinstance(entry, dict)
        for pair in (entry.get("params") or [])
        if isinstance(pair, (list, tuple)) and len(pair) >= 2 and pair[0]
    ))


def model_params_for(model_id: str) -> list[dict[str, str]]:
    """Return ordered parameter name/value pairs for a Gaia model ID."""
    entry = _models().get(str(model_id or ""), {})
    raw_params = entry.get("params", []) if isinstance(entry, dict) else []
    if not isinstance(raw_params, list):
        raise HTTPException(503, "型号参数数据格式无效")
    return [
        {"name": str(pair[0]), "value": str(pair[1])}
        for pair in raw_params
        if isinstance(pair, (list, tuple)) and len(pair) >= 2
        and pair[0] not in (None, "") and pair[1] not in (None, "")
    ]



# ---------------------------------------------------------------------------
# 三品类参数（2026-12-08）：手机 / 平板 / 笔记本
# 参数文件的 models 以 Gaia model_id 为 key，value 形如
#   {"model_name": "...", "brand_name": "...", "params": [["参数名", "参数值"], ...]}
# 手机文件通过 static 挂载提供，平板/笔记本文件在 gaia_runtime 只读挂载里。
# ---------------------------------------------------------------------------
import os as _os
from functools import lru_cache as _lru_cache

_GAIA_RUNTIME = Path(_os.getenv("GAIA_CATEGORY_POOL_ROOT", "/app/gaia_runtime"))

CATEGORY_PARAM_FILES: dict[str, Path] = {
    "phone": MODEL_PARAMS_PATH,
    "tablet": _GAIA_RUNTIME / "model_params_tablet.json",
    "laptop": _GAIA_RUNTIME / "model_params_laptop.json",
}


@_lru_cache(maxsize=3)
def _category_payload(category: str) -> dict:
    path = CATEGORY_PARAM_FILES.get(category)
    if path is None:
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    models = payload.get("models") if isinstance(payload, dict) else None
    return models if isinstance(models, dict) else {}


def _pairs(raw_params) -> list[dict[str, str]]:
    if not isinstance(raw_params, list):
        return []
    return [
        {"name": str(pair[0]), "value": str(pair[1])}
        for pair in raw_params
        if isinstance(pair, (list, tuple)) and len(pair) >= 2
        and pair[0] not in (None, "") and pair[1] not in (None, "")
    ]


def category_params_for(category: str, model_id: str) -> dict | None:
    """按品类 + Gaia model_id 取型号详细参数；查不到返回 None。"""
    entry = _category_payload(category).get(str(model_id or ""))
    if not isinstance(entry, dict):
        return None
    params = _pairs(entry.get("params", []))
    return {
        "model_id": str(model_id),
        "model_name": str(entry.get("model_name") or ""),
        "brand_name": str(entry.get("brand_name") or ""),
        "params": params,
        "param_count": len(params),
    }


def category_params_available(category: str) -> bool:
    return bool(_category_payload(category))
