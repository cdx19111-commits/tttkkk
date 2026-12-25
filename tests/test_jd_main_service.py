"""京东主图（笔记本）后端：模板 / 型号 / 预览 / 生成 / 下载。"""
import io
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dev" / "main-image-service"))

import server  # noqa: E402
import jd_main  # noqa: E402
import engine  # noqa: E402
from catalog import SourceAsset  # noqa: E402

HEADERS = {"x-gallery-role": "business"}


def _source_asset(asset_id, name, color, rel_path, brand="联想", model="laptop"):
    return SourceAsset(asset_id, f"model-{asset_id}", name, color, rel_path,
                       400, 300, f"sha-{asset_id}", brand, model, "A")


@pytest.fixture
def jd_env(tmp_path, monkeypatch):
    data = tmp_path / "main-image"
    data.mkdir()
    v03 = tmp_path / "v03"
    src_dir = v03 / "images" / "laptop" / "all"
    src_dir.mkdir(parents=True)
    for name in ("a.png", "b.png"):
        Image.new("RGBA", (400, 300), (190, 60, 60, 255)).save(src_dir / name)

    monkeypatch.setattr(server, "DATA_DIR", data)
    monkeypatch.setattr(server, "SERVICE_DB", data / "main_images.db")
    monkeypatch.setattr(server, "TEMPLATE_DIR", data / "templates")
    monkeypatch.setattr(server, "THUMB_DIR", data / "thumbs")
    monkeypatch.setattr(server, "REAL_V03", v03)
    monkeypatch.setattr(server, "REAL_DB", v03 / "gallery.db")
    monkeypatch.setattr(server, "FONT_PATH", "/System/Library/Fonts/Hiragino Sans GB.ttc")
    monkeypatch.setattr(engine, "_CUTOUT_CACHE", tmp_path / "cutout-cache")

    grouped = {
        ("laptop", "lenovo", "thinkpadx1"): [
            _source_asset("asset_a", "联想 ThinkPad X1 Carbon", "黑色", "images/laptop/all/a.png"),
        ],
        ("laptop", "lenovo", "yoga14"): [
            _source_asset("asset_b", "联想 YOGA 14", "银色", "images/laptop/all/b.png"),
        ],
    }
    monkeypatch.setattr(jd_main, "load_catalog_sources", lambda db_path: grouped)
    jd_main.reset_catalog_cache()
    client = TestClient(server.app, headers=HEADERS)
    yield client
    jd_main.reset_catalog_cache()


def _create_template(client, name="白底模板", **extra):
    return client.post("/api/v1/main-images/jd/templates", data={"name": name, **extra})


