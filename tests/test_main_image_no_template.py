"""Server-side no-template toggle, white generation and display names."""
import asyncio
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dev" / "main-image-service"))
sys.path.insert(0, str(ROOT / "dev" / "main-image-service" / "tool"))

import server  # noqa: E402
from engine import compose  # noqa: E402
from sample_config import FONT_PATH  # noqa: E402


class FakeRequest:
    def __init__(self, payload):
        self._payload = payload

    async def json(self):
        return self._payload


@pytest.fixture()
def template_db(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    template_dir = tmp_path / "templates"
    data_dir.mkdir()
    template_dir.mkdir()
    monkeypatch.setattr(server, "DATA_DIR", data_dir)
    monkeypatch.setattr(server, "TEMPLATE_DIR", template_dir)
    monkeypatch.setattr(server, "SERVICE_DB", data_dir / "main_images.db")
    server.init_db()
    with sqlite3.connect(server.SERVICE_DB) as conn:
        conn.execute("delete from main_templates")
        conn.commit()
    return template_dir


def _insert_source_template(template_dir):
    image = template_dir / "source.png"
    Image.new("RGB", (1080, 1080), (230, 240, 255)).save(image)
    config = {
        "product_image": {"center_x": 540, "center_y": 540, "max_width": 520,
                          "max_height": 650, "fit_mode": "contain"},
        "product_name": {"center_x": 540, "center_y": 150, "font_size": 52,
                         "color": "#1a1a1a", "max_width": 520, "align": "center",
                         "bold": True, "text": "自定义"},
        "template_path": str(image),
    }
    with closing(sqlite3.connect(server.SERVICE_DB)) as conn:
        cur = conn.execute(
            """insert into main_templates
               (scope, shop_id, category, name, image_path, config_json, version, active, created_at)
               values ('shop','129675602','ios_phone','苹果手机',?,?,1,1, '2026-11-30T00:00:00')""",
            (str(image), json.dumps(config, ensure_ascii=False)),
        )
        conn.commit()
        return cur.lastrowid


def test_template_mode_toggles_the_same_row_and_restores_text(template_db):
    source_id = _insert_source_template(template_db)
    image_path = Path(server.db().execute(
        "select image_path from main_templates where id=?", (source_id,)).fetchone()["image_path"])

    enabled = asyncio.run(server.set_template_mode(
        source_id, FakeRequest({"enabled": True, "product_name": {"center_y": 220}})))

    assert enabled["id"] == source_id
    assert enabled["version"] == 1
    assert enabled["active"] is True
    assert enabled["config"]["background_mode"] == "white"
    assert "use_original_product" not in enabled["config"]
    assert enabled["config"]["product_name"]["text"] == ""
    assert enabled["config"]["product_name"]["center_y"] == 220
    assert enabled["config"]["saved_product_name_text"] == "自定义"
    assert Path(enabled["config"]["template_path"]) == image_path
    with closing(sqlite3.connect(server.SERVICE_DB)) as conn:
        assert conn.execute("select count(*) from main_templates").fetchone()[0] == 1

    disabled = asyncio.run(server.set_template_mode(
        source_id, FakeRequest({"enabled": False})))

    assert disabled["id"] == source_id
    assert disabled["version"] == 1
    assert "background_mode" not in disabled["config"]
    assert "use_original_product" not in disabled["config"]
    assert disabled["config"]["product_name"]["text"] == "自定义"
    assert disabled["config"]["product_name"]["center_y"] == 220
    with closing(sqlite3.connect(server.SERVICE_DB)) as conn:
        assert conn.execute("select count(*) from main_templates").fetchone()[0] == 1


def test_template_mode_is_idempotent(template_db):
    source_id = _insert_source_template(template_db)
    first = asyncio.run(server.set_template_mode(source_id, FakeRequest({"enabled": True})))
    second = asyncio.run(server.set_template_mode(source_id, FakeRequest({"enabled": True})))
    assert first["config"]["saved_product_name_text"] == "自定义"
    assert second["config"]["saved_product_name_text"] == "自定义"
    assert second["version"] == 1


@pytest.mark.parametrize("target,expected", [
    (SimpleNamespace(model_name="iPhone 11", brand_label="苹果", brand="apple"), "iPhone 11"),
    (SimpleNamespace(model_name="iPad 10", brand_label="苹果", brand="apple"), "iPad 10"),
    (SimpleNamespace(model_name="X9", brand_label="小米", brand="xiaomi"), "小米 X9"),
    (SimpleNamespace(model_name="小米 14", brand_label="小米", brand="xiaomi"), "小米 14"),
    (SimpleNamespace(model_name="K80", brand_label="Redmi", brand="redmi"), "Redmi K80"),
    (SimpleNamespace(model_name="Galaxy S24", brand_label="三星", brand="samsung"), "三星 Galaxy S24"),
])
def test_display_model_name(target, expected):
    assert server.display_model_name(target) == expected


def test_compose_white_mode_uses_white_canvas():
    if not Path(FONT_PATH).is_file():
        pytest.skip("本机没有模板字体")
    cfg = {
        "global": {"font_path": FONT_PATH, "bg_mode": "white", "prefer_ai_remove_bg": False},
        "templates": {"test": {
            "background_mode": "white",
            "template_path": "/does/not/exist.png",
            "product_image": {"center_x": 540, "center_y": 540, "max_width": 400,
                              "max_height": 400, "fit_mode": "contain"},
            "product_name": {"center_x": 540, "center_y": 150, "font_size": 52,
                             "color": "#000000", "max_width": 520, "align": "center",
                             "bold": True},
        }},
    }
    product = Image.new("RGBA", (400, 400), (255, 0, 0, 255))
    image = compose("test", product, "小米 X9", cfg)
    assert image.size == (1080, 1080)
    assert image.getpixel((0, 0))[:3] == (255, 255, 255)
    assert image.getpixel((540, 540))[:3] == (255, 0, 0)


def test_delete_template_blocked_while_batch_running(template_db):
    source_id = _insert_source_template(template_db)
    with sqlite3.connect(server.SERVICE_DB) as conn:
        conn.execute(
            """insert into runs(run_id, scope, started_at, status, counts_json)
               values ('run-test', 'shop', '2026-11-30T00:00:00', 'running', '{}')""")
        conn.commit()

    server.RUN_LOCK.acquire()
    try:
        with pytest.raises(server.HTTPException) as blocked:
            server.delete_template(source_id)
        assert blocked.value.status_code == 409
        assert "批量生成任务" in blocked.value.detail
    finally:
        server.RUN_LOCK.release()

    # A stale "running" row without a live lock must not block deletion.
    assert server.delete_template(source_id)["ok"] is True
