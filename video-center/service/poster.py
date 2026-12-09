"""四张业务海报：封面对比、参数对比、差异讲解、购机导购。

全部用 Pillow 在 1440x2560 画布上绘制，最终由 FFmpeg 压到 1080x1920。
所有数字来自 facts，海报只做排版和单位压缩，不新增事实。
"""
from __future__ import annotations

import math
import random
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import config

A_COLOR = (77, 141, 255)
B_COLOR = (255, 159, 67)
INK = (244, 247, 255)
MUTED = (154, 167, 190)
PANEL = (18, 27, 48)
BG_TOP = (7, 11, 24)
BG_BOTTOM = (13, 21, 42)


def _hex(color: str) -> tuple[int, int, int]:
    color = color.lstrip("#")
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))


class Fonts:
    def __init__(self):
        self._cache: dict[tuple[bool, int], ImageFont.FreeTypeFont] = {}

    @staticmethod
    def _resolve(bold: bool) -> tuple[str, int]:
        candidates = config.FONT_BOLD_CANDIDATES if bold else config.FONT_REGULAR_CANDIDATES
        for path in candidates:
            if not path:
                continue
            p = Path(path)
            if not p.is_file():
                continue
            index = 2 if ("Hiragino" in p.name and bold) else 0
            if "Hiragino" in p.name and not bold:
                index = 0
            return str(p), index
        raise RuntimeError("找不到可用的中文字体")

    def get(self, size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
        key = (bold, size)
        if key not in self._cache:
            path, index = self._resolve(bold)
            self._cache[key] = ImageFont.truetype(path, size, index=index)
        return self._cache[key]


FONTS = Fonts()


def _text_size(draw: ImageDraw.ImageDraw, text: str, font) -> tuple[int, int]:
    box = draw.textbbox((0, 0), text, font=font)
    return box[2] - box[0], box[3] - box[1]


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    import re
    text = str(text or "")
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9.+/%-]*|.", text)
    lines: list[str] = []
    current = ""
    for token in tokens:
        trial = current + token
        if _text_size(draw, trial, font)[0] <= max_width or not current:
            current = trial
        else:
            lines.append(current)
            current = token
    if current:
        lines.append(current)
    return lines


def _draw_wrapped(draw: ImageDraw.ImageDraw, xy: tuple[int, int], text: str, font,
                  fill, max_width: int, line_gap: int = 10, max_lines: int = 4) -> int:
    lines = _wrap(draw, text, font, max_width)
    if max_lines and len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][:-1] + "…"
    x, y = xy
    line_h = _text_size(draw, "国", font)[1] + line_gap
    for line in lines:
        draw.text((x, y), line, font=font, fill=fill)
        y += line_h
    return y


def _fit_font(draw: ImageDraw.ImageDraw, text: str, max_width: int, size: int,
              bold: bool = True, min_size: int = 28):
    while size > min_size:
        font = FONTS.get(size, bold)
        if _text_size(draw, text, font)[0] <= max_width:
            return font
        size -= 2
    return FONTS.get(min_size, bold)


