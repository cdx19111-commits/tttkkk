"""把图库真实参数整理成海报、文案和审核用的结构化事实。

这里的所有结论都必须能回溯到 params；没有的字段显示“参数缺失”，
不猜测、不补全。海报展示值只做单位压缩，保留原值到 facts.raw。
"""
from __future__ import annotations

import re
from datetime import datetime, timezone


def _num(text: str) -> float | None:
    match = re.search(r"(\d+(?:\.\d+)?)", str(text or ""))
    return float(match.group(1)) if match else None


def _all_nums(text: str) -> list[float]:
    return [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)", str(text or ""))]


def _first(pattern: str, text: str) -> str:
    match = re.search(pattern, str(text or ""))
    return match.group(1) if match else ""


def screen_display(raw: str) -> str:
    raw = str(raw or "").strip()
    if not raw:
        return "参数缺失"
    nums = re.findall(r"(\d+(?:\.\d+)?)\s*英寸", raw)
    if not nums:
        return raw[:24]
    if "背屏" in raw and len(nums) >= 2:
        return f"{nums[0]}英寸 + {nums[1]}英寸背屏"
    return f"{nums[0]}英寸"


def battery_display(raw: str) -> str:
    raw = str(raw or "").strip()
    m = re.search(r"(\d+(?:\.\d+)?)\s*mAh", raw, re.I)
    if m:
        return f"{_trim(m.group(1))}mAh"
    return raw[:20] or "参数缺失"


def charging_display(raw: str) -> str:
    raw = str(raw or "").strip()
    m = re.search(r"(\d+(?:\.\d+)?)\s*[wW]", raw)
    if m:
        return f"{_trim(m.group(1))}W"
    return raw[:20] or "参数缺失"


def weight_display(raw: str) -> str:
    raw = str(raw or "").strip()
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:g|克)", raw, re.I)
    if m:
        return f"{_trim(m.group(1))}g"
    return raw[:16] or "参数缺失"


def thickness_display(raw: str) -> str:
    raw = str(raw or "").strip()
    m = re.search(r"(\d+(?:\.\d+)?)\s*mm", raw, re.I)
    if m:
        return f"{_trim(m.group(1))}mm"
    return raw[:16] or "参数缺失"


def cpu_display(raw: str) -> str:
    raw = re.sub(r"\s+", "", str(raw or ""))
    raw = raw.replace("移动平台", "")
    return raw[:22] or "参数缺失"


def camera_display(raw: str) -> str:
    raw = re.sub(r"\s+", "", str(raw or ""))
    raw = raw.replace("像素", "")
    raw = raw.replace("后置摄像头", "")
    return raw[:24] or "参数缺失"


def protection_display(raw: str) -> str:
    raw = str(raw or "").strip()
    m = re.search(r"(IP\d{2})", raw, re.I)
    if m:
        return m.group(1).upper()
    return raw.split("，")[0][:12] or "参数缺失"


def system_display(raw: str) -> str:
    raw = re.sub(r"\s+", "", str(raw or ""))
    match = re.search(r"(小米澎湃OS|OriginOS|HyperOS|ColorOS|MagicOS|HarmonyOS|iOS)\s*[\d.]*", raw, re.I)
    if match:
        return match.group(0)
    return raw[:20] or "参数缺失"


def main_screen_display(raw: str) -> str:
    nums = re.findall(r"(\d+(?:\.\d+)?)\s*英寸", str(raw or ""))
    return f"{nums[0]}英寸" if nums else ""


def camera_short(raw: str) -> str:
    raw = str(raw or "")
    if "2亿像素主摄" in raw or "2亿主摄" in raw:
        return "2亿像素主摄"
    if "2亿" in raw and "潜望" in raw:
        return "2亿像素潜望"
    if "2亿" in raw:
        return "2亿像素主摄"
    if raw:
        return "5000万像素三摄" if "5000万+5000万+5000万" in raw else raw[:16]
    return ""


def aperture_display(raw: str) -> str:
    """光圈只取长焦一项，用于解释同像素下的进光差异。"""
    raw = str(raw or "")
    match = re.search(r"长焦[：:]\s*[ƒfF]\s*/?\s*([\d.]+)", raw)
    if match:
        return f"f/{match.group(1)}"
    return ""


