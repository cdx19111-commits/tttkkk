"""Chinese font face selection for generated main images."""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dev" / "main-image-service" / "tool"))

import utils  # noqa: E402


class FakeFont:
    def __init__(self, index):
        self.index = index

    def getname(self):
        names = [
            "Noto Sans CJK JP",
            "Noto Sans CJK KR",
            "Noto Sans CJK SC",
            "Noto Sans CJK TC",
        ]
        if self.index >= len(names):
            raise OSError("bad face")
        return (names[self.index], "Regular")


def _fake_truetype(monkeypatch):
    calls = []

    def fake(path, size, index=0):
        calls.append((str(path), size, index))
        if index > 3:
            raise OSError("bad face")
        return FakeFont(index)

    monkeypatch.setattr(utils.ImageFont, "truetype", fake)
    return calls


def test_ttc_uses_simplified_chinese_face(monkeypatch, tmp_path):
    font = tmp_path / "NotoSansCJK-Regular.ttc"
    font.write_bytes(b"fake collection")
    utils._FONT_INDEX_CACHE.clear()
    monkeypatch.delenv("MAIN_IMAGE_FONT_INDEX", raising=False)
    _fake_truetype(monkeypatch)

    assert utils.font_face_index(str(font)) == 2
    loaded = utils.load_font(str(font), 52)
    assert loaded.getname()[0] == "Noto Sans CJK SC"
    assert loaded.index == 2


def test_font_index_env_override(monkeypatch, tmp_path):
    font = tmp_path / "font.ttc"
    font.write_bytes(b"fake collection")
    utils._FONT_INDEX_CACHE.clear()
    monkeypatch.setenv("MAIN_IMAGE_FONT_INDEX", "1")
    _fake_truetype(monkeypatch)

    assert utils.font_face_index(str(font)) == 1


def test_resize_preserves_face_index(monkeypatch):
    calls = _fake_truetype(monkeypatch)
    font = SimpleNamespace(path="/tmp/font.ttc", index=2)

    resized = utils._reload_font(font, 36)

    assert resized.index == 2
    assert calls[-1][2] == 2


def test_single_face_font_stays_index_zero(monkeypatch, tmp_path):
    font = tmp_path / "NotoSansSC-Regular.otf"
    font.write_bytes(b"fake font")
    utils._FONT_INDEX_CACHE.clear()
    monkeypatch.delenv("MAIN_IMAGE_FONT_INDEX", raising=False)
    _fake_truetype(monkeypatch)

    assert utils.font_face_index(str(font)) == 0
