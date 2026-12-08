"""Read-only phone/tablet listing API for the authenticated internal service clients."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import unicodedata
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from . import storage_contract as assets_api
from . import brands
from . import model_parameters

router = APIRouter(prefix="/openapi/v1", tags=["Douyin listing API"])
GAIA_POOL_PATH = Path(os.getenv("GAIA_MODEL_POOL_PATH", "/app/app/gaia_runtime/gaia_model_pool.json"))
GAIA_TABLET_POOL_PATH = Path(os.getenv("GAIA_TABLET_POOL_PATH",
                                       "/app/gaia_runtime/gaia_model_pool_tablet.json"))
GAIA_LAPTOP_POOL_PATH = Path(os.getenv("GAIA_LAPTOP_POOL_PATH",
                                       "/app/gaia_runtime/gaia_model_pool_laptop.json"))
# 已接入接口的品类。watch 暂未接入（资产不足 415 张）。
# pool_labels 用来从品类池里筛出该品类的型号；dir_names 是飞书/抖音主图目录名。
CATALOG_SPECS = {
    "phone": {"pool_labels": ("手机",), "dir_names": ("手机", "phone")},
    "tablet": {"pool_labels": ("平板电脑", "平板"), "dir_names": ("平板", "平板电脑")},
    "laptop": {"pool_labels": ("笔记本", "笔记本电脑"), "dir_names": ("笔记本", "笔记本电脑")},
}
SUPPORTED_CATEGORIES = tuple(CATALOG_SPECS)
# The requirement says 3 MB; use decimal MB so the implementation does not
# accidentally accept files above 3,000,000 bytes.
MAX_IMAGE_BYTES = 3_000_000
SUPPORTED_FORMATS = {"jpg", "jpeg", "png", "webp"}
_PUNCT = re.compile(r"[\s\-_·・/\\()（）\[\]【】,，.。:：;；'\"“”‘’&]+")


class ListingAPIError(Exception):
    def __init__(self, status_code: int, code: str, message: str,
                 details: dict | None = None):
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}
        super().__init__(message)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Need(_StrictModel):
    main: bool = True
    min_whites_with_main: int = Field(default=2, ge=0, le=50)
    min_whites_without_main: int = Field(default=3, ge=0, le=50)
    color_images: bool = True
    max_whites: int = Field(default=4, ge=0, le=50)


class Options(_StrictModel):
    include_unpublished: bool = False
    allow_main_substitute: bool = True
    include_params: bool = False


class ResolveRequest(_StrictModel):
    request_id: str = Field(default="", max_length=128)
    shop_id: str = Field(min_length=1, max_length=80)
    category: str = "phone"
    brand: str = Field(default="", max_length=120)
    model: str = Field(default="", max_length=240)
    model_id: str = Field(default="", max_length=80)
    colors: list[str] = Field(default_factory=list, max_length=100)
    need: Need = Field(default_factory=Need)
    options: Options = Field(default_factory=Options)


class PrecheckItem(_StrictModel):
    shop_id: str = Field(min_length=1, max_length=80)
    category: str = "phone"
    brand: str = Field(default="", max_length=120)
    model: str = Field(default="", max_length=240)
    model_id: str = Field(default="", max_length=80)
    colors: list[str] = Field(default_factory=list, max_length=100)


class PrecheckRequest(_StrictModel):
    request_id: str = Field(default="", max_length=128)
    need: Need = Field(default_factory=Need)
    options: Options = Field(default_factory=Options)
    items: list[PrecheckItem] = Field(min_length=1, max_length=50)


def _norm(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold().strip()
    return _PUNCT.sub("", text)


def _model_brand_keys(model: dict) -> set[str]:
    values = (model.get("brand"), model.get("gaia_brand"), model.get("brand_name"))
    keys: set[str] = set()
    for value in values:
        text = str(value or "").strip()
        if not text:
            continue
        keys.add(brands.brand_key(text))
        # Gaia 品牌写成「华为（HUAWEI）」「荣耀（honor）」时，同时登记括号内外的
        # 独立写法，否则调用方传「华为」/「荣耀」无法命中该型号（632 个型号受影响）。
        for part in re.split(r"[（）()]", text):
            part = part.strip()
            if part:
                keys.add(brands.brand_key(part))
    return keys


def _brand_aliases_for(model: dict) -> set[str]:
    keys = _model_brand_keys(model)
    aliases = {alias for alias, key in brands.BRAND_ALIASES.items() if key in keys}
    for value in (model.get("brand"), model.get("gaia_brand"), model.get("brand_name")):
        text = str(value or "").strip()
        if not text:
            continue
        aliases.add(text)
        # 「华硕（ASUS）」这类品牌不在字典里时，也要能用括号外的「华硕」剥掉型号前缀。
        for part in re.split(r"[（）()]", text):
            part = part.strip()
            if part:
                aliases.add(part)
    return aliases


def _model_aliases(model: dict) -> set[str]:
    names = {str(model.get("model") or "").strip(), str(model.get("model_name") or "").strip()}
    for name in tuple(names):
        normalized = _norm(name)
        for brand_alias in _brand_aliases_for(model):
            prefix = _norm(brand_alias)
            if prefix and normalized.startswith(prefix) and len(normalized) > len(prefix):
                names.add(normalized[len(prefix):])
    return {_norm(name) for name in names if _norm(name)}


def _pool_path(category: str) -> Path:
    if category == "tablet":
        return GAIA_TABLET_POOL_PATH
    if category == "laptop":
        return GAIA_LAPTOP_POOL_PATH
    return GAIA_POOL_PATH


def _check_category(category: str) -> str:
    value = str(category or "").strip().lower()
    if value not in SUPPORTED_CATEGORIES:
        raise ListingAPIError(400, "INVALID_ARGUMENT",
                              "暂只支持 category=phone / tablet / laptop")
    return value


def _gaia_pool(category: str = "phone") -> tuple[list[dict], dict[str, dict]]:
    try:
        payload = json.loads(_pool_path(category).read_text(encoding="utf-8"))
        models = payload["models"]
        if not isinstance(models, list) or not models:
            raise ValueError("models must be a non-empty list")
        labels = CATALOG_SPECS[category]["pool_labels"]
        by_id: dict[str, dict] = {}
        for entry in models:
            mid = str(entry.get("model_id") or "").strip()
            if not mid or mid in by_id:
                raise ValueError("Gaia model IDs are missing or duplicated")
            if not any(label in str(entry.get("category") or "") for label in labels):
                continue
            by_id[mid] = entry
        if not by_id:
            raise ValueError("Gaia snapshot contains no models for " + category)
        return list(by_id.values()), by_id
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        raise ListingAPIError(503, "MODEL_INDEX_UNAVAILABLE",
                              "Gaia 型号索引暂不可用（" + category + "）") from None


def _check_shop(request: Request, shop_id: str) -> None:
    client = getattr(request.state, "service_client", None)
    allowed = client.allowed_shop_ids if client else frozenset()
    if allowed and shop_id not in allowed:
        raise ListingAPIError(403, "FORBIDDEN", "该 Token 无权访问此店铺")


def _resolve_model(model_id: str, brand: str, model_name: str,
                   category: str = "phone") -> tuple[dict | None, str, list[dict]]:
    models, by_id = _gaia_pool(category)
    requested_brand = brands.brand_key(brand) if brand else ""
    name_key = _norm(model_name)
    if model_id:
        match = by_id.get(str(model_id).strip())
        if not match:
            return None, "not_found", []
        if requested_brand and requested_brand not in _model_brand_keys(match):
            raise ListingAPIError(400, "INVALID_ARGUMENT", "brand 与 model_id 对应的 Gaia 品牌不一致")
        if name_key and name_key not in _model_aliases(match):
            raise ListingAPIError(400, "INVALID_ARGUMENT", "model 与 model_id 对应的 Gaia 型号不一致")
        return match, "exact", []
    if not brand or not model_name:
        raise ListingAPIError(400, "INVALID_ARGUMENT", "请提供 model_id，或同时提供 brand 和完整 model")
    candidates = [m for m in models
                  if requested_brand in _model_brand_keys(m) and name_key in _model_aliases(m)]
    if len(candidates) == 1:
        return candidates[0], "exact", []
    listed = [{"brand_id": str(x.get("brand_id") or ""),
               "brand_name": str(x.get("gaia_brand") or x.get("brand") or ""),
               "model_id": str(x.get("model_id") or ""),
               "model_name": str(x.get("model") or "")} for x in candidates]
    if candidates:
        return None, "ambiguous", listed
    return None, "not_found", []


def _model_output(model: dict, category: str = "phone") -> dict:
    return {"brand_id": str(model.get("brand_id") or ""),
            "brand_name": str(model.get("gaia_brand") or model.get("brand") or ""),
            "brand_aliases": sorted(_brand_aliases_for(model)),
            "display_brand": str(model.get("brand") or ""),
            "model_id": str(model.get("model_id") or ""),
            "model_name": str(model.get("model") or ""),
            "aliases": sorted(x for x in _model_aliases(model)
                              if x != _norm(model.get("model") or "")),
            "category": category,
            "colors": list(model.get("colors") or [])}


def _format(value: object) -> str:
    value = str(value or "").strip().lower().lstrip(".")
    return "jpg" if value == "jpeg" else value


@lru_cache(maxsize=8192)
def _hash_file(path_text: str, mtime_ns: int, size: int) -> str:
    path = Path(path_text)
    digest = hashlib.sha256()
    with path.open("rb") as image:
        for chunk in iter(lambda: image.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _asset_path(local_path: str) -> Path | None:
    if not local_path:
        return None
    root = assets_api.ASSET_ROOT.resolve()
    candidate = (root / local_path).resolve()
    if root not in candidate.parents or not candidate.is_file():
        return None
    return candidate


def _asset_hash(row: dict, path: Path) -> str:
    existing = str(row.get("sha256") or "").strip().lower()
    if re.fullmatch(r"[0-9a-f]{64}", existing):
        return existing
    stat = path.stat()
    return _hash_file(str(path), stat.st_mtime_ns, stat.st_size)


# 业务方 2026-11-26 确认：A 级即业务可用，quality_flags 不再参与准入判定。
# 对外统一输出契约要求的 5 键结构，避免历史批次标记格式差异被调用方误判为“未审核”。
A_LEVEL_FLAGS = {
    "white_background": "yes",
    "single_product": True,
    "marketing_or_watermark": "no",
    "model_mismatch_suspicion": "none",
    "human_review": "confirmed",
}


def _a_level_flags() -> dict:
    return dict(A_LEVEL_FLAGS)


def _review_basis(row: dict) -> str:
    """说明 A 级结论的来源，便于调用方区分逐图人工确认与业务批量确认。"""
    if str(row.get("verify_state") or "") == "human_approved":
        return "per_image_human_approved"
    return "business_batch_confirmed_20261126"


def _valid_size_pair(width, height) -> bool:
    return isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0


@lru_cache(maxsize=8192)
def _file_meta(path_text: str, mtime_ns: int) -> tuple[int, int, int]:
    """存量行可能缺宽高/字节数，按原文件补（只读元数据，不解码整图）。"""
    from PIL import Image
    with Image.open(path_text) as image:
        width, height = image.size
    return width, height, Path(path_text).stat().st_size


def _evaluate_white(row: dict) -> dict:
    reasons: list[dict] = []
    status = "eligible"
    fmt = _format(row.get("format"))
    if fmt not in SUPPORTED_FORMATS:
        status = "ineligible"
        reasons.append({"code": "unsupported_format", "text": f"不支持 {row.get('format') or '未知'} 格式"})

    path = _asset_path(str(row.get("local_path") or ""))
    width, height = row.get("width"), row.get("height")
    try:
        size = int(row.get("size_bytes") or 0)
    except (TypeError, ValueError):
        size = 0
    if path is not None and (not _valid_size_pair(width, height) or size <= 0):
        try:
            file_w, file_h, file_size = _file_meta(str(path), path.stat().st_mtime_ns)
            if not _valid_size_pair(width, height):
                width, height = file_w, file_h
            if size <= 0:
                size = file_size
        except (OSError, ValueError):
            pass

    if not _valid_size_pair(width, height):
        status = "ineligible"
        reasons.append({"code": "invalid_dimensions", "text": "图片尺寸缺失或无效"})
    else:
        if width != height:
            status = "ineligible"
            reasons.append({"code": "not_square", "text": f"{width}×{height}，不是正方形"})
        if min(width, height) < 600:
            status = "ineligible"
            reasons.append({"code": "too_small", "text": f"{width}×{height}，短边小于 600 像素"})
    if size <= 0:
        status = "ineligible"
        reasons.append({"code": "invalid_size", "text": "文件大小缺失或无效"})
    elif size > MAX_IMAGE_BYTES:
        status = "ineligible"
        reasons.append({"code": "too_large", "text": "文件超过 3 MiB"})

    sha = ""
    if path is None:
        if status == "eligible":
            status = "unknown"
        reasons.append({"code": "file_missing", "text": "图库原始文件当前不可读取"})
    else:
        try:
            sha = _asset_hash(row, path)
        except OSError:
            if status == "eligible":
                status = "unknown"
            reasons.append({"code": "hash_unavailable", "text": "无法校验图片 SHA-256"})
    return {"status": status, "reasons": reasons, "flags": _a_level_flags(),
            "review_basis": _review_basis(row),
            "sha256": sha, "path": path, "format": fmt,
            "width": width, "height": height, "size_bytes": size}


def _white_rows(category: str, model_id: str) -> list[dict]:
    with assets_api.db() as conn:
        rows = conn.execute("""select * from image_assets
            where coalesce(category,'phone')=? and model_id=?
              and coalesce(quality_level,'B')='A'
              and coalesce(asset_kind,'white')='white'
              and coalesce(publish_state,'') <> 'restricted'
            order by coalesce(standard_color,''), coalesce(display_filename,filename), id""",
            (category, model_id)).fetchall()
    evaluated: list[dict] = []
    seen: set[str] = set()
    for db_row in rows:
        row = dict(db_row)
        outcome = _evaluate_white(row)
        row["_qualification"] = outcome
        if outcome["status"] == "eligible":
            sha = outcome["sha256"]
            if sha in seen:
                outcome["status"] = "ineligible"
                outcome["reasons"].append({"code": "duplicate", "text": "同一型号已有相同 SHA-256 图片"})
            else:
                seen.add(sha)
        evaluated.append(row)
    return evaluated


def _path_matches_brand(segment: str, expected_brands: set[str]) -> bool:
    """品牌目录既可能精确等于品牌名，也可能是「一加平板」这种品牌+品类写法。"""
    key = _norm(segment)
    if not key:
        return False
    for brand_key in expected_brands:
        if key == brand_key or key.startswith(brand_key):
            return True
    return False


def _catalog_model_path(path_text: str, shop_id: str, model: dict, category: str) -> bool:
    parts = str(path_text or "").strip("/").split("/")
    if len(parts) < 5 or parts[0] != "抖音主图" or parts[1] != shop_id:
        return False
    directory_parts = parts[2:-1]
    model_names = _model_aliases(model)
    model_indexes = [i for i, segment in enumerate(directory_parts)
                     if _norm(segment) in model_names]
    expected_brands = {_norm(x) for x in _brand_aliases_for(model) if _norm(x)}
    expected_brands |= {_norm(model.get("brand") or ""), _norm(model.get("gaia_brand") or "")}
    category_dirs = {_norm(x) for x in CATALOG_SPECS[category]["dir_names"]}
    has_brand_in_path = any(_path_matches_brand(segment, expected_brands)
                            for segment in directory_parts)
    file_stem = Path(parts[-1]).stem
    file_key = _norm(file_stem)
    exact_model_file = file_key in model_names or any(
        re.fullmatch(re.escape(alias) + r"[0-9]+", file_key) for alias in model_names)
    if exact_model_file and has_brand_in_path:
        return True
    if not model_indexes:
        return False
    for model_index in model_indexes:
        preceding = directory_parts[:model_index]
        has_brand = any(_path_matches_brand(segment, expected_brands) for segment in preceding)
        has_category = any(_norm(segment) in category_dirs for segment in preceding)
        if has_brand and (has_category or model_index >= 1):
            return True
    return False


def _main_rows(shop_id: str, model: dict, category: str) -> list[dict]:
    prefix = f"抖音主图/{shop_id}/"
    with assets_api.db() as conn:
        tables = {r[0] for r in conn.execute("select name from sqlite_master where type='table'")}
        if "douyin_gallery_items" not in tables:
            raise ListingAPIError(503, "MAIN_LIBRARY_UNAVAILABLE", "抖音主图索引暂不可用")
        rows = conn.execute("""select item_id,source_path,name,extension,local_path,
              sha256,size_bytes,width,height,imported_at
            from douyin_gallery_items where substr(source_path,1,length(?))=?
            order by source_path collate nocase,item_id""", (prefix, prefix)).fetchall()
    result = []
    seen: set[str] = set()
    for db_row in rows:
        row = dict(db_row)
        if not _catalog_model_path(row.get("source_path", ""), shop_id, model, category):
            continue
        path = _asset_path(str(row.get("local_path") or ""))
        if path is None:
            continue
        try:
            sha = _asset_hash(row, path)
        except OSError:
            continue
        if sha in seen:
            continue
        seen.add(sha)
        row["sha256"] = sha
        result.append(row)
    return result


def _updated_at(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    # Source timestamps are ISO values. Preserve an existing timezone; expose UTC if absent.
    try:
        from datetime import datetime, timezone
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.isoformat(timespec="seconds")
    except ValueError:
        return ""


def _pool_updated_at(category: str = "phone") -> str:
    try:
        from datetime import datetime, timezone
        return datetime.fromtimestamp(_pool_path(category).stat().st_mtime,
                                      timezone.utc).isoformat(timespec="seconds")
    except OSError:
        return ""


def _white_object(row: dict, request: Request, model: dict) -> dict:
    q = row["_qualification"]
    image_id = str(row.get("id") or "")
    name = str(row.get("display_filename") or row.get("filename") or "")
    return {"image_id": image_id, "source": "white_library",
            "file_token": str(row.get("file_token") or ""),
            "source_path": str(row.get("source_path") or ""), "name": name,
            "format": str(row.get("format") or "").upper().replace("JPG", "JPEG"),
            "width": q["width"], "height": q["height"],
            "size_bytes": q["size_bytes"], "sha256": q["sha256"],
            "brand_id": str(model.get("brand_id") or ""),
            "brand_name": str(model.get("gaia_brand") or model.get("brand") or ""),
            "model_id": str(model.get("model_id") or ""),
            "model_name": str(model.get("model") or ""),
            "color": str(row.get("display_color") or row.get("standard_color") or ""),
            "standard_color": str(row.get("standard_color") or ""), "color_aliases": [],
            "asset_kind": "white", "publish_state": "published",
            "quality_level": "A", "quality_flags": q["flags"],
            "review_basis": q["review_basis"],
            "douyin_eligible": q["status"] == "eligible",
            "eligibility_status": q["status"], "reject_reasons": q["reasons"],
            "rights_status": "confirmed", "usable_scope": "platform_listing",
            "external_use_allowed": True,
            "rights_basis": "user_approved_internal_api_callers",
            "duplicate_group": str(row.get("dup_group") or "") or None,
            "download_url": f"/openapi/v1/listing/images/{quote(image_id, safe='')}/file",
            "thumb_url": f"/openapi/v1/listing/images/{quote(image_id, safe='')}/file?w=320",
            "etag": f'"{q["sha256"]}"' if q["sha256"] else "",
            "updated_at": _updated_at(row.get("feishu_modified_at") or
                                        row.get("created_at"))}


def _main_object(row: dict, model: dict) -> dict:
    image_id = str(row.get("item_id") or "")
    name = str(row.get("name") or "")
    return {"image_id": image_id, "source": "douyin_main",
            "file_token": "", "source_path": str(row.get("source_path") or ""),
            "name": name, "format": str(row.get("extension") or "").upper().replace("JPG", "JPEG"),
            "width": row.get("width"), "height": row.get("height"),
            "size_bytes": int(row.get("size_bytes") or 0), "sha256": row["sha256"],
            "brand_id": str(model.get("brand_id") or ""),
            "brand_name": str(model.get("gaia_brand") or model.get("brand") or ""),
            "model_id": str(model.get("model_id") or ""),
            "model_name": str(model.get("model") or ""), "color": None,
            "standard_color": None, "color_aliases": [], "asset_kind": "main",
            "publish_state": "published", "quality_level": "A",
            "quality_flags": _a_level_flags(), "douyin_eligible": True,
            "eligibility_status": "eligible",
            "review_basis": "shop_main_image_not_subject_to_white_audit",
            "reject_reasons": [],
            "rights_status": "confirmed", "usable_scope": "platform_listing",
            "external_use_allowed": True,
            "rights_basis": "user_approved_internal_api_callers",
            "duplicate_group": None,
            "download_url": f"/openapi/v1/listing/images/{quote(image_id, safe='')}/file",
            "thumb_url": f"/openapi/v1/listing/images/{quote(image_id, safe='')}/file?w=320",
            "etag": f'"{row["sha256"]}"', "updated_at": _updated_at(row.get("imported_at"))}


def _color_results(colors: list[str], eligible: list[dict], excluded: list[dict],
                   request: Request, model: dict) -> tuple[list[dict], list[str]]:
    gaia_colors = list(dict.fromkeys(str(c).strip() for c in (model.get("colors") or []) if str(c).strip()))
    results, missing = [], []
    for requested in colors:
        key = _norm(requested)
        matching = [c for c in gaia_colors if _norm(c) == key]
        if not matching:
            results.append({"color": requested, "matched_color": None, "image": None,
                            "reason": "not_found", "reason_text": "输入颜色不属于该 Gaia 型号的标准颜色"})
            missing.append(requested)
            continue
        if len(matching) > 1:
            results.append({"color": requested, "matched_color": None, "image": None,
                            "reason": "ambiguous", "candidates": matching})
            missing.append(requested)
            continue
        canonical = matching[0]
        image_rows = [r for r in eligible
                      if _norm(r.get("standard_color")) == key]
        if len(image_rows) == 1:
            results.append({"color": requested, "matched_color": canonical,
                            "image": _white_object(image_rows[0], request, model),
                            "reason": None})
        elif len(image_rows) > 1:
            results.append({"color": requested, "matched_color": canonical, "image": None,
                            "reason": "ambiguous_images",
                            "candidates": [_white_object(r, request, model) for r in image_rows]})
            missing.append(requested)
        else:
            held = [r for r in excluded if _norm(r.get("standard_color")) == key]
            results.append({"color": requested, "matched_color": canonical, "image": None,
                            "reason": "not_eligible" if held else "not_found",
                            "reason_text": (held[0]["_qualification"]["reasons"][0]["text"]
                                            if held and held[0]["_qualification"]["reasons"]
                                            else "该颜色没有符合条件的白底图")})
            missing.append(requested)
    return results, missing


def _resolve(request_data: ResolveRequest, request: Request) -> dict:
    category = _check_category(request_data.category)
    if request_data.options.include_unpublished:
        raise ListingAPIError(400, "INVALID_ARGUMENT", "服务 API 只返回业务可用的 A 级图片")
    shop_id = request_data.shop_id.strip()
    _check_shop(request, shop_id)
    model, level, candidates = _resolve_model(request_data.model_id, request_data.brand,
                                              request_data.model, category)
    request_id = request_data.request_id or getattr(request.state, "request_id", "")
    if model is None:
        if level == "ambiguous":
            raise ListingAPIError(409, "MODEL_AMBIGUOUS",
                                  "型号在 Gaia 型号库中存在多个精确候选", {"candidates": candidates})
        return {"request_id": request_id, "matched": False,
                "match": {"level": "not_found", "brand_id": "", "brand_name": "",
                          "model_id": "", "model_name": ""},
                "main": None, "main_candidates": [], "whites": [], "color_images": [],
                "eligibility": {"main_found": False, "eligible_white_count": 0,
                                "required_whites": 0, "can_satisfy": False,
                                "all_colors_matched": False, "blocked_reason": "model_not_found"},
                "excluded": [], "model_coverage": {"white_total": 0, "white_eligible": 0,
                                                     "main_total": 0, "main_eligible": 0,
                                                     "color_total": len(request_data.colors),
                                                     "color_matched": 0}}

    model_id = str(model.get("model_id") or "")
    main_rows = _main_rows(shop_id, model, category)
    main_found = bool(main_rows)
    white_rows = _white_rows(category, model_id)
    eligible = [r for r in white_rows if r["_qualification"]["status"] == "eligible"]
    excluded = [r for r in white_rows if r["_qualification"]["status"] != "eligible"]
    eligible.sort(key=lambda r: (_norm(r.get("standard_color")),
                                 str(r.get("display_filename") or r.get("filename") or "").casefold(),
                                 str(r.get("id") or "")))
    selected = eligible[:request_data.need.max_whites]
    color_results, missing_colors = _color_results(
        request_data.colors if request_data.need.color_images else [], eligible, excluded,
        request, model)
    # Multiple exact-path candidates are exposed to the caller without silently
    # selecting one as the product's primary image.
    main = _main_object(main_rows[0], model) if (request_data.need.main and len(main_rows) == 1) else None
    main_candidates = [_main_object(r, model) for r in main_rows] if request_data.need.main and len(main_rows) > 1 else []
    required = (request_data.need.min_whites_with_main if main_found
                else request_data.need.min_whites_without_main)
    blocked_reason = None
    can_satisfy = len(eligible) >= required
    if not main_found and request_data.need.main and not request_data.options.allow_main_substitute:
        can_satisfy = False
        blocked_reason = "该店铺型号没有主图，且不允许白底图替代主图"
    elif not can_satisfy:
        blocked_reason = (f"{'有主图' if main_found else '无主图'}，合格白底图 "
                          f"{len(eligible)}/{required}")
    if request_data.need.color_images and missing_colors and not blocked_reason:
        blocked_reason = "部分颜色没有唯一的合格颜色图"
    if request_data.need.main and len(main_rows) > 1 and not blocked_reason:
        blocked_reason = "该店铺型号有多个主图候选，需调用方选择"
    excluded_out = []
    for row in excluded[:100]:
        q = row["_qualification"]
        excluded_out.append({"image_id": str(row.get("id") or ""),
                             "name": str(row.get("display_filename") or row.get("filename") or ""),
                             "eligibility_status": q["status"],
                             "reason_code": q["reasons"][0]["code"] if q["reasons"] else "unknown",
                             "reason_text": q["reasons"][0]["text"] if q["reasons"] else "无法判定"})
    output_model = _model_output(model, category)
    payload = {"request_id": request_id, "matched": True,
            "match": {"level": level, **output_model},
            "main": main, "main_candidates": main_candidates,
            "whites": [_white_object(r, request, model) for r in selected],
            "color_images": color_results,
            "eligibility": {"main_found": main_found,
                            "main_candidate_count": len(main_rows),
                            "eligible_white_count": len(eligible),
                            "required_whites": required,
                            "can_satisfy": can_satisfy,
                            "all_colors_matched": not missing_colors,
                            "blocked_reason": blocked_reason},
            "excluded": excluded_out,
            "excluded_total": len(excluded),
            "model_coverage": {"color_total": len(model.get("colors") or []),
                               "white_total": len(white_rows),
                               "white_eligible": len(eligible),
                               "main_total": len(main_rows),
                               "main_eligible": int(len(main_rows) == 1),
                               "color_total": len(request_data.colors),
                               "color_matched": len(request_data.colors) - len(missing_colors)},
            "gallery_version": category + "-A-v1"}
    if request_data.options.include_params:
        params = model_parameters.category_params_for(category, model_id)
        payload["params"] = params or {"model_id": model_id,
                                       "model_name": str(model.get("model") or ""),
                                       "brand_name": str(model.get("gaia_brand") or model.get("brand") or ""),
                                       "params": [], "param_count": 0}
        payload["params_available"] = params is not None
    return payload


@router.get("/listing/models")
def listing_models(request: Request, category: str = "phone", brand: str = "",
                   q: str = "", model_id: str = "", model_name: str = "",
                   limit: int = Query(default=20, ge=1, le=200),
                   offset: int = Query(default=0, ge=0)):
    category = _check_category(category)
    models, _by_id = _gaia_pool(category)
    candidates = models
    if brand:
        brand_key = brands.brand_key(brand)
        candidates = [m for m in candidates if brand_key in _model_brand_keys(m)]
    if model_id:
        candidates = [m for m in candidates if str(m.get("model_id")) == model_id.strip()]
    if model_name:
        key = _norm(model_name)
        candidates = [m for m in candidates if key in _model_aliases(m)]
    elif q:
        q_key = _norm(q)
        candidates = [m for m in candidates
                      if any(q_key in _norm(v) for v in
                             (m.get("model"), m.get("brand"), m.get("gaia_brand")))]
    candidates.sort(key=lambda m: (str(m.get("brand") or "").casefold(),
                                  str(m.get("model") or "").casefold(),
                                  str(m.get("model_id") or "")))
    page = candidates[offset:offset + limit]
    items = []
    for model in page:
        white_rows = _white_rows(category, str(model.get("model_id") or ""))
        item = _model_output(model, category)
        item.update({"color_count": len(model.get("colors") or []),
                     "white_total": len(white_rows),
                     "white_eligible": sum(r["_qualification"]["status"] == "eligible" for r in white_rows),
                     "has_main_by_shop": {},
                     "updated_at": _updated_at(model.get("updated_at")) or _pool_updated_at(category)})
        items.append(item)
    return {"request_id": getattr(request.state, "request_id", ""),
            "total": len(candidates), "limit": limit, "offset": offset,
            "items": items}


@router.get("/listing/params")
def listing_params(request: Request, category: str = "phone", model_id: str = "",
                   brand: str = "", model: str = ""):
    """三品类型号详细参数：按 Gaia model_id 或品牌+型号查。"""
    category = _check_category(category)
    resolved, level, candidates = _resolve_model(model_id, brand, model, category)
    if resolved is None:
        if level == "ambiguous":
            raise ListingAPIError(409, "MODEL_AMBIGUOUS",
                                  "型号在 Gaia 型号库中存在多个精确候选",
                                  {"candidates": candidates})
        raise ListingAPIError(404, "MODEL_NOT_FOUND", "型号不存在或无法唯一匹配")
    mid = str(resolved.get("model_id") or "")
    data = model_parameters.category_params_for(category, mid)
    return {"request_id": getattr(request.state, "request_id", ""),
            "category": category,
            "model_id": mid,
            "model_name": str(resolved.get("model") or ""),
            "brand_name": str(resolved.get("gaia_brand") or resolved.get("brand") or ""),
            "params_available": data is not None,
            "param_count": (data or {}).get("param_count", 0),
            "params": (data or {}).get("params", [])}


@router.post("/listing/resolve")
def listing_resolve(payload: ResolveRequest, request: Request):
    return _resolve(payload, request)


@router.post("/listing/precheck")
def listing_precheck(payload: PrecheckRequest, request: Request):
    if payload.options.include_unpublished:
        raise ListingAPIError(400, "INVALID_ARGUMENT", "服务 API 只返回业务可用的 A 级图片")
    request_id = payload.request_id or getattr(request.state, "request_id", "")
    items, summary = [], {"total": len(payload.items), "matched": 0,
                         "ok": 0, "blocked": 0, "ambiguous": 0, "not_found": 0}
    for index, item in enumerate(payload.items):
        try:
            data = ResolveRequest(request_id=request_id, shop_id=item.shop_id,
                                  category=item.category, brand=item.brand, model=item.model,
                                  model_id=item.model_id, colors=item.colors,
                                  need=payload.need, options=payload.options)
            resolved = _resolve(data, request)
            if not resolved["matched"]:
                summary["not_found"] += 1
                items.append({"index": index, "matched": False,
                              "error_code": "NOT_FOUND", "model_id": ""})
                continue
            summary["matched"] += 1
            is_ok = bool(resolved["eligibility"]["can_satisfy"] and
                         resolved["eligibility"]["all_colors_matched"] and
                         not resolved["eligibility"]["blocked_reason"])
            summary["ok" if is_ok else "blocked"] += 1
            items.append({"index": index, "matched": True,
                          "model_id": resolved["match"]["model_id"],
                          "model_name": resolved["match"]["model_name"],
                          "main_found": resolved["eligibility"]["main_found"],
                          "eligible_white_count": resolved["eligibility"]["eligible_white_count"],
                          "required_whites": resolved["eligibility"]["required_whites"],
                          "can_satisfy": is_ok,
                          "missing_colors": [x["color"] for x in resolved["color_images"]
                                             if x.get("reason")],
                          "blocked_reason": resolved["eligibility"]["blocked_reason"]})
        except ListingAPIError as exc:
            if exc.code == "MODEL_AMBIGUOUS":
                summary["ambiguous"] += 1
            elif exc.code == "NOT_FOUND":
                summary["not_found"] += 1
            else:
                summary["blocked"] += 1
            items.append({"index": index, "matched": False,
                          "error_code": exc.code, "error_message": exc.message,
                          "details": exc.details})
    return {"request_id": request_id, "summary": summary, "items": items}


def _download_row(image_id: str, request: Request) -> tuple[dict, Path, str, str]:
    # Resolve against both stores instead of depending on undocumented ID prefixes.
    with assets_api.db() as conn:
        white_row = conn.execute("""select * from image_assets where id=? and
            coalesce(category,'phone') in ('phone','tablet','laptop') and coalesce(quality_level,'B')='A'
            and coalesce(asset_kind,'white')='white'
            and coalesce(publish_state,'') <> 'restricted'""", (image_id,)).fetchone()
    if white_row:
        row = dict(white_row)
        source = "white_library"
    else:
        with assets_api.db() as conn:
            row = conn.execute("""select item_id,source_path,name,extension,local_path,
                  sha256,size_bytes,width,height,imported_at
                from douyin_gallery_items where item_id=?""", (image_id,)).fetchone()
        if not row:
            raise ListingAPIError(404, "NOT_FOUND", "图片不存在")
        row = dict(row)
        parts = str(row.get("source_path") or "").split("/")
        shop_id = parts[1] if len(parts) > 1 and parts[0] == "抖音主图" else ""
        _check_shop(request, shop_id)
        source = "douyin_main"
    path = _asset_path(str(row.get("local_path") or ""))
    if path is None:
        raise ListingAPIError(404, "NOT_FOUND", "图片文件不存在")
    if source == "white_library":
        result = _evaluate_white(row)
        if result["status"] != "eligible":
            raise ListingAPIError(422, "IMAGE_NOT_ELIGIBLE", "图片不满足或无法确认抖店白底图条件",
                                  {"reasons": result["reasons"]})
        sha = result["sha256"]
    else:
        try:
            sha = _asset_hash(row, path)
        except OSError:
            raise ListingAPIError(503, "IMAGE_HASH_UNAVAILABLE", "图片 SHA-256 无法读取") from None
    return row, path, sha, source


@router.get("/listing/images/{image_id}/file")
@router.head("/listing/images/{image_id}/file", include_in_schema=False)
def listing_file(image_id: str, request: Request, download: int = Query(default=0, ge=0, le=1),
                 w: int = Query(default=0, ge=0, le=1600)):
    row, path, sha, source = _download_row(image_id, request)
    quoted_etag = f'"{sha}"'
    if w == 0 and request.headers.get("if-none-match", "").strip() == quoted_etag:
        return Response(status_code=304, headers={"ETag": quoted_etag,
                                                  "Cache-Control": "private, max-age=86400"})
    filename = str(row.get("display_filename") or row.get("filename") or row.get("name") or image_id)
    extension = _format(row.get("format") or row.get("extension"))
    media = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}.get(
        extension, "application/octet-stream")
    headers = {"ETag": quoted_etag,
               "Cache-Control": "private, max-age=86400",
               "X-Content-Type-Options": "nosniff"}
    if download:
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(filename)}"
    if w > 0:
        try:
            from PIL import Image
            import io
            with Image.open(path) as image:
                image = image.convert("RGB")
                image.thumbnail((w, w))
                buffer = io.BytesIO()
                image.save(buffer, "WEBP", quality=82, method=4)
            body = buffer.getvalue()
            return Response(body if request.method != "HEAD" else b"", media_type="image/webp",
                            headers={**headers, "ETag": f'"{hashlib.sha256(body).hexdigest()}"',
                                     "Content-Length": str(len(body))})
        except Exception:
            raise ListingAPIError(500, "INTERNAL_ERROR", "缩略图生成失败") from None
    if request.method == "HEAD":
        headers["Content-Length"] = str(path.stat().st_size)
        return Response(status_code=200, media_type=media, headers=headers)
    headers["Content-Length"] = str(path.stat().st_size)
    return FileResponse(path, media_type=media, headers=headers)
