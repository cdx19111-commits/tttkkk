"""型号参数对比接口：规则判优 + 大模型结论（大模型调用全部打桩，不产生真实费用）。"""
import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import param_compare_api as pca

MODELS = {
    "100": {
        "model_name": "测试 主型号", "brand_name": "测试",
        "params": [
            ["电池容量", "5000mAh"], ["重量", "180g"], ["屏幕刷新率", "120Hz"],
            ["分辨率", "2400*1080"], ["摄像头总数", "三摄像头（后双）"],
            ["NFC", "支持"], ["CPU型号", "骁龙 8 Gen3"], ["屏幕类型", "全面屏"],
        ],
    },
    "200": {
        "model_name": "测试 竞品", "brand_name": "测试",
        "params": [
            ["电池容量", "4500mAh"], ["重量", "190g"], ["屏幕刷新率", "60Hz"],
            ["分辨率", "1600*720"], ["摄像头总数", "2"],
            ["NFC", "不支持"], ["CPU型号", "天玑 800"], ["屏幕类型", "全面屏"],
        ],
    },
}


def _client(tmp_path, monkeypatch):
    params = tmp_path / "model_params.json"
    params.write_text(json.dumps({"generated_at": "test", "models": MODELS}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(pca, "PARAMS_PATH", params)
    monkeypatch.setattr(pca, "CACHE_PATH", tmp_path / "cache.json")
    monkeypatch.setattr(pca, "_CACHE", {"stamp": None, "models": None})
    app = FastAPI()
    app.include_router(pca.router)
    return TestClient(app)


def test_numeric_rules_pick_the_better_side():
    assert pca.judge("电池容量", "5000mAh", "4500mAh")[0] == "left"
    assert pca.judge("电池容量", "4500mAh", "5000mAh")[0] == "right"
    assert pca.judge("重量", "180g", "190g")[0] == "left"  # 越轻越好
    assert pca.judge("屏幕刷新率", "120Hz", "60Hz")[0] == "left"
    assert pca.judge("分辨率", "2400*1080", "1600*720")[0] == "left"
    assert pca.judge("摄像头总数", "三摄像头（后双）", "2")[0] == "left"
    assert pca.judge("NFC", "支持", "不支持")[0] == "left"
    assert pca.judge("电池容量", "5000mAh", "5000mAh")[0] == "tie"


def test_missing_value_is_unknown_and_text_goes_to_llm():
    assert pca.judge("电池容量", "5000mAh", "")[0] == "unknown"
    assert pca.judge("CPU型号", "骁龙 8 Gen3", "天玑 800")[0] is None


def test_endpoint_merges_rules_and_llm_summary(tmp_path, monkeypatch):
    seen = {}

    def fake_llm(models, left, right, rows):
        seen["pending"] = [row["name"] for row in rows if row["winner"] is None]
        return {
            "verdicts": [{"param": "CPU型号", "winner": "left"}, {"param": "屏幕类型", "winner": "tie"}],
            "summary": "主型号电池更大、屏幕更好。",
            "note": "竞品没有明显优势。",
        }

    monkeypatch.setattr(pca, "_call_llm", fake_llm)
    client = _client(tmp_path, monkeypatch)
    response = client.post("/api/v1/param-compare/summary", json={"left": "100", "right": "200"})
    assert response.status_code == 200
    data = response.json()
    assert seen["pending"] == ["CPU型号", "屏幕类型"]
    assert data["counts"] == {"total": 8, "left": 7, "right": 0, "tie": 1, "unknown": 0}
    assert data["summary"] == "主型号电池更大、屏幕更好。"
    assert data["llm_ok"] is True
    assert data["cached"] is False

    again = client.post("/api/v1/param-compare/summary", json={"left": "100", "right": "200"})
    assert again.json()["cached"] is True


def test_endpoint_survives_llm_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(pca, "_call_llm", lambda *args, **kwargs: {})
    client = _client(tmp_path, monkeypatch)
    response = client.post("/api/v1/param-compare/summary", json={"left": "100", "right": "200"})
    assert response.status_code == 200
    data = response.json()
    assert data["llm_ok"] is False
    assert data["counts"]["unknown"] == 2  # CPU型号 / 屏幕类型 判不了
    assert data["summary"] == ""


def test_endpoint_rejects_same_model_and_unknown_model(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    assert client.post("/api/v1/param-compare/summary", json={"left": "100", "right": "100"}).status_code == 400
    assert client.post("/api/v1/param-compare/summary", json={"left": "100", "right": "999"}).status_code == 404
