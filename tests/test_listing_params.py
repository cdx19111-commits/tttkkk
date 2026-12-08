"""型号详细参数：三品类参数查询与 listing 接口暴露。"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import listing_api, model_parameters


@pytest.fixture
def param_files(tmp_path, monkeypatch):
    payload = {"models": {
        "7907": {"model_name": "荣耀 Magic5 Pro", "brand_name": "荣耀（honor）",
                 "params": [["电池容量", "5100mAh"], ["屏幕尺寸", "6.81英寸"]]},
    }}
    path = tmp_path / "params.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    files = dict(model_parameters.CATEGORY_PARAM_FILES)
    files["phone"] = path
    monkeypatch.setattr(model_parameters, "CATEGORY_PARAM_FILES", files)
    model_parameters._category_payload.cache_clear()
    yield files
    model_parameters._category_payload.cache_clear()


def test_category_params_returns_pairs(param_files):
    data = model_parameters.category_params_for("phone", "7907")
    assert data["model_name"] == "荣耀 Magic5 Pro"
    assert data["param_count"] == 2
    assert data["params"][0] == {"name": "电池容量", "value": "5100mAh"}


def test_category_params_missing_model_returns_none(param_files):
    assert model_parameters.category_params_for("phone", "999999") is None


def test_category_params_unknown_category_returns_none(param_files):
    assert model_parameters.category_params_for("watch", "7907") is None


def test_category_params_available_flag(param_files):
    assert model_parameters.category_params_available("phone") is True
    assert model_parameters.category_params_available("watch") is False


@pytest.fixture
def client(tmp_path, monkeypatch, param_files):
    from fastapi.testclient import TestClient
    from app.integration_service import app

    pool = {"models": [
        {"model_id": "7907", "category": "手机", "brand": "荣耀（honor）",
         "gaia_brand": "荣耀（honor）", "model": "荣耀 Magic5 Pro", "colors": ["亮黑色"]},
        {"model_id": "32793", "category": "平板电脑", "brand": "Apple",
         "gaia_brand": "Apple", "model": "苹果 iPad (A16) 11代", "colors": ["粉色"]},
    ]}
    pool_path = tmp_path / "pool.json"
    pool_path.write_text(json.dumps(pool, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(listing_api, "GAIA_POOL_PATH", pool_path)
    monkeypatch.setattr(listing_api, "GAIA_TABLET_POOL_PATH", pool_path)
    return TestClient(app, headers={"x-gallery-role": "business"})


def test_params_endpoint_returns_model_params(client):
    r = client.get("/openapi/v1/listing/params", params={"category": "phone", "model_id": "7907"})
    assert r.status_code == 200
    body = r.json()
    assert body["category"] == "phone"
    assert body["model_id"] == "7907"
    assert body["params_available"] is True
    assert body["param_count"] == 2


def test_params_endpoint_without_params_record(client):
    r = client.get("/openapi/v1/listing/params", params={"category": "tablet", "model_id": "32793"})
    assert r.status_code == 200
    body = r.json()
    assert body["params_available"] is False
    assert body["param_count"] == 0
    assert body["params"] == []


def test_params_endpoint_unknown_model(client):
    r = client.get("/openapi/v1/listing/params", params={"category": "phone", "model_id": "1"})
    assert r.status_code == 404
    assert r.json()["code"] == "MODEL_NOT_FOUND"


def test_params_endpoint_rejects_watch(client):
    r = client.get("/openapi/v1/listing/params", params={"category": "watch", "model_id": "7907"})
    assert r.status_code == 400
    assert r.json()["code"] == "INVALID_ARGUMENT"


def test_params_endpoint_by_brand_and_model(client):
    r = client.get("/openapi/v1/listing/params",
                   params={"category": "phone", "brand": "荣耀", "model": "Magic5 Pro"})
    assert r.status_code == 200
    assert r.json()["model_id"] == "7907"
