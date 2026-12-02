"""Catalog helpers: shop/model matching and source-image selection."""
from __future__ import annotations

import hashlib
import re
import sqlite3
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import sys

for _parent in (Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[1]):
    if (_parent / "app" / "brands.py").is_file():
        sys.path.insert(0, str(_parent))
        break

from app import brands  # noqa: E402

_PUNCT = re.compile(r"[\s\-_·・/\\()（）\[\]【】,，.。:：;；'\"“”‘’&]+")


def _norm(value: object) -> str:
    return _PUNCT.sub("", unicodedata.normalize("NFKC", str(value or "")).casefold())


_ALL_BRANDS = sorted(
    {_norm(a) for a in brands.BRAND_ALIASES}
    | {_norm(k) for k in set(brands.BRAND_ALIASES.values())},
    key=len,
    reverse=True,
)


def brand_key(value: str) -> str:
    cleaned = re.sub(r"[（(].*?[)）]", "", str(value or "")).strip()
    return brands.brand_key(cleaned)


def model_key(value: str) -> str:
    normalized = _norm(value)
    for alias in _ALL_BRANDS:
        if alias and normalized.startswith(alias) and len(normalized) > len(alias):
            return normalized[len(alias):]
    return normalized


def brand_group(value: str) -> str:
    key = brand_key(value)
    for group in brands.BRAND_GROUPS:
        if key in group["keys"]:
            return group["id"]
    return key


_FOLDABLE_MARKERS = (
    "duo", "fold", "flip", "trifold", "tri-fold", "mate x", "pura x",
    "magic v", "razr", "pocket", "w22", "w23", "w24", "折叠", "折叠屏",
)


def orientation_ok(category: str, size: tuple[int, int], model_name: str = "") -> bool:
    """A product cutout should not be a side view or a flat-lay strip.

    Foldables and tri-folds are legitimately much wider than a normal phone
    when opened.  Only those model names get the wider phone ratio; ordinary
    phones keep the strict portrait gate so side-view shots are still rejected.
    """
    width, height = size
    if not width or not height:
        return False
    ratio = width / height
    if category == "phone":
        folded = any(marker in str(model_name or "").casefold()
                     for marker in _FOLDABLE_MARKERS)
        return 0.30 <= ratio <= (2.60 if folded else 1.08)
    if category == "tablet":
        return 0.55 <= ratio <= 1.65
    if category == "watch":
        return 0.55 <= ratio <= 1.25
    return True


def target_key(group: str, model: str) -> str:
    """Unique per-shop model key: brand group + model key."""
    return f"{group}:{model}" if group else model


def is_black(color: str) -> bool:
    text = str(color or "").casefold()
    return any(word in text for word in ("黑", "black", "午夜", "曜石", "墨", "玄"))


@dataclass
class ExistingMain:
    item_id: str
    source_path: str
    name: str
    extension: str
    local_path: str
    width: int | None
    height: int | None

    @property
    def stem(self) -> str:
        return Path(self.name).stem


@dataclass
class SourceAsset:
    asset_id: str
    model_id: str
    model_name: str
    color: str
    local_path: str
    width: int | None
    height: int | None
    sha256: str = ""
    brand: str = ""
    category: str = "phone"
    quality: str = "A"


@dataclass
class Target:
    model_name: str
    brand: str
    group: str
    key: str
    template_key: str
    existing: ExistingMain
    sources: list[SourceAsset] = field(default_factory=list)
    shop_id: str = ""
    category: str = "phone"
    brand_label: str = ""


