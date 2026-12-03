"""No-template white mode, shared template toggle, display names and batch scoping."""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
VERSION = ROOT / "frontend-modules/douyin-main/versions/1.0.31"


def test_layout_editor_has_same_row_template_toggle():
    html = (VERSION / "index.html").read_text(encoding="utf-8")
    js = (VERSION / "module.js").read_text(encoding="utf-8")

    assert 'id="dyLayoutNoTemplate"' in html
    assert "去模板（白底）" in html
    assert "加模板" in js
    assert "async function toggleTemplateMode(" in js
    assert "function applyLayoutTemplateMode(" in js
    assert "/template-mode" in js
    assert 'textContent = enabled ? \'加模板\' : \'去模板（白底）\'' in js


def test_confirm_dialogs_are_in_page_modals():
    html = (VERSION / "index.html").read_text(encoding="utf-8")
    js = (VERSION / "module.js").read_text(encoding="utf-8")

    assert 'id="dyConfirm"' in html
    assert 'id="dyConfirmTitle"' in html
    assert "function dyConfirm(" in js
    assert "function dyAlert(" in js
    assert "window.confirm" not in js
    assert " alert(" not in js
    assert "是否立即重新生成" not in js
    assert "previewTemplate(data.id)" not in js
    assert "如需生成，请关闭编辑器" in js
    assert "当前有批量生成任务正在运行，请等任务结束后再删除模板" in js


def test_android_display_name_and_template_scoped_batch():
    js = (VERSION / "module.js").read_text(encoding="utf-8")

    assert "item.display_name || item.model_name" in js
    assert 'id="dyGenTemplateFilter"' in (VERSION / "index.html").read_text(encoding="utf-8")
    assert "syncGenerateTemplateFilter" in js
    assert "item.has_template !== false" in js
    assert "template_key: scopeTemplateKey" in js
    assert "only_with_template: true" in js


def test_editor_uses_original_product_and_disables_custom_text_in_no_template_mode():
    js = (VERSION / "module.js").read_text(encoding="utf-8")

    assert "background_mode === 'white'" in js
    assert "mode=original" not in js
    assert "$('dyLayoutTextInput').disabled = enabled" in js
    assert "无模板模式使用型号名" in js


def test_template_categories_match_business_catalogue():
    js = (VERSION / "module.js").read_text(encoding="utf-8")
    html = (VERSION / "index.html").read_text(encoding="utf-8")

    assert "tablet: '平板'" in js
    assert "laptop: '笔记本'" in js
    assert 'value="tablet"' in html
    assert 'value="laptop"' in html
    assert "android_tablet" not in js
    assert "other_digital" not in js
