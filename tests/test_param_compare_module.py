"""型号参数对比模块（param-compare）的静态契约测试。

不依赖 FastAPI 运行环境：直接校验版本目录、清单与挂载约定，
防止发布一个页面/脚本对不上、或缺少 mount 导出的模块包。
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE_ROOT = ROOT / "frontend-modules" / "param-compare"
REQUIRED_IDS = ("pcSlotLeft", "pcSlotRight", "pcLeftName", "pcRightName",
                "pcBrands", "pcModels", "pcModelSearch", "pcModelCount",
                "pcParamBtn", "pcParamPop", "pcParamList", "pcParamSearch",
                "pcTable", "pcTableBody", "pcPreview", "pcModal", "pcModalBody", "pcDownload")


def test_current_points_to_a_complete_version_directory():
    current = MODULE_ROOT / "current"
    assert current.is_symlink(), "current 必须是指向版本目录的符号链接"
    target = current.resolve()
    assert target.parent == MODULE_ROOT / "versions"
    assert target.name == json.loads((current / "module.json").read_text(encoding="utf-8"))["version"]
    for filename in ("module.json", "index.html", "module.js", "module.css"):
        assert (current / filename).is_file()
        assert (current / filename).stat().st_size > 0


def test_manifest_is_valid_for_the_gallery_loader():
    metadata = json.loads((MODULE_ROOT / "current" / "module.json").read_text(encoding="utf-8"))
    assert metadata["id"] == "param-compare"
    assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", metadata["version"])
    assert isinstance(metadata["order"], int)
    assert metadata.get("surface", "view") == "view"
    for key in ("title", "subtitle", "nav_label", "icon"):
        assert isinstance(metadata[key], str) and 0 < len(metadata[key]) <= 120


def test_script_exports_mount_and_stays_inside_its_root():
    script = (MODULE_ROOT / "current" / "module.js").read_text(encoding="utf-8")
    assert re.search(r"export function mount\(rootElement", script)
    # 模块只操作传入的 root，不抓页面全局元素
    assert "document.getElementById" not in script
    assert "document.querySelector('#" not in script


def test_page_markup_contains_every_element_the_script_uses():
    html = (MODULE_ROOT / "current" / "index.html").read_text(encoding="utf-8")
    for element_id in REQUIRED_IDS:
        assert f'id="{element_id}"' in html, f"index.html 缺少 #{element_id}"