def load_targets(shop_id: str, wanted: list[str], db_path: Path) -> list[Target]:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        shop_items: dict[tuple[str, str], list[ExistingMain]] = defaultdict(list)
        for row in conn.execute(
            "select item_id, source_path, name, extension, local_path, width, height "
            "from douyin_gallery_items where source_path like ?",
            (f"抖音主图/{shop_id}/%",),
        ):
            parts = str(row["source_path"]).split("/")
            if len(parts) < 6:
                continue
            shop_items[(brand_group(parts[3]), model_key(parts[4]))].append(
                ExistingMain(row["item_id"], row["source_path"], row["name"],
                             row["extension"], row["local_path"], row["width"], row["height"])
            )

        sources: dict[tuple[str, str], list[SourceAsset]] = defaultdict(list)
        for row in conn.execute(
            "select id, model_id, coalesce(nullif(model_name,''), model_dir), "
            "coalesce(nullif(display_color,''), nullif(standard_color,''), color), "
            "local_path, width, height, coalesce(sha256,''), "
            "coalesce(nullif(brand_name,''), nullif(display_brand,''), brand_dir, '') "
            "from image_assets where category='phone' and asset_kind='white' "
            "and quality_level='A'"
        ):
            sources[(brand_group(row[8]), model_key(row[2]))].append(
                SourceAsset(row[0], str(row[1] or ""), row[2], row[3] or "",
                            row[4], row[5], row[6], row[7], row[8], "phone")
            )
    finally:
        conn.close()

    result: list[Target] = []
    for wanted_name in wanted:
        wanted_key = model_key(wanted_name)
        candidates = [
            (key, items) for key, items in shop_items.items()
            if key[1] == wanted_key and key in sources and items
        ]
        if not candidates:
            raise RuntimeError(f"sample target not found: {wanted_name}")
        # Prefer the exact brand group from the requested name; otherwise first.
        key, items = sorted(candidates, key=lambda x: (x[0][0], -len(x[1])))[0]
        model_name = str(items[0].source_path).split("/")[4]
        template_key = "ios_phone" if key[0] == "apple" else "android_phone"
        result.append(Target(model_name=model_name, brand=key[0], group=key[0],
                             key=target_key(key[0], key[1]), template_key=template_key,
                             existing=sorted(items, key=lambda x: (x.local_path, x.item_id))[0],
                             sources=sources[key], shop_id=shop_id, category="phone",
                             brand_label=key[0]))
    return result


_CATEGORY_FOLDERS = {"手机", "平板", "手表", "笔记本", "其他数码"}


def _clean_brand(value: str) -> str:
    """荣耀（honor） -> 荣耀; Apple -> Apple."""
    return re.sub(r"[（(].*?[)）]", "", str(value or "")).strip()


def _brand_display_name(brand: str, group: str = "") -> str:
    cleaned = _clean_brand(brand)
    if cleaned:
        # Keep Chinese display names as-is; map ASCII aliases to canonical labels.
        if re.search(r"[\u4e00-\u9fff]", cleaned):
            return cleaned
        return brands.brand_label(cleaned) or cleaned
    return brands.brand_label(group) or group


def _strip_brand_prefix(name: str, brand: str = "") -> str:
    stem = re.sub(r"\.(png|jpe?g|webp)$", "", str(name or ""), flags=re.I).strip()
    if brand:
        key = brands.brand_key(brand)
        candidates = {brand, brand.replace(" ", ""), key, brands.brand_label(brand)}
        candidates |= {alias for alias, value in brands.BRAND_ALIASES.items() if value == key}
        for prefix in sorted((x for x in candidates if x), key=len, reverse=True):
            if stem.casefold().startswith(prefix.casefold()):
                stem = stem[len(prefix):].lstrip("_- ")
                break
    return stem or str(name or "").strip()


def _file_stem(name: str, brand: str = "") -> str:
    stem = _strip_brand_prefix(name, brand)
    # Flat files use _color suffixes; keep hyphens in model names.
    return re.split(r"_", stem)[0].strip() or stem


_CATEGORY_NAMES = {
    "手机": "phone", "phone": "phone",
    "平板": "tablet", "tablet": "tablet",
    "手表": "watch", "watch": "watch",
    "笔记本": "laptop", "laptop": "laptop",
}


def _normalized_category(category: str) -> str:
    return _CATEGORY_NAMES.get(str(category or ""), str(category or "laptop"))


def _template_for(category: str, brand_group_value: str) -> tuple[str, str]:
    normalized = _normalized_category(category)
    if normalized == "phone":
        return ("ios_phone" if brand_group_value == "apple" else "android_phone", "phone")
    if normalized == "tablet":
        return ("ipad" if brand_group_value == "apple" else "android_tablet", "tablet")
    if normalized == "watch":
        return ("watch", "watch")
    return ("other_digital", "laptop")


