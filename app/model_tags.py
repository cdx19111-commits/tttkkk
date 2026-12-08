"""Persist model tag rules independently from gallery assets."""
import json
import operator
import os
import re
import sqlite3
import unicodedata
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from fastapi import HTTPException

BASE_FIELDS = {
    "model": "型号", "brand": "品牌", "colors": "Gaia 标准颜色",
    "images": "已有颜色图片", "missing_colors": "缺图颜色",
}
COMPARISONS = {
    "大于": operator.gt, ">": operator.gt, "高于": operator.gt, "超过": operator.gt,
    "小于": operator.lt, "<": operator.lt, "低于": operator.lt, "低于等于": operator.le,
    "大于等于": operator.ge, "不少于": operator.ge, "不小于": operator.ge, "至少": operator.ge, ">=": operator.ge,
    "小于等于": operator.le, "不超过": operator.le, "不大于": operator.le, "至多": operator.le, "<=": operator.le,
}
EQUALITY = {"等于", "为", "是", "="}
TEXT_OPS = {"包含", "不包含", "不等于"} | EQUALITY
PREFIX = re.compile("^(" + "|".join(map(re.escape, sorted(
    set(COMPARISONS) | TEXT_OPS, key=lambda value: (-len(value), value)
))) + r")\s*(.*)$")
NUMBER = re.compile(r"^([+-]?\d+(?:\.\d+)?)\s*([a-z%°\"\u3400-\u9fff]+)?$")
UNITS = {
    "毫安时": ("mah", 1), "安时": ("mah", 1000), "ah": ("mah", 1000),
    "瓦": ("w", 1), "千瓦": ("w", 1000), "kw": ("w", 1000),
    "英寸": ("inch", 1), '"': ("inch", 1),
}
PRESENCE = {"为空", "有值", "无图片", "有图片"}
TAG_STORE = Path(os.getenv("MODEL_TAG_DB", "/app/tag-data/rules.sqlite3"))


def normalize(value):
    return unicodedata.normalize("NFKC", str(value)).strip().casefold().replace("毫安小时", "毫安时")


def measurement(value):
    match = NUMBER.fullmatch(re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", normalize(value)))
    if not match:
        return None
    number, unit = match.groups()
    unit = (unit or "").strip()
    key, factor = UNITS.get(unit, (unit, 1))
    return Decimal(number) * factor, key


def parse_condition(raw):
    text = normalize(raw)
    if text in PRESENCE:
        return text, "", None
    match = PREFIX.match(text)
    operation, expected = match.groups() if match else ("等于", text)
    number = measurement(expected)
    if not expected or (operation in COMPARISONS and number is None):
        raise ValueError("请输入有效条件，例如「大于 4000 毫安时」或「包含 Apple」")
    return operation, expected, number


def field_values(row, field):
    if field.startswith("param:"):
        return [param["value"] for param in row["model_params"] if param["name"] == field[6:]]
    if field == "images":
        return [image.get("color") or "未标色" for image in row["images"]]
    value = row.get(field)
    return value if isinstance(value, list) else [value]


def evaluate_condition(row, field, condition):
    operation, expected, target = condition
    values = [normalize(v) for v in field_values(row, field)
              if v is not None and normalize(v) not in {"", "—", "-", "未知", "暂无数据"}]
    if operation in PRESENCE:
        if field == "missing_colors" and not row["colors"]:
            return None
        return bool(values) == (operation in {"有值", "有图片"})
    if not values:
        return None
    if operation in COMPARISONS or (target and target[1] and operation in EQUALITY | {"不等于"}):
        op = COMPARISONS.get(operation, operator.eq)
        results = []
        for value in values:
            actual = measurement(value)
            if actual and (not target[1] or actual[1] == target[1]):
                results.append(op(actual[0], target[0]))
            else:
                results.append(None)
        matched = True if True in results else None if None in results else False
    else:
        matched = any(expected in v for v in values) if operation in {"包含", "不包含"} else expected in values
    return not matched if matched is not None and operation in {"不等于", "不包含"} else matched


def compile_rule(rule):
    return [(clause["join"], clause["field"], parse_condition(clause["condition"]))
            for clause in rule["clauses"]]


def evaluate_rule(row, clauses):
    result = None
    for join, field, condition in clauses:
        current = evaluate_condition(row, field, condition)
        if join == "first":
            result = current
        elif join == "or":
            result = True if result is True or current is True else None if None in (result, current) else False
        else:
            if join == "and_not" and current is not None:
                current = not current
            result = False if result is False or current is False else None if None in (result, current) else True
    return result


def connect():
    db = sqlite3.connect(TAG_STORE)
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS model_tags (
            id INTEGER PRIMARY KEY AUTOINCREMENT, category TEXT NOT NULL,
            name TEXT NOT NULL, clauses TEXT NOT NULL, UNIQUE(category, name))""")
        return db
    except sqlite3.Error:
        db.close()
        raise


def list_rules(category):
    if not TAG_STORE.exists():
        return []
    with closing(connect()) as db:
        rows = db.execute("SELECT id, name, clauses FROM model_tags WHERE category = ? ORDER BY id", (category,))
        return [{"id": tag_id, "name": name, "clauses": json.loads(clauses)} for tag_id, name, clauses in rows]


def save_rule(category, name, clauses):
    TAG_STORE.parent.mkdir(parents=True, exist_ok=True)
    try:
        with closing(connect()) as db, db:
            cursor = db.execute("INSERT INTO model_tags(category, name, clauses) VALUES (?, ?, ?)",
                                (category, name, json.dumps(clauses, ensure_ascii=False)))
            return cursor.lastrowid
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "该品类已有同名标签") from exc


def evaluate_rows(rows, rules, filters):
    compiled = [(str(rule["id"]), compile_rule(rule)) for rule in rules]
    for row in rows:
        row["tags"] = {key: evaluate_rule(row, clauses) for key, clauses in compiled}
        if all((row["tags"][key] is True) == expected for key, expected in filters.items()):
            yield row