def back_screen_display(raw: str) -> str:
    raw = str(raw or "")
    match = re.search(r"背屏[：:]\s*([\d.]+)\s*英寸", raw)
    if match:
        return f"{match.group(1)}英寸背屏"
    return "无背屏"


def _trim(text: str) -> str:
    value = str(text)
    if value.endswith(".0"):
        value = value[:-2]
    return value


COMPARE_ROWS = [
    ("screen", "屏幕", "屏幕尺寸"),
    ("cpu", "处理器", "CPU型号"),
    ("battery", "电池", "电池容量"),
    ("charging", "充电", "有线充电"),
    ("camera", "后置影像", "后置摄像头像素"),
    ("weight", "重量", "重量"),
    ("thickness", "厚度", "厚度"),
    ("protection", "防护", "三防功能"),
    ("system", "系统", "操作系统"),
]


def compare_rows(params_a: dict, params_b: dict) -> list[dict]:
    formatters = {
        "screen": screen_display,
        "cpu": cpu_display,
        "battery": battery_display,
        "charging": charging_display,
        "camera": camera_display,
        "weight": weight_display,
        "thickness": thickness_display,
        "protection": protection_display,
        "system": system_display,
    }
    rows = []
    for key, label, param in COMPARE_ROWS:
        raw_a = params_a.get(param, "")
        raw_b = params_b.get(param, "")
        val_a = formatters[key](raw_a)
        val_b = formatters[key](raw_b)
        rows.append({
            "key": key, "label": label, "param": param,
            "a": val_a, "b": val_b, "raw_a": raw_a, "raw_b": raw_b,
            "different": val_a != val_b,
            "missing": (not raw_a) or (not raw_b),
        })
    return rows


def _delta_note(label: str, a_num: float, b_num: float, unit: str, lower_is_light: bool = False) -> str:
    diff = abs(a_num - b_num)
    if diff <= 0:
        return "两项一致"
    if lower_is_light:
        lighter = "A" if a_num < b_num else "B"
        return f"{lighter} 轻 {_trim(round(diff, 2))}{unit}"
    bigger = "A" if a_num > b_num else "B"
    return f"{bigger} 多 {_trim(round(diff, 2))}{unit}"


def build_diffs(rows: list[dict], params_a: dict, params_b: dict) -> list[dict]:
    by_key = {row["key"]: row for row in rows}
    candidates: list[dict] = []

    screen = by_key.get("screen", {})
    screen_a = _num(screen.get("raw_a", ""))
    screen_b = _num(screen.get("raw_b", ""))
    back_a = back_screen_display(params_a.get("屏幕尺寸", "")) if params_a.get("屏幕尺寸") else ""
    back_b = back_screen_display(params_b.get("屏幕尺寸", "")) if params_b.get("屏幕尺寸") else ""
    if back_a and back_b and back_a != back_b:
        candidates.append({
            "priority": 100, "label": "背屏",
            "a": back_a, "b": back_b,
            "note": f"{'B' if back_b != '无背屏' else 'A'} 多一块背屏，主屏尺寸不受影响",
        })
    if screen_a and screen_b and abs(screen_a - screen_b) >= 0.2:
        candidates.append({
            "priority": 90, "label": "屏幕尺寸",
            "a": f"{_trim(screen_a)}英寸", "b": f"{_trim(screen_b)}英寸",
            "note": _delta_note("屏幕", screen_a, screen_b, "英寸"),
        })

    battery = by_key.get("battery", {})
    battery_a = _num(battery.get("raw_a", ""))
    battery_b = _num(battery.get("raw_b", ""))
    if battery_a and battery_b and abs(battery_a - battery_b) >= 50:
        candidates.append({
            "priority": 85, "label": "电池容量",
            "a": f"{_trim(battery_a)}mAh", "b": f"{_trim(battery_b)}mAh",
            "note": _delta_note("电池", battery_a, battery_b, "mAh"),
        })

    weight = by_key.get("weight", {})
    weight_a = _num(weight.get("raw_a", ""))
    weight_b = _num(weight.get("raw_b", ""))
    if weight_a and weight_b and abs(weight_a - weight_b) >= 8:
        candidates.append({
            "priority": 80, "label": "机身重量",
            "a": f"{_trim(weight_a)}g", "b": f"{_trim(weight_b)}g",
            "note": _delta_note("重量", weight_a, weight_b, "g", lower_is_light=True),
        })

    camera = by_key.get("camera", {})
    if camera.get("different") and not camera.get("missing"):
        candidates.append({
            "priority": 75, "label": "后置影像",
            "a": camera.get("a", ""), "b": camera.get("b", ""),
            "note": "两款的影像组合不同，按实际拍摄需求选择",
        })

    aperture_a = aperture_display(params_a.get("光圈", ""))
    aperture_b = aperture_display(params_b.get("光圈", ""))
    if aperture_a and aperture_b and aperture_a != aperture_b:
        candidates.append({
            "priority": 70, "label": "长焦光圈",
            "a": aperture_a, "b": aperture_b,
            "note": "光圈数值越小，同条件下理论进光量越大",
        })

    charging = by_key.get("charging", {})
    if charging.get("different") and not charging.get("missing"):
        candidates.append({
            "priority": 60, "label": "有线充电",
            "a": charging.get("a", ""), "b": charging.get("b", ""),
            "note": "充电功率按图库参数原值展示",
        })

    protection = by_key.get("protection", {})
    if protection.get("different") and not protection.get("missing"):
        candidates.append({
            "priority": 50, "label": "防护等级",
            "a": protection.get("a", ""), "b": protection.get("b", ""),
            "note": "以图库参数原文为准",
        })

    candidates.sort(key=lambda item: item["priority"], reverse=True)
    return candidates[:3]


