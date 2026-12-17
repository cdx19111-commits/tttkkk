"""Local-only API integration checks; all DB/session files are temporary."""
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TEMP = tempfile.TemporaryDirectory(prefix="gallery-coverage-api-")
BASE = Path(TEMP.name)
DB = BASE / "gallery.db"
POOL = BASE / "gaia_model_pool.json"
os.environ.update({"ASSET_ROOT": str(BASE), "ASSET_DB": str(DB), "THUMB_DIR": str(BASE / "thumbs"),
                   "GAIA_MODEL_POOL_PATH": str(POOL), "SESSION_DB": str(BASE / "sessions.db"),
                   "SESSION_COOKIE_SECURE": "0", "GALLERY_PASSWORD_HASH": "test-only-credential-epoch"})
POOL.write_text(json.dumps({"schema_version": 1, "generated_at": "test-snapshot",
                            "models": [{"model_id": "g1", "brand": "Apple", "model": "iPhone Test",
                                        "launch_year": 2024, "colors": ["黑色", "白色"]}]}), encoding="utf-8")
conn = sqlite3.connect(DB)
conn.execute("""create table image_assets(
    id text, category text, model_id text, standard_color text, quality_level text,
    asset_kind text, asset_type text, source_channel text, publish_state text, match_status text)""")
conn.executemany("insert into image_assets values(?,?,?,?,?,?,?,?,?,?)", [
    ("white-a", "phone", "g1", "黑色", "A", "white", "白底图", "feishu_white", None, "已匹配"),
    ("douyin", "phone", "g1", "白色", "A", "main", "抖音主图", "douyin", None, "已匹配"),
    ("low", "phone", "g1", "白色", "B", "white", "白底图", "feishu_white", None, "待处理"),
    ("unknown", "phone", "g1", "蓝色", "A", "", "未分类", "unknown", None, "待处理"),
])
conn.execute("create table douyin_gallery_items (item_id text primary key, size_bytes integer)")
conn.execute("create table douyin_gallery_folders (folder_id text primary key)")
conn.execute("insert into douyin_gallery_items values('dy-1', 123)")
conn.execute("insert into douyin_gallery_folders values('root')")
conn.commit(); conn.close()

from fastapi import HTTPException
from fastapi.testclient import TestClient
from app import main
from app.main import app
from app import assets_api, coverage_monitor
from app.coverage_service import app as coverage_app


@pytest.fixture(autouse=True)
def current_service_boundaries(monkeypatch, tmp_path):
    monkeypatch.setattr(assets_api, "ASSET_DB", DB)
    monkeypatch.setattr(main.storage_contract, "ASSET_DB", DB)
    assets_api.reset_schema_cache()
    main.storage_contract.reset_schema_cache()
    monkeypatch.setattr(coverage_monitor, "ASSET_DB", DB)
    monkeypatch.setattr(coverage_monitor, "POOL_PATH", POOL)
    coverage_monitor._CATEGORY_PARAMS_CACHE.clear()
    yield
    coverage_monitor._CATEGORY_PARAMS_CACHE.clear()
    assets_api.reset_schema_cache()
    main.storage_contract.reset_schema_cache()


def test_coverage_routes_open_access_and_count_only_white_a(tmp_path, monkeypatch):
    make_frontend_module(tmp_path)
    monkeypatch.setattr(main, "FRONTEND_MODULE_ROOT", tmp_path)
    anonymous = TestClient(app)
    # 2026-11-27 起入口鉴权取消：网关本地路由无需登录即可访问。
    assert anonymous.get("/frontend-modules/manifest.json").status_code == 200
    # 私有读服务仍必须由网关注入角色，未带角色一律 401。
    private_client = TestClient(coverage_app)
    private_client.headers["x-gallery-role"] = "business"
    assert TestClient(coverage_app).get("/api/v1/coverage-monitor").status_code == 401
    response = private_client.get("/api/v1/coverage-monitor?scope=post2021")
    assert response.status_code == 200
    data = response.json()
    assert data["summary"]["models_total"] == 1
    assert data["summary"]["combinations_total"] == 2
    assert data["summary"]["combinations_covered"] == 1
    assert data["summary"]["combinations_missing"] == 1
    assert data["summary"]["white_pool"]["white_A_records"] == 1
    assert data["items"][0]["color"] == "白色"
    pools = private_client.get("/api/v1/asset-pools").json()
    assert pools["overlapping_views"] is True
    counts = {p["id"]: p["asset_count"] for p in pools["pools"]}
    assert counts["white_A_visible"] == 1
    assert counts["douyin_main_separate"] == 1
    assert counts["douyin_marked_in_phone_base"] == 1
    assert anonymous.get("/").status_code == 200
    assert 'id="module-nav-items"' in anonymous.get("/").text
    manifest = anonymous.get("/frontend-modules/manifest.json").json()
    assert [item["id"] for item in manifest["modules"]] == ["coverage"]
    module_script = manifest["modules"][0]["script_url"]
    assert anonymous.get(module_script).status_code == 200


