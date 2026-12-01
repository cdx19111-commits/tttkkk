#!/usr/bin/env python3
"""把盖亚平板/手表/笔记本型号快照转成 coverage-api 只读的品类型号池。

输入是 `work/tablet_watch_governance_20261130/gaia_<category>_fresh.json`
（model_id -> 型号/品牌/颜色），输出是可直接放到生产
`/opt/gallery-mvp/app/gaia_runtime/gaia_model_pool_<category>.json` 的文件。

只做格式归一和排序，不推断颜色、不修改型号；原始颜色与
「是否双维成色」信息都保留，由 coverage-api 在读取时决定有效色。
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INPUT = ROOT / "work" / "tablet_watch_governance_20261130"
CATEGORIES = {
    "tablet": "平板电脑",
    "watch": "智能手表",
    "laptop": "笔记本",
}
TZ = timezone(timedelta(hours=8))


def build_one(raw_path: Path, category: str, generated_at: str) -> dict:
    raw = json.loads(raw_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not raw:
        raise ValueError(f"{raw_path} 不是非空的 model_id 字典")
    models = []
    for model_id, item in raw.items():
        if not isinstance(item, dict):
            raise ValueError(f"{raw_path} 中 {model_id} 不是对象")
        mid = str(item.get("model_id") or model_id).strip()
        model = str(item.get("model") or "").strip()
        brand = str(item.get("brand") or "").strip()
        if not mid or not model or not brand:
            raise ValueError(f"{raw_path} 中 {model_id} 缺少 model_id/model/brand")
        colors = [str(x).strip() for x in (item.get("colors") or []) if str(x).strip()]
        dual = [str(x).strip() for x in (item.get("colors_dual_yes") or []) if str(x).strip()]
        models.append({
            "model_id": mid,
            "brand_id": str(item.get("brand_id") or "").strip(),
            "brand": brand,
            "model": model,
            "category": str(item.get("category") or CATEGORIES[category]).strip(),
            "has_dual_yes": bool(item.get("has_dual_yes")),
            "colors": sorted(set(colors)),
            "colors_dual_yes": sorted(set(dual)),
            "records": int(item.get("records") or 0),
        })
    models.sort(key=lambda m: (m["brand"], m["model"], m["model_id"]))
    ids = [m["model_id"] for m in models]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{raw_path} 中 model_id 重复")
    return {
        "schema_version": 1,
        "category": category,
        "category_label": CATEGORIES[category],
        "generated_at": generated_at,
        "source": f"Gaia 货品分页快照（{raw_path.name}，{generated_at}）",
        "model_count": len(models),
        "color_combination_count": sum(
            len(m["colors_dual_yes"]) if m["has_dual_yes"] and m["colors_dual_yes"] else len(m["colors"])
            for m in models),
        "models": models,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default=str(DEFAULT_INPUT), help="原始 gaia_<category>_fresh.json 所在目录")
    parser.add_argument("--output", required=True, help="输出目录（建议 deploy/gaia-category-pools/<日期>）")
    parser.add_argument("--generated-at", default="", help="Gaia 快照时间，默认取源文件 mtime（Asia/Shanghai）")
    args = parser.parse_args()
    src = Path(args.input)
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    for category in CATEGORIES:
        raw_path = src / f"gaia_{category}_fresh.json"
        if not raw_path.is_file():
            raise SystemExit(f"缺少输入文件：{raw_path}")
        generated_at = args.generated_at or datetime.fromtimestamp(
            raw_path.stat().st_mtime, TZ).isoformat(timespec="seconds")
        payload = build_one(raw_path, category, generated_at)
        dest = out / f"gaia_model_pool_{category}.json"
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        dest.write_text(text, encoding="utf-8")
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        print(f"{category}: {payload['model_count']} 型号 / "
              f"{payload['color_combination_count']} 组合 -> {dest.name} sha256={digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
