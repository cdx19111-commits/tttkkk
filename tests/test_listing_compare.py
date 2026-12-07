"""参数对比图接口：三品类参数库匹配、差异筛选与 PNG 输出。"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import listing_compare
from app.listing_api import ListingAPIError


@pytest.fixture
def params(tmp_path, monkeypatch):
    payload = {
        "models": {
            "a": {"model_name": "测试机型 A", "brand_name": "测试",
                  "params": [["电池容量", "5000mAh"], ["屏幕尺寸", "6.7英寸"], ["NFC", "支持"]]},
            "b": {"model_name": "测试机型 B", "brand_name": "测试",
                  "params": [["电池容量", "4800mAh"], ["屏幕尺寸", "6.7英寸"], ["NFC", "不支持"]]},
        }
    }
    path = tmp_path / "params.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    files = dict(listing_compare.PARAMS_FILES)
    files["phone"] = path
    monkeypatch.setattr(listing_compare, "PARAMS_FILES", files)
    listing_compare._param_index.cache_clear()
    yield path
    listing_compare._param_index.cache_clear()


def test_lookup_exact_name(params):
    entry = listing_compare._lookup("phone", "测试机型 A")
    assert entry["params"]["电池容量"] == "5000mAh"


def test_lookup_accepts_brand_prefix(params):
    entry = listing_compare._lookup("phone", "测试 测试机型 B")
    assert entry["model_name"] == "测试机型 B"


def test_lookup_missing_model_raises(params):
    with pytest.raises(ListingAPIError) as exc:
        listing_compare._lookup("phone", "不存在的型号")
    assert exc.value.code == "MODEL_NOT_FOUND"


def test_build_rows_keeps_only_differences(params):
    entries = [listing_compare._lookup("phone", "测试机型 A"),
               listing_compare._lookup("phone", "测试机型 B")]
    rows = listing_compare._build_rows(entries, [], include_same=False)
    names = [name for name, _ in rows]
    assert "电池容量" in names and "NFC" in names
    assert "屏幕尺寸" not in names


def test_build_rows_respects_requested_even_if_same(params):
    entries = [listing_compare._lookup("phone", "测试机型 A"),
               listing_compare._lookup("phone", "测试机型 B")]
    rows = listing_compare._build_rows(entries, ["屏幕尺寸"], include_same=False)
    assert [r[0] for r in rows] == ["屏幕尺寸"]


def test_build_rows_include_same_when_asked(params):
    entries = [listing_compare._lookup("phone", "测试机型 A"),
               listing_compare._lookup("phone", "测试机型 B")]
    rows = listing_compare._build_rows(entries, [], include_same=True)
    assert len(rows) == 3


def test_render_returns_png(params):
    entries = [listing_compare._lookup("phone", "测试机型 A"),
               listing_compare._lookup("phone", "测试机型 B")]
    rows = listing_compare._build_rows(entries, [], include_same=False)
    body = listing_compare._render("测试标题", [e["model_name"] for e in entries], rows, "页脚")
    assert body[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(body) > 1000


def test_param_index_missing_file_raises(tmp_path, monkeypatch):
    files = dict(listing_compare.PARAMS_FILES)
    files["tablet"] = tmp_path / "missing.json"
    monkeypatch.setattr(listing_compare, "PARAMS_FILES", files)
    listing_compare._param_index.cache_clear()
    with pytest.raises(ListingAPIError) as exc:
        listing_compare._param_index("tablet")
    assert exc.value.code == "PARAMS_UNAVAILABLE"
    listing_compare._param_index.cache_clear()
