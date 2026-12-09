"""任务持久化：SQLite 单文件，服务重启后任务、失败原因和生成结果都还在。"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from . import config

_LOCK = threading.Lock()
_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  model_a_id TEXT NOT NULL,
  model_b_id TEXT NOT NULL,
  model_a_name TEXT NOT NULL,
  model_b_name TEXT NOT NULL,
  status TEXT NOT NULL,
  stage TEXT NOT NULL,
  progress INTEGER NOT NULL,
  error TEXT NOT NULL DEFAULT '',
  payload TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at DESC);
"""


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _conn() -> sqlite3.Connection:
    config.JOBS_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(config.JOBS_DB), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init() -> None:
    with _conn() as conn:
        conn.executescript(_SCHEMA)


def create_job(model_a: dict, model_b: dict, options: dict | None = None) -> dict:
    job_id = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    payload = {
        "model_a": model_a,
        "model_b": model_b,
        "options": options or {},
        "script": None,
        "timing": None,
        "artifacts": {},
        "warnings": [],
    }
    now = _now()
    with _LOCK, _conn() as conn:
        conn.execute(
            "INSERT INTO jobs (id,created_at,updated_at,model_a_id,model_b_id,model_a_name,"
            "model_b_name,status,stage,progress,error,payload) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (job_id, now, now, model_a["model_id"], model_b["model_id"],
             model_a["model"], model_b["model"], "queued", "queued", 0, "",
             json.dumps(payload, ensure_ascii=False)),
        )
        conn.commit()
    return get_job(job_id)


def _row_to_job(row: sqlite3.Row) -> dict:
    job = dict(row)
    try:
        job["payload"] = json.loads(job.get("payload") or "{}")
    except ValueError:
        job["payload"] = {}
    return job


def get_job(job_id: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    return _row_to_job(row) if row else None


def list_jobs(limit: int = 20) -> list[dict]:
    limit = max(1, min(int(limit or 20), 100))
    with _conn() as conn:
        rows = conn.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [_row_to_job(row) for row in rows]


def update_job(job_id: str, *, status: str | None = None, stage: str | None = None,
               progress: int | None = None, error: str | None = None,
               payload: dict | None = None) -> dict | None:
    fields = ["updated_at=?"]
    values: list[Any] = [_now()]
    if status is not None:
        fields.append("status=?"); values.append(status)
    if stage is not None:
        fields.append("stage=?"); values.append(stage)
    if progress is not None:
        fields.append("progress=?"); values.append(max(0, min(int(progress), 100)))
    if error is not None:
        fields.append("error=?"); values.append(error)
    if payload is not None:
        fields.append("payload=?"); values.append(json.dumps(payload, ensure_ascii=False))
    values.append(job_id)
    with _LOCK, _conn() as conn:
        conn.execute(f"UPDATE jobs SET {','.join(fields)} WHERE id=?", values)
        conn.commit()
    return get_job(job_id)


def mutate_payload(job_id: str, fn) -> dict | None:
    """读-改-写 payload；用于把各阶段结果写回同一个任务。"""
    with _LOCK:
        job = get_job(job_id)
        if not job:
            return None
        payload = job.get("payload") or {}
        fn(payload)
        with _conn() as conn:
            conn.execute("UPDATE jobs SET payload=?, updated_at=? WHERE id=?",
                         (json.dumps(payload, ensure_ascii=False), _now(), job_id))
            conn.commit()
    return get_job(job_id)


def active_job() -> dict | None:
    with _conn() as conn:
        row = conn.execute(
            "SELECT * FROM jobs WHERE status IN ('queued','running') ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
    return _row_to_job(row) if row else None


def mark_failed(job_id: str, message: str, stage: str | None = None) -> dict | None:
    payload_patch = None
    job = get_job(job_id)
    if job:
        payload = job.get("payload") or {}
        payload.setdefault("warnings", []).append({"at": _now(), "message": message})
        payload_patch = payload
    return update_job(job_id, status="failed", stage=stage or (job or {}).get("stage", "failed"),
                      progress=(job or {}).get("progress", 0), error=message[:2000],
                      payload=payload_patch)
