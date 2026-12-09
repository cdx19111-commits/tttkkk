"""型号参数对比：规则判优 + DeepSeek 结论。

只读接口，不写业务库：
- 入参：主型号、竞品型号、要对比的参数名（缺省用 15 项重点参数）
- 规则引擎先判能判的（数值大小、支持/不支持、有无、像素/容量/刷新率）
- 规则判不了的文字项交给 DeepSeek 判，并让它写主型号优势总结
- 结果按（两型号 + 参数 + 数据版本）缓存到 runtime 目录，避免重复调用

安全：DeepSeek Key 只从环境变量读取，不落日志、不写文件、不回传前端。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path
from threading import Lock
from time import monotonic
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

router = APIRouter()

PARAMS_PATH = Path(__file__).resolve().parent / "static" / "model_params.json"
CACHE_PATH = Path(os.getenv("PARAM_COMPARE_CACHE", "/app/runtime/param_compare_cache.json"))
TZ = ZoneInfo("Asia/Shanghai")

# 与前端「默认重点参数」保持一致；前端传参时以传入为准。
DEFAULT_KEY_PARAMS = [
    "CPU型号", "后置摄像头像素", "前置摄像头像素", "摄像头总数",
    "屏幕类型", "屏幕尺寸", "分辨率", "屏幕刷新率",
    "电池容量", "有线充电", "无线充电",
    "面部识别", "指纹识别", "NFC", "重量",
]
MAX_PARAMS = 40
CACHE_TTL_SECONDS = 30 * 24 * 3600
CACHE_VERSION = "v6"  # 提示词/结构变化时递增，避免命中旧结论

_YI = 100_000_000
_WAN = 10_000
_CN_NUM = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
_NUMBER_RE = re.compile(r"(\d+(?:\.\d+)?)")
_PIXEL_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[*x×]\s*(\d+(?:\.\d+)?)")

# (取值方式, 方向)：high = 越大越好，low = 越小越好
RULES: dict[str, tuple[str, str]] = {
    "电池容量": ("mah", "high"),
    "有线充电": ("watt", "high"),
    "无线充电": ("watt", "high"),
    "屏幕刷新率": ("hz", "high"),
    "屏幕尺寸": ("inch", "high"),
    "重量": ("gram", "low"),
    "分辨率": ("pixels", "high"),
    "摄像头总数": ("camera_count", "high"),
    "后置摄像头像素": ("megapixel", "high"),
    "前置摄像头像素": ("megapixel", "high"),
    "面部识别": ("yesno", "high"),
    "指纹识别": ("yesno", "high"),
    "NFC": ("yesno", "high"),
    "红外功能": ("yesno", "high"),
    "是否支持快充": ("yesno", "high"),
}


class CompareRequest(BaseModel):
    left: str = Field(min_length=1, max_length=40)
    right: str = Field(min_length=1, max_length=40)
    params: list[str] | None = Field(default=None, max_length=MAX_PARAMS)


# ---------- 数据 ----------

_CACHE: dict[str, object] = {"stamp": None, "models": None}


def _load_models() -> dict[str, dict]:
    try:
        stat = PARAMS_PATH.stat()
    except OSError as exc:
        raise HTTPException(503, "型号参数数据暂不可用") from exc
    stamp = (stat.st_mtime_ns, stat.st_size)
    if _CACHE.get("stamp") == stamp and isinstance(_CACHE.get("models"), dict):
        return _CACHE["models"]  # type: ignore[return-value]
    try:
        payload = json.loads(PARAMS_PATH.read_text(encoding="utf-8"))
        raw_models = payload["models"]
        if not isinstance(raw_models, dict):
            raise ValueError("models 不是对象")
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(503, "型号参数数据格式无效") from exc
    models: dict[str, dict] = {}
    for model_id, raw in raw_models.items():
        if not isinstance(raw, dict):
            continue
        params: dict[str, str] = {}
        for pair in raw.get("params") or []:
            if isinstance(pair, (list, tuple)) and len(pair) >= 2 and pair[0] not in (None, "") and pair[1] not in (None, ""):
                params.setdefault(str(pair[0]), str(pair[1]).strip())
        models[str(model_id)] = {
            "model_id": str(model_id),
            "name": str(raw.get("model_name") or model_id),
            "brand": str(raw.get("brand_name") or ""),
            "params": params,
        }
    _CACHE["stamp"] = stamp
    _CACHE["models"] = models
    return models


def _pick(entry: dict, names: list[str]) -> list[str]:
    available = entry["params"]
    return [name for name in names if name in available]


# ---------- 规则判优 ----------

def _numbers(text: str) -> list[float]:
    return [float(value) for value in _NUMBER_RE.findall(text)]


def _megapixels(text: str) -> float | None:
    """『1亿8百万+200万』取主摄：1.08 亿 → 10800 万。"""
    if "亿" in text:
        head = text.split("亿")[0]
        values = _numbers(head)
        return values[-1] * _YI / _WAN if values else None
    values = _numbers(text)
    return max(values) if values else None


def _camera_count(text: str) -> float | None:
    digits = _numbers(text)
    if digits:
        return max(digits)
    for char in text:
        if char in _CN_NUM:
            return float(_CN_NUM[char])
    return None


def _pixels(text: str) -> float | None:
    match = _PIXEL_RE.search(text)
    if match:
        return float(match.group(1)) * float(match.group(2))
    return None


def _yes_no(text: str) -> int | None:
    value = text.strip()
    if not value:
        return None
    if value.startswith("不支持") or value.startswith("否") or value in {"无", "没有"}:
        return 0
    if value.startswith("支持") or value.startswith("是") or value in {"有", "带"}:
        return 1
    return None


def _measure(value: str, kind: str) -> float | None:
    if kind == "mah":
        return _numbers(value)[0] if _numbers(value) else None
    if kind == "watt":
        return max(_numbers(value)) if _numbers(value) else None
    if kind == "hz":
        return max(_numbers(value)) if _numbers(value) else None
    if kind == "inch":
        return _numbers(value)[0] if _numbers(value) else None
    if kind == "gram":
        return _numbers(value)[0] if _numbers(value) else None
    if kind == "pixels":
        return _pixels(value)
    if kind == "camera_count":
        return _camera_count(value)
    if kind == "megapixel":
        return _megapixels(value)
    if kind == "yesno":
        return _yes_no(value)
    return None


def judge(name: str, left: str, right: str) -> tuple[str, str] | tuple[None, str]:
    """返回 (winner, note)；winner ∈ left/right/tie/None，None 表示要交给大模型。"""
    if not left and not right:
        return "unknown", "双方都缺这项参数"
    if not left or not right:
        return "unknown", "一方缺这项参数，未计入胜负"
    rule = RULES.get(name)
    if not rule:
        return None, ""
    kind, direction = rule
    a, b = _measure(left, kind), _measure(right, kind)
    if a is None or b is None:
        return None, ""
    if a == b:
        return "tie", ""
    if direction == "low":
        return ("left", "") if a < b else ("right", "")
    return ("left", "") if a > b else ("right", "")


# ---------- 大模型 ----------

_PROMPT = """你是手机参数对比文案助手。下面是「主型号」和「对比机型」的参数，每行带初步判定。
要求：
1. 只对「待判」参数给出 winner：left（主型号更好）/ right（对比机型更好）/ tie（持平）；已判定的不要改。
2. 只依据给定数据判断，不要引入外部知识，不要编造参数值。
3. summary 用 1-3 句中文，只写主型号占优的参数：强在哪、强多少（引用具体数值）；持平项和落后项都不要写。
   第一句必须以主型号名称开头，例如「vivo S19 搭载……」「华为 Pura 70 的……」。
