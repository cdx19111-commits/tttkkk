"""把配音时间轴渲染成 1080x1920 透明字幕条，供 FFmpeg 按时间叠加。"""
from __future__ import annotations

import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import config

W, H = config.VIDEO_W, config.VIDEO_H
FONT_PATH = next((p for p in [
    config.FONT_BOLD_CANDIDATES[1] if len(config.FONT_BOLD_CANDIDATES) > 1 else "",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
] if p and Path(p).is_file()), "")


def _font(size: int):
    if not FONT_PATH:
        raise RuntimeError("找不到字幕字体")
    index = 2 if "Hiragino" in Path(FONT_PATH).name and "GB" in FONT_PATH else 0
    return ImageFont.truetype(FONT_PATH, size, index=index)


def _wrap(text: str, font, max_width: int) -> list[str]:
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9.+/%-]*(?:英寸|毫安时|毫安|毫米|赫兹|万|亿|克|瓦|倍)?|.", text)
    lines, current = [], ""
    for token in tokens:
        trial = current + token
        if font.getlength(trial) <= max_width or not current:
            current = trial
        else:
            lines.append(current)
            current = token
    if current:
        lines.append(current)
    return lines


def render_subtitles(job_dir: Path, cues: list[dict]) -> list[Path]:
    out_dir = job_dir / "subs"
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for index, cue in enumerate(cues):
        text = re.sub(r"\s+", "", str(cue.get("text") or ""))
        size = 54 if len(text) <= 15 else (46 if len(text) <= 20 else 40)
        font = _font(size)
        lines = _wrap(text, font, 980)
        if len(lines) > 2:
            lines = lines[:2]
            lines[-1] = lines[-1][:-1] + "…"
        line_h = int(size * 1.32)
        padding_x, padding_y = 36, 20
        widths = [font.getlength(line) for line in lines]
        box_w = int(max(widths) + padding_x * 2)
        box_h = line_h * len(lines) + padding_y * 2 + 10
        canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(canvas)
        x = (W - box_w) // 2
        y = 1625 if len(lines) == 1 else 1585
        # 柔和阴影 + 半透明底
        shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        sd.rounded_rectangle((x + 4, y + 8, x + box_w + 4, y + box_h + 8), radius=20,
                             fill=(0, 0, 0, 120))
        canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(10)))
        draw = ImageDraw.Draw(canvas)
        draw.rounded_rectangle((x, y, x + box_w, y + box_h), radius=20,
                               fill=(5, 9, 18, 196), outline=(77, 141, 255, 130), width=2)
        ty = y + padding_y
        for line in lines:
            tw = font.getlength(line)
            draw.text(((W - tw) / 2, ty), line, font=font, fill=(255, 255, 255),
                      stroke_width=2, stroke_fill=(0, 0, 0, 220))
            ty += line_h
        path = out_dir / f"sub_{index:02d}.png"
        canvas.save(path, "PNG")
        paths.append(path)
    return paths
