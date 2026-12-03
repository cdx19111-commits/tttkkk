#!/usr/bin/env python3
"""把 EJ 笔记本/平板参数工作簿匹配到 Gaia 品类型号池，生成只读参数数据。

匹配只认型号名称的归一化结果，优先级：
1. 完全归一化名称一致；
2. 品牌中英文别名（苹果/Apple、联想/Lenovo 等）一致；
3. 去掉末尾「系列」后一致。

同一 Gaia 型号名对应多个 Gaia ID 时，参数同时挂到这些 ID（同名变体）；
同一名称对应多个 EJ 型号时，取参数最多的一条。匹配不上的型号不生成参数，
不猜、不模糊拼接。

输出格式与手机 `model_params.json` 保持一致：
`{"models": {"<gaia_model_id>": {"model_name", "ej_id", "mapping_method", "params": [[name, value]]}}}`
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import unicodedata
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path

warnings.filterwarnings("ignore")
import openpyxl

TZ = timezone(timedelta(hours=8))
CATEGORIES = {
    "laptop": {
        "label": "笔记本",
        "order": [
            "产品类型", "操作系统", "系统", "屏幕尺寸", "屏幕分辨率", "屏幕比例",
            "屏幕刷新率", "屏幕类型", "屏幕色域", "屏幕亮度", "像素密度", "屏占比",
            "触控屏", "护眼模式", "Delta E", "重量", "厚度", "长度", "宽度",
            "外壳是否金属", "外壳材质", "电池容量", "电池类型", "官方续航",
            "电源适配器", "无线网卡", "有线网卡", "蓝牙", "Type-C接口数量",
            "Type-A接口数量", "数据接口", "视频接口", "音频接口", "其他接口",
            "摄像头", "摄像头参数", "摄像头物理开关", "指纹识别", "面部识别",
            "扬声器", "音频系统", "麦克风", "键盘描述", "散热情况",
        ],
    },
    "tablet": {
        "label": "平板电脑",
        "order": [
            "产品定位", "操作系统", "屏幕尺寸", "屏幕分辨率", "屏幕刷新率",
            "屏幕类型", "屏幕像素密度", "处理器型号", "内存类型", "存储扩展",
            "电池容量", "电池类型", "官方续航", "有线充电", "产品重量",
            "产品尺寸", "机身材质", "移动网络", "WiFi功能", "蓝牙", "NFC",
            "GPS功能", "数据接口", "视频接口", "音频接口", "功能按键",
            "摄像头数量", "摄像头情况", "像素", "扬声器", "麦克风",
            "指纹识别", "面部识别", "是否墨水屏",
        ],
    },
}
BRAND_ALIASES = [
    ("苹果", "apple"), ("apple", "apple"),
    ("联想", "lenovo"), ("lenovo", "lenovo"),
    ("戴尔", "dell"), ("dell", "dell"),
    ("惠普", "hp"), ("hp", "hp"),
    ("华硕", "asus"), ("asus", "asus"),
    ("宏碁", "acer"), ("acer", "acer"),
    ("微星", "msi"), ("msi", "msi"),
    ("三星", "samsung"), ("samsung", "samsung"),
    ("华为", "huawei"), ("huawei", "huawei"),
    ("荣耀", "honor"), ("honor", "honor"),
    ("小米", "xiaomi"), ("xiaomi", "xiaomi"),
    ("机械革命", "mechrevo"), ("mechrevo", "mechrevo"),
    ("雷神", "thunderobot"), ("thunderobot", "thunderobot"),
    ("神舟", "hasee"), ("hasee", "hasee"),
]


def norm(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = re.sub(r"\s+", "", text).lower()
    return re.sub(r"[^\w\u4e00-\u9fff+]", "", text)


def collapse_brand(name: object) -> str:
    """「三星 三星 Galaxy」这类重复品牌只保留一个。"""
    text = str(name or "").strip()
    parts = text.split()
    if len(parts) >= 2 and parts[0].lower() == parts[1].lower():
        return " ".join(parts[1:])
    return text


def alias_norm(key: str) -> str:
    for source, target in BRAND_ALIASES:
        key = key.replace(source, target)
    return key


def name_keys(name: object) -> list[tuple[str, str]]:
    """返回 [(key, method)]，按精确 → 别名 → 去「系列」排序。"""
    collapsed = collapse_brand(name)
    base = norm(collapsed)
    series = norm(re.sub(r"系列$", "", collapsed))
    out: list[tuple[str, str]] = []
    for key, method in ((base, "exact_norm"),
                        (alias_norm(base), "alias_norm"),
                        (series, "series_norm"),
                        (alias_norm(series), "series_norm")):
        if key and (key, method) not in out:
            out.append((key, method))
    return out


def read_ej(path: Path) -> tuple[dict[str, dict], dict[str, str]]:
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = workbook.active
    ws.reset_dimensions()
    rows = ws.iter_rows(values_only=True)
    header = next(rows)
    index = {str(name).strip(): i for i, name in enumerate(header)}
    required = ("型号ID", "型号名称", "参数项名称", "参数值名称")
    missing = [name for name in required if name not in index]
    if missing:
        raise ValueError(f"{path.name} 缺少列：{missing}")
    by_id: dict[str, dict] = {}
    names: dict[str, str] = {}
    for row in rows:
        if not row:
            continue
        raw_id = row[index["型号ID"]]
        if raw_id is None or str(raw_id).strip() == "":
            continue
        if isinstance(raw_id, float) and raw_id.is_integer():
            model_id = str(int(raw_id))
        else:
            model_id = str(raw_id).strip()
        model_name = str(row[index["型号名称"]] or "").strip()
        param = str(row[index["参数项名称"]] or "").strip()
        value = str(row[index["参数值名称"]] or "").strip()
        names[model_id] = model_name
        entry = by_id.setdefault(model_id, {"name": model_name, "params": {}})
        if param and value and value.lower() not in {"none", "null"}:
            values = entry["params"].setdefault(param, [])
            if value not in values:
                values.append(value)
    workbook.close()
    return by_id, names


def build(category: str, xlsx: Path, pool_path: Path, generated_at: str) -> dict:
    spec = CATEGORIES[category]
    by_id, names = read_ej(xlsx)
    pool = json.loads(pool_path.read_text(encoding="utf-8"))
    gaia_models = pool.get("models")
    if not isinstance(gaia_models, list) or not gaia_models:
        raise ValueError(f"{pool_path} 的 models 不是非空数组")

    ej_by_key: dict[str, list[str]] = collections.defaultdict(list)
    for eid, entry in by_id.items():
        for key, _method in name_keys(entry["name"]):
            ej_by_key[key].append(eid)

    present_fields = set()
    for entry in by_id.values():
        present_fields.update(entry["params"])
    param_fields = [field for field in spec["order"] if field in present_fields]
    param_fields += sorted(present_fields - set(param_fields))

    models: dict[str, dict] = {}
    methods = collections.Counter()
    candidates_seen = 0
    for model in gaia_models:
        mid = str(model.get("model_id") or "").strip()
        if not mid:
            continue
        candidates: set[str] = set()
        method = ""
        for key, candidate_method in name_keys(model.get("model")):
            hits = ej_by_key.get(key, [])
            if hits:
                candidates.update(hits)
                method = method or candidate_method
        if not candidates:
            continue
        candidates_seen += 1
        eid = max(candidates, key=lambda item: (len(by_id[item]["params"]), item))
        source = {field: "；".join(values) for field, values in by_id[eid]["params"].items()}
        params: list[list[str]] = []
        for field in param_fields:
            if source.get(field):
                params.append([field, source[field]])
        if not params:
            continue
        models[mid] = {
            "model_name": model.get("model", ""),
            "ej_id": eid,
            "ej_model_name": names.get(eid, ""),
            "mapping_method": method,
            "params": params,
        }
        methods[method] += 1

    field_coverage = {
        field: sum(1 for entry in models.values()
                   if any(pair[0] == field for pair in entry["params"]))
        for field in param_fields
    }
    return {
        "schema_version": 1,
        "category": category,
        "category_label": spec["label"],
        "generated_at": generated_at,
        "source": f"EJ 参数工作簿 {xlsx.name}（{generated_at}）",
        "gaia_pool": f"{pool_path.name}（{pool.get('generated_at', '未知')}）",
        "ej_models": len(by_id),
        "gaia_models": len(gaia_models),
        "matched_models": len(models),
        "models_with_candidates": candidates_seen,
        "mapping_methods": dict(methods),
        "param_fields": param_fields,
        "field_coverage": field_coverage,
        "models": models,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--laptop-xlsx", required=True)
    parser.add_argument("--tablet-xlsx", required=True)
    parser.add_argument("--pool-dir", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--generated-at", default="")
    args = parser.parse_args()
    generated_at = args.generated_at or datetime.now(TZ).isoformat(timespec="seconds")
    pool_dir = Path(args.pool_dir)
    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)
    inputs = {"laptop": Path(args.laptop_xlsx), "tablet": Path(args.tablet_xlsx)}
    for category in ("laptop", "tablet"):
        payload = build(category, inputs[category],
                        pool_dir / f"gaia_model_pool_{category}.json", generated_at)
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        dest = out_dir / f"model_params_{category}.json"
        dest.write_text(text, encoding="utf-8")
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        print(f"{category}: EJ {payload['ej_models']} / Gaia {payload['gaia_models']} / "
              f"匹配 {payload['matched_models']}；字段 {len(payload['param_fields'])}；"
              f"{dest.name} sha256={digest}")
        print("  字段覆盖:", payload["field_coverage"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
