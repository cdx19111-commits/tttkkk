"""Read-only HTTP endpoint for live Gaia-to-white-gallery coverage."""
from __future__ import annotations

import csv
import io
import json
import os
import queue
import re
import sqlite3
import threading
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from fastapi.responses import StreamingResponse

from .coverage_engine import _norm, asset_pools_summary, calculate, white_pool_rows
from .model_parameters import model_param_fields, model_params_for
from . import model_tags
from .storage_contract import read_gaia_pool, read_phone_rows

router = APIRouter(prefix="/api/v1", tags=["coverage-monitor"])
POOL_PATH = Path(os.getenv("GAIA_MODEL_POOL_PATH", "/app/gaia_runtime/gaia_model_pool.json"))
ASSET_ROOT = Path(os.getenv("ASSET_ROOT", "/data/v03"))
ASSET_DB = Path(os.getenv("ASSET_DB", str(Path(os.getenv("ASSET_ROOT", "/data/v03")) / "gallery.db")))
CATEGORY_POOL_ROOT = Path(os.getenv("GAIA_CATEGORY_POOL_ROOT", "/app/gaia_runtime"))
CATEGORY_POOL_FILES = {
    "tablet": "gaia_model_pool_tablet.json",
    "watch": "gaia_model_pool_watch.json",
    "laptop": "gaia_model_pool_laptop.json",
    "earphone": "gaia_model_pool_earphone.json",
}
CATEGORY_LABELS = {"phone": "手机", "tablet": "平板电脑", "watch": "智能手表", "laptop": "笔记本",
                   "earphone": "耳机"}

# launch_year 数据修正表（model_id → 正确上市年份）。
# 池里这几条的年份是错的，会让 2020 年以前的机型混进笔记本型号表。
# 放代码里而不是改池文件：池是生成物，重新生成会把错值带回来。
# 2026-12-07 用「型号名里的年份 vs launch_year」交叉比对全池 1,619 条，只有这 2 条是真错。
LAUNCH_YEAR_FIXES = {
    "3517": 2014,   # Apple-Macbook Air 2014款，池里错标 2022
    "6733": 2018,   # 神舟 战神 Z7 2018，池里错标 2020
}

# 2026-12-07：非手机品类在前台型号表的展示口径。
# 业务确认：笔记本只要 2020 年及以后、且有盖亚标准颜色的型号。
# 改之前这里没有任何过滤，混进两类 badcase：
#   1. 图库有图但型号不在盖亚池里的「兜底行」，渲染成「Gala 暂无标准颜色」——共 342 个；
#   2. 池内 launch_year 标错的型号——如 3517「Apple-Macbook Air 2014款」被标成 2022。
# allow_unlinked=False 表示「不在池里的型号不单独出行」。
CATEGORY_DISPLAY_RULES = {
    "laptop": {"min_year": 2020, "require_colors": True, "allow_unlinked": False},
    "tablet": {"min_year": None, "require_colors": True, "allow_unlinked": True},
    "watch": {"min_year": None, "require_colors": True, "allow_unlinked": True},
    "earphone": {"min_year": None, "require_colors": True, "allow_unlinked": False},
}
CATEGORY_PARAMS_FILES = {"tablet": "model_params_tablet.json", "laptop": "model_params_laptop.json",
                         "earphone": "model_params_earphone.json"}
_CATEGORY_PARAMS_CACHE: dict[str, dict] = {}


