import json

from fastapi.testclient import TestClient

from app import coverage_monitor, model_parameters, model_tags
from app.coverage_service import app


def test_tag_rules_match_current_parameters_and_filter_before_pagination(tmp_path, monkeypatch):
    monkeypatch.setattr(model_tags, "TAG_STORE", tmp_path / "tags.sqlite3")
    params_file = tmp_path / "params.json"
    monkeypatch.setattr(model_parameters, "MODEL_PARAMS_PATH", params_file)

    def update(capacity):
        params_file.write_text(json.dumps({"models": {
            "1": {"params": [["电池容量", "4000mAh"]]},
            "2": {"params": [["电池容量", capacity]]},
            "4": {"params": [["电池容量", "4800mAh"]]},
        }}))

    update("4.5Ah")
    monkeypatch.setattr(coverage_monitor, "_pool", lambda: {"models": [
        {"model_id": str(index), "model": f"机型{index}", "brand": brand, "colors": ["银色"]}
        for index, brand in enumerate(["品牌 A", "品牌 A", "品牌 A", "Apple"], 1)
    ]})
    monkeypatch.setattr(coverage_monitor, "_phone_rows", lambda: [])
    client = TestClient(app, headers={"x-gallery-role": "review"})
    endpoint = "/api/v1/coverage-module/model-tags"
    assert client.get(endpoint, params={"category": "phone"}).json()["fields"]["param:电池容量"] == "电池容量"
    clauses = [
        {"field": "param:电池容量", "condition": "大于 4000 毫安时", "join": "first"},
        {"field": "brand", "condition": "等于 Apple", "join": "and_not"},
    ]
    payload = {"name": "大容量电池", "clauses": clauses}
    assert client.post(endpoint, params={"category": "phone"}, json=payload,
                       headers={"x-gallery-role": "business"}).status_code == 403
    response = client.post(endpoint, params={"category": "phone"}, json=payload)
    assert response.status_code == 201
    tag_id = str(response.json()["id"])
    assert client.post(endpoint, params={"category": "phone"}, json=payload).status_code == 409
    table = "/api/v1/coverage-module/model-asset-table"
    items = client.get(table).json()["items"]
    assert [item["tags"][tag_id] for item in items] == [False, True, None, False]
    matches = client.get(table, params={"tag_filter": f"{tag_id}:yes", "limit": 1}).json()
    assert matches["total"] == 1 and matches["items"][0]["model_id"] == "2"
    assert client.get(table, params={"tag_filter": f"{tag_id}:no"}).json()["total"] == 3
    update("3999mAh")
    assert client.get(table, params={"tag_filter": f"{tag_id}:yes"}).json()["total"] == 0


def test_missing_operand_does_not_become_match_by_negation():
    row = {"brand": "Apple", "model_params": []}
    first = ("first", "brand", model_tags.parse_condition("等于 Apple"))
    unknown = ("and_not", "param:NFC", model_tags.parse_condition("等于 支持"))
    other = ("or", "brand", model_tags.parse_condition("等于 Apple"))
    assert model_tags.evaluate_rule(row, [first, unknown]) is None
    assert model_tags.evaluate_rule(row, [first, unknown, other]) is True
