"""Nightly auto task: template revisions, A-only scope, all shops."""
import asyncio
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dev" / "main-image-service"))
sys.path.insert(0, str(ROOT / "dev" / "main-image-service" / "tool"))

import server  # noqa: E402


class FakeRequest:
    def __init__(self, payload):
        self._payload = payload

    async def json(self):
        return self._payload


@pytest.fixture()
def service_db(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    template_dir = tmp_path / "templates"
    data_dir.mkdir()
    template_dir.mkdir()
    monkeypatch.setattr(server, "DATA_DIR", data_dir)
    monkeypatch.setattr(server, "TEMPLATE_DIR", template_dir)
    monkeypatch.setattr(server, "SERVICE_DB", data_dir / "main_images.db")
    server.init_db()
    with sqlite3.connect(server.SERVICE_DB) as conn:
        conn.execute("""insert into main_templates
            (scope, shop_id, category, name, image_path, config_json, version,
             revision, active, created_at)
            values ('shop', '129675602', 'ios_phone', '苹果手机', '/tmp/test.png',
                    '{"product_image": {}, "product_name": {}}', 1, 1, 1,
                    '2026-12-02T00:00:00')""")
        conn.commit()
    return server.SERVICE_DB


def test_template_revision_increments_only_on_content_change(service_db):
    with sqlite3.connect(service_db) as conn:
        row = conn.execute(
            "select id, revision from main_templates where category='ios_phone' limit 1"
        ).fetchone()
    template_id, before = row

    first = asyncio.run(server.update_template_config(
        template_id, FakeRequest({"product_name": {"text": "自动任务测试"}})))
    assert first["revision"] == before + 1

    # Saving the exact same layout again must not trigger a full category rerun.
    second = asyncio.run(server.update_template_config(
        template_id, FakeRequest({"product_name": {"text": "自动任务测试"}})))
    assert second["revision"] == first["revision"]


def test_revision_columns_exist_after_migration(service_db):
    with sqlite3.connect(service_db) as conn:
        template_cols = {row[1] for row in conn.execute("pragma table_info(main_templates)")}
        generated_cols = {row[1] for row in conn.execute("pragma table_info(generated_mains)")}
        categories = {row[0] for row in conn.execute("select distinct category from main_templates")}
    assert "revision" in template_cols
    assert "template_revision" in generated_cols
    assert categories == {"ios_phone"}
    assert not any(row[0] == "global" for row in sqlite3.connect(service_db).execute(
        "select scope from main_templates"))


def test_daily_task_runs_all_shops_but_skips_b_only_models(service_db, monkeypatch):
    class FakeTarget:
        def __init__(self, quality, template_key="ios_phone"):
            self.sources = [SimpleNamespace(quality=quality)]
            self.key = f"key-{quality}"
            self.template_key = template_key

    calls = []

    def fake_targets(shop_id):
        return [FakeTarget("A"), FakeTarget("B"), FakeTarget("A", "laptop")]

    def fake_generate(conn, target, force, run_id):
        calls.append((target.key, force))
        return {"status": "ok"}

    monkeypatch.setattr(server, "targets", fake_targets)
    monkeypatch.setattr(server, "generate_one", fake_generate)
    monkeypatch.setattr(server, "resolve_template",
                        lambda conn, shop, category: object() if category == "ios_phone" else None)

    counts = server._run_daily(["shop-a", "shop-b"])

    assert calls == [("key-A", False), ("key-A", False)]
    assert counts["ok"] == 2
    assert counts["skipped"] == 4


def test_backup_retention_keeps_newest_runs(monkeypatch, tmp_path):
    import os
    import time
    backup = tmp_path / "backups"
    backup.mkdir()
    for index in range(4):
        run = backup / f"run-{index}"
        run.mkdir()
        os.utime(run, (time.time() - index * 10, time.time() - index * 10))
    monkeypatch.setattr(server, "SERVICE_BACKUP", backup)
    monkeypatch.setenv("MAIN_IMAGE_BACKUP_KEEP_RUNS", "2")

    server._prune_backups()

    remaining = sorted(p.name for p in backup.iterdir())
    assert remaining == ["run-0", "run-1"]