def make_frontend_module(root, module_id="coverage", version="1.0.0", surface=None):
    version_dir = root / module_id / "versions" / version
    version_dir.mkdir(parents=True)
    metadata = {
        "id": module_id, "version": version, "title": "覆盖监控",
        "subtitle": "缺口分析", "nav_label": "覆盖监控", "icon": "◉", "order": 20,
    }
    if surface:
        metadata["surface"] = surface
    (version_dir / "module.json").write_text(json.dumps(metadata), encoding="utf-8")
    for filename in main.MODULE_FILES:
        (version_dir / filename).write_text("<div></div>", encoding="utf-8")
    (root / module_id / "current").symlink_to(f"versions/{version}")
    return version_dir


def test_frontend_module_manifest_and_asset_routes_are_scoped(tmp_path, monkeypatch):
    make_frontend_module(tmp_path)
    (tmp_path / "broken").mkdir()
    monkeypatch.setattr(main, "FRONTEND_MODULE_ROOT", tmp_path)

    manifest = main.frontend_module_manifest()
    payload = json.loads(manifest.body)
    assert [item["id"] for item in payload["modules"]] == ["coverage"]
    response = main.frontend_module_asset("coverage", "1.0.0", "module.js")
    assert str(response.path).endswith("/coverage/versions/1.0.0/module.js")
    assert response.headers["cache-control"] == "private, max-age=31536000, immutable"


def test_route_surface_module_is_not_added_to_spa_manifest_and_docs_redirects(tmp_path, monkeypatch):
    version_dir = make_frontend_module(tmp_path, module_id="docs", surface="route")
    (version_dir / "index.html").write_text(
        '<link rel="stylesheet" href="module.css"><script src="module.js"></script>',
        encoding="utf-8",
    )
    monkeypatch.setattr(main, "FRONTEND_MODULE_ROOT", tmp_path)

    payload = json.loads(main.frontend_module_manifest().body)
    assert payload["modules"] == []
    response = main.api_guide()
    assert response.status_code == 302
    assert response.headers["location"] == "/frontend-modules/docs/1.0.0/index.html"

    anonymous = TestClient(app)
    page = anonymous.get("/docs", follow_redirects=False)
    assert page.status_code == 302
    assert page.status_code == 302
    module_page = anonymous.get(page.headers["location"])
    assert module_page.status_code == 200
    assert 'href="module.css"' in module_page.text
    assert 'src="module.js"' in module_page.text


@pytest.mark.parametrize(
    "module_id,version,filename",
    [("../other", "1.0.0", "module.js"),
     ("coverage", "../latest", "module.js"),
     ("coverage", "1.0.0", "../../main.py")],
)
def test_frontend_module_asset_rejects_traversal(tmp_path, monkeypatch, module_id, version, filename):
    make_frontend_module(tmp_path)
    monkeypatch.setattr(main, "FRONTEND_MODULE_ROOT", tmp_path)
    with pytest.raises(HTTPException) as error:
        main.frontend_module_asset(module_id, version, filename)
    assert error.value.status_code == 404


def test_frontend_module_current_symlink_cannot_escape_module_root(tmp_path, monkeypatch):
    module = tmp_path / "coverage"
    module.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "module.json").write_text(json.dumps({
        "id": "coverage", "version": "1.0.0", "title": "x",
        "subtitle": "x", "nav_label": "x", "icon": "x",
    }), encoding="utf-8")
    (module / "current").symlink_to(outside)
    monkeypatch.setattr(main, "FRONTEND_MODULE_ROOT", tmp_path)
    assert main._module_current_dir("coverage") is None