def _db():
    if not ASSET_DB.is_file():
        raise HTTPException(503, "图库只读数据库不可用")
    conn = sqlite3.connect(f"file:{ASSET_DB}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def _pool() -> dict:
    return read_gaia_pool(POOL_PATH)


def _phone_rows() -> list[dict]:
    return read_phone_rows(ASSET_DB)


def _key(value: str) -> str:
    return _norm(value)


EXPORT_MAX_FILES = 6000
EXPORT_MAX_BYTES = 8 * 1024 ** 3
_SAFE_PART = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


class _ExportStopped(Exception):
    pass


class _ZipQueue(io.RawIOBase):
    """Non-seekable writer so ZipFile streams through the HTTP response."""

    def __init__(self, channel: queue.Queue, stop: threading.Event):
        self.channel = channel
        self.stop = stop

    def writable(self) -> bool:
        return True

    def write(self, data) -> int:
        payload = bytes(data)
        while not self.stop.is_set():
            try:
                self.channel.put(payload, timeout=0.5)
                return len(payload)
            except queue.Full:
                continue
        raise _ExportStopped()


def _safe_part(value: object) -> str:
    text = _SAFE_PART.sub("_", str(value or "")).strip(" .")
    return text or "未命名"


def _download_entries(q: str = "", brand: str = "", model_id: str = "", color: str = "", allowed_models=None):
    pool = _pool()
    gallery, _excluded = white_pool_rows(_phone_rows())
    by_model: dict[str, list[dict]] = {}
    for row in gallery:
        by_model.setdefault(str(row["_model_id"]), []).append(row)
    needle = _key(q)
    models = [m for m in pool["models"] if not needle or needle in _key(
        str(m.get("brand", "")) + str(m.get("model", "")) + str(m.get("model_id", "")) + " ".join(m.get("colors", [])))]
    models = [m for m in models if (not brand or m.get("brand") == brand)
              and (not model_id or str(m.get("model_id")) == model_id)
              and (not color or color in m.get("colors", []))]

    if allowed_models is not None:
        models = [model for model in models if str(model["model_id"]) in allowed_models]

    root = ASSET_ROOT.resolve()
    entries: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for model in models:
        mid = str(model.get("model_id"))
        for row in by_model.get(mid, []):
            local_path = str(row.get("local_path") or "")
            if not local_path:
                continue
            path = Path(local_path)
            if not path.is_absolute():
                path = ASSET_ROOT / path
            try:
                path = path.resolve()
                path.relative_to(root)
            except (OSError, ValueError):
                continue
            if not path.is_file():
                continue
            image_id = str(row.get("id") or "")
            key = (mid, image_id or str(path))
            if key in seen:
                continue
            seen.add(key)
            filename = str(row.get("filename") or row.get("name") or path.name)
            color_name = str(row.get("standard_color") or "")
            arcname = "/".join([
                _safe_part(model.get("brand")),
                _safe_part(model.get("model")),
                _safe_part(color_name),
                _safe_part(f"{image_id}_{filename}"),
            ])
            entries.append({
                "path": path,
                "arcname": arcname,
                "model": str(model.get("model") or ""),
                "brand": str(model.get("brand") or ""),
                "model_id": mid,
                "color": color_name,
                "image_id": image_id,
                "filename": filename,
                "sha256": str(row.get("sha256") or ""),
                "size": path.stat().st_size,
                "local_path": local_path,
            })
    return pool, entries, _excluded


def _manifest_bytes(entries: list[dict]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["型号", "品牌", "Gaia 型号 ID", "标准颜色", "图片 ID", "文件名", "SHA256", "大小(字节)", "图库相对路径"])
    for entry in entries:
        writer.writerow([entry["model"], entry["brand"], entry["model_id"], entry["color"],
                         entry["image_id"], entry["filename"], entry["sha256"], entry["size"],
                         entry["local_path"]])
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


def _zip_response(entries: list[dict], total_bytes: int) -> StreamingResponse:
    manifest = _manifest_bytes(entries)
    channel: queue.Queue = queue.Queue(maxsize=16)
    stop = threading.Event()

    def put(item) -> None:
        while not stop.is_set():
            try:
                channel.put(item, timeout=0.5)
                return
            except queue.Full:
                continue

    def build() -> None:
        try:
            with zipfile.ZipFile(_ZipQueue(channel, stop), "w", zipfile.ZIP_STORED,
                                 allowZip64=True) as archive:
                archive.writestr("manifest.csv", manifest)
                for entry in entries:
                    archive.write(str(entry["path"]), entry["arcname"])
            put(None)
        except _ExportStopped:
            pass
        except BaseException as exc:
            put(exc)

    threading.Thread(target=build, name="asset-export", daemon=True).start()

    def body():
        try:
            while True:
                item = channel.get()
                if item is None:
                    return
                if isinstance(item, BaseException):
                    raise item
                yield item
        finally:
            stop.set()

    filename = f"asset-export-{datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d-%H%M')}.zip"
    return StreamingResponse(body(), media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "no-store",
        "X-Export-Files": str(len(entries)),
        "X-Export-Bytes": str(total_bytes),
    })


