"""参数对比图：把 2-4 个型号的关键参数画成一张可直接发群的 PNG。

数据源是各品类的型号参数文件：
  phone  -> /app/app/static/model_params.json（只读挂载）
  tablet -> /app/gaia_runtime/model_params_tablet.json
  laptop -> /app/gaia_runtime/model_params_laptop.json

参数文件结构不完全一致（手机以 ej_id 为 key，平板/笔记本以型号名为 key），
统一按每条记录里的 model_name 建索引。
"""
from __future__ import annotations

import json
import os
import unicodedata
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import Response

from .listing_api import ListingAPIError, _check_category

router = APIRouter(prefix="/openapi/v1", tags=["Listing compare image"])

PARAMS_FILES = {
    "phone": Path(os.getenv("LISTING_PARAMS_PHONE", "/app/app/static/model_params.json")),
    "tablet": Path(os.getenv("LISTING_PARAMS_TABLET", "/app/gaia_runtime/model_params_tablet.json")),
    "laptop": Path(os.getenv("LISTING_PARAMS_LAPTOP", "/app/gaia_runtime/model_params_laptop.json")),
}
FONT_PATH = Path(os.getenv("LISTING_FONT_PATH", "/data/fonts/NotoSansCJK-Regular.ttc"))

MAX_MODELS = 4
MAX_ROWS = 30
_PUNCT = __import__("re").compile(r"[\s\-_·・/\\()（）\[\]【】,，.。:：;；'\"“”‘’&]+")


def _norm(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold().strip()
    return _PUNCT.sub("", text)


@lru_cache(maxsize=4)
def _param_index(category: str) -> dict[str, dict]:
    try:
        payload = json.loads(PARAMS_FILES[category].read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise ListingAPIError(503, "PARAMS_UNAVAILABLE", "型号参数暂不可用") from None
    models = payload.get("models") or {}
    entries = models.values() if isinstance(models, dict) else models
    index: dict[str, dict] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("model_name") or "").strip()
        if not name:
            continue
        params = {str(k): str(v) for k, v in (entry.get("params") or []) if str(k).strip()}
        index.setdefault(_norm(name), {"model_name": name,
                                       "brand_name": str(entry.get("brand_name") or ""),
                                       "params": params})
    if not index:
        raise ListingAPIError(503, "PARAMS_UNAVAILABLE", "型号参数暂不可用")
    return index


def _lookup(category: str, name: str) -> dict:
    index = _param_index(category)
    key = _norm(name)
    found = index.get(key)
    if found:
        return found
    # 允许传「品牌 + 型号」时截掉品牌前缀再试一次
    for alias, entry in index.items():
        if alias.endswith(key) or key.endswith(alias):
            return entry
    raise ListingAPIError(404, "MODEL_NOT_FOUND", f"参数库里没有型号：{name}")


def _build_rows(entries: list[dict], requested: list[str], include_same: bool) -> list[tuple[str, list[str]]]:
    if requested:
        fields = [str(x).strip() for x in requested if str(x).strip()]
    else:
        ordered: list[str] = []
        seen: set[str] = set()
        for entry in entries:
            for key in entry["params"]:
                if key not in seen:
                    seen.add(key)
                    ordered.append(key)
        fields = ordered
    rows: list[tuple[str, list[str]]] = []
    for field in fields:
        values = [entry["params"].get(field, "—") for entry in entries]
        if not include_same and len(set(values)) <= 1 and not requested:
            continue
        rows.append((field, values))
    return rows[:MAX_ROWS]


def _font(size: int):
    from PIL import ImageFont
    try:
        return ImageFont.truetype(str(FONT_PATH), size)
    except OSError:
        return ImageFont.load_default()


def _render(title: str, column_names: list[str], rows: list[tuple[str, list[str]]],
            footer: str) -> bytes:
    from PIL import Image, ImageDraw

    padding = 36
    title_h = 64
    head_h = 56
    row_h = 52
    field_w = 230
    col_w = 260
    width = padding * 2 + field_w + col_w * len(column_names)
    height = padding * 2 + title_h + head_h + row_h * len(rows) + 48 + (36 if footer else 0)

    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    title_font = _font(38)
    head_font = _font(25)
    body_font = _font(24)
    small_font = _font(20)

    draw.text((padding, padding), title, font=title_font, fill="#1f2328")
    y = padding + title_h

    # 表头
    draw.rectangle([padding, y, width - padding, y + head_h], fill="#eef1f5")
    draw.text((padding + 16, y + 14), "参数", font=head_font, fill="#3c4149")
    for i, name in enumerate(column_names):
        draw.text((padding + field_w + col_w * i + 16, y + 14), name, font=head_font, fill="#3c4149")
    y += head_h

    for index, (field, values) in enumerate(rows):
        if index % 2 == 1:
            draw.rectangle([padding, y, width - padding, y + row_h], fill="#fafbfc")
        draw.text((padding + 16, y + 13), field, font=body_font, fill="#3c4149")
        all_same = len(set(values)) <= 1
        for i, value in enumerate(values):
            color = "#8a9199" if all_same else "#1f2328"
            draw.text((padding + field_w + col_w * i + 16, y + 13), value, font=body_font, fill=color)
        y += row_h

    draw.line([padding, y, width - padding, y], fill="#d8dee6", width=1)
    if footer:
        draw.text((padding, y + 12), footer, font=small_font, fill="#8a9199")

    import io
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


@router.post("/listing/compare-image")
async def compare_image(request: Request):
    try:
        payload = await request.json()
    except Exception:
        raise ListingAPIError(400, "INVALID_ARGUMENT", "请求体必须是 JSON") from None
    if not isinstance(payload, dict):
        raise ListingAPIError(400, "INVALID_ARGUMENT", "请求体必须是 JSON 对象")
    category = _check_category(payload.get("category") or "phone")
    names = payload.get("models") or []
    if not isinstance(names, list) or not 1 <= len(names) <= MAX_MODELS:
        raise ListingAPIError(400, "INVALID_ARGUMENT", f"models 需要 1-{MAX_MODELS} 个型号")
    requested = payload.get("params") or []
    if not isinstance(requested, list):
        raise ListingAPIError(400, "INVALID_ARGUMENT", "params 必须是字符串数组")
    include_same = bool(payload.get("include_same"))
    title = str(payload.get("title") or "").strip()[:80]

    entries = [_lookup(category, str(name)) for name in names]
    column_names = [entry["model_name"] for entry in entries]
    rows = _build_rows(entries, [str(x) for x in requested], include_same)
    if not rows:
        raise ListingAPIError(422, "NO_DIFF", "所选型号没有可对比的差异参数")

    label = {"phone": "手机", "tablet": "平板电脑", "laptop": "笔记本"}[category]
    heading = title or f"{label}参数对比"
    diff_count = sum(1 for _, values in rows if len(set(values)) > 1)
    footer = f"共 {len(rows)} 项参数，其中 {diff_count} 项存在差异；数据来源：型号参数库"
    body = _render(heading, column_names, rows, footer)
    return Response(body, media_type="image/png",
                    headers={"Cache-Control": "no-store",
                             "X-Compare-Rows": str(len(rows)),
                             "X-Compare-Diffs": str(diff_count)})
