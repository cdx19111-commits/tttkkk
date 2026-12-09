"""讲解稿生成：DeepSeek 只允许引用图库事实，输出后做数字与禁用词校验。

校验不通过会重试一次；仍不通过则使用由参数直接拼出的兜底稿，
保证视频能交付，同时把“用了兜底稿”的原因记录到任务里。
"""
from __future__ import annotations

import json
import re
from typing import Any

import httpx

from . import config

SCENE_IDS = ["cover", "params", "diff", "guide"]
FORBIDDEN = [
    "价格", "售价", "多少钱", "元起", "块钱", "销量", "好评", "差评", "实测", "手感",
    "发热", "信号", "跑分", "帧率", "游戏", "续航时间", "充电时间", "用户评价", "口碑",
    "吊打", "秒杀", "完胜", "闭眼", "智商税", "翻车", "碾压", "天花板", "绝对",
    "最好", "最强", "最大", "最小", "最高", "最低", "最佳", "最值得", "最划算",
]
MAX_TOTAL_CHARS = 215
MIN_TOTAL_CHARS = 145


class ScriptError(RuntimeError):
    pass


def _chat(prompt: str, temperature: float = 0.5, max_tokens: int = 1800) -> str:
    conf = config.llm_config()
    if not conf["api_key"]:
        raise ScriptError("未配置 DEEPSEEK_API_KEY")
    body: dict[str, Any] = {
        "model": conf["model"],
        "messages": [
            {"role": "system", "content": "你只输出严格 JSON，不编造事实表中没有的信息。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    headers = {"Authorization": f"Bearer {conf['api_key']}", "Content-Type": "application/json"}
    try:
        with httpx.Client(base_url=conf["base_url"], timeout=120, trust_env=False) as client:
            response = client.post("/chat/completions", headers=headers, json=body)
            response.raise_for_status()
            payload = response.json()
    except httpx.HTTPError as exc:
        raise ScriptError(f"LLM 调用失败：{type(exc).__name__}") from exc
    try:
        return payload["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as exc:
        raise ScriptError("LLM 返回结构异常") from exc


def _call_llm(facts: dict, feedback: str = "") -> str:
    prompt = f"""你是爱回收图库的短视频编导。请根据下面的真实参数事实表，写一条 42~48 秒、竖屏 9:16 的“两款手机对比”口播稿。

严格规则：
1. 只能使用事实表里出现的型号、参数、数字和差异；不得补充价格、销量、优惠、手感、发热、信号、续航实测、跑分、游戏帧率、用户评价等事实表没有的信息。
2. 不得使用“最好、最强、最大、最高、第一、唯一、绝对、吊打、秒杀、闭眼买、智商税”等绝对化或贬损表达。
3. 四段口播必须分别对应四张图：cover（封面对比）、params（参数速览）、diff（关键差异）、guide（购机建议）。每段 38~50 个汉字，总字数不得超过 200；每段最多 2 句，宁可少说也不要超长。
4. hook 是封面上的短句，8~18 个汉字，有信息量但不夸大；title 是视频标题，8~28 个汉字。
5. 数字一律用阿拉伯数字；单位用中文，例如“7000毫安时”“6.3英寸”“191克”“100瓦”，不要写 mAh、W、g 这类符号。
6. 只输出一个 JSON 对象，不要 Markdown，不要解释。格式：
{{"title":"...","hook":"...","scenes":[{{"id":"cover","narration":"..."}},{{"id":"params","narration":"..."}},{{"id":"diff","narration":"..."}},{{"id":"guide","narration":"..."}}]}}

事实表：
{facts['fact_sheet']}
"""
    if feedback:
        prompt += f"\n上一条输出不合格，必须修正：{feedback}\n请重新输出完整 JSON。\n"
    return _chat(prompt, temperature=0.45)


def _compress_draft(facts: dict, draft: dict) -> str:
    prompt = f"""你是短视频口播压缩编辑。下面是一份已经写好但太长的四段口播稿，事实都来自图库。请在不新增事实、不改变数字、不删除关键差异的前提下压缩。

硬性要求：
1. 必须仍然四段，id 依次为 cover、params、diff、guide。
2. 每段 35~50 个汉字，总字数 155~190；每段最多 2 句。
3. 保留至少两个关键差异和对应数字；不得出现价格、销量、手感、发热、信号、实测、用户评价、"最好/最强/最大/第一/唯一"等表述。
4. 可以合并同义句、删掉铺垫词，但不能新增事实表没有的信息。
5. 只输出 JSON：{{"title":"...","hook":"...","scenes":[{{"id":"cover","narration":"..."}},{{"id":"params","narration":"..."}},{{"id":"diff","narration":"..."}},{{"id":"guide","narration":"..."}}]}}

初稿：
{json.dumps(draft, ensure_ascii=False)}

事实表（只能用这里的信息）：
{facts['fact_sheet']}
"""
    return _chat(prompt, temperature=0.15, max_tokens=1200)


def _extract_json(text: str) -> dict:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start:end + 1])
        raise


def _ground_numbers(text: str, fact_text: str) -> list[str]:
    normalized_fact = fact_text.replace(",", "").replace(" ", "")
    missing = []
    for raw in re.findall(r"\d+(?:\.\d+)?", text or ""):
        token = raw.rstrip("0").rstrip(".") if "." in raw else raw
        candidates = {raw, token, str(int(float(raw))) if float(raw).is_integer() else raw}
        if not any(candidate and candidate in normalized_fact for candidate in candidates):
            missing.append(raw)
    return missing


def validate_script(data: dict, facts: dict) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["输出不是 JSON 对象"]
    title = str(data.get("title") or "").strip()
    hook = str(data.get("hook") or "").strip()
    if not (6 <= len(title) <= 32):
        errors.append("title 长度需在 6~32 字")
    if not (6 <= len(hook) <= 22):
        errors.append("hook 长度需在 6~22 字")
    scenes = data.get("scenes")
    if not isinstance(scenes, list) or len(scenes) != 4:
        return errors + ["scenes 必须正好 4 段"]
    if [str(s.get("id")) for s in scenes] != SCENE_IDS:
        errors.append("scenes 顺序必须是 cover/params/diff/guide")
    total = 0
    fact_text = facts["fact_sheet"] + " " + facts["model_a"]["model"] + " " + facts["model_b"]["model"]
    normalized_fact = fact_text.replace(" ", "")
    for idx, scene in enumerate(scenes):
        narration = str(scene.get("narration") or "").strip()
        length = len(re.sub(r"\s", "", narration))
        total += length
        if length < 32 or length > 62:
            errors.append(f"第 {idx + 1} 段字数 {length} 不在 32~62")
        for word in FORBIDDEN:
            if word in narration or word in hook or word in title:
                errors.append(f"出现禁用词「{word}」")
        missing = _ground_numbers(narration, fact_text)
        if missing:
            errors.append(f"第 {idx + 1} 段出现事实表没有的数字：{','.join(missing)}")
        for name in (facts["model_a"]["model"], facts["model_b"]["model"]):
            compact = name.replace(" ", "")
            if len(compact) >= 4 and compact not in normalized_fact:
                errors.append(f"事实表型号名异常：{name}")
    for word in FORBIDDEN:
        if word in title or word in hook:
            errors.append(f"标题/封面出现禁用词「{word}」")
    missing_hook = _ground_numbers(hook, fact_text)
    if missing_hook:
        errors.append(f"hook 出现事实表没有的数字：{','.join(missing_hook)}")
    if total < MIN_TOTAL_CHARS:
        errors.append(f"总字数 {total} 少于 {MIN_TOTAL_CHARS}")
    if total > MAX_TOTAL_CHARS:
        errors.append(f"总字数 {total} 超过 {MAX_TOTAL_CHARS}")
    # 两款型号至少都要在口播中出现；B 的完整名是 A 的超集时，B 出现即可
    joined = "".join(str(s.get("narration") or "") for s in scenes).replace(" ", "")
    if len(facts["model_b"]["model"].replace(" ", "")) >= 4 and \
            facts["model_b"]["model"].replace(" ", "") not in joined:
        errors.append(f"口播没有提到对比机型 {facts['model_b']['model']}")
    return errors


def fallback_script(facts: dict) -> dict:
    a, b = facts["model_a"]["model"], facts["model_b"]["model"]
    rows = {row["key"]: row for row in facts["rows"]}
    screen_a, screen_b = rows.get("screen", {}).get("a", ""), rows.get("screen", {}).get("b", "")
    battery_a, battery_b = rows.get("battery", {}).get("a", ""), rows.get("battery", {}).get("b", "")
    diffs = facts["diffs"]
    diff_text = "；".join(f"{d['label']}，{a}是{d['a']}，{b}是{d['b']}" for d in diffs[:3])
    guide = facts["guide"]["conclusion"]
    battery_diff = next((d for d in diffs if d["label"] == "电池容量"), None)
    has_back_screen = any(d["label"] == "背屏" for d in diffs)
    if has_back_screen and battery_diff:
        diff_num = abs(float(re.findall(r"[\d.]+", battery_diff["note"])[0])) if re.findall(
            r"[\d.]+", battery_diff["note"]) else ""
        hook = f"多一块背屏，电池少 {int(diff_num)}mAh" if diff_num else "多一块背屏，怎么选？"
    elif any(d["label"] == "屏幕尺寸" for d in diffs):
        hook = "大屏和续航，怎么选？"
    else:
        hook = "真实参数，一次看清"
    scenes = [
        f"只按图库真实参数，对比{a}和{b}。",
        f"核心参数：A款{screen_a}、{battery_a}；B款{screen_b}、{battery_b}。",
        f"主要差异：{diffs[0]['label']}，A款{diffs[0]['a']}、B款{diffs[0]['b']}；"
        f"{diffs[1]['label']}，A款{diffs[1]['a']}、B款{diffs[1]['b']}。",
        f"怎么选？{guide}参数来自图库，发布前请复核。",
    ]
    return {
        "title": f"{a} vs {b}：真实参数对比",
        "hook": hook,
        "scenes": [{"id": scene_id, "narration": text} for scene_id, text in zip(SCENE_IDS, scenes)],
    }


def generate_script(facts: dict) -> dict:
    attempts: list[dict] = []
    feedback = ""
    last_errors: list[str] = []
    for attempt in range(2):
        try:
            raw = _call_llm(facts, feedback)
        except ScriptError as exc:
            attempts.append({"attempt": attempt + 1, "error": str(exc)})
            last_errors = [str(exc)]
            break
        try:
            data = _extract_json(raw)
        except ValueError:
            errors = ["输出不是合法 JSON"]
            attempts.append({"attempt": attempt + 1, "raw": raw[:4000], "errors": errors})
            feedback = "；".join(errors)
            last_errors = errors
            continue
        errors = validate_script(data, facts)
        attempts.append({"attempt": attempt + 1, "raw": raw[:4000], "errors": errors})
        if not errors:
            return {
                "title": data["title"].strip(),
                "hook": data["hook"].strip(),
                "scenes": [{"id": s["id"], "narration": s["narration"].strip()} for s in data["scenes"]],
                "source": "llm",
                "model": config.llm_config()["model"],
                "attempts": attempts,
                "warnings": [],
            }
        # 初稿事实正确但超长时，单独做一次“压缩改写”，比反复重写更容易控制字数
        if isinstance(data, dict) and isinstance(data.get("scenes"), list) and len(data["scenes"]) == 4:
            try:
                raw_short = _compress_draft(facts, data)
                short = _extract_json(raw_short)
                short_errors = validate_script(short, facts)
                attempts.append({"attempt": f"{attempt + 1}-compress", "raw": raw_short[:4000],
                                 "errors": short_errors})
                if not short_errors:
                    return {
                        "title": short["title"].strip(),
                        "hook": short["hook"].strip(),
                        "scenes": [{"id": s["id"], "narration": s["narration"].strip()}
                                   for s in short["scenes"]],
                        "source": "llm",
                        "model": config.llm_config()["model"],
                        "attempts": attempts,
                        "warnings": [],
                        "compressed": True,
                    }
            except (ScriptError, ValueError, KeyError, TypeError) as exc:
                attempts.append({"attempt": f"{attempt + 1}-compress", "error": str(exc)[:500]})
        feedback = "；".join(errors[:6])
        last_errors = errors

    script = fallback_script(facts)
    script["scenes"] = script["scenes"][:4]
    script.update({
        "source": "fallback",
        "model": "rule-based",
        "attempts": attempts,
        "warnings": ["LLM 稿件未通过校验，已使用参数模板兜底稿：" + "；".join(last_errors[:4])],
    })
    return script
