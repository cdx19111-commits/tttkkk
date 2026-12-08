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