@router.get("/coverage-module/model-asset-download")
def model_asset_download(q: str = "", brand: str = "", model_id: str = "", color: str = "",
                         count: bool = False, tag_filter: str = ""):
    """Export the current A-pool filter as a ZIP of original images plus manifest.csv."""
    allowed_models = None
    if tag_filter:
        rules = model_tags.list_rules("phone")
        filters = _tag_filters(tag_filter, rules)
        result = _phone_model_table(q=q, brand=brand, model_id=model_id, color=color,
                                    options=False, offset=0, limit=None, rules=rules, filters=filters)
        allowed_models = {item["model_id"] for item in result["items"]}
    pool, entries, _excluded = _download_entries(q, brand, model_id, color, allowed_models)
    total_bytes = sum(entry["size"] for entry in entries)
    if count:
        return {
            "files": len(entries),
            "models": len({entry["model_id"] for entry in entries}),
            "bytes": total_bytes,
            "gaia_snapshot_at": pool.get("generated_at"),
        }
    if not entries:
        raise HTTPException(404, "当前筛选没有可下载图片")
    if len(entries) > EXPORT_MAX_FILES or total_bytes > EXPORT_MAX_BYTES:
        raise HTTPException(413, f"筛选结果过大（{len(entries)} 张，约 {total_bytes / 1024 / 1024:.1f} MB），请缩小品牌或型号范围")
    return _zip_response(entries, total_bytes)


@router.get("/coverage-upload-context")
def coverage_upload_context(model_id: str, color: str):
    """Return authoritative Gaia model/color/parameter data for a missing combo."""
    mid = str(model_id or "").strip()
    requested_color = str(color or "").strip()
    if not mid or not requested_color:
        raise HTTPException(400, "必须提供 Gaia 型号 ID 和标准颜色")
    model = next((x for x in _pool()["models"] if str(x.get("model_id", "")).strip() == mid), None)
    if model is None:
        raise HTTPException(404, "Gaia 型号不存在")
    colors = [str(x).strip() for x in model.get("colors", []) if str(x).strip()]
    canonical = next((x for x in colors if _key(x) == _key(requested_color)), None)
    if canonical is None:
        raise HTTPException(422, "颜色不属于该 Gaia 型号的标准颜色")
    rows = _phone_rows()
    gallery, excluded = white_pool_rows(rows)
    if any(x.get("_model_id") == mid and x.get("_color_key") == _key(canonical) for x in gallery):
        raise HTTPException(409, "该型号颜色已有 A 级白底图，请刷新缺口清单")
    params = model_params_for(mid)
    return {
        "model_id": mid,
        "brand": str(model.get("brand", "")),
        "model": str(model.get("model", "")),
        "launch_year": model.get("launch_year"),
        "color": canonical,
        "colors": colors,
        "model_params": params,
        "parameter_status": "available" if params else "missing",
        "can_upload": bool(params),
        "gallery_snapshot": "live_read_only",
        "excluded_gallery_rows": excluded,
    }


@router.get("/coverage-monitor")
def coverage_monitor(scope: str = Query("post2021", pattern="^(all|post2021)$"),
                     category: str = Query("phone", pattern="^(phone|tablet|laptop|earphone|watch)$"),
                     q: str = "", offset: int = Query(0, ge=0),
                     limit: int = Query(100, ge=1, le=500), view: str = "combinations"):
    if category == "phone":
        pool = _pool()
        rows = _phone_rows()
        gallery, excluded = white_pool_rows(rows)
        result = calculate(pool, gallery, excluded, scope=scope, q=q, offset=offset, limit=limit)
    else:
        raw_pool = _category_pool(category)
        pool = {**raw_pool, "models": [
            {**model, "colors": _effective_colors(model, category)}
            for model in raw_pool.get("models", [])
        ]}
        gallery, quality, excluded = _category_gallery_rows(category)
        result = calculate(pool, gallery, excluded, scope="all", q=q, offset=offset, limit=limit,
                           include_no_color=False)
        result["summary"]["quality_mix"] = quality
    result["category"] = category
    result["category_label"] = CATEGORY_LABELS.get(category, category)
    result["coverage_basis"] = "A_white"
    if view == "models":
        result["items_total"] = result["models_total"]
        result["items"] = result["models"]
    return result