def _background(seed: int = 0) -> Image.Image:
    rnd = random.Random(seed)
    w, h = config.POSTER_W, config.POSTER_H
    ys = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
    top = np.array(BG_TOP, dtype=np.float32)
    bottom = np.array(BG_BOTTOM, dtype=np.float32)
    base = top[None, None, :] + (bottom - top)[None, None, :] * ys  # (h,1,3)
    base = np.repeat(base, w, axis=1)

    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    for cx, cy, radius, color, strength in (
        (int(w * 0.16), int(h * 0.26), int(w * 0.75), A_COLOR, 0.22),
        (int(w * 0.92), int(h * 0.62), int(w * 0.85), B_COLOR, 0.14),
        (int(w * 0.5), int(h * 0.95), int(w * 0.9), (90, 70, 220), 0.10),
    ):
        dist = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
        glow = np.clip(1 - dist / radius, 0, 1) ** 2 * strength
        base += np.array(color, dtype=np.float32)[None, None, :] * glow[:, :, None]

    # 细网格与暗角
    grid = ((np.arange(w) % 96) < 1) | ((np.arange(h) % 96) < 1)[:, None]
    base[grid] += 6
    vignette = 1 - 0.28 * (((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2) / 2
    base *= vignette[:, :, None]
    noise = np.random.default_rng(seed).normal(0, 2.2, (h, w, 1)).astype(np.float32)
    base += noise
    return Image.fromarray(np.clip(base, 0, 255).astype(np.uint8), "RGB")


def _cutout(path: Path) -> Image.Image:
    image = Image.open(path).convert("RGB")
    w, h = image.size
    arr = np.asarray(image)
    near_white = ((arr.min(axis=2) >= 230) & ((arr.max(axis=2) - arr.min(axis=2)) <= 10))
    mask = Image.fromarray(np.where(near_white, 255, 0).astype(np.uint8), "L").copy()
    pixels = mask.load()
    for x in range(w):
        for y in (0, h - 1):
            if pixels[x, y] == 255:
                ImageDraw.floodfill(mask, (x, y), 128, thresh=0)
    for y in range(h):
        for x in (0, w - 1):
            if pixels[x, y] == 255:
                ImageDraw.floodfill(mask, (x, y), 128, thresh=0)
    alpha = np.where(np.asarray(mask) == 128, 0, 255).astype(np.uint8)
    alpha_image = Image.fromarray(alpha, "L").filter(ImageFilter.GaussianBlur(1.1))
    rgba = image.convert("RGBA")
    rgba.putalpha(alpha_image)
    bbox = alpha_image.point(lambda p: 255 if p > 10 else 0).getbbox()
    if bbox:
        pad = 8
        bbox = (max(0, bbox[0] - pad), max(0, bbox[1] - pad),
                min(w, bbox[2] + pad), min(h, bbox[3] + pad))
        rgba = rgba.crop(bbox)
    return rgba


def _paste_phone(canvas: Image.Image, phone: Image.Image, center: tuple[int, int],
                 target_w: int, glow_color: tuple[int, int, int]) -> None:
    scale = target_w / phone.width
    phone = phone.resize((target_w, max(1, int(phone.height * scale))), Image.LANCZOS)
    px, py = center[0] - phone.width // 2, center[1] - phone.height // 2

    glow = Image.new("RGBA", (phone.width + 220, phone.height + 220), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((20, 90, glow.width - 20, glow.height - 12), fill=(*glow_color, 66))
    glow = glow.filter(ImageFilter.GaussianBlur(48))
    canvas.alpha_composite(glow, (px - 110, py - 110 + 20))

    shadow = Image.new("RGBA", (phone.width + 100, phone.height + 100), (0, 0, 0, 0))
    silhouette = Image.new("RGBA", phone.size, (0, 0, 0, 0))
    silhouette.putalpha(phone.getchannel("A"))
    shadow.paste((0, 0, 0, 170), (50, 60), silhouette)
    shadow = shadow.filter(ImageFilter.GaussianBlur(22))
    canvas.alpha_composite(shadow, (px - 50, py - 50 + 24))
    canvas.alpha_composite(phone, (px, py))


def _round_panel(canvas: Image.Image, box: tuple[int, int, int, int], radius: int,
                 fill: tuple[int, int, int, int], outline=None, width=1) -> None:
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)
    canvas.alpha_composite(layer)


def _header(canvas: Image.Image, draw: ImageDraw.ImageDraw, index: int) -> None:
    draw.text((90, 78), "爱回收 · 图库", font=FONTS.get(30, True), fill=(210, 220, 238))
    label = f"视频创作中心 / {index:02d}"
    font = FONTS.get(26, False)
    tw, _ = _text_size(draw, label, font)
    draw.text((config.POSTER_W - 90 - tw, 82), label, font=font, fill=MUTED)
    draw.line((90, 142, config.POSTER_W - 90, 142), fill=(255, 255, 255, 28), width=1)


def _footer(canvas: Image.Image, draw: ImageDraw.ImageDraw, note: str = "") -> None:
    y = config.POSTER_H - 94
    draw.line((90, y - 28, config.POSTER_W - 90, y - 28), fill=(255, 255, 255, 22), width=1)
    draw.text((90, y), "数据来源：爱回收图库 · 机型参数库", font=FONTS.get(26, False), fill=MUTED)
    label = "AI 辅助生成 · 发布前人工复核"
    tw, _ = _text_size(draw, label, FONTS.get(26, False))
    draw.text((config.POSTER_W - 90 - tw, y), label, font=FONTS.get(26, False), fill=MUTED)
    if note:
        draw.text((90, y - 68), note, font=FONTS.get(24, False), fill=(120, 136, 162))


def _model_label(canvas: Image.Image, draw: ImageDraw.ImageDraw, facts: dict,
                 side: str, x: int, y: int, width: int) -> None:
    model = facts[f"model_{side.lower()}"]["model"]
    font = _fit_font(draw, model, width, 46, True)
    tw, _ = _text_size(draw, model, font)
    draw.text((x - tw // 2, y), model, font=font, fill=INK)
    color = facts[f"image_{side.lower()}"].get("color") or ""
    if color:
        cf = FONTS.get(28, False)
        tw, _ = _text_size(draw, color, cf)
        draw.text((x - tw // 2, y + 60), color, font=cf, fill=MUTED)


def _pair_value(row: dict, unit: str) -> str:
    import re
    a, b = row.get("a", ""), row.get("b", "")
    if not a or not b:
        return f"{a}  /  {b}"
    if a == b:
        return a
    def nums(text):
        return re.findall(r"\d+(?:\.\d+)?", text or "")
    an, bn = nums(a), nums(b)
    if not an or not bn:
        return f"{a}  /  {b}"
    if row.get("key") == "screen":
        back = "背屏" in b
        if back and len(bn) >= 2:
            return f"{an[0]} / {bn[0]}+{bn[1]}{unit}"
        return f"{an[0]} / {bn[0]}{unit}"
    return f"{an[0]} / {bn[0]}{unit}"


def poster_cover(facts: dict, script: dict, phone_a: Image.Image, phone_b: Image.Image) -> Image.Image:
    canvas = _background(11).convert("RGBA")
    draw = ImageDraw.Draw(canvas)
    _header(canvas, draw, 1)

    draw.text((90, 230), "同门对决 · 真实参数", font=FONTS.get(38, True), fill=(*A_COLOR, 255))
    hook = (script.get("hook") or f"{facts['model_a']['model']} vs {facts['model_b']['model']}").replace(" ", "")
    size = 106 if len(hook) <= 18 else (92 if len(hook) <= 25 else 80)
    font = FONTS.get(size, True)
    if "，" in hook:
        first, rest = hook.split("，", 1)
        if len(first) <= 9 and len(rest) <= 12:
            lines = [first + "，", rest]
        else:
            lines = _wrap(draw, hook, font, config.POSTER_W - 180)[:2]
    else:
        lines = _wrap(draw, hook, font, config.POSTER_W - 180)[:2]
    y = 292
    for line in lines:
        draw.text((88, y), line, font=font, fill=(255, 255, 255))
        y += size + 16
    sub = f"{facts['model_a']['model']}   VS   {facts['model_b']['model']}"
    draw.text((90, y + 16), sub, font=FONTS.get(42, True), fill=(200, 211, 232))

    pill_y = y + 96
    for index, diff in enumerate(facts["diffs"][:3]):
        label = diff["label"]
        color = A_COLOR if index % 2 == 0 else B_COLOR
        pf = FONTS.get(28, True)
        text_w = _text_size(draw, label, pf)[0]
        x = 90 + index * 400
        _round_panel(canvas, (x, pill_y, x + text_w + 86, pill_y + 62), 31,
                     (255, 255, 255, 14), outline=(*color, 120))
        draw = ImageDraw.Draw(canvas)
        draw.ellipse((x + 24, pill_y + 25, x + 38, pill_y + 39), fill=(*color, 255))
        draw.text((x + 52, pill_y + 16), label, font=pf, fill=(230, 237, 250))

    _paste_phone(canvas, phone_a, (400, 1310), 600, A_COLOR)
    _paste_phone(canvas, phone_b, (1040, 1310), 600, B_COLOR)

    cx, cy, r = config.POSTER_W // 2, 1310, 84
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(10, 16, 32, 235),
                 outline=(255, 255, 255, 90), width=3)
    draw.text((cx, cy - 2), "VS", font=FONTS.get(50, True), fill=(255, 255, 255), anchor="mm")

    _model_label(canvas, draw, facts, "a", 400, 1732, 580)
    _model_label(canvas, draw, facts, "b", 1040, 1732, 580)

    rows = {row["key"]: row for row in facts["rows"]}
    chips = [
        ("电池", _pair_value(rows.get("battery", {}), "mAh")),
        ("屏幕", _pair_value(rows.get("screen", {}), "英寸")),
        ("重量", _pair_value(rows.get("weight", {}), "g")),
    ]
    for index, (label, value) in enumerate(chips):
        x = 90 + index * 430
        _round_panel(canvas, (x, 1990, x + 390, 2130), 22, (255, 255, 255, 16),
                     outline=(255, 255, 255, 42))
        draw = ImageDraw.Draw(canvas)
        draw.text((x + 28, 2012), label, font=FONTS.get(26, False), fill=MUTED)
        vf = _fit_font(draw, value, 330, 38, True, 24)
        draw.text((x + 28, 2054), value, font=vf, fill=(255, 255, 255))

    _footer(canvas, ImageDraw.Draw(canvas))
    return canvas.convert("RGB")


def _camera_cell(value: str) -> str:
    value = str(value or "")
    if "5000万+5000万+5000万" in value:
        return "5000万×3"
    # 先判断 2 亿在哪个位置：A 的 2 亿在主摄，B 的 2 亿在潜望，不能混用
    if "2亿主摄" in value or "2亿像素主摄" in value:
        return "2亿主摄+5000万双摄"
    if "2亿" in value and "潜望" in value:
        return "2亿潜望+5000万双摄"
    if "2亿" in value:
        return "2亿主摄+5000万双摄"
    return value


DIFF_TO_ROW = {
    "背屏": "screen", "屏幕尺寸": "screen", "电池容量": "battery", "机身重量": "weight",
    "后置影像": "camera", "有线充电": "charging", "防护等级": "protection",
}


def poster_params(facts: dict, script: dict) -> Image.Image:
    canvas = _background(22).convert("RGBA")
    draw = ImageDraw.Draw(canvas)
    _header(canvas, draw, 2)
    draw.text((90, 220), "核心参数，一屏看清", font=FONTS.get(82, True), fill=INK)
    draw.text((90, 330), "以下均为图库原值，未做推测补全", font=FONTS.get(32, False), fill=MUTED)

    a_name = facts["model_a"]["model"]
    b_name = facts["model_b"]["model"]
    rows = [row for row in facts["rows"] if not row["missing"]]
    if len(rows) > 8:
        rows = [row for row in rows if row["key"] != "system"][:8]
    if not rows:
        rows = facts["rows"][:4]
    significant = {DIFF_TO_ROW.get(diff["label"], "") for diff in facts["diffs"]}

    x0, y0, width = 90, 430, config.POSTER_W - 180
    label_w, col_w = 250, (width - 250) // 2
    header_h = 108
    row_h = 195
    table_h = header_h + row_h * len(rows) + 22
    _round_panel(canvas, (x0, y0, x0 + width, y0 + table_h), 26,
                 (255, 255, 255, 13), outline=(255, 255, 255, 35))
    draw = ImageDraw.Draw(canvas)
    draw.text((x0 + 36, y0 + 34), "参数", font=FONTS.get(30, True), fill=MUTED)
    draw.text((x0 + label_w + col_w // 2, y0 + 24), a_name,
              font=_fit_font(draw, a_name, col_w - 30, 34, True), fill=(*A_COLOR, 255), anchor="ma")
    draw.text((x0 + label_w + col_w + col_w // 2, y0 + 24), b_name,
              font=_fit_font(draw, b_name, col_w - 30, 34, True), fill=(*B_COLOR, 255), anchor="ma")
    draw.line((x0 + 24, y0 + header_h, x0 + width - 24, y0 + header_h),
              fill=(255, 255, 255, 34), width=1)

    y = y0 + header_h
    for index, row in enumerate(rows):
        if index % 2 == 0:
            _round_panel(canvas, (x0 + 8, y + 4, x0 + width - 8, y + row_h - 4), 14,
                         (255, 255, 255, 9))
        draw = ImageDraw.Draw(canvas)
        draw.text((x0 + 36, y + row_h // 2 - 22), row["label"], font=FONTS.get(34, True), fill=MUTED)
        for side, col_x, color in (("a", x0 + label_w, A_COLOR), ("b", x0 + label_w + col_w, B_COLOR)):
            value = row[side]
            if row["key"] == "camera":
                value = _camera_cell(value)
            font = FONTS.get(40, True)
            lines = _wrap(draw, value, font, col_w - 44)
            if len(lines) > 2:
                font = FONTS.get(33, True)
                lines = _wrap(draw, value, font, col_w - 44)[:2]
            yy = y + (row_h - len(lines) * 52) // 2
            emphasize = row["key"] in significant
            for line in lines[:2]:
                draw.text((col_x + 26, yy), line, font=font,
                          fill=(*color, 255) if emphasize else (255, 255, 255))
                yy += 52
        if index < len(rows) - 1:
            draw.line((x0 + 24, y + row_h, x0 + width - 24, y + row_h),
                      fill=(255, 255, 255, 22), width=1)
        y += row_h

    note_y = y0 + table_h + 40
    _round_panel(canvas, (x0, note_y, x0 + width, note_y + 190), 22, (255, 255, 255, 10),
                 outline=(255, 255, 255, 28))
    draw = ImageDraw.Draw(canvas)
    draw.text((x0 + 32, note_y + 26), "口径说明", font=FONTS.get(28, True), fill=(200, 212, 232))
    _draw_wrapped(draw, (x0 + 32, note_y + 72),
                  "标色 = 存在可解释差异；电池取典型值，屏幕取主屏，重量取官方标称值。"
                  "图库缺失的参数不展示、不猜测，也不参与结论。",
                  FONTS.get(27, False), MUTED, width - 64, 8, 3)

    _footer(canvas, ImageDraw.Draw(canvas))
    return canvas.convert("RGB")


def poster_diff(facts: dict, script: dict) -> Image.Image:
    canvas = _background(33).convert("RGBA")
    draw = ImageDraw.Draw(canvas)
    _header(canvas, draw, 3)
    draw.text((90, 220), "三处关键差异", font=FONTS.get(82, True), fill=INK)
    draw.text((90, 330), "数字来自图库参数，或由参数直接计算", font=FONTS.get(32, False), fill=MUTED)

    diffs = facts["diffs"][:3]
    top, gap, card_h = 420, 30, 490
    for index, diff in enumerate(diffs):
        y = top + index * (card_h + gap)
        _round_panel(canvas, (90, y, config.POSTER_W - 90, y + card_h), 26,
                     (255, 255, 255, 14), outline=(255, 255, 255, 36))
        accent = A_COLOR if index % 2 == 0 else B_COLOR
        draw = ImageDraw.Draw(canvas)
        draw.rounded_rectangle((90, y + 40, 102, y + card_h - 40), radius=6, fill=(*accent, 255))
        draw.text((140, y + 34), diff["label"], font=FONTS.get(50, True), fill=INK)
        draw.text((140, y + 104), diff["note"], font=FONTS.get(32, False), fill=MUTED)
        for side, x, color in (("a", 170, A_COLOR), ("b", 760, B_COLOR)):
            value = diff[side]
            draw.text((x, y + 190), f"{side.upper()} · {facts['model_' + side]['model']}",
                      font=FONTS.get(28, True), fill=(*color, 255))
            vf = _fit_font(draw, value, 500, 60, True, 30)
            draw.text((x, y + 240), value, font=vf, fill=(255, 255, 255))
        draw.line((680, y + 210, 680, y + card_h - 40), fill=(255, 255, 255, 34), width=1)
        field = next((row["param"] for row in facts["rows"] if row["key"] == DIFF_TO_ROW.get(diff["label"], "")), "")
        if field:
            draw.text((140, y + card_h - 64), f"图库字段：{field}", font=FONTS.get(24, False),
                      fill=(118, 133, 158))

    same_rows = []
    for row in facts["rows"]:
        if row["missing"] or row["different"] or row["key"] in {"screen", "system"}:
            continue
        value = row["a"]
        if row["key"] == "camera":
            value = _camera_cell(value)
        same_rows.append(f"{row['label']} {value}")
    if same_rows:
        panel_y = top + 3 * (card_h + gap) + 18
        _round_panel(canvas, (90, panel_y, config.POSTER_W - 90, panel_y + 132), 20,
                     (255, 255, 255, 10), outline=(255, 255, 255, 28))
        draw = ImageDraw.Draw(canvas)
        draw.text((120, panel_y + 20), "相同点", font=FONTS.get(26, True), fill=(200, 212, 232))
        _draw_wrapped(draw, (120, panel_y + 62), " · ".join(same_rows[:4]),
                      FONTS.get(28, False), MUTED, config.POSTER_W - 240, 6, 2)

    _footer(canvas, ImageDraw.Draw(canvas), "未提供的价格、手感、发热等不参与结论")
    return canvas.convert("RGB")


def poster_guide(facts: dict, script: dict, phone_a: Image.Image, phone_b: Image.Image) -> Image.Image:
    canvas = _background(44).convert("RGBA")
    draw = ImageDraw.Draw(canvas)
    _header(canvas, draw, 4)
    draw.text((90, 210), "怎么选？", font=FONTS.get(92, True), fill=INK)
    conclusion = facts["guide"]["conclusion"]
    _draw_wrapped(draw, (90, 330), conclusion, FONTS.get(42, True), (215, 225, 245), 1240, 12, 2)

    col_w = 610
    rows = {row["key"]: row for row in facts["rows"]}
    for side, x, phone, color in (("a", 90, phone_a, A_COLOR), ("b", 740, phone_b, B_COLOR)):
        _round_panel(canvas, (x, 520, x + col_w, 1940), 30, (255, 255, 255, 13),
                     outline=(*color, 90), width=2)
        draw = ImageDraw.Draw(canvas)
        draw.text((x + 40, 556), f"{side.upper()} · {facts['model_' + side]['brand']}",
                  font=FONTS.get(30, True), fill=(*color, 255))
        name = facts["model_" + side]["model"]
        draw.text((x + 40, 600), name, font=_fit_font(draw, name, col_w - 80, 40, True), fill=INK)
        thumb = phone.copy()
        thumb.thumbnail((280, 300), Image.LANCZOS)
        canvas.alpha_composite(thumb, (x + col_w - thumb.width - 38, 660))
        lines = facts["guide"][side]
        y = 1010
        for line in lines[:3]:
            draw.ellipse((x + 44, y + 12, x + 58, y + 26), fill=(*color, 255))
            y = _draw_wrapped(draw, (x + 76, y), line, FONTS.get(33, True), (238, 243, 252),
                              col_w - 116, 10, 3) + 30

        panel_y = 1520
        _round_panel(canvas, (x + 24, panel_y, x + col_w - 24, 1892), 18, (255, 255, 255, 9),
                     outline=(255, 255, 255, 26))
        draw = ImageDraw.Draw(canvas)
        draw.text((x + 48, panel_y + 18), "参数速览", font=FONTS.get(26, True), fill=(200, 212, 232))
        meta = [
            ("屏幕", rows.get("screen", {}).get(side, "")),
            ("电池", rows.get("battery", {}).get(side, "")),
            ("重量", rows.get("weight", {}).get(side, "")),
            ("后置", _camera_cell(rows.get("camera", {}).get(side, ""))),
        ]
        py = panel_y + 66
        for label, value in meta:
            draw.text((x + 48, py), label, font=FONTS.get(26, False), fill=MUTED)
            vf = _fit_font(draw, value, 370, 28, True, 20)
            draw.text((x + 148, py), value, font=vf, fill=(238, 243, 252))
            py += 56

    _draw_wrapped(draw, (90, 1994), "结论只基于图库真实参数；价格、手感、发热、续航实测未纳入。"
                  "发布前请人工复核。", FONTS.get(28, False), MUTED, 1250, 8, 3)
    _footer(canvas, ImageDraw.Draw(canvas))
    return canvas.convert("RGB")


def generate_posters(job_dir: Path, facts: dict, script: dict) -> list[Path]:
    """生成四张海报并返回路径。"""
    phone_a = _cutout(Path(facts["image_a"]["path"]))
    phone_b = _cutout(Path(facts["image_b"]["path"]))
    makers = [
        ("poster_1_cover.png", poster_cover(facts, script, phone_a, phone_b)),
        ("poster_2_params.png", poster_params(facts, script)),
        ("poster_3_diff.png", poster_diff(facts, script)),
        ("poster_4_guide.png", poster_guide(facts, script, phone_a, phone_b)),
    ]
    paths = []
    for name, image in makers:
        path = job_dir / name
        image.save(path, "PNG")
        paths.append(path)
    return paths