def _parse_item(source_path: str):
    parts = str(source_path).split("/")
    if len(parts) >= 6:
        return parts[2], parts[3], parts[4]
    if len(parts) == 5:
        if parts[2] in _CATEGORY_FOLDERS:
            return parts[2], parts[3], _file_stem(parts[4], parts[3])
        return "", parts[2], _file_stem(parts[3], parts[2])
    if len(parts) == 4:
        return "", parts[2], _file_stem(parts[3], parts[2])
    return None


def _asset_from_row(row: sqlite3.Row) -> SourceAsset:
    return SourceAsset(
        row["id"], str(row["model_id"] or ""),
        str(row["model_name"] or row["model_dir"] or ""),
        str(row["color"] or ""), str(row["local_path"] or ""),
        row["width"], row["height"], str(row["sha256"] or ""),
        str(row["brand"] or ""), str(row["category"] or "phone"),
        str(row["quality_level"] or "A"),
    )


def load_catalog_sources(db_path: Path) -> dict[tuple[str, str, str], list[SourceAsset]]:
    """Global catalog: all usable white sources, grouped by category+brand+model.

    Phones keep the existing A-level gate.  Tablet/watch/laptop currently have
    no A-level white assets, so they use the best B-level white source instead
    of disappearing from the catalog entirely.  X-level assets are never used.
    """
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    grouped: dict[tuple[str, str, str], list[SourceAsset]] = defaultdict(list)
    try:
        for row in conn.execute(
            "select id, model_id, coalesce(nullif(model_name,''), model_dir) as model_name, "
            "model_dir, coalesce(nullif(display_color,''), nullif(standard_color,''), color) as color, "
            "local_path, width, height, coalesce(sha256,'') as sha256, "
            "coalesce(nullif(brand_name,''), nullif(display_brand,''), brand_dir, '') as brand, "
            "category, quality_level "
            "from image_assets where asset_kind='white' and quality_level in ('A','B')"
        ):
            category = str(row["category"] or "phone")
            key = (category, brand_group(row["brand"]), model_key(row["model_name"]))
            grouped[key].append(_asset_from_row(row))
    finally:
        conn.close()
    selected: dict[tuple[str, str, str], list[SourceAsset]] = {}
    for key, items in grouped.items():
        category = key[0]
        if category == "phone":
            items = [x for x in items if x.quality == "A"]
        else:
            a_level = [x for x in items if x.quality == "A"]
            items = a_level or [x for x in items if x.quality == "B"]
        if items:
            selected[key] = items
    return selected


def load_shop_existing(shop_id: str, db_path: Path) -> dict[tuple[str, str], ExistingMain]:
    """Existing Feishu-derived items, used only to choose the output location."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    grouped: dict[tuple[str, str], list[ExistingMain]] = defaultdict(list)
    try:
        columns = {row[1] for row in conn.execute("pragma table_info(douyin_gallery_items)")}
        active_filter = " and coalesce(is_active,1)=1" if "is_active" in columns else ""
        for row in conn.execute(
            "select item_id, source_path, name, extension, local_path, width, height "
            "from douyin_gallery_items where source_path like ?" + active_filter,
            (f"抖音主图/{shop_id}/%",),
        ):
            parsed = _parse_item(row["source_path"])
            if not parsed:
                continue
            _, brand, model = parsed
            grouped[(brand_group(brand), model_key(model))].append(
                ExistingMain(row["item_id"], row["source_path"], row["name"],
                             row["extension"], row["local_path"], row["width"], row["height"])
            )
    finally:
        conn.close()
    return {key: sorted(items, key=lambda x: (x.local_path, x.item_id))[0]
            for key, items in grouped.items()}


def shop_style(shop_id: str, db_path: Path) -> str:
    """Use the shop's existing directory depth; new shops get the canonical deep layout."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        depths = [len(str(row[0]).split("/")) for row in conn.execute(
            "select source_path from douyin_gallery_items where source_path like ?",
            (f"抖音主图/{shop_id}/%",))]
    finally:
        conn.close()
    if any(depth >= 6 for depth in depths):
        return "deep"
    if any(depth == 5 for depth in depths):
        return "flat_category"
    return "deep"