@router.get("/asset-pools")
def asset_pools():
    """Counts overlapping white-gallery views and the separate Douyin sub-gallery."""
    data = asset_pools_summary(_phone_rows())
    conn = _db()
    try:
        tables = {r[0] for r in conn.execute("select name from sqlite_master where type='table'")}
        if not {"douyin_gallery_items", "douyin_gallery_folders"} <= tables:
            raise HTTPException(503, "抖音分图库表不可用，拒绝显示不完整池统计")
        images, = conn.execute("select count(*) from douyin_gallery_items").fetchone()
        folders, = conn.execute("select count(*) from douyin_gallery_folders").fetchone()
        size_bytes, = conn.execute("select coalesce(sum(size_bytes),0) from douyin_gallery_items").fetchone()
    finally:
        conn.close()
    data["base"] = "image_assets(phone) + separate Douyin sub-gallery (read-only)"
    data["pools"].append({"id": "douyin_main_separate", "description": "独立抖音分图库；不参与白底图库型号×颜色覆盖",
                          "asset_count": int(images), "folder_count": int(folders), "size_bytes": int(size_bytes),
                          "storage": "douyin_gallery_items / douyin_gallery_folders"})
    return data


class TagClause(BaseModel):
    field: str = Field(max_length=200)
    condition: str = Field(min_length=1, max_length=200)
    join: str


