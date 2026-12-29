import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_unified_platform_module_is_complete_and_versioned():
    version = ROOT / "frontend-modules/asset-platform/versions/1.0.3"
    meta = json.loads((version / "module.json").read_text(encoding="utf-8"))
    assert meta["id"] == "asset-platform"
    assert meta["title"] == meta["nav_label"] == "图片资产管理平台"
    assert all((version / name).is_file() for name in ("index.html", "module.js", "module.css"))
    html = (version / "index.html").read_text(encoding="utf-8")
    js = (version / "module.js").read_text(encoding="utf-8")
    assert all(label in html for label in ("A 池", "B 池", "C 池", "apSuggestions"))
    assert "/frontend-modules/white-gallery/1.0.3/index.html" in js
    assert "/frontend-modules/white-gallery/1.0.3/module.js" in js
    css = (version / "module.css").read_text(encoding="utf-8")
    assert "/frontend-modules/white-gallery/1.0.3/module.css" in css
    assert "data-view=\"library\"" in js
    assert "data-view=\"white-gallery\"" in js
    # B/C keep their existing keyword search contract; no new facet filters are added.
    assert "request(`/${platform.pool}/items?${params.toString()}`)" in js
    assert "params.set('brand'" not in js and "params.set('color'" not in js
    assert all(path in js for path in (
        "/api/v1/images-facets", "/api/v1/brand-tree", "/api/v1/pool-management/",
        "/assets/${encodeURIComponent(platform.current.asset_id)}/pool",
    ))
    assert "const $ = (id, root) => root.querySelector" in js
    assert "platform.poolCounts?.A" in js
    assert "#decisions" in js and "#white-gallery" in js


def test_api_guide_lists_pool_api_from_live_openapi():
    version = ROOT / "frontend-modules/docs/versions/1.0.3"
    meta = json.loads((version / "module.json").read_text(encoding="utf-8"))
    html = (version / "index.html").read_text(encoding="utf-8")
    js = (version / "module.js").read_text(encoding="utf-8")
    assert meta["version"] == "1.0.3" and meta["surface"] == "route"
    assert 'id="apiInventory"' in html and "/openapi.json" in js
    assert "/api/v1/pool-management/{pool}/items" in js
    assert "当前接口清单" in html and "Swagger 接口详情" in html
    assert "model_exact" in html and "model_source" in html
    assert "asset_kind" in html and "asset_type" in html and "white" in html
    assert '"/api/v1/coverage/{model_id}": "读取单个 Gaia 型号的标准颜色覆盖情况"' in js


def test_current_platform_resolves_white_gallery_release_from_manifest():
    version = ROOT / "frontend-modules/asset-platform/versions/1.0.4"
    js = (version / "module.js").read_text()
    css = (version / "module.css").read_text()
    assert "/frontend-modules/manifest.json" in js
    assert "galleryModule.html_url" in js
    assert "galleryModule.script_url" in js
    assert "galleryModule.style_url" in js
    assert "/white-gallery/1.0.3/" not in js + css


def test_current_platform_uses_one_model_table_for_all_categories():
    version = ROOT / "frontend-modules/asset-platform/versions/1.1.14"
    meta = json.loads((version / "module.json").read_text(encoding="utf-8"))
    assert meta["version"] == "1.1.14"
    js = (version / "module.js").read_text(encoding="utf-8")
    html = (version / "index.html").read_text(encoding="utf-8")
    # 型号表覆盖全部品类，型号是第一列，图片也作为型号参数展示
    assert "category: categorySelect.value" in js
    assert "options: 'true'" in js and "facetsParams.set('category'" in js
    assert "['型号','品牌','Gaia 标准颜色','已有颜色图片','缺图颜色'" in js
    assert "图片读取当前 A 级白底图库" in js and "图片读取当前已发布白底图库" in js
    assert "category_image_total" in js and "visibleImages" in js
    assert "data.param_fields" in js and "paramsNote" in js
    assert "按型号查看白底图片" in html
    # 不再加载 white-gallery 图片库
    assert "/frontend-modules/manifest.json" not in js
    assert "platform.gallery" not in js


def test_asset_platform_1_1_17_has_earphone_option_and_param_columns():
    version = ROOT / "frontend-modules/asset-platform/versions/1.1.17"
    meta = json.loads((version / "module.json").read_text(encoding="utf-8"))
    js = (version / "module.js").read_text(encoding="utf-8")
    assert meta["version"] == "1.1.17"
    assert '<option value="earphone">耳机</option>' in js
    assert "data.param_fields" in js


def test_asset_platform_1_1_18_uses_logo_mark_as_favicon():
    version = ROOT / "frontend-modules/asset-platform/versions/1.1.18"
    meta = json.loads((version / "module.json").read_text(encoding="utf-8"))
    js = (version / "module.js").read_text(encoding="utf-8")
    assert meta["version"] == "1.1.18"
    assert "function installFaviconFromLogo()" in js
    assert "document.querySelector('.logo-mark')" in js
    assert "link.rel = 'icon'" in js
    assert "canvas.toDataURL('image/png')" in js
    assert (ROOT / "frontend-modules/asset-platform/current").resolve() == version.resolve()


def test_coverage_1_3_2_adds_earphone_card():
    version = ROOT / "frontend-modules/coverage/versions/1.3.2"
    meta = json.loads((version / "module.json").read_text(encoding="utf-8"))
    js = (version / "module.js").read_text(encoding="utf-8")
    assert meta["version"] == "1.3.2"
    assert "耳机" in meta["subtitle"]
    assert "earphone: {label: '耳机'}" in js
    assert "'phone', 'tablet', 'laptop', 'earphone'" in js


def test_coverage_1_3_3_adds_watch_card():
    version = ROOT / "frontend-modules/coverage/versions/1.3.3"
    meta = json.loads((version / "module.json").read_text(encoding="utf-8"))
    js = (version / "module.js").read_text(encoding="utf-8")
    assert meta["version"] == "1.3.3"
    assert "手表" in meta["subtitle"]
    assert "watch: {label: '手表'}" in js
    assert "'phone', 'tablet', 'laptop', 'earphone', 'watch'" in js
    assert "coverageCategory === 'watch'" in js


def test_coverage_1_3_4_is_fluid_five_cards_and_removes_year_scope_switch():
    version = ROOT / "frontend-modules/coverage/versions/1.3.4"
    meta = json.loads((version / "module.json").read_text(encoding="utf-8"))
    html = (version / "index.html").read_text(encoding="utf-8")
    js = (version / "module.js").read_text(encoding="utf-8")
    css = (version / "module.css").read_text(encoding="utf-8")
    assert meta["version"] == "1.3.4"
    assert "coverageScopeSwitch" not in html and "2021 年及以后" not in html and "盖亚全量" not in html
    assert "coverageScope" not in js and "post2021" not in js
    assert "2021" not in js and "盖亚全量" not in js
    assert "data-coverage-scope" not in js
    assert "scope: 'all'" in js
    assert "max-width: none" in css
    assert ".coverage-scope-switch" not in css
    assert "grid-template-columns: repeat(5, minmax(0, 1fr))" in css
    assert "min-width: 900px" in css
    assert (ROOT / "frontend-modules/coverage/current").resolve() == version.resolve()