def test_models_and_template_flow(jd_env):
    client = jd_env
    models = client.get("/api/v1/main-images/jd/models?limit=100")
    assert models.status_code == 200
    payload = models.json()
    assert payload["total"] == 2
    assert payload["stats"] == {"total": 2, "ok": 0, "missing": 2, "stale": 0, "failed": 0}
    assert payload["active_template"] is None
    assert all(item["status"] == "missing" for item in payload["items"])
    assert all(item["source_thumb_url"].startswith("/api/v1/images/") for item in payload["items"])
    assert {item["brand"] for item in payload["items"]} == {"联想"}
    keys = {item["key"] for item in payload["items"]}
    first_key = sorted(keys)[0]

    # 没有任何模板时不能生成
    blocked = client.post("/api/v1/main-images/jd/generate", json={"model_key": first_key})
    assert blocked.status_code == 409

    created = _create_template(client, name="京东笔记本 A 版")
    assert created.status_code == 200
    template = created.json()
    assert template["active"] is True
    assert template["config"]["background_mode"] == "white"
    assert template["config"]["product_image"]["max_width"] == 600
    template_id = template["id"]

    listed = client.get("/api/v1/main-images/jd/templates").json()
    assert listed["active_id"] == template_id
    assert listed["items"][0]["name"] == "京东笔记本 A 版"

    # 修改版式：坐标 / 字号 → revision +1
    changed = client.post(f"/api/v1/main-images/jd/templates/{template_id}/config", json={
        "product_image": {"center_x": 500, "center_y": 600, "max_width": 640, "max_height": 560},
        "product_name": {"center_x": 500, "center_y": 120, "font_size": 72},
    })
    assert changed.status_code == 200
    assert changed.json()["revision"] == 2
    assert changed.json()["config"]["product_name"]["font_size"] == 72

    # 同内容重复保存不涨 revision
    again = client.post(f"/api/v1/main-images/jd/templates/{template_id}/config", json={
        "product_image": changed.json()["config"]["product_image"],
        "product_name": changed.json()["config"]["product_name"],
    })
    assert again.status_code == 200
    assert again.json()["revision"] == 2

    # 生成
    generated = client.post("/api/v1/main-images/jd/generate", json={"model_key": first_key})
    assert generated.status_code == 200
    body = generated.json()
    assert body["status"] == "ok"
    assert body["template_revision"] == 2
    assert body["output_url"].startswith("/api/v1/main-images/jd/output")

    with Image.open(io.BytesIO(client.get(body["output_url"].split("&t=")[0]).content)) as image:
        assert image.size == (1080, 1080)

    after = client.get("/api/v1/main-images/jd/models?status=ok").json()
    assert after["total"] == 1
    assert after["items"][0]["key"] == first_key
    assert after["items"][0]["status"] == "ok"

    # 生成同一模板同样版式 → skipped
    repeat = client.post("/api/v1/main-images/jd/generate", json={"model_key": first_key}).json()
    assert repeat.get("skipped") is True

    # 换版式后旧图变待更新
    tweaked = client.post(f"/api/v1/main-images/jd/templates/{template_id}/config", json={
        "product_name": {"font_size": 80},
    })
    assert tweaked.json()["revision"] == 3
    stale = client.get("/api/v1/main-images/jd/models?status=stale").json()
    assert stale["total"] == 1
    assert stale["items"][0]["status"] == "stale"

    # 预览接口使用传入的临时配置，不落盘
    preview = client.post("/api/v1/main-images/jd/preview-config", json={
        "model_key": first_key, "template_id": template_id,
        "config": {"product_name": {"font_size": 44}},
    })
    assert preview.status_code == 200
    assert preview.headers["content-type"].startswith("image/png")
    with Image.open(io.BytesIO(preview.content)) as image:
        assert image.size == (1080, 1080)

    # 缩略图
    thumb = client.get(f"/api/v1/main-images/jd/output-thumb?model_key={first_key}&size=200")
    assert thumb.status_code == 200
    assert thumb.headers["content-type"].startswith("image/jpeg")

    # 单张下载带 attachment 文件名
    download = client.get(f"/api/v1/main-images/jd/output?model_key={first_key}&download=1")
    assert download.status_code == 200
    assert "attachment" in download.headers.get("content-disposition", "")

    # 批量 ZIP
    batch = client.post("/api/v1/main-images/jd/download-selected", json={"model_keys": [first_key]})
    assert batch.status_code == 200
    assert batch.headers["content-type"].startswith("application/zip")
    with zipfile.ZipFile(io.BytesIO(batch.content)) as archive:
        names = archive.namelist()
    assert len(names) == 1 and names[0].endswith(".png")


def test_upload_background_template_and_delete(jd_env):
    client = jd_env
    buffer = io.BytesIO()
    Image.new("RGBA", (900, 900), (240, 240, 240, 255)).save(buffer, "PNG")
    buffer.seek(0)
    uploaded = client.post(
        "/api/v1/main-images/jd/templates",
        data={"name": "带背景模板"},
        files={"file": ("bg.png", buffer.getvalue(), "image/png")},
    )
    assert uploaded.status_code == 200
    template = uploaded.json()
    assert template["image_url"]
    assert "background_mode" not in template["config"]
    image_response = client.get(template["image_url"])
    assert image_response.status_code == 200
    with Image.open(io.BytesIO(image_response.content)) as image:
        assert image.size == (1080, 1080)

    # 第二张模板自动成为当前，第一张取消 active
    second = _create_template(client, name="第二张").json()
    listed = client.get("/api/v1/main-images/jd/templates").json()
    assert listed["active_id"] == second["id"]
    them = {item["id"]: item for item in listed["items"]}
    assert them[template["id"]]["active"] is False
    assert them[second["id"]]["active"] is True

    # 设为当前
    activated = client.post(f"/api/v1/main-images/jd/templates/{template['id']}/activate")
    assert activated.status_code == 200
    assert activated.json()["active_id"] == template["id"]

    # 删除当前模板后，剩余模板自动接为当前
    deleted = client.post(f"/api/v1/main-images/jd/templates/{template['id']}/delete")
    assert deleted.status_code == 200
    assert deleted.json()["active_id"] == second["id"]
    assert client.get(f"/api/v1/main-images/jd/templates/{template['id']}/image").status_code == 404


def test_upload_rejects_non_square(jd_env):
    client = jd_env
    buffer = io.BytesIO()
    Image.new("RGBA", (900, 800), (20, 20, 20, 255)).save(buffer, "PNG")
    rejected = client.post(
        "/api/v1/main-images/jd/templates",
        data={"name": "非正方形"},
        files={"file": ("bg.png", buffer.getvalue(), "image/png")},
    )
    assert rejected.status_code == 422
    assert "正方形" in rejected.json()["detail"]


def test_model_filters_and_brand_counts(jd_env):
    client = jd_env
    filtered = client.get("/api/v1/main-images/jd/models?q=YOGA").json()
    assert filtered["total"] == 1
    assert filtered["items"][0]["model_name"].endswith("YOGA 14")
    brand = filtered["brands"][0]
    assert brand["brand"] == "联想" and brand["count"] == 2
    missing = client.get("/api/v1/main-images/jd/models?brand=联想&status=missing").json()
    assert missing["total"] == 2
    none = client.get("/api/v1/main-images/jd/models?q=不存在的型号").json()
    assert none["total"] == 0 and none["items"] == []