class TagRule(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    clauses: list[TagClause] = Field(min_length=1, max_length=12)


def _tag_fields(category):
    if category not in CATEGORY_LABELS:
        raise HTTPException(422, "不支持的品类")
    parameters = model_param_fields() if category == "phone" else _category_params(category)["fields"]
    return {**model_tags.BASE_FIELDS, **{f"param:{field}": field for field in parameters}}


@router.get("/coverage-module/model-tags")
def model_tag_fields(category: str):
    return {"fields": _tag_fields(category)}


@router.post("/coverage-module/model-tags", status_code=201)
def create_model_tag(category: str, rule: TagRule, request: Request):
    if request.state.role != "review":
        raise HTTPException(403, "需要复核权限")
    fields = _tag_fields(category)
    name = rule.name.strip()
    if not name:
        raise HTTPException(422, "请填写标签名称")
    clauses = []
    for index, clause in enumerate(rule.clauses):
        joins = {"and", "or", "and_not"} if index else {"first"}
        if clause.field not in fields or clause.join not in joins:
            raise HTTPException(422, f"第 {index + 1} 条条件的字段或逻辑无效")
        try:
            model_tags.parse_condition(clause.condition)
        except ValueError as exc:
            raise HTTPException(422, f"第 {index + 1} 条条件：{exc}") from exc
        clauses.append({"field": clause.field, "condition": clause.condition.strip(), "join": clause.join})
    return {"id": model_tags.save_rule(category, name, clauses)}


def _tag_filters(tag_filter, rules):
    allowed = {str(rule["id"]) for rule in rules}
    filters = {}
    for selection in tag_filter.split(",") if tag_filter else ():
        key, _, value = selection.partition(":")
        if key not in allowed or value not in {"yes", "no"}:
            raise HTTPException(422, "标签筛选无效")
        filters[key] = value == "yes"
    return filters


@router.get("/coverage-module/model-asset-table")
def model_asset_table(q: str = "", brand: str = "", model_id: str = "", color: str = "", options: bool = False,
                      category: str = "phone", offset: int = Query(0, ge=0),
                      limit: int = Query(25, ge=1, le=100), tag_filter: str = ""):
    """One row per model: 型号在前，其余字段（含图片）都是该型号的参数。

    phone 继续使用既有 A 级白底覆盖口径；tablet / watch / laptop / earphone 读取各自
    的 Gaia 只读型号池，图片取当前已发布的白底图。
    """
    if category not in CATEGORY_LABELS:
        raise HTTPException(422, f"不支持的品类：{category}")
    rules = [] if options else model_tags.list_rules(category)
    filters = _tag_filters(tag_filter, rules)
    kwargs = dict(q=q, brand=brand, model_id=model_id, color=color, options=options,
                  offset=offset, limit=limit, rules=rules, filters=filters)
    result = _phone_model_table(**kwargs) if category == "phone" else _other_model_table(category=category, **kwargs)
    if not options:
        result["tag_rules"] = rules
    return result


def _phone_model_table(*, q: str, brand: str, model_id: str, color: str, options: bool,
                       offset: int, limit: int, rules=(), filters=None) -> dict:
    """手机：沿用已上线的 A 级白底图 + 型号参数口径。"""
    pool = _pool()
    gallery, excluded = white_pool_rows(_phone_rows())
    by_model = {}
    for row in gallery:
        by_model.setdefault(row["_model_id"], []).append(row)
    needle = _key(q)
    models = [m for m in pool["models"] if not needle or needle in _key(
        str(m.get("brand", "")) + str(m.get("model", "")) + str(m.get("model_id", "")) + " ".join(m.get("colors", [])))]
    if options:
        return {"options": [{"model_id":str(m["model_id"]),"brand":m.get("brand", ""),"model":m.get("model", ""),"colors":m.get("colors", [])} for m in pool["models"]]}
    models = [m for m in models if (not brand or m.get("brand") == brand) and (not model_id or str(m["model_id"]) == model_id) and (not color or color in m.get("colors", []))]
    visible_images = sum(len(by_model.get(str(m["model_id"]), [])) for m in models)
    items = []
    for model in models if filters else models[offset:offset + limit]:
        mid = str(model["model_id"])
        colors = list(dict.fromkeys(str(c).strip() for c in model.get("colors", []) if str(c).strip()))
        images = [{"id": row["id"], "color": row.get("standard_color", ""),
                   "thumb_url": f"/api/v1/images/{row['id']}/file?w=160",
                   "file_url": f"/api/v1/images/{row['id']}/file"} for row in by_model.get(mid, [])]
        present = {_key(image["color"]) for image in images}
        items.append({**model, "model_id": mid, "colors": colors, "images": images,
                      "missing_colors": [color for color in colors if _key(color) not in present],
                      "model_params": model_params_for(mid)})
    total = len(models)
    if rules:
        items = list(model_tags.evaluate_rows(items, rules, filters or {}))
    if filters:
        total = len(items)
        visible_images = sum(len(item["images"]) for item in items)
        items = items[offset:None if limit is None else offset + limit]
    return {"total": total, "items": items, "gaia_snapshot_at": pool.get("generated_at"),
            "gallery_mode": "live_read_only", "excluded": excluded, "category": "phone",
            "image_total": visible_images, "category_image_total": len(gallery),
            "model_params_available": True}


def _display_brand(value: object) -> str:
    """Gaia 品牌名去掉括号里的英文，和图片目录品牌对齐（华为（HUAWEI）→ 华为）。"""
    text = str(value or "").strip()
    return re.sub(r"[（(][^（）()]*[）)]", "", text).strip() or text


def _category_pool(category: str) -> dict:
    if category == "phone":
        return _pool()
    path = CATEGORY_POOL_ROOT / CATEGORY_POOL_FILES[category]
    return read_gaia_pool(path)


def _category_params(category: str) -> dict:
    """Read EJ-matched params for a non-phone category; mtime cache allows data-only updates."""
    filename = CATEGORY_PARAMS_FILES.get(category)
    if not filename:
        return {"models": {}, "fields": [], "generated_at": "", "status": "not_available"}
    path = CATEGORY_POOL_ROOT / filename
    if not path.is_file():
        return {"models": {}, "fields": [], "generated_at": "", "status": "missing"}
    try:
        mtime = path.stat().st_mtime_ns
        cached = _CATEGORY_PARAMS_CACHE.get(category)
        if cached and cached["mtime"] == mtime:
            return cached
        payload = json.loads(path.read_text(encoding="utf-8"))
        models = payload.get("models")
        fields = payload.get("param_fields")
        if not isinstance(models, dict) or not isinstance(fields, list):
            raise ValueError("models/param_fields 格式无效")
        result = {
            "mtime": mtime,
            "models": models,
            "fields": [str(field).strip() for field in fields if str(field).strip()],
            "generated_at": str(payload.get("generated_at") or ""),
            "status": "ok",
        }
        _CATEGORY_PARAMS_CACHE[category] = result
        return result
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return {"models": {}, "fields": [], "generated_at": "", "status": "invalid"}


def _params_for_entry(entry: object) -> list[dict[str, str]]:
    raw = entry.get("params", []) if isinstance(entry, dict) else []
    if not isinstance(raw, list):
        return []
    return [
        {"name": str(pair[0]), "value": str(pair[1])}
        for pair in raw
        if isinstance(pair, (list, tuple)) and len(pair) >= 2
        and pair[0] not in (None, "") and pair[1] not in (None, "")
    ]


def _effective_colors(model: dict, category: str = "") -> list[str]:
    """有「是否双维成色=是」的颜色时只用这些颜色，否则保持原样。

    笔记本例外：2026-11-27 全量缺口表只有 16 个 Apple 型号有双维行，但
    全量表仍按 gaia_colors 统计全部颜色（4,739 组合），和曹鼎轩手里的
    找图表保持一致；严格双维的 52 组合另表，不用于覆盖监控。
    """
    if category == "laptop":
        colors = model.get("colors")
    else:
        dual = model.get("colors_dual_yes")
        colors = dual if model.get("has_dual_yes") and isinstance(dual, list) and dual else model.get("colors")
    return list(dict.fromkeys(str(c).strip() for c in (colors or []) if str(c).strip()))


def _category_visible_rows(category: str) -> list[dict]:
    """当前前台可见的非手机白底图：白底用途 + 已发布。"""
    conn = _db()
    try:
        rows = [dict(row) for row in conn.execute(
            "select * from image_assets where lower(category)=? "
            "and lower(coalesce(asset_kind,''))='white' "
            "and lower(coalesce(publish_state,''))='published'", (category,))]
    finally:
        conn.close()
    return rows


def _category_gallery_rows(category: str) -> tuple[list[dict], dict, dict]:
    """非手机覆盖只认已发布白底图中的 A 级图；B/X 只做质量提示。"""
    rows = _category_visible_rows(category)
    gallery: list[dict] = []
    quality = {"A": 0, "B": 0, "X": 0, "other": 0}
    excluded = {"category_records": len(rows), "not_A": 0, "missing_model_or_color": 0}
    for row in rows:
        level = str(row.get("quality_level") or "").strip().upper() or "other"
        quality[level] = quality.get(level, 0) + 1
        if level != "A":
            excluded["not_A"] += 1
            continue
        mid = str(row.get("model_id") or "").strip()
        color = _asset_color(row)
        if not mid or not color:
            excluded["missing_model_or_color"] += 1
            continue
        gallery.append({**row, "_model_id": mid, "_color_key": _key(color)})
    return gallery, quality, excluded


def _asset_color(row: dict) -> str:
    return str(row.get("standard_color") or row.get("gaia_color") or row.get("official_color") or "").strip()


def _image_entry(row: dict) -> dict:
    color = _asset_color(row)
    return {"id": row["id"], "color": color,
            "thumb_url": f"/api/v1/images/{row['id']}/file?w=160",
            "file_url": f"/api/v1/images/{row['id']}/file"}


def _category_model_items(category: str) -> tuple[list[dict], str, int]:
    """把 Gaia 型号池和图片按型号汇总；未关联 Gaia 的图片单独成行。"""
    pool = _category_pool(category)
    rows = _category_visible_rows(category)
    by_model: dict[str, dict] = {}
    by_dir: dict[str, dict] = {}
    for row in rows:
        image = _image_entry(row)
        mid = str(row.get("model_id") or "").strip()
        if mid:
            bucket = by_model.setdefault(mid, {
                "brand": _display_brand(row.get("display_brand") or row.get("brand_dir")),
                "model": str(row.get("model_name") or row.get("model_dir") or "").strip(),
                "images": [],
            })
            bucket["images"].append(image)
        else:
            name = str(row.get("model_dir") or "").strip()
            if not name:
                continue
            bucket = by_dir.setdefault(name, {
                "brand": _display_brand(row.get("display_brand") or row.get("brand_dir")),
                "model": name,
                "images": [],
            })
            bucket["images"].append(image)

    rule = CATEGORY_DISPLAY_RULES.get(category, {})
    min_year = rule.get("min_year")
    require_colors = rule.get("require_colors", False)

    items: list[dict] = []
    seen: set[str] = set()
    for model in pool.get("models", []):
        mid = str(model.get("model_id") or "").strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        colors = _effective_colors(model, category)
        if require_colors and not colors:
            continue
        if min_year:
            year = LAUNCH_YEAR_FIXES.get(mid, model.get("launch_year"))
            if isinstance(year, int) and year < min_year:
                continue
        images = by_model.get(mid, {}).get("images", [])
        present = {_key(image["color"]) for image in images if image["color"]}
        items.append({
            "model_id": mid,
            "model": str(model.get("model") or "").strip(),
            "brand": _display_brand(model.get("brand")),
            "category": category,
            "category_label": CATEGORY_LABELS[category],
            "colors": colors,
            "images": images,
            "missing_colors": [c for c in colors if _key(c) not in present],
            "model_params": [],
            "unlinked": False,
        })
    # 兜底行：图库里有图、但型号不在盖亚池里。
    # 笔记本按业务口径不出这种行（allow_unlinked=False）——不在池里就等于没有盖亚标准颜色，
    # 显示成「Gala 暂无标准颜色」只会制造 badcase。
    if rule.get("allow_unlinked", True):
        for mid, bucket in by_model.items():
            if mid in seen:
                continue
            items.append({
                "model_id": mid, "model": bucket["model"], "brand": bucket["brand"],
                "category": category, "category_label": CATEGORY_LABELS[category],
                "colors": [], "images": bucket["images"], "missing_colors": [],
                "model_params": [], "unlinked": False,
            })
        for name, bucket in by_dir.items():
            items.append({
                "model_id": "", "model": name, "brand": bucket["brand"],
                "category": category, "category_label": CATEGORY_LABELS[category],
                "colors": [], "images": bucket["images"], "missing_colors": [],
                "model_params": [], "unlinked": True, "option_id": f"dir:{name}",
            })
    items.sort(key=lambda item: (_key(item["brand"]), _key(item["model"]), item["model_id"]))
    return items, str(pool.get("generated_at") or ""), len(rows)


def _other_model_table(*, category: str, q: str, brand: str, model_id: str, color: str,
                       options: bool, offset: int, limit: int, rules=(), filters=None) -> dict:
    items, snapshot_at, image_total = _category_model_items(category)
    if options:
        return {"options": [{"model_id": item.get("option_id") or item["model_id"],
                             "brand": item["brand"], "model": item["model"],
                             "colors": item["colors"]} for item in items]}
    params_data = _category_params(category)
    params_models = params_data["models"]
    param_fields = params_data["fields"]
    for item in items:
        entry = params_models.get(item["model_id"]) if item["model_id"] else None
        item["model_params"] = _params_for_entry(entry)
    needle = _key(q)
    brand_key = _key(brand)
    color_key = _key(color)
    filtered = []
    for item in items:
        if brand_key and _key(item["brand"]) != brand_key:
            continue
        if model_id:
            if model_id.startswith("dir:"):
                if not item.get("unlinked") or item["model"] != model_id[4:]:
                    continue
            elif item["model_id"] != model_id:
                continue
        if color_key:
            owns = {_key(c) for c in item["colors"]} | {_key(image["color"]) for image in item["images"]}
            if color_key not in owns:
                continue
        if needle:
            # 逐字段匹配，避免「型号 + 型号 ID」拼起来产生跨字段误命中
            # （例如 WATCH FIT 3 曾命中 联想 Watch Fit + ID 32801）。
            fields = [item["brand"], item["model"], item["model_id"],
                      item["brand"] + item["model"],
                      *item["colors"], *(image["color"] for image in item["images"])]
            if not any(needle in _key(field) for field in fields if field):
                continue
        filtered.append(item)
    if filters:
        filtered = list(model_tags.evaluate_rows(filtered, rules, filters))
    page = filtered[offset:offset + limit]
    if rules and not filters:
        page = list(model_tags.evaluate_rows(page, rules, {}))
    return {"total": len(filtered), "items": page,
            "gaia_snapshot_at": snapshot_at, "gallery_mode": "live_read_only",
            "category": category, "category_label": CATEGORY_LABELS[category],
            "image_total": sum(len(item["images"]) for item in filtered),
            "category_image_total": image_total,
            "param_fields": param_fields,
            "params_snapshot_at": params_data["generated_at"],
            "model_params_status": params_data["status"],
            "model_params_available": params_data["status"] == "ok" and bool(param_fields)}
