"""平板（tablet）品类接入 listing 接口。

手机与平板共用同一套接口，通过 category 切换 Gaia 型号池、主图目录和图片过滤条件。
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import listing_api


def test_check_category_accepts_open_categories():
    assert listing_api._check_category("phone") == "phone"
    assert listing_api._check_category("tablet") == "tablet"
    assert listing_api._check_category("laptop") == "laptop"
    assert listing_api._check_category(" TABLET ") == "tablet"


@pytest.mark.parametrize("category", ["watch", "", "tablets", "desktop"])
def test_check_category_rejects_unsupported(category):
    with pytest.raises(listing_api.ListingAPIError) as exc:
        listing_api._check_category(category)
    assert exc.value.code == "INVALID_ARGUMENT"


def _write_pool(path, models):
    path.write_text(json.dumps({"models": models}, ensure_ascii=False), encoding="utf-8")


def test_tablet_pool_only_keeps_tablet_models(tmp_path, monkeypatch):
    pool = tmp_path / "tablet.json"
    _write_pool(pool, [
        {"model_id": "32793", "category": "平板电脑", "brand": "Apple", "model": "iPad (A16) 11代"},
        {"model_id": "7907", "category": "手机", "brand": "荣耀", "model": "荣耀 Magic5 Pro"},
    ])
    monkeypatch.setattr(listing_api, "GAIA_TABLET_POOL_PATH", pool)
    models, by_id = listing_api._gaia_pool("tablet")
    assert set(by_id) == {"32793"}
    assert models[0]["model"] == "iPad (A16) 11代"


def test_tablet_model_resolves_by_brand_and_short_name(tmp_path, monkeypatch):
    pool = tmp_path / "tablet.json"
    _write_pool(pool, [
        {"model_id": "7378", "category": "平板电脑", "brand": "华为（HUAWEI）",
         "gaia_brand": "华为（HUAWEI）", "model": "华为 MatePad Pro 13.2", "colors": ["雅川青"]},
    ])
    monkeypatch.setattr(listing_api, "GAIA_TABLET_POOL_PATH", pool)
    model, level, _ = listing_api._resolve_model("", "华为", "MatePad Pro 13.2", "tablet")
    assert level == "exact"
    assert model["model_id"] == "7378"


def test_tablet_main_path_with_brand_directory():
    model = {"model": "三星 Galaxy Tab S9", "brand": "三星"}
    assert listing_api._catalog_model_path(
        "抖音主图/s1/平板/三星/三星 Galaxy Tab S9_1.png", "s1", model, "tablet")


def test_tablet_main_path_with_brand_plus_category_directory():
    """「一加平板」这种品牌+品类混合目录也要能匹配。"""
    model = {"model": "一加平板 Pro", "brand": "一加"}
    assert listing_api._catalog_model_path(
        "抖音主图/s1/平板/一加平板/一加平板 Pro_2.png", "s1", model, "tablet")


def test_main_path_rejects_other_shop():
    model = {"model": "三星 Galaxy Tab S9", "brand": "三星"}
    assert not listing_api._catalog_model_path(
        "抖音主图/s2/平板/三星/三星 Galaxy Tab S9_1.png", "s1", model, "tablet")


def test_main_path_rejects_other_model():
    model = {"model": "三星 Galaxy Tab S9", "brand": "三星"}
    assert not listing_api._catalog_model_path(
        "抖音主图/s1/平板/三星/三星 Galaxy Tab S9 Ultra_1.png", "s1", model, "tablet")


def test_main_path_rejects_brand_only_without_model():
    """只有品牌目录、文件名也不是该型号时不能误判为主图。"""
    model = {"model": "三星 Galaxy Tab S9", "brand": "三星"}
    assert not listing_api._catalog_model_path(
        "抖音主图/s1/平板/三星/三星 Galaxy Tab S9 Ultra_1.png", "s1", model, "tablet")


def test_phone_category_still_works():
    model = {"model": "荣耀 Magic5 Pro", "brand": "荣耀"}
    assert listing_api._catalog_model_path(
        "抖音主图/s1/手机/荣耀/荣耀 Magic5 Pro.jpg", "s1", model, "phone")
