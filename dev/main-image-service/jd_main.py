"""京东主图（笔记本）：模板版式编辑与主图生成。

- 只服务笔记本品类；模板是全局的，不绑定店铺。
- 接口挂在 main-image-api 的 ``/api/v1/main-images/jd/*`` 下，复用网关既有的
  ``/api/v1/main-images/{rest:path}`` 代理合同（GET/HEAD/POST），不需要改网关。
- 只在 main-image-data 的 main_images.db 里新建 ``jd_templates`` /
  ``jd_generated`` 两张表，生成图写在 main-image-data 下；不写 gallery.db，
  也不动抖音主图的模板、生成记录和图片。
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import threading
import time
import unicodedata
import uuid
import zipfile
from datetime import datetime
from io import BytesIO, StringIO
from pathlib import Path
from types import SimpleNamespace
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from starlette.background import BackgroundTask

import server as srv
from catalog import (is_black, load_catalog_sources, target_key,
                     _brand_display_name, _strip_brand_prefix)

router = APIRouter(prefix="/api/v1/main-images/jd")

JD_CATEGORY = "laptop"
SCHEMA_SQL = """
create table if not exists jd_templates(
  id integer primary key autoincrement,
  name text not null default '',
  image_path text not null default '',
  config_json text not null,
  revision integer not null default 1,
  active integer not null default 0,
  created_at text not null,
  updated_at text not null
);
create table if not exists jd_generated(
  model_key text primary key,
  model_name text not null default '',
  brand text not null default '',
  asset_id text not null default '',
  source_path text not null default '',
  template_id integer,
  template_revision integer not null default 0,
  output_path text not null default '',
  output_sha text not null default '',
  width integer,
  height integer,
  status text not null default 'ok',
  error text not null default '',
  generated_at text,
  updated_at text
);
"""

# ---------------------------------------------------------------------------
# 路径与数据库
# ---------------------------------------------------------------------------


def _open_db() -> sqlite3.Connection:
    conn = srv.db()
    conn.executescript(SCHEMA_SQL)
    return conn


def _jd_root() -> Path:
    return Path(srv.DATA_DIR) / "jd-main"


def _output_dir() -> Path:
    path = _jd_root() / "outputs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _template_dir() -> Path:
    path = Path(srv.TEMPLATE_DIR) / "jd"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _thumb_dir() -> Path:
    path = Path(srv.THUMB_DIR) / "jd"
    path.mkdir(parents=True, exist_ok=True)
    return path


# 业务方上传图片要求单张不超过 300KB；用 300,000 字节留出余量。
JD_OUTPUT_MAX_BYTES = 300_000
JD_OUTPUT_QUALITIES = tuple(range(95, 4, -5))


def _output_name(model_key: str) -> str:
    return hashlib.sha256(model_key.encode("utf-8")).hexdigest()[:24] + ".jpg"


def _output_file_type(path: Path) -> tuple[str, str]:
    suffix = path.suffix.lower()
    if suffix in (".jpg", ".jpeg"):
        return "image/jpeg", ".jpg"
    if suffix == ".webp":
        return "image/webp", ".webp"
    return "image/png", ".png"


def _write_output_jpeg(image, path: Path) -> int:
    """把生成的京东主图存成 JPEG，必要时逐档降质，保证不超过 300KB。"""
    from PIL import Image

    if image.mode in ("RGBA", "LA", "P"):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, "white")
        background.paste(rgba, mask=rgba.getchannel("A"))
        image = background
    else:
        image = image.convert("RGB")
    for quality in JD_OUTPUT_QUALITIES:
        buffer = BytesIO()
        image.save(buffer, "JPEG", quality=quality, optimize=True)
        data = buffer.getvalue()
        if len(data) <= JD_OUTPUT_MAX_BYTES:
            path.write_bytes(data)
            return len(data)
    # 极端图片（例如大量噪点）在最低常规质量下仍超限时继续降质；
    # 宁可质量再低一点，也要保证业务能够上传。
    for quality in (4, 3, 2, 1):
        buffer = BytesIO()
        image.save(buffer, "JPEG", quality=quality, optimize=True)
        data = buffer.getvalue()
        if len(data) <= JD_OUTPUT_MAX_BYTES:
            path.write_bytes(data)
            return len(data)
    raise RuntimeError("生成主图压缩后仍超过 300KB")


def _upload_file(path: Path) -> tuple[Path, str, str]:
    """返回可直接交给业务上传的文件（≤300KB）、媒体类型和扩展名。

    新生成的主图本身已是 ≤300KB 的 JPEG；历史 PNG 超过限制时按需转成
    JPEG 缓存再返回，不修改历史文件、也不写数据库。
    """
    media_type, ext = _output_file_type(path)
    try:
        within_limit = path.stat().st_size <= JD_OUTPUT_MAX_BYTES
    except OSError:
        within_limit = True
    if within_limit:
        return path, media_type, ext
    cache = _thumb_dir() / f"upload-{path.stem}-{int(path.stat().st_mtime)}.jpg"
    if not cache.is_file():
        from PIL import Image
        with Image.open(path) as image:
            _write_output_jpeg(image, cache)
    return cache, "image/jpeg", ".jpg"


def _unlink_generated_files(model_key: str, output_path: str) -> bool:
    """删除一张已生成主图的输出文件和缩略图缓存，返回是否删到了文件。"""
    removed = False
    if output_path:
        try:
            path = _output_dir() / output_path
            if path.is_file():
                path.unlink()
                removed = True
        except OSError:
            pass
    digest = hashlib.sha1(model_key.encode("utf-8")).hexdigest()[:10]
    try:
        for cached in _thumb_dir().glob(f"{digest}-*.jpg"):
            cached.unlink(missing_ok=True)
    except OSError:
        pass
    return removed


def prune_out_of_scope() -> dict:
    """清掉不在当前前端可见型号池里的 jd_generated 记录和输出文件。

    一次性治理用：把旧目录里生成的主图（型号/源图已不在前端可见范围）
    全部删除。返回删了哪些 key，方便留档。
    """
    items = jd_catalog()
    allowed_keys = {item["key"] for item in items}
    allowed_assets = {str(item["asset_id"]) for item in items}
    conn = _open_db()
    try:
        rows = conn.execute(
            "select model_key, asset_id, output_path from jd_generated").fetchall()
        doomed = [row for row in rows
                  if row["model_key"] not in allowed_keys
                  or str(row["asset_id"]) not in allowed_assets]
        for row in doomed:
            conn.execute("delete from jd_generated where model_key=?", (row["model_key"],))
        conn.commit()
    finally:
        conn.close()
    removed_files = 0
    for row in doomed:
        if _unlink_generated_files(row["model_key"], row["output_path"] or ""):
            removed_files += 1
    return {"removed": len(doomed), "removed_keys": [row["model_key"] for row in doomed],
            "removed_files": removed_files}


# ---------------------------------------------------------------------------
# 笔记本型号池：与「图片资产管理平台」前端可见的笔记本范围完全一致
# ---------------------------------------------------------------------------

_CATALOG_LOCK = threading.Lock()
_CATALOG: dict = {"at": 0.0, "items": [], "by_key": {}}
_CATALOG_TTL = 30.0

# 与 app/coverage_monitor.py CATEGORY_DISPLAY_RULES['laptop'] 相同的可见门槛：
# 在 Gaia 笔记本池里、有标准色、launch_year >= 2020（含两个错年份修正），
# 图片必须 published + A 级 + 无 disposition 软隐藏标记。前端看不到的一律不进池。
JD_LAPTOP_POOL_PATH = Path(os.environ.get(
    "MAIN_IMAGE_JD_LAPTOP_POOL",
    "/app/gaia_runtime/gaia_model_pool_laptop.json"))
JD_LAPTOP_MIN_YEAR = 2020
JD_LAPTOP_LAUNCH_YEAR_FIXES = {"3517": 2014, "6733": 2018}


def reset_catalog_cache() -> None:
    with _CATALOG_LOCK:
        _CATALOG.update(at=0.0, items=[], by_key={})


def _visible_laptop_model_ids() -> set[str]:
    """商品资产管理平台笔记本型号表当前可见的 model_id 集合。

    与 app/coverage_monitor.py 的 _category_model_items 同一套条件：
    Gaia 笔记本池内有 colors，且有上市年份时 >= 2020（LAUNCH_YEAR_FIXES 同步）。
    读不到池文件就报错：宁可不展示，也不能退回旧的全量目录。
    """
    path = Path(JD_LAPTOP_POOL_PATH)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(
            f"京东主图型号池不可用：读不到 Gaia 笔记本型号池 {path}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
        raise RuntimeError("京东主图型号池不可用：Gaia 笔记本型号池格式无效")
    valid: set[str] = set()
    for model in payload["models"]:
        mid = str(model.get("model_id") or "").strip()
        if not mid:
            continue
        colors = [str(c).strip() for c in (model.get("colors") or []) if str(c).strip()]
        if not colors:
            continue
        year = JD_LAPTOP_LAUNCH_YEAR_FIXES.get(mid, model.get("launch_year"))
        if isinstance(year, int) and year < JD_LAPTOP_MIN_YEAR:
            continue
        valid.add(mid)
    if not valid:
        raise RuntimeError("京东主图型号池不可用：Gaia 笔记本型号池为空")
    return valid


def _blocked_asset_ids() -> set[str]:
    """不在前端可见口径里的白底图：非 published、非 A 级、或带 disposition 软隐藏标记。"""
    conn = sqlite3.connect(f"file:{srv.REAL_DB}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "select id from image_assets where lower(category)='laptop' "
            "and lower(coalesce(asset_kind,''))='white' and ("
            " lower(coalesce(publish_state,'')) <> 'published' "
            " or coalesce(disposition,'') <> '' "
            " or upper(coalesce(quality_level,'')) <> 'A')"
        ).fetchall()
        return {str(row[0]) for row in rows}
    finally:
        conn.close()


def _build_catalog() -> list[dict]:
    valid_model_ids = _visible_laptop_model_ids()
    blocked = _blocked_asset_ids()
    grouped = load_catalog_sources(srv.REAL_DB)
    items: list[dict] = []
    seen: set[str] = set()
    for (category, group, model_part), assets in grouped.items():
        if category != JD_CATEGORY or not assets:
            continue
        if not str(model_part or "").strip():
            # 极少数白底图没有型号名 / model_dir，不能作为可生成的型号。
            continue
        # 只认前端「图片资产管理平台」笔记本列表可见的那批图：
        # Gaia 笔记本池内 + 有标准色 + 2020 后 + A 级 + published + 非软隐藏。
        assets = [a for a in assets
                  if str(a.model_id) in valid_model_ids
                  and a.quality == "A"
                  and str(a.asset_id) not in blocked]
        if not assets:
            continue
        best = sorted(assets, key=lambda a: (a.quality != "A", is_black(a.color),
                                               a.color or "", a.asset_id))[0]
        brand_label = _brand_display_name(best.brand, group)
        raw_name = str(best.model_name or model_part or "").strip()
        if not raw_name:
            continue
        short = _strip_brand_prefix(raw_name, brand_label).strip() or raw_name or model_part
        display = srv.display_model_name(SimpleNamespace(
            model_name=short, brand_label=brand_label, brand=group))
        key = target_key(group, model_part)
        if key in seen:
            key = f"{key}:{JD_CATEGORY}"
        seen.add(key)
        items.append({
            "key": key,
            "model_name": display,
            "brand": brand_label or group or "",
            "asset_id": str(best.asset_id),
            "quality": str(best.quality or ""),
            "color": str(best.color or ""),
            "source_path": str(best.local_path or ""),
        })
    items.sort(key=lambda item: (item["brand"], item["model_name"], item["key"]))
    return items


def jd_catalog() -> list[dict]:
    with _CATALOG_LOCK:
        fresh = bool(_CATALOG["items"]) and time.time() - _CATALOG["at"] < _CATALOG_TTL
    if not fresh:
        items = _build_catalog()
        with _CATALOG_LOCK:
            _CATALOG.update(at=time.time(), items=items,
                            by_key={item["key"]: item for item in items})
        return items
    with _CATALOG_LOCK:
        return _CATALOG["items"]


def jd_item(key: str) -> Optional[dict]:
    with _CATALOG_LOCK:
        item = _CATALOG["by_key"].get(key)
    if item is not None:
        return item
    jd_catalog()
    with _CATALOG_LOCK:
        return _CATALOG["by_key"].get(key)


# ---------------------------------------------------------------------------
# 模板
# ---------------------------------------------------------------------------


def _default_config() -> dict:
    return {
        "product_image": {
            "center_x": 540, "center_y": 560, "max_width": 600, "max_height": 520,
            "fit_mode": "contain", "auto_crop_square": False, "square_size": 0,
            "add_shadow": False,
        },
        "product_name": {
            "center_x": 540, "center_y": 130, "font_size": 56, "color": "#1a1a1a",
            "max_width": 900, "align": "center", "auto_shrink": True, "bold": True,
            "text": "", "origin": "center",
        },
    }


def _clamp_config(cfg: dict) -> dict:
    product = cfg.setdefault("product_image", {})
    text = cfg.setdefault("product_name", {})
    for section in (product, text):
        for key in ("center_x", "center_y"):
            if key in section:
                try:
                    section[key] = max(0, min(1080, int(float(section[key]))))
                except (TypeError, ValueError):
                    section.pop(key, None)
    for key in ("max_width", "max_height"):
        if key in product:
            try:
                product[key] = max(40, min(1080, int(float(product[key]))))
            except (TypeError, ValueError):
                product.pop(key, None)
    for key in ("font_size", "max_width"):
        if key in text:
            try:
                text[key] = max(10, min(1080, int(float(text[key]))))
            except (TypeError, ValueError):
                text.pop(key, None)
    if "text" in text:
        text["text"] = str(text["text"] or "")[:80]
    if "color" in text:
        text["color"] = str(text["color"] or "#1a1a1a")[:24]
    return cfg


def _template_payload(row: sqlite3.Row) -> dict:
    cfg = json.loads(row["config_json"] or "{}")
    return {
        "id": row["id"], "name": row["name"], "revision": row["revision"],
        "version": row["revision"], "active": bool(row["active"]),
        "image_url": (f"/api/v1/main-images/jd/templates/{row['id']}/image"
                      if row["image_path"] else ""),
        "config": cfg, "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


def _require_template(conn: sqlite3.Connection, template_id: int) -> sqlite3.Row:
    row = conn.execute("select * from jd_templates where id=?", (template_id,)).fetchone()
    if not row:
        raise HTTPException(404, "模板不存在")
    return row


def _active_template(conn: sqlite3.Connection):
    return conn.execute(
        "select * from jd_templates where active=1 order by id desc limit 1").fetchone()


# ---------------------------------------------------------------------------
# 生成状态
# ---------------------------------------------------------------------------


def _row_status(row, active) -> str:
    if row is None:
        return "missing"
    if row["status"] == "failed":
        return "failed"
    if not row["output_path"] or not (_output_dir() / row["output_path"]).is_file():
        return "missing_file"
    if active is not None and (row["template_id"] != active["id"]
                               or row["template_revision"] != active["revision"]):
        return "stale"
    return "ok"


def _status_bucket(status: str) -> str:
    if status in ("ok", "stale", "failed"):
        return status
    return "missing"


def _output_urls(key: str) -> dict:
    encoded = quote(key, safe="")
    return {
        "output_url": f"/api/v1/main-images/jd/output?model_key={encoded}",
        "output_thumb_url": f"/api/v1/main-images/jd/output-thumb?model_key={encoded}&size=360",
        "download_url": f"/api/v1/main-images/jd/output?model_key={encoded}&download=1",
    }


def _item_payload(item: dict, row, active) -> dict:
    status = _row_status(row, active)
    payload = dict(item)
    payload.update({
        "status": status,
        "generated": status in ("ok", "stale"),
        "generated_at": row["generated_at"] if row else None,
        "template_id": row["template_id"] if row else None,
        "template_revision": row["template_revision"] if row else None,
        "error": row["error"] if row else "",
        "source_thumb_url": f"/api/v1/images/{quote(item['asset_id'], safe='')}/file?w=360",
    })
    if status in ("ok", "stale"):
        payload.update(_output_urls(item["key"]))
    return payload


def _compose_for_item(item: dict, cfg: dict, template_image_path: str = ""):
    tcfg = json.loads(json.dumps(cfg))
    tcfg["template_path"] = template_image_path
    product, _stats = srv.cutout_product(Path(srv.REAL_V03) / item["source_path"])
    text = str((tcfg.get("product_name") or {}).get("text") or "").strip() or item["model_name"]
    return srv.compose("jd", product, text, {
        "global": {"font_path": srv.FONT_PATH, "bg_mode": "white",
                   "prefer_ai_remove_bg": False},
        "templates": {"jd": tcfg},
    })


def _generation_response(row) -> dict:
    result = {
        "model_key": row["model_key"], "status": row["status"],
        "error": row["error"], "generated_at": row["generated_at"],
        "template_id": row["template_id"], "template_revision": row["template_revision"],
    }
    if row["status"] != "failed":
        result.update(_output_urls(row["model_key"]))
        result["output_url"] += f"&t={int(time.time())}"
    return result


# ---------------------------------------------------------------------------
# 接口：型号列表
# ---------------------------------------------------------------------------


@router.get("/models")
def jd_models(q: str = "", brand: str = "", status: str = "", generated: int = 0,
              limit: int = Query(60, ge=1, le=5000),
              offset: int = Query(0, ge=0)):
    conn = _open_db()
    try:
        active = _active_template(conn)
        generated_rows = {row["model_key"]: row
                          for row in conn.execute("select * from jd_generated")}
    finally:
        conn.close()

    items = jd_catalog()
    stats = {"total": 0, "ok": 0, "missing": 0, "stale": 0, "failed": 0}
    brand_counts: dict[str, int] = {}
    rows = []
    for item in items:
        row = generated_rows.get(item["key"])
        st = _row_status(row, active)
        stats["total"] += 1
        stats[_status_bucket(st)] += 1
        brand_counts[item["brand"]] = brand_counts.get(item["brand"], 0) + 1
        rows.append((item, row, st))

    if generated:
        rows = [r for r in rows if r[2] in ("ok", "stale")]

    if status:
        wanted = "missing" if status in ("missing", "missing_file") else status
        rows = [r for r in rows if _status_bucket(r[2]) == wanted]

    if brand:
        rows = [r for r in rows if r[0]["brand"] == brand]

    needle = (q or "").strip().casefold()
    if needle:
        rows = [r for r in rows
                if needle in r[0]["model_name"].casefold()
                or needle in r[0]["brand"].casefold()]

    total = len(rows)
    page = rows[offset:offset + limit]
    return {
        "total": total, "limit": limit, "offset": offset,
        "items": [_item_payload(item, row, active) for item, row, _st in page],
        "stats": stats,
        "brands": [{"brand": name, "count": count}
                   for name, count in sorted(brand_counts.items(),
                                             key=lambda kv: (-kv[1], kv[0]))],
        "active_template": _template_payload(active) if active else None,
    }


# ---------------------------------------------------------------------------
# 接口：模板
# ---------------------------------------------------------------------------


@router.get("/templates")
def jd_templates():
    conn = _open_db()
    try:
        rows = conn.execute(
            "select * from jd_templates order by active desc, id desc").fetchall()
    finally:
        conn.close()
    return {"items": [_template_payload(row) for row in rows],
            "active_id": next((row["id"] for row in rows if row["active"]), None)}


@router.post("/templates")
async def jd_create_template(name: str = Form(""), file: Optional[UploadFile] = File(None)):
    name = (name or "").strip()[:60] or "京东笔记本模板"
    image_path = ""
    if file is not None and getattr(file, "filename", ""):
        content = await file.read()
        if len(content) > 5 * 1024 * 1024:
            raise HTTPException(413, "模板图不能超过 5MB")
        temp = _template_dir() / f".upload-{uuid.uuid4().hex}"
        temp.write_bytes(content)
        try:
            try:
                canvas = srv.normalize_template_image(temp)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            except Exception as exc:
                raise HTTPException(422, "模板图无法解码") from exc
            target = _template_dir() / f"{uuid.uuid4().hex}.png"
            canvas.save(target, "PNG", optimize=True)
            image_path = str(target)
        finally:
            temp.unlink(missing_ok=True)

    cfg = _default_config()
    if not image_path:
        cfg["background_mode"] = "white"
    now = srv.now()
    conn = _open_db()
    try:
        conn.execute("update jd_templates set active=0, updated_at=?", (now,))
        cur = conn.execute(
            """insert into jd_templates (name, image_path, config_json, revision,
               active, created_at, updated_at) values (?,?,?,?,?,?,?)""",
            (name, image_path, json.dumps(cfg, ensure_ascii=False), 1, 1, now, now))
        conn.commit()
        row = conn.execute("select * from jd_templates where id=?", (cur.lastrowid,)).fetchone()
    finally:
        conn.close()
    return _template_payload(row)


@router.post("/templates/{template_id}/config")
async def jd_update_template_config(template_id: int, request: Request):
    payload = await request.json()
    product = payload.get("product_image") or {}
    text = payload.get("product_name") or {}
    conn = _open_db()
    try:
        row = _require_template(conn, template_id)
        cfg = json.loads(row["config_json"])
        cfg["product_image"] = {**cfg.get("product_image", {}), **product}
        cfg["product_name"] = {**cfg.get("product_name", {}), **text}
        cfg = _clamp_config(cfg)
        changed = json.dumps(cfg, ensure_ascii=False, sort_keys=True) != json.dumps(
            json.loads(row["config_json"]), ensure_ascii=False, sort_keys=True)
        revision_sql = "revision=revision+1" if changed else "revision=revision"
        now = srv.now()
        conn.execute(
            f"""update jd_templates set config_json=?, {revision_sql}, active=1,
                updated_at=? where id=?""",
            (json.dumps(cfg, ensure_ascii=False), now, template_id))
        conn.execute("update jd_templates set active=0, updated_at=? where id<>?",
                     (now, template_id))
        conn.commit()
        new = conn.execute("select * from jd_templates where id=?", (template_id,)).fetchone()
    finally:
        conn.close()
    return _template_payload(new)


@router.post("/templates/{template_id}/activate")
def jd_activate_template(template_id: int):
    conn = _open_db()
    try:
        _require_template(conn, template_id)
        now = srv.now()
        conn.execute("update jd_templates set active=0, updated_at=? where id<>?",
                     (now, template_id))
        conn.execute("update jd_templates set active=1, updated_at=? where id=?",
                     (now, template_id))
        conn.commit()
        rows = conn.execute(
            "select * from jd_templates order by active desc, id desc").fetchall()
    finally:
        conn.close()
    return {"items": [_template_payload(row) for row in rows], "active_id": template_id}


@router.post("/templates/{template_id}/delete")
def jd_delete_template(template_id: int):
    conn = _open_db()
    try:
        row = _require_template(conn, template_id)
        conn.execute("delete from jd_templates where id=?", (template_id,))
        if row["active"]:
            latest = conn.execute(
                "select * from jd_templates order by id desc limit 1").fetchone()
            if latest:
                conn.execute("update jd_templates set active=1 where id=?", (latest["id"],))
        conn.commit()
        rows = conn.execute(
            "select * from jd_templates order by active desc, id desc").fetchall()
    finally:
        conn.close()
    image_path = str(row["image_path"] or "")
    if image_path:
        try:
            Path(image_path).unlink(missing_ok=True)
        except OSError:
            pass
    return {"items": [_template_payload(r) for r in rows],
            "active_id": next((r["id"] for r in rows if r["active"]), None)}


@router.get("/templates/{template_id}/image")
def jd_template_image(template_id: int):
    conn = _open_db()
    try:
        row = _require_template(conn, template_id)
    finally:
        conn.close()
    if not row["image_path"]:
        raise HTTPException(404, "该模板没有背景图")
    path = Path(row["image_path"])
    if not path.is_file():
        raise HTTPException(404, "模板背景图不存在")
    return FileResponse(path, media_type="image/png",
                        headers={"Cache-Control": "private, no-cache"})


@router.post("/templates/{template_id}/rename")
async def jd_rename_template(template_id: int, request: Request):
    """改模板名称；不动版式，所以不涨 revision，不会把已生成主图标成待更新。"""
    payload = await request.json()
    name = str(payload.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "模板名称不能为空")
    if len(name) > 60:
        raise HTTPException(400, "模板名称不能超过 60 个字")
    conn = _open_db()
    try:
        row = _require_template(conn, template_id)
        if name != row["name"]:
            conn.execute("update jd_templates set name=?, updated_at=? where id=?",
                         (name, srv.now(), template_id))
            conn.commit()
            row = conn.execute("select * from jd_templates where id=?", (template_id,)).fetchone()
    finally:
        conn.close()
    return _template_payload(row)


JD_PREVIEW_MODEL_KEY = "apple:macbookair24年13寸"


def _preview_sample_item():
    """模板卡片缩略图用的示例型号；找不到固定示例就退回型号池第一个。"""
    item = jd_item(JD_PREVIEW_MODEL_KEY)
    if item is not None:
        return item
    items = jd_catalog()
    return items[0] if items else None


@router.get("/templates/{template_id}/preview-image")
def jd_template_preview_image(template_id: int):
    """模板卡片的缩略图 = 用固定笔记本示例型号实际套一遍该模板的效果。"""
    conn = _open_db()
    try:
        row = _require_template(conn, template_id)
    finally:
        conn.close()
    item = _preview_sample_item()
    if not item:
        raise HTTPException(409, "没有可用于预览的笔记本型号")
    cfg = json.loads(row["config_json"])
    image = _compose_for_item(item, cfg, row["image_path"] or "")
    from PIL import Image
    if image.mode == "RGBA":
        background = Image.new("RGB", image.size, "white")
        background.paste(image, mask=image.getchannel("A"))
        image = background
    else:
        image = image.convert("RGB")
    image.thumbnail((480, 480), Image.Resampling.LANCZOS)
    buffer = BytesIO()
    image.save(buffer, "JPEG", quality=88)
    return Response(buffer.getvalue(), media_type="image/jpeg",
                    headers={"Cache-Control": "private, no-cache"})


# ---------------------------------------------------------------------------
# 接口：商品图 / 预览 / 生成 / 下载
# ---------------------------------------------------------------------------


@router.get("/product-cutout")
def jd_product_cutout(model_key: str = Query(...)):
    item = jd_item(model_key)
    if not item:
        raise HTTPException(404, "型号不存在")
    path = Path(srv.REAL_V03) / item["source_path"]
    if not path.is_file():
        raise HTTPException(404, "商品图文件不存在")
    try:
        product, _stats = srv.cutout_product(path)
    except Exception as exc:  # noqa: BLE001 - surface the reason to the editor
        raise HTTPException(422, f"商品图抠图失败：{exc}") from exc
    buffer = BytesIO()
    product.save(buffer, "PNG")
    return Response(buffer.getvalue(), media_type="image/png",
                    headers={"Cache-Control": "private, no-cache"})


@router.post("/preview-config")
async def jd_preview_config(request: Request):
    payload = await request.json()
    model_key = str(payload.get("model_key") or "")
    template_id = payload.get("template_id")
    incoming = payload.get("config") or {}
    item = jd_item(model_key)
    if not item:
        raise HTTPException(404, "型号不存在")
    conn = _open_db()
    try:
        if template_id:
            template = _require_template(conn, int(template_id))
        else:
            template = _active_template(conn)
    finally:
        conn.close()
    if not template:
        raise HTTPException(409, "还没有模板")
    cfg = json.loads(template["config_json"])
    for section in ("product_image", "product_name"):
        cfg[section] = {**cfg.get(section, {}), **(incoming.get(section) or {})}
    cfg = _clamp_config(cfg)
    image = _compose_for_item(item, cfg, template["image_path"] or "")
    buffer = BytesIO()
    image.save(buffer, "PNG")
    return Response(buffer.getvalue(), media_type="image/png",
                    headers={"Cache-Control": "private, no-cache"})


@router.post("/generate")
async def jd_generate(request: Request):
    payload = await request.json()
    model_key = str(payload.get("model_key") or "")
    template_id = payload.get("template_id")
    force = bool(payload.get("force"))
    item = jd_item(model_key)
    if not item:
        raise HTTPException(404, "型号不存在")

    conn = _open_db()
    try:
        if template_id:
            template = _require_template(conn, int(template_id))
        else:
            template = _active_template(conn)
        if not template:
            raise HTTPException(409, "还没有模板，请先在「模板管理」里新建模板")
        cfg = json.loads(template["config_json"])
        prev = conn.execute(
            "select * from jd_generated where model_key=?", (model_key,)).fetchone()
        if (not force and prev is not None and prev["status"] == "ok"
                and prev["template_id"] == template["id"]
                and prev["template_revision"] == template["revision"]
                and prev["output_path"]
                and (_output_dir() / prev["output_path"]).is_file()):
            return {**_generation_response(prev), "skipped": True}
    finally:
        conn.close()

    output_dir = _output_dir()
    out_name = _output_name(model_key)
    out_path = output_dir / out_name
    now = srv.now()
    try:
        image = _compose_for_item(item, cfg, template["image_path"] or "")
        staging = out_path.with_name(out_path.name + f".{uuid.uuid4().hex}.tmp")
        try:
            _write_output_jpeg(image, staging)
            os.replace(staging, out_path)
        finally:
            staging.unlink(missing_ok=True)
        previous_output = prev["output_path"] if prev is not None else ""
        if previous_output and previous_output != out_name:
            try:
                (_output_dir() / previous_output).unlink(missing_ok=True)
            except OSError:
                pass
        digest = srv.sha256(out_path)
        width, height = image.size
        status, error = "ok", ""
    except Exception as exc:  # noqa: BLE001 - record and return to the page
        status, error = "failed", str(exc)[:500]
        digest = ""
        width = height = None

    conn = _open_db()
    try:
        prev = conn.execute(
            "select * from jd_generated where model_key=?", (model_key,)).fetchone()
        previous_ok = (prev is not None and prev["status"] != "failed"
                       and prev["output_path"]
                       and (output_dir / prev["output_path"]).is_file())
        if status == "failed" and previous_ok:
            # 生成失败时不破坏上一张可用主图。
            return {**_generation_response(prev), "status": "failed", "error": error}
        if status == "failed":
            conn.execute(
                """insert into jd_generated (model_key, model_name, brand, asset_id,
                   source_path, template_id, template_revision, output_path, output_sha,
                   width, height, status, error, generated_at, updated_at)
                   values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   on conflict(model_key) do update set
                     model_name=excluded.model_name, brand=excluded.brand,
                     asset_id=excluded.asset_id, source_path=excluded.source_path,
                     template_id=excluded.template_id,
                     template_revision=excluded.template_revision,
                     status=excluded.status, error=excluded.error,
                     updated_at=excluded.updated_at""",
                (model_key, item["model_name"], item["brand"], item["asset_id"],
                 item["source_path"], template["id"], template["revision"], "", "",
                 None, None, "failed", error, None, now))
        else:
            conn.execute(
                """insert into jd_generated (model_key, model_name, brand, asset_id,
                   source_path, template_id, template_revision, output_path, output_sha,
                   width, height, status, error, generated_at, updated_at)
                   values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   on conflict(model_key) do update set
                     model_name=excluded.model_name, brand=excluded.brand,
                     asset_id=excluded.asset_id, source_path=excluded.source_path,
                     template_id=excluded.template_id,
                     template_revision=excluded.template_revision,
                     output_path=excluded.output_path, output_sha=excluded.output_sha,
                     width=excluded.width, height=excluded.height, status=excluded.status,
                     error=excluded.error, generated_at=excluded.generated_at,
                     updated_at=excluded.updated_at""",
                (model_key, item["model_name"], item["brand"], item["asset_id"],
                 item["source_path"], template["id"], template["revision"], out_name,
                 digest, width, height, "ok", "", now, now))
        conn.commit()
        row = conn.execute(
            "select * from jd_generated where model_key=?", (model_key,)).fetchone()
    finally:
        conn.close()
    return _generation_response(row)


@router.get("/output")
def jd_output(model_key: str = Query(...), download: int = 0):
    conn = _open_db()
    try:
        row = conn.execute(
            "select * from jd_generated where model_key=?", (model_key,)).fetchone()
    finally:
        conn.close()
    if not row or not row["output_path"]:
        raise HTTPException(404, "还没有生成主图")
    path = _output_dir() / row["output_path"]
    if not path.is_file():
        raise HTTPException(404, "生成文件不存在")
    served, media_type, ext = _upload_file(path)
    if download:
        item = jd_item(model_key) or {}
        name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_",
                      item.get("model_name") or model_key).strip() or "京东主图"
        return FileResponse(served, media_type=media_type, filename=f"{name}{ext}")
    return FileResponse(served, media_type=media_type,
                        headers={"Cache-Control": "private, no-cache"})


@router.get("/output-thumb")
def jd_output_thumb(model_key: str = Query(...), size: int = Query(360, ge=80, le=800)):
    conn = _open_db()
    try:
        row = conn.execute(
            "select * from jd_generated where model_key=?", (model_key,)).fetchone()
    finally:
        conn.close()
    if not row or not row["output_path"]:
        raise HTTPException(404, "还没有生成主图")
    path = _output_dir() / row["output_path"]
    if not path.is_file():
        raise HTTPException(404, "生成文件不存在")
    digest = hashlib.sha1(model_key.encode("utf-8")).hexdigest()[:10]
    stamp = int(path.stat().st_mtime)
    cache = _thumb_dir() / f"{digest}-{size}-{stamp}.jpg"
    if not cache.is_file():
        from PIL import Image
        with Image.open(path) as image:
            image = image.convert("RGBA")
            background = Image.new("RGB", image.size, "white")
            background.paste(image, mask=image.getchannel("A"))
            background.thumbnail((size, size), Image.Resampling.LANCZOS)
            background.save(cache, "JPEG", quality=85, optimize=True)
    return FileResponse(cache, media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400"})


@router.post("/output/delete")
async def jd_delete_output(request: Request):
    """删除一张已生成的京东主图（badcase 处理）：删生成记录 + 输出文件 + 缩略图缓存。

    只动 jd_generated 和 jd-main 的输出文件，不碰白底源图、模板和 gallery.db。
    删除后该型号回到未生成状态，可以重新生成。
    """
    payload = await request.json()
    model_key = str(payload.get("model_key") or "")
    if not model_key:
        raise HTTPException(400, "缺少型号")
    conn = _open_db()
    try:
        row = conn.execute("select * from jd_generated where model_key=?",
                           (model_key,)).fetchone()
        if not row:
            raise HTTPException(404, "这条主图不存在或已经删除")
        conn.execute("delete from jd_generated where model_key=?", (model_key,))
        conn.commit()
    finally:
        conn.close()
    file_removed = _unlink_generated_files(model_key, row["output_path"] or "")
    return {"ok": True, "model_key": model_key, "deleted": True,
            "file_removed": file_removed}


@router.post("/download-selected")
async def jd_download_selected(request: Request):
    payload = await request.json()
    keys = list(dict.fromkeys(
        str(value) for value in (payload.get("model_keys") or []) if str(value)))
    if not keys:
        raise HTTPException(400, "请先选择要下载的主图")
    if len(keys) > 200:
        raise HTTPException(400, f"单次最多下载 200 张，当前选中 {len(keys)} 张")
    conn = _open_db()
    try:
        rows = {row["model_key"]: row for row in conn.execute("select * from jd_generated")}
    finally:
        conn.close()
    selected = []
    for key in keys:
        row = rows.get(key)
        if not row or row["status"] == "failed" or not row["output_path"]:
            continue
        path = _output_dir() / row["output_path"]
        if not path.is_file():
            continue
        item = jd_item(key) or {}
        served, _media_type, ext = _upload_file(path)
        selected.append((item.get("model_name") or key, served, ext))
    if not selected:
        raise HTTPException(404, "选中的型号没有可下载的主图")
    total_bytes = sum(path.stat().st_size for _, path, _ext in selected)
    if total_bytes > 500 * 1024 * 1024:
        raise HTTPException(413, "选中图片太大，超过单次下载限制")

    temp = tempfile.NamedTemporaryFile(prefix="jd-main-", suffix=".zip", delete=False)
    temp.close()
    try:
        used = set()
        with zipfile.ZipFile(temp.name, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, path, ext in selected:
                stem = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", name).strip() or "主图"
                filename = f"{stem}{ext}"
                counter = 2
                while filename in used:
                    filename = f"{stem}_{counter}{ext}"
                    counter += 1
                used.add(filename)
                archive.write(path, filename)
    except Exception:
        try:
            os.unlink(temp.name)
        except OSError:
            pass
        raise
    zip_name = f"京东主图_{datetime.now(srv.TZ).strftime('%Y%m%d_%H%M')}.zip"
    return FileResponse(temp.name, media_type="application/zip", filename=zip_name,
                        background=BackgroundTask(
                            lambda: os.path.exists(temp.name) and os.unlink(temp.name)))

# ---------------------------------------------------------------------------
# 型号表格导入：读取上传的 xlsx/csv，按 品牌 + 系列 + 型号 匹配当前京东主图型号池
# ---------------------------------------------------------------------------

_SHEET_MAX_BYTES = 10 * 1024 * 1024
_SHEET_MAX_ROWS = 5000
_SHEET_MAX_MATCHES = 30
_SHEET_MODEL_HEADERS = {"型号", "型号名称", "型号名", "机型", "机型名称", "产品型号", "商品型号", "model", "modelname"}
_SHEET_BRAND_HEADERS = {"品牌", "品牌名称", "brand"}
_SHEET_SERIES_HEADERS = {"系列", "系列名称", "产品系列", "series"}


def _sheet_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _sheet_header_key(value) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).strip().casefold()
    return re.sub(r"[\s\n\r\t:：()（）\[\]【】]+", "", text)


def _sheet_header_kind(value) -> str:
    key = _sheet_header_key(value)
    if not key:
        return ""
    if key in _SHEET_MODEL_HEADERS:
        return "model"
    if key in _SHEET_BRAND_HEADERS:
        return "brand"
    if key in _SHEET_SERIES_HEADERS:
        return "series"
    return ""


def _parse_sheet_grid(grid, sheet_name: str = "") -> list[dict]:
    """从二维表里识别型号行：支持重复表头、空行、品牌/系列向下填充。"""
    imported: list[dict] = []
    header = None
    last_brand = ""
    last_series = ""
    for row_no, values in enumerate(grid, start=1):
        cells = [_sheet_text(value) for value in values]
        colmap: dict[str, int] = {}
        for index, value in enumerate(cells):
            kind = _sheet_header_kind(value)
            if kind and kind not in colmap:
                colmap[kind] = index
        if "model" in colmap:
            # 每段新表头都重新开始；表格里常见的“多段重复表头”就是这样处理。
            header = colmap
            last_brand = ""
            last_series = ""
            continue
        if header is None:
            continue
        model_col = header["model"]
        if model_col >= len(cells):
            continue
        model = cells[model_col].strip()
        if not model or _sheet_header_kind(model) == "model":
            continue
        brand = ""
        series = ""
        if "brand" in header and header["brand"] < len(cells):
            brand = cells[header["brand"]].strip()
        if "series" in header and header["series"] < len(cells):
            series = cells[header["series"]].strip()
        if brand:
            last_brand = brand
        if series:
            last_series = series
        imported.append({
            "sheet": sheet_name,
            "row": row_no,
            "brand": last_brand,
            "series": last_series,
            "model": model,
        })
        if len(imported) > _SHEET_MAX_ROWS:
            raise HTTPException(422, f"型号行超过 {_SHEET_MAX_ROWS} 行，请拆小一点再传")
    return imported


def _decode_sheet_text(content: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16", "gb18030"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="replace")


def _read_sheet_grids(content: bytes):
    """把上传内容转成 [(sheet_name, rows)]；xlsx 用 openpyxl，其余按 CSV。"""
    if content[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise HTTPException(422, "不支持旧版 .xls，请另存为 .xlsx 或 .csv 后再传")
    if content[:4] == b"PK\x03\x04":
        from openpyxl import load_workbook
        try:
            workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
        except Exception as exc:
            raise HTTPException(422, "Excel 文件无法读取，请确认是有效的 .xlsx") from exc
        try:
            grids = []
            for worksheet in workbook.worksheets:
                if getattr(worksheet, "sheet_state", "visible") != "visible":
                    continue
                rows = [[_sheet_text(cell) for cell in row]
                        for row in worksheet.iter_rows(values_only=True)]
                grids.append((str(worksheet.title or "Sheet"), rows))
            if not grids:
                raise HTTPException(422, "Excel 里没有可读的工作表")
            return grids
        finally:
            workbook.close()
    text = _decode_sheet_text(content)
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",\t;|")
    except csv.Error:
        dialect = csv.excel
    rows = [list(row) for row in csv.reader(StringIO(text), dialect)]
    return [("csv", rows)]


def _sheet_norm(value) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return re.sub(r"[\s\-_·・/\\()（）\[\]【】,，.。:：;；'\"“”‘’&]+", "", text)


def _sheet_brand_key(value) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).strip().casefold()
    text = re.sub(r"[（(][^（）()]*[）)]", "", text).strip()
    text = re.sub(r"[\s_\-·・]+", "", text)
    if text in {"苹果", "apple"}:
        return "apple"
    return text


def _sheet_model_forms(brand: str, series: str, model: str) -> set[str]:
    """从 品牌/系列/型号 造出用于匹配的候选文本（忽略空格标点、小写）。"""
    m = _sheet_norm(model)
    if not m:
        return set()
    forms = {m}
    s = _sheet_norm(series)
    b = _sheet_norm(brand)
    s_short = re.sub(r"(系列|系)$", "", s)
    for prefix in (s, s_short, b, b + s, b + s_short):
        if prefix:
            forms.add(prefix + m)
    if _sheet_brand_key(brand) == "apple":
        forms.add("macbook" + m)  # 表里写“Air 25年 13寸”，池里叫“MacBook Air 25年 13寸”
    return {form for form in forms if len(form) >= 2}


def _match_sheet_row(row: dict, catalog: list[dict]) -> list[dict]:
    brand = _sheet_brand_key(row.get("brand"))
    pool = catalog
    if brand:
        pool = [item for item in catalog if _sheet_brand_key(item.get("brand")) == brand]
    if not pool:
        return []
    forms = _sheet_model_forms(row.get("brand") or "", row.get("series") or "",
                               row.get("model") or "")
    if not forms:
        return []
    exact = []
    partial = []
    for item in pool:
        name = _sheet_norm(item.get("model_name"))
        if not name:
            continue
        if name in forms:
            exact.append(item)
        elif any(form in name for form in forms):
            partial.append(item)
    found = list(exact) + [item for item in partial if item not in exact]
    found.sort(key=lambda item: (item.get("model_name") or "", item.get("key") or ""))
    return found


@router.post("/sheet-import/preview")
async def jd_sheet_import_preview(file: UploadFile = File(...)):
    """上传型号表格正文，返回逐行匹配结果；不写库、不自动生成。"""
    content = await file.read()
    if not content:
        raise HTTPException(400, "上传的文件是空的")
    if len(content) > _SHEET_MAX_BYTES:
        raise HTTPException(413, "表格文件不能超过 10MB")
    try:
        grids = _read_sheet_grids(content)
        parsed: list[dict] = []
        for sheet_name, grid in grids:
            parsed.extend(_parse_sheet_grid(grid, sheet_name))
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(422, f"表格解析失败：{exc}") from exc
    if not parsed:
        raise HTTPException(422, "没有读到型号行；请确认表格里有一列的列名是「型号」")
    if len(parsed) > _SHEET_MAX_ROWS:
        raise HTTPException(422, f"型号行超过 {_SHEET_MAX_ROWS} 行，请拆小一点再传")

    catalog = jd_catalog()
    rows = []
    for item in parsed:
        matches = _match_sheet_row(item, catalog)
        if len(matches) == 1:
            status = "matched"
        elif matches:
            status = "ambiguous"
        else:
            status = "unmatched"
        rows.append({
            **item,
            "status": status,
            "candidate_count": len(matches),
            "matches": [{"key": match["key"], "model_name": match["model_name"],
                         "brand": match["brand"]} for match in matches[:_SHEET_MAX_MATCHES]],
            "matches_truncated": len(matches) > _SHEET_MAX_MATCHES,
        })

    unique_keys = {(_sheet_norm(row.get("brand")), _sheet_norm(row.get("series")),
                    _sheet_norm(row.get("model"))) for row in rows}
    good_keys = {row["matches"][0]["key"] for row in rows if row["status"] == "matched"}
    summary = {
        "total_rows": len(rows),
        "unique_models": len(unique_keys),
        "duplicate_rows": len(rows) - len(unique_keys),
        "matched": sum(1 for row in rows if row["status"] == "matched"),
        "ambiguous": sum(1 for row in rows if row["status"] == "ambiguous"),
        "unmatched": sum(1 for row in rows if row["status"] == "unmatched"),
        "matched_keys": len(good_keys),
        "pool_total": len(catalog),
    }
    return {
        "file_name": file.filename or "",
        "sheets": [name for name, _grid in grids],
        "rows": rows,
        "summary": summary,
    }