def build_guide(model_a: str, model_b: str, rows: list[dict], params_a: dict,
                params_b: dict, diffs: list[dict]) -> dict:
    by_key = {row["key"]: row for row in rows}

    def line_for(side: str, other: str) -> list[str]:
        lines: list[str] = []
        screen = by_key.get("screen", {})
        battery = by_key.get("battery", {})
        weight = by_key.get("weight", {})
        charging = by_key.get("charging", {})
        camera = by_key.get("camera", {})
        raw_side = side.lower()
        raw_other = "b" if side == "A" else "a"
        my_screen = screen.get(f"raw_{raw_side}", "")
        other_screen = screen.get(f"raw_{raw_other}", "")
        my_battery = _num(battery.get(f"raw_{raw_side}", ""))
        other_battery = _num(battery.get(f"raw_{raw_other}", ""))
        my_weight = _num(weight.get(f"raw_{raw_side}", ""))
        other_weight = _num(weight.get(f"raw_{raw_other}", ""))
        back = back_screen_display(my_screen) if my_screen else ""

        if back and back != "无背屏":
            lines.append(f"想要背屏：{back}")
        if my_battery and other_battery and my_battery > other_battery + 50:
            lines.append(f"更看重续航：{_trim(my_battery)}mAh，多 {_trim(round(my_battery - other_battery))}mAh")
        if my_weight and other_weight and my_weight < other_weight - 8:
            lines.append(f"更看重轻便：{_trim(my_weight)}g，轻 {_trim(round(other_weight - my_weight))}g")
        if screen.get("different") and not screen.get("missing"):
            my_screen_num = _num(my_screen)
            other_screen_num = _num(other_screen)
            if my_screen_num and other_screen_num and abs(my_screen_num - other_screen_num) >= 0.2:
                word = "更大屏" if my_screen_num > other_screen_num else "更小屏"
                lines.append(f"{word}：{_trim(my_screen_num)}英寸")
        if camera.get("different") and not camera.get("missing") and len(lines) < 3:
            lines.append(f"影像侧重：{camera_short(camera.get(f'raw_{raw_side}', ''))}")
        if len(lines) < 3 and my_screen:
            lines.append(f"主屏：{main_screen_display(my_screen)}")
        if len(lines) < 3 and not charging.get("missing"):
            lines.append(f"充电：{charging.get(f'{raw_side}', '')}")
        if len(lines) < 3 and my_battery:
            lines.append(f"电池：{_trim(my_battery)}mAh")
        if len(lines) < 3 and my_weight:
            lines.append(f"重量：{_trim(my_weight)}g")
        if not lines:
            lines.append(f"核心参数：{screen.get(f'{raw_side}', '')} / "
                         f"{battery.get(f'{raw_side}', '')}")
        return lines[:3]

    conclusion = "按真实参数取舍："
    if any(diff["label"] == "背屏" for diff in diffs):
        pro_side = "B" if any(d["label"] == "背屏" and d["b"] != "无背屏" for d in diffs) else "A"
        std_side = "A" if pro_side == "B" else "B"
        pro_name = model_b if pro_side == "B" else model_a
        std_name = model_a if pro_side == "B" else model_b
        conclusion = f"想要背屏玩法选 {pro_name}；更看重电池续航选 {std_name}。"
    elif any(diff["label"] == "屏幕尺寸" for diff in diffs):
        bigger_side = "A" if _num(by_key.get("screen", {}).get("raw_a", "")) > _num(
            by_key.get("screen", {}).get("raw_b", "")) else "B"
        bigger = model_a if bigger_side == "A" else model_b
        lighter_side = "A" if _num(by_key.get("weight", {}).get("raw_a", "")) < _num(
            by_key.get("weight", {}).get("raw_b", "")) else "B"
        lighter = model_a if lighter_side == "A" else model_b
        conclusion = f"要大屏和长续航选 {bigger}；要轻便选 {lighter}。"
    return {
        "a": line_for("A", model_b),
        "b": line_for("B", model_a),
        "conclusion": conclusion,
    }