def test_restricted_white_assets_are_not_offered(jd_env, tmp_path, monkeypatch):
    import sqlite3

    gallery = tmp_path / "gallery.db"
    conn = sqlite3.connect(gallery)
    conn.execute("create table image_assets(id text, category text, asset_kind text, publish_state text)")
    conn.executemany("insert into image_assets values (?,?,?,?)", [
        ("asset_a", "laptop", "white", "restricted"),
        ("asset_b", "laptop", "white", "published"),
    ])
    conn.commit()
    conn.close()
    monkeypatch.setattr(server, "REAL_DB", gallery)
    jd_main.reset_catalog_cache()

    payload = jd_env.get("/api/v1/main-images/jd/models?limit=100").json()
    assert payload["total"] == 1
    assert payload["items"][0]["asset_id"] == "asset_b"
    assert payload["items"][0]["model_name"].endswith("YOGA 14")


def test_rename_keeps_revision_and_template_preview_image(jd_env):
    client = jd_env
    created = _create_template(client, name="旧名字").json()
    template_id = created["id"]

    renamed = client.post(f"/api/v1/main-images/jd/templates/{template_id}/rename",
                          json={"name": "新名字"})
    assert renamed.status_code == 200
    data = renamed.json()
    assert data["name"] == "新名字"
    assert data["revision"] == created["revision"] == 1
    assert data["active"] is True
    assert client.get("/api/v1/main-images/jd/templates").json()["items"][0]["name"] == "新名字"

    # 重命名不影响生成记录：不涨 revision，也不把已生成图变成待更新
    key = client.get("/api/v1/main-images/jd/models?limit=100").json()["items"][0]["key"]
    generated = client.post("/api/v1/main-images/jd/generate", json={"model_key": key})
    assert generated.status_code == 200 and generated.json()["status"] == "ok"
    again = client.post(f"/api/v1/main-images/jd/templates/{template_id}/rename",
                        json={"name": "再改一次"})
    assert again.status_code == 200 and again.json()["revision"] == 1
    assert client.get("/api/v1/main-images/jd/models?status=ok").json()["total"] == 1

    # 模板卡片缩略图 = 实际套用该模板后的效果图（480px JPEG）
    preview = client.get(f"/api/v1/main-images/jd/templates/{template_id}/preview-image")
    assert preview.status_code == 200
    assert preview.headers["content-type"].startswith("image/jpeg")
    with Image.open(io.BytesIO(preview.content)) as image:
        assert image.size == (480, 480)

    # 空名字拒绝
    assert client.post(f"/api/v1/main-images/jd/templates/{template_id}/rename",
                       json={"name": "   "}).status_code == 400
    assert client.post(f"/api/v1/main-images/jd/templates/{template_id}/rename",
                       json={"name": "x" * 61}).status_code == 400
    assert client.get("/api/v1/main-images/jd/templates").json()["items"][0]["name"] == "再改一次"


def test_delete_generated_main_removes_record_file_and_allows_regeneration(jd_env):
    client = jd_env
    template = _create_template(client).json()
    key = client.get("/api/v1/main-images/jd/models?limit=100").json()["items"][0]["key"]
    generated = client.post("/api/v1/main-images/jd/generate", json={"model_key": key})
    assert generated.status_code == 200 and generated.json()["status"] == "ok"
    output_url = generated.json()["output_url"].split("&t=")[0]
    assert client.get(output_url).status_code == 200
    assert client.get(f"/api/v1/main-images/jd/output-thumb?model_key={key}&size=200").status_code == 200

    deleted = client.post("/api/v1/main-images/jd/output/delete", json={"model_key": key})
    assert deleted.status_code == 200
    data = deleted.json()
    assert data["deleted"] is True and data["file_removed"] is True
    assert client.get(output_url).status_code == 404
    assert client.get(f"/api/v1/main-images/jd/output-thumb?model_key={key}&size=200").status_code == 404

    models = client.get("/api/v1/main-images/jd/models?limit=100").json()
    assert models["stats"]["ok"] == 0 and models["stats"]["missing"] == 2
    assert all(item["status"] == "missing" for item in models["items"])
    assert client.post("/api/v1/main-images/jd/output/delete", json={"model_key": key}).status_code == 404
    assert client.post("/api/v1/main-images/jd/output/delete", json={"model_key": ""}).status_code == 400

    # 删除后回到未生成，可以重新生成
    again = client.post("/api/v1/main-images/jd/generate", json={"model_key": key})
    assert again.status_code == 200 and again.json()["status"] == "ok"
    assert client.get("/api/v1/main-images/jd/models?status=ok").json()["total"] == 1
