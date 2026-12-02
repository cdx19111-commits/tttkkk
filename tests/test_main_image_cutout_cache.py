"""Cutout cache is reused across shops and nightly runs."""
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dev" / "main-image-service"))

import engine  # noqa: E402


def test_cutout_is_cached_by_source_sha(monkeypatch, tmp_path):
    source = tmp_path / "source.png"
    image = Image.new("RGB", (200, 200), "white")
    ImageDraw.Draw(image).rectangle((50, 30, 150, 170), fill="black")
    image.save(source)
    cache = tmp_path / "cache"
    monkeypatch.setattr(engine, "_CUTOUT_CACHE", cache)
    calls = {"n": 0}
    original = engine._cutout_product_uncached

    def counted(path, tolerance=14):
        calls["n"] += 1
        return original(path, tolerance)

    monkeypatch.setattr(engine, "_cutout_product_uncached", counted)

    first, first_stats = engine.cutout_product(source)
    second, second_stats = engine.cutout_product(source)

    assert calls["n"] == 1
    assert first.size == second.size
    assert first_stats["cropped_size"] == second_stats["cropped_size"]
    assert list(cache.glob("*.png"))