def fact_sheet(facts: dict) -> str:
    lines = [
        f"型号A：{facts['model_a']['model']}（品牌 {facts['model_a']['brand']}）",
        f"型号B：{facts['model_b']['model']}（品牌 {facts['model_b']['brand']}）",
        "",
        "图库参数（原值）：",
    ]
    for row in facts["rows"]:
        lines.append(f"- {row['param']}：A={row['raw_a'] or '缺失'}；B={row['raw_b'] or '缺失'}"
                     f"（展示：A={row['a']}；B={row['b']}）")
    aperture_a = facts["params_a"].get("光圈", "")
    aperture_b = facts["params_b"].get("光圈", "")
    if aperture_a or aperture_b:
        lines.append(f"- 光圈：A={aperture_a or '缺失'}；B={aperture_b or '缺失'}")
    lines.extend(["", "由真实参数直接计算的差异（只能引用这些数字）："])
    for diff in facts["diffs"]:
        lines.append(f"- {diff['label']}：A={diff['a']}；B={diff['b']}；说明：{diff['note']}")
    lines.extend(["", "购机建议（规则计算，不是新增事实）："])
    for item in facts["guide"]["a"]:
        lines.append(f"- {facts['model_a']['model']}：{item}")
    for item in facts["guide"]["b"]:
        lines.append(f"- {facts['model_b']['model']}：{item}")
    lines.append(f"- 结论：{facts['guide']['conclusion']}")
    lines.extend(["", "禁止新增：价格、销量、优惠、手感、发热、信号、续航实测、跑分、游戏帧率、用户评价。"])
    return "\n".join(lines)


def build_facts(model_a: dict, model_b: dict, image_a: dict, image_b: dict) -> dict:
    params_a = model_a.get("params") or {}
    params_b = model_b.get("params") or {}
    rows = compare_rows(params_a, params_b)
    diffs = build_diffs(rows, params_a, params_b)
    guide = build_guide(model_a["model"], model_b["model"], rows, params_a, params_b, diffs)
    facts = {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "model_a": {k: model_a.get(k) for k in ("model_id", "model", "brand", "launch_time", "colors")},
        "model_b": {k: model_b.get(k) for k in ("model_id", "model", "brand", "launch_time", "colors")},
        "params_a": params_a,
        "params_b": params_b,
        "rows": rows,
        "diffs": diffs,
        "guide": guide,
        "image_a": image_a,
        "image_b": image_b,
        "source": {
            "type": "gallery_readonly_api",
            "endpoint": "/api/v1/coverage-module/model-asset-table",
        },
    }
    facts["fact_sheet"] = fact_sheet(facts)
    return facts