def test_model_table_keeps_full_models_and_strict_color_coverage(monkeypatch):
    monkeypatch.setattr(coverage_monitor, 'model_params_for', lambda mid: [{'name':'CPU','value':'test'}])
    result = coverage_monitor.model_asset_table(q='', offset=0, limit=25)
    assert result['total'] == 1
    row = result['items'][0]
    assert row['colors'] == ['黑色', '白色']
    assert row['missing_colors'] == ['白色']
    assert [image['id'] for image in row['images']] == ['white-a']
    assert row['model_params'][0]['value'] == 'test'
    assert coverage_monitor.model_asset_table(q='does-not-exist', offset=0, limit=25)['total'] == 0


def test_model_table_supports_tablet_watch_laptop(tmp_path, monkeypatch):
    """非手机品类：型号为第一维度，品牌/颜色/图片都是该型号的参数。"""
    pool = {
        "schema_version": 1,
        "generated_at": "tablet-snapshot",
        "models": [
            {"model_id": "t1", "brand": "华为（HUAWEI）", "model": "华为 MatePad Test",
             "colors": ["白色", "黑色"], "colors_dual_yes": [], "has_dual_yes": False},
            {"model_id": "t2", "brand": "Apple", "model": "iPad Test",
             "colors": [], "colors_dual_yes": [], "has_dual_yes": False},
        ],
    }
    (tmp_path / "gaia_model_pool_tablet.json").write_text(json.dumps(pool, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(coverage_monitor, "CATEGORY_POOL_ROOT", tmp_path)

    conn = sqlite3.connect(DB)
    conn.execute("alter table image_assets add column gaia_color text")
    conn.execute("alter table image_assets add column model_dir text")
    conn.execute("alter table image_assets add column brand_dir text")
    conn.executemany("insert into image_assets values(?,?,?,?,?,?,?,?,?,?,?,?,?)", [
        ("t-img-1", "tablet", "t1", "白色", "B", "white", "白底图", "feishu_white", "published", "已匹配", "", "", "华为"),
        ("t-img-2", "tablet", "t1", "", "B", "white", "白底图", "feishu_white", "published", "已匹配", "白色", "", "华为"),
        ("t-img-3", "tablet", "", "", "B", "white", "白底图", "feishu_white", "published", "待处理", "", "华为 擎云 C5", "华为"),
    ])
    conn.commit()
    conn.close()

    result = coverage_monitor.model_asset_table(category="tablet", q="", offset=0, limit=25)
    assert result["category"] == "tablet"
    assert result["total"] == 3
    by_model = {item["model"]: item for item in result["items"]}
    matepad = by_model["华为 MatePad Test"]
    assert matepad["brand"] == "华为"
    assert matepad["colors"] == ["白色", "黑色"]
    assert matepad["missing_colors"] == ["黑色"]
    assert [image["id"] for image in matepad["images"]] == ["t-img-1", "t-img-2"]

    coverage_client = TestClient(coverage_app)
    coverage_client.headers["x-gallery-role"] = "business"
    data = coverage_client.get("/api/v1/coverage-monitor?category=tablet&scope=all").json()
    assert data["category"] == "tablet"
    assert data["category_label"] == "平板电脑"
    assert data["coverage_basis"] == "A_white"
    assert data["summary"]["combinations_total"] == 2
    assert data["summary"]["combinations_covered"] == 0
    assert data["summary"]["combinations_missing"] == 2
    assert data["summary"]["quality_mix"] == {"A": 0, "B": 3, "X": 0, "other": 0}
    assert data["summary"]["models_without_colors"] == 1
    assert data["items_total"] == 2
    assert data["items"][0]["color"] == "白色"
    assert coverage_monitor._effective_colors(
        {"colors": ["黑", "白", "金"], "colors_dual_yes": ["黑"], "has_dual_yes": True},
        "laptop") == ["黑", "白", "金"]
    assert matepad["model_params"] == []
    unlinked = by_model["华为 擎云 C5"]
    assert unlinked["unlinked"] is True and unlinked["colors"] == []

    options = coverage_monitor.model_asset_table(category="tablet", options=True, offset=0, limit=25)["options"]
    assert "dir:华为 擎云 C5" in [option["model_id"] for option in options]
    huawei = coverage_monitor.model_asset_table(category="tablet", brand="华为", offset=0, limit=25)
    assert huawei["total"] == 2
    assert huawei["image_total"] == 3 and huawei["category_image_total"] == 3
    single = coverage_monitor.model_asset_table(category="tablet", model_id="t1", offset=0, limit=25)
    assert single["total"] == 1 and single["image_total"] == 2 and single["category_image_total"] == 3
    assert coverage_monitor.model_asset_table(category="tablet", q="matepad", offset=0, limit=25)["total"] == 1
    with pytest.raises(HTTPException) as error:
        coverage_monitor.model_asset_table(category="camera", offset=0, limit=25)
    assert error.value.status_code == 422


def test_non_phone_search_does_not_join_model_and_model_id(tmp_path, monkeypatch):
    pool = {"generated_at": "watch-snapshot", "models": [
        {"model_id": "w1", "brand": "华为", "model": "华为 WATCH FIT 3",
         "colors": ["黑色"], "colors_dual_yes": [], "has_dual_yes": False},
        {"model_id": "32801", "brand": "联想", "model": "联想 Watch Fit",
         "colors": ["银色"], "colors_dual_yes": [], "has_dual_yes": False},
    ]}
    (tmp_path / "gaia_model_pool_watch.json").write_text(json.dumps(pool, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(coverage_monitor, "CATEGORY_POOL_ROOT", tmp_path)
    result = coverage_monitor.model_asset_table(category="watch", q="WATCH FIT 3", offset=0, limit=25)
    assert [item["model"] for item in result["items"]] == ["华为 WATCH FIT 3"]
    assert result["image_total"] == 0 and result["category_image_total"] == 0


def test_model_table_attaches_ej_category_params(tmp_path, monkeypatch):
    pool = {"generated_at": "tablet-snapshot", "models": [
        {"model_id": "t1", "brand": "华为", "model": "华为 MatePad Test",
         "colors": ["白色"], "colors_dual_yes": [], "has_dual_yes": False},
        {"model_id": "t2", "brand": "Apple", "model": "iPad Test",
         "colors": [], "colors_dual_yes": [], "has_dual_yes": False},
    ]}
    (tmp_path / "gaia_model_pool_tablet.json").write_text(json.dumps(pool, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "model_params_tablet.json").write_text(json.dumps({
        "generated_at": "2026-12-03T14:30:00+08:00",
        "param_fields": ["屏幕尺寸", "处理器型号"],
        "models": {"t1": {
            "model_name": "华为 MatePad Test", "ej_id": "1", "mapping_method": "exact_norm",
            "params": [["屏幕尺寸", "11.5英寸"], ["处理器型号", "骁龙888"]],
        }},
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(coverage_monitor, "CATEGORY_POOL_ROOT", tmp_path)

    result = coverage_monitor.model_asset_table(category="tablet", offset=0, limit=25)
    assert result["param_fields"] == ["屏幕尺寸", "处理器型号"]
    assert result["params_snapshot_at"] == "2026-12-03T14:30:00+08:00"
    assert result["model_params_status"] == "ok"
    assert result["model_params_available"] is True
    by_model = {item["model"]: item for item in result["items"]}
    assert by_model["华为 MatePad Test"]["model_params"] == [
        {"name": "屏幕尺寸", "value": "11.5英寸"},
        {"name": "处理器型号", "value": "骁龙888"},
    ]
    assert by_model["iPad Test"]["model_params"] == []

    # 参数文件缺失：表格照常返回，只是没有参数列
    (tmp_path / "model_params_tablet.json").unlink()
    coverage_monitor._CATEGORY_PARAMS_CACHE.clear()
    missing = coverage_monitor.model_asset_table(category="tablet", offset=0, limit=25)
    assert missing["param_fields"] == [] and missing["model_params_available"] is False
    assert missing["model_params_status"] == "missing"


def test_model_table_survives_invalid_category_params(tmp_path, monkeypatch):
    pool = {"generated_at": "tablet-snapshot", "models": [
        {"model_id": "t1", "brand": "华为", "model": "华为 MatePad Test",
         "colors": [], "colors_dual_yes": [], "has_dual_yes": False},
    ]}
    (tmp_path / "gaia_model_pool_tablet.json").write_text(json.dumps(pool, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "model_params_tablet.json").write_text("{invalid", encoding="utf-8")
    monkeypatch.setattr(coverage_monitor, "CATEGORY_POOL_ROOT", tmp_path)
    result = coverage_monitor.model_asset_table(category="tablet", offset=0, limit=25)
    assert result["total"] >= 1
    assert result["param_fields"] == []
    assert result["model_params_status"] == "invalid"
    assert next(item for item in result["items"] if item["model_id"] == "t1")["model_params"] == []


def test_earphone_model_table_and_five_fields(tmp_path, monkeypatch):
    pool = {"generated_at": "earphone-snapshot", "models": [
        {"model_id": "e1", "brand": "Apple", "model": "苹果 AirPods Max",
         "colors": ["午夜蓝", "星光色"], "colors_dual_yes": [], "has_dual_yes": False,
         "earphone_attrs": {"佩戴方式，仅耳机有": ["头戴式"]}},
    ]}
    (tmp_path / "gaia_model_pool_earphone.json").write_text(json.dumps(pool, ensure_ascii=False), encoding="utf-8")
    fields = ["佩戴方式，仅耳机有", "蓝牙版本，仅耳机有", "类型，仅耳机、音响有",
              "插头类型，仅耳机有", "充电形式，仅耳机有"]
    (tmp_path / "model_params_earphone.json").write_text(json.dumps({
        "generated_at": "2026-12-17T14:00:00+08:00",
        "param_fields": fields,
        "models": {"e1": {"model_name": "苹果 AirPods Max", "params": [
            ["佩戴方式，仅耳机有", "头戴式"], ["充电形式，仅耳机有", "有线充电、无线充电"]]}},
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(coverage_monitor, "CATEGORY_POOL_ROOT", tmp_path)

    result = coverage_monitor.model_asset_table(category="earphone", offset=0, limit=25)
    assert result["category"] == "earphone" and result["category_label"] == "耳机"
    assert result["total"] == 1
    assert result["param_fields"] == fields
    assert result["model_params_status"] == "ok" and result["model_params_available"] is True
    item = result["items"][0]
    assert item["colors"] == ["午夜蓝", "星光色"]
    assert item["model_params"] == [
        {"name": "佩戴方式，仅耳机有", "value": "头戴式"},
        {"name": "充电形式，仅耳机有", "value": "有线充电、无线充电"},
    ]


def test_earphone_is_a_catalog_category():
    from app import categories
    assert categories.label("earphone") == "耳机"
    assert categories.get("earphone")["gaia_cat3"] == ("耳机/耳麦",)
    assert "earphone" in [item["id"] for item in categories.public_catalog()["categories"]]


def test_coverage_monitor_supports_earphone_pool(tmp_path, monkeypatch):
    pool = {"generated_at": "earphone-snapshot", "models": [
        {"model_id": "e1", "brand": "Apple", "model": "苹果 AirPods Max",
         "colors": ["午夜蓝", "星光色"], "colors_dual_yes": [], "has_dual_yes": False},
        {"model_id": "e2", "brand": "beats", "model": "Beats EP",
         "colors": ["蓝色"], "colors_dual_yes": [], "has_dual_yes": False},
    ]}
    (tmp_path / "gaia_model_pool_earphone.json").write_text(json.dumps(pool, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(coverage_monitor, "CATEGORY_POOL_ROOT", tmp_path)
    result = coverage_monitor.coverage_monitor(category="earphone", scope="all", q="", offset=0, limit=100, view="combinations")
    assert result["category"] == "earphone" and result["category_label"] == "耳机"
    assert result["summary"]["models_total"] == 2
    assert result["summary"]["combinations_total"] == 3
    assert result["summary"]["combinations_covered"] == 0
    assert result["summary"]["combinations_missing"] == 3


def test_coverage_monitor_supports_watch_pool(tmp_path, monkeypatch):
    pool = {"generated_at": "watch-snapshot", "models": [
        {"model_id": "w1", "brand": "Apple", "model": "Apple Watch Test",
         "colors": ["黑色", "白色"], "colors_dual_yes": ["黑色"], "has_dual_yes": True},
        {"model_id": "w2", "brand": "华为", "model": "华为 WATCH Test",
         "colors": ["银色"], "colors_dual_yes": [], "has_dual_yes": False},
    ]}
    (tmp_path / "gaia_model_pool_watch.json").write_text(json.dumps(pool, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(coverage_monitor, "CATEGORY_POOL_ROOT", tmp_path)
    result = coverage_monitor.coverage_monitor(category="watch", scope="all", q="", offset=0, limit=100, view="combinations")
    assert result["category"] == "watch" and result["category_label"] == "智能手表"
    assert result["summary"]["models_total"] == 2
    # w1 有双维=是行，只用是色“黑色”；w2 用全部颜色“银色”。
    assert result["summary"]["combinations_total"] == 2
    assert result["summary"]["combinations_covered"] == 0
    assert result["summary"]["combinations_missing"] == 2
    response = TestClient(coverage_app)
    response.headers["x-gallery-role"] = "business"
    parsed = response.get("/api/v1/coverage-monitor?category=watch&scope=all").json()
    assert parsed["category"] == "watch"
    assert parsed["category_label"] == "智能手表"