_CATEGORY_FOLDERS_BY_ID = {
    "phone": "手机", "tablet": "平板", "watch": "手表", "laptop": "笔记本",
}


def default_existing(shop_id: str, model_name: str, brand: str,
                     category: str, db_path: Path, style: str | None = None) -> ExistingMain:
    """Synthetic output location for a model absent from the shop's imported folder."""
    safe = re.sub(r'[\\/:*?"<>|]', "_", str(model_name or "")).strip() or "未命名"
    category = _normalized_category(category)
    cat_folder = _CATEGORY_FOLDERS_BY_ID.get(category, "其他数码")
    brand = str(brand or "未标品牌").strip() or "未标品牌"
    style = style or shop_style(shop_id, db_path)
    if style == "flat_category":
        rel = f"{cat_folder}/{brand}/{safe}.png"
    elif style == "flat_brand":
        rel = f"{brand}/{safe}.png"
    else:
        rel = f"{cat_folder}/{brand}/{safe}/{safe}.png"
    local = f"douyin_main_images/manual/{shop_id}/{rel}"
    digest = hashlib.sha256(f"{shop_id}|{brand_group(brand)}|{model_key(model_name)}|{category}".encode()).hexdigest()[:24]
    return ExistingMain(
        f"manual:{digest}", f"抖音主图/{shop_id}/{rel}", f"{safe}.png", "png", local, 0, 0,
    )


def load_shop_targets(shop_id: str, db_path: Path) -> list[Target]:
    """Global model catalog, attached to one shop's output locations.

    The Feishu-derived folder list is no longer a whitelist: every shop sees
    every model that has a usable white source.  Existing shop items are used
    only to decide which file to replace; missing items get a synthetic path
    under the shop's local gallery.
    """
    catalog = load_catalog_sources(db_path)
    existing_by_key = load_shop_existing(shop_id, db_path)
    style = shop_style(shop_id, db_path)
    result: list[Target] = []
    seen_keys: set[str] = set()
    for (asset_category, group, model_key_value), assets in catalog.items():
        source = sorted(
            assets,
            key=lambda x: (x.quality != "A", is_black(x.color), x.color, x.asset_id),
        )[0]
        target_template, category = _template_for(asset_category, group)
        brand_label = _brand_display_name(source.brand, group)
        model_name = _strip_brand_prefix(source.model_name or model_key_value, brand_label)
        key_value = target_key(group, model_key_value)
        if key_value in seen_keys:
            key_value = f"{key_value}:{category}"
        seen_keys.add(key_value)
        existing = existing_by_key.get((group, model_key_value))
        if existing is None:
            existing = default_existing(shop_id, model_name, brand_label, category, db_path, style)
        result.append(Target(
            model_name=model_name, brand=group, group=group, key=key_value,
            template_key=target_template, existing=existing, sources=assets,
            shop_id=shop_id, category=category, brand_label=brand_label,
        ))
    return sorted(result, key=lambda x: (x.category, x.brand, x.model_name))


def load_all_sources(db_path: Path) -> dict[tuple[str, str], list[SourceAsset]]:
    """All A-level phone white sources grouped by (brand group, model key)."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    sources: dict[tuple[str, str], list[SourceAsset]] = defaultdict(list)
    try:
        for row in conn.execute(
            "select id, model_id, coalesce(nullif(model_name,''), model_dir), "
            "coalesce(nullif(display_color,''), nullif(standard_color,''), color), "
            "local_path, width, height, coalesce(sha256,''), "
            "coalesce(nullif(brand_name,''), nullif(display_brand,''), brand_dir, '') "
            "from image_assets where category='phone' and asset_kind='white' "
            "and quality_level='A'"
        ):
            sources[(brand_group(row[8]), model_key(row[2]))].append(
                SourceAsset(row[0], str(row[1] or ""), row[2], row[3] or "",
                            row[4], row[5], row[6], row[7], row[8], "phone"))
    finally:
        conn.close()
    return sources
