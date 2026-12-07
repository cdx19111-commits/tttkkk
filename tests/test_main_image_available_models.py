import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dev" / "main-image-service"))

import server  # noqa: E402


def _target(name, key, category, template_key, qualities, colors):
    sources = [SimpleNamespace(quality=q, color=c) for q, c in zip(qualities, colors)]
    return SimpleNamespace(model_name=name, key=key, brand_label="Apple",
                           brand="apple", category=category,
                           template_key=template_key, sources=sources)


def test_available_models_reports_template_and_main_coverage(monkeypatch, tmp_path):
    service_db = tmp_path / "main_images.db"
    conn = sqlite3.connect(service_db)
    conn.executescript("""
        create table main_templates(scope text, shop_id text, category text, active integer);
        create table generated_mains(shop_id text, model_key text, status text, output_path text);
    """)
    conn.execute("insert into main_templates values ('shop','s1','laptop',1)")
    conn.execute("insert into generated_mains values ('s1','apple:macbookair24','ok','out/mac.png')")
    conn.execute("insert into generated_mains values ('s1','apple:macbookair23','ok','out/missing.png')")
    conn.commit(); conn.close()
    out = tmp_path / "out"; out.mkdir(); (out / "mac.png").write_bytes(b"png")

    targets = [
        _target("MacBook Air 24年 13寸", "apple:macbookair24", "laptop", "laptop",
                ["A", "A"], ["银色", "深空灰色"]),
        _target("MacBook Air 22年 13寸", "apple:macbookair22", "laptop", "laptop",
                ["A"], ["银色"]),
        _target("MacBook Air 23年 13寸", "apple:macbookair23", "laptop", "laptop",
                ["A"], ["银色"]),
        _target("iPad 10", "apple:ipad10", "tablet", "tablet", ["A"], ["银色"]),
    ]
    monkeypatch.setattr(server, "SERVICE_V03", tmp_path)
    monkeypatch.setattr(server, "targets", lambda shop_id: targets)

    def fake_db():
        connection = sqlite3.connect(service_db)
        connection.row_factory = sqlite3.Row
        return connection

    monkeypatch.setattr(server, "db", fake_db)

    result = server.available_models(shop_id="s1", q="MacBook", limit=20)

    assert result["total"] == 3
    by_key = {item["model_key"]: item for item in result["items"]}
    first = by_key["apple:macbookair24"]
    assert first["template_found"] is True
    assert first["template_active"] is True
    assert first["a_level_white_count"] == 2
    assert first["generated_main_found"] is True
    assert first["color_count"] == 2
    assert first["color_matched_count"] == 2
    assert first["blocked_reason"] == ""
    second = by_key["apple:macbookair22"]
    assert second["generated_main_found"] is False
    assert second["blocked_reason"] == "no_generated_main"
    third = by_key["apple:macbookair23"]
    assert third["generated_main_found"] is False
    assert third["blocked_reason"] == "generated_file_missing"