4. 用 ** 把主型号占优的关键描述包起来（参数名 + 数值或结论），每句最多 2 处，例如 **骁龙8+ Gen1**、**4730mAh 电池**。
5. summary 里不要出现「竞品」「对手」「对方」等字眼，也不要提主型号落后或不足的项。
6. 语气像给消费者看的商品介绍，客观、不夸张。
只输出 JSON：{"verdicts":[{"param":"参数名","winner":"left|right|tie"}],"summary":"..."}"""


def _call_llm(models: dict[str, dict], left: dict, right: dict, rows: list[dict]) -> dict:
    key = (os.getenv("DEEPSEEK_API_KEY") or "").strip()
    if not key:
        return {}
    base = (os.getenv("DEEPSEEK_BASE_URL") or "https://api.deepseek.com").rstrip("/")
    model = os.getenv("DEEPSEEK_MODEL") or "deepseek-chat"
    pending = [row["name"] for row in rows if row["winner"] is None]
    labels = {"left": "主型号优", "right": "对比机型优", "tie": "持平", "unknown": "数据缺失", None: "待判"}
    table = "\n".join(
        f"- {row['name']}：主型号={row['left'] or '无'}；对比机型={row['right'] or '无'}；初步判定={labels.get(row['winner'], '待判')}"
        for row in rows
    )
    user = (
        f"主型号：{left['name']}；对比机型：{right['name']}\n"
        f"参数：\n{table}\n"
        f"需要你判断 winner 的参数：{ '、'.join(pending) if pending else '（无，只需写 summary）' }"
    )
    body = {
        "model": model,
        "messages": [{"role": "system", "content": _PROMPT}, {"role": "user", "content": user}],
        "temperature": 0.3,
        "max_tokens": 900,
        "response_format": {"type": "json_object"},
    }
    try:
        with httpx.Client(timeout=httpx.Timeout(30.0, connect=6.0), trust_env=False) as client:
            response = client.post(
                base + "/chat/completions",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json=body,
            )
        if response.status_code != 200:
            return {}
        content = response.json()["choices"][0]["message"]["content"]
        data = json.loads(content)
        return data if isinstance(data, dict) else {}
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        return {}


# ---------- 缓存 ----------

def _cache_key(left: str, right: str, params: list[str]) -> str:
    try:
        stat = PARAMS_PATH.stat()
        version = f"{stat.st_mtime_ns}:{stat.st_size}"
    except OSError:
        version = "missing"
    raw = json.dumps([CACHE_VERSION, left, right, params, version], ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _cache_read(key: str) -> dict | None:
    try:
        payload = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    item = payload.get(key)
    if not isinstance(item, dict):
        return None
    if datetime.now(TZ).timestamp() - float(item.get("ts") or 0) > CACHE_TTL_SECONDS:
        return None
    return item.get("data") if isinstance(item.get("data"), dict) else None


def _cache_write(key: str, data: dict) -> None:
    try:
        payload = {}
        if CACHE_PATH.exists():
            try:
                payload = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
            except ValueError:
                payload = {}
        if len(payload) > 500:
            payload = dict(sorted(payload.items(), key=lambda kv: float(kv[1].get("ts") or 0))[-300:])
        payload[key] = {"ts": datetime.now(TZ).timestamp(), "data": data}
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        temp = CACHE_PATH.with_suffix(".tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        temp.replace(CACHE_PATH)
    except OSError:
        pass


# ---------- 接口 ----------

@router.post("/api/v1/param-compare/summary")
def param_compare_summary(payload: CompareRequest):
    models = _load_models()
    left = models.get(payload.left.strip())
    right = models.get(payload.right.strip())
    if not left or not right:
        raise HTTPException(404, "型号不存在")
    if left["model_id"] == right["model_id"]:
        raise HTTPException(400, "主型号和竞品不能是同一个")

    requested = [str(name).strip() for name in (payload.params or DEFAULT_KEY_PARAMS)]
    requested = [name for name in dict.fromkeys(requested) if name]
    if not requested:
        raise HTTPException(400, "至少选择一个参数")
    if len(requested) > MAX_PARAMS:
        raise HTTPException(400, f"参数最多 {MAX_PARAMS} 项")

    common = [name for name in requested if name in left["params"] or name in right["params"]]
    if not common:
        raise HTTPException(400, "这两个型号没有可对比的参数")

    cache_key = _cache_key(left["model_id"], right["model_id"], common)
    cached = _cache_read(cache_key)
    if cached:
        cached["cached"] = True
        return cached

    rows = []
    for name in common:
        left_value = left["params"].get(name, "")
        right_value = right["params"].get(name, "")
        winner, note = judge(name, left_value, right_value)
        rows.append({
            "name": name, "left": left_value, "right": right_value,
            "winner": winner, "source": "rule" if winner else "pending", "reason": note,
        })

    # 即使规则全部判完，也要让大模型写结论（没有待判项时只生成 summary）。
    llm = _call_llm(models, left, right, rows)
    verdicts = {str(item.get("param")): str(item.get("winner")) for item in (llm.get("verdicts") or []) if isinstance(item, dict)}
    for row in rows:
        if row["winner"] is None:
            winner = verdicts.get(row["name"], "unknown")
            row["winner"] = winner if winner in {"left", "right", "tie"} else "unknown"
            row["source"] = "llm" if winner in {"left", "right", "tie"} else "unknown"

    counts = {"total": len(rows), "left": 0, "right": 0, "tie": 0, "unknown": 0}
    for row in rows:
        counts[row["winner"]] += 1
    comparable = counts["left"] + counts["right"] + counts["tie"]

    result = {
        "left": {"model_id": left["model_id"], "name": left["name"], "brand": left["brand"]},
        "right": {"model_id": right["model_id"], "name": right["name"], "brand": right["brand"]},
        "rows": rows,
        "counts": counts,
        "comparable": comparable,
        "summary": str(llm.get("summary") or "").strip(),
        "note": str(llm.get("note") or "").strip(),
        "llm_ok": bool(llm),
        "generated_at": datetime.now(TZ).isoformat(timespec="seconds"),
        "cached": False,
    }
    if llm:
        _cache_write(cache_key, result)
    return result

# Finite visual themes share a disk cache across requests. Parameter values and
# product photos stay in Gallery and never enter the image-generation request.
SOCIAL_THEMES = (
    "electric cobalt and warm marigold, torn paper and offset print grain",
    "violet and vivid lime, iridescent foil and translucent acrylic",
    "indigo and coral orange, luminous concentric waves and tactile halftone",
    "deep teal and bright apricot, folded paper and luminous glass",
)
SOCIAL_ART_DIR = Path("/app/runtime/seedream-social")
SOCIAL_ART_LOCK = Lock()
SOCIAL_ART_RETRY_AFTER: dict[int, float] = {}


@router.get("/api/v1/param-compare/social-art/{theme}", include_in_schema=False)
def social_art(theme: int):
    if not 0 <= theme < len(SOCIAL_THEMES):
        raise HTTPException(404, "未知封面主题")
    with SOCIAL_ART_LOCK:
        art = SOCIAL_ART_DIR / f"seedream55-v1-{theme}.png"
        if not art.exists():
            if monotonic() < SOCIAL_ART_RETRY_AFTER.get(theme, 0):
                raise HTTPException(503, "AI 封面底图暂不可用")
            try:
                key = (os.getenv("GALLERY_SEEDREAM_API_KEY") or
                       (SOCIAL_ART_DIR / "ark.key").read_text(encoding="utf-8")).strip()
                if not key:
                    raise ValueError("empty key")
                with httpx.Client(timeout=httpx.Timeout(75.0, connect=8.0), trust_env=False) as client:
                    response = client.post(
                        "https://ark.cn-beijing.volces.com/api/v3/images/generations",
                        headers={"Authorization": f"Bearer {key}"},
                        json={
                            "model": "doubao-seedream-5-5-261028",
                            "size": "1728x2304",
                            "response_format": "b64_json",
                            "watermark": False,
                            "prompt": (
                                "Create portrait 3:4 art for a premium consumer-tech comparison campaign. "
                                "Background artwork only, absolutely no letters, words, devices, people or logos. "
                                f"Art direction: {SOCIAL_THEMES[theme]}. "
                                "Bold editorial asymmetry and rich physical texture. Distinct left and right "
                                "color fields with an energetic diagonal intersection. Refined maximum contrast, "
                                "keep spacious centers for real product cutouts and a bright quiet upper area."
                            ),
                        },
                    )
                    response.raise_for_status()
                    image = base64.b64decode(response.json()["data"][0]["b64_json"], validate=True)
                if not image.startswith(b"\x89PNG\r\n\x1a\n") or len(image) > 12 * 1024 * 1024:
                    raise ValueError("invalid generated image")
                SOCIAL_ART_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
                temp = art.with_suffix(".tmp")
                temp.write_bytes(image)
                temp.replace(art)
            except (OSError, httpx.HTTPError, KeyError, IndexError, TypeError, ValueError):
                SOCIAL_ART_RETRY_AFTER[theme] = monotonic() + 60
                raise HTTPException(503, "AI 封面底图暂不可用") from None
        return Response(art.read_bytes(), media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})
