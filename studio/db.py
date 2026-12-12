"""SQLite persistence layer for MyVoice Studio (voices, jobs, settings)."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import clone_speak

WORKSPACE_DIR = clone_speak.WORKSPACE_DIR
DATA_DIR = WORKSPACE_DIR / "data"
DB_PATH = DATA_DIR / "studio.db"
JOBS_OUT_DIR = WORKSPACE_DIR / "output" / "studio_jobs"

DEFAULT_SETTINGS: dict[str, Any] = {
    "idle_unload_minutes": 15,
    "llm_base_url": "",
    "llm_api_key": "",
    "llm_model": "",
}

_lock = threading.Lock()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_db() -> None:
    """Initialize SQLite schema and seed default voices/settings if empty."""
    JOBS_OUT_DIR.mkdir(parents=True, exist_ok=True)
    with _lock:
        conn = _connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS voices (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    lang_key TEXT NOT NULL,
                    language TEXT NOT NULL,
                    lang_code TEXT NOT NULL,
                    model TEXT NOT NULL,
                    license TEXT NOT NULL DEFAULT '',
                    ref_audio TEXT NOT NULL DEFAULT '',
                    ref_text TEXT NOT NULL DEFAULT '',
                    extra_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL DEFAULT '',
                    voice_id TEXT NOT NULL,
                    voice_name TEXT NOT NULL DEFAULT '',
                    lang_key TEXT NOT NULL DEFAULT 'en',
                    model TEXT NOT NULL DEFAULT '',
                    genre TEXT NOT NULL DEFAULT 'custom',
                    style TEXT NOT NULL DEFAULT 'simple',
                    speed REAL NOT NULL DEFAULT 1.0,
                    emphasis REAL NOT NULL DEFAULT 0.5,
                    script TEXT NOT NULL,
                    advanced_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'queued',
                    completed_segments INTEGER NOT NULL DEFAULT 0,
                    total_segments INTEGER NOT NULL DEFAULT 0,
                    progress_msg TEXT NOT NULL DEFAULT 'Queued',
                    out_path TEXT NOT NULL DEFAULT '',
                    metrics_json TEXT NOT NULL DEFAULT '{}',
                    error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    started_at TEXT NOT NULL DEFAULT '',
                    finished_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            conn.commit()

            # Seed settings
            for k, v in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                    (k, json.dumps(v)),
                )

            # Seed voices from voices.json (or voices.example.json on fresh public clone)
            count = conn.execute("SELECT COUNT(*) FROM voices").fetchone()[0]
            if count == 0:
                cfg_path = WORKSPACE_DIR / "voices.json"
                if not cfg_path.exists():
                    cfg_path = WORKSPACE_DIR / "voices.example.json"
                if cfg_path.exists():
                    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                    now = _utc_now()
                    for lang_key, vcfg in cfg.get("voices", {}).items():
                        extra = {
                            k: v
                            for k, v in vcfg.items()
                            if k
                            not in {
                                "model",
                                "license",
                                "language",
                                "lang_code",
                                "ref_audio",
                                "ref_text",
                            }
                        }
                        display_name = f"My {vcfg.get('language', lang_key.upper())} Voice"
                        conn.execute(
                            """
                            INSERT INTO voices (
                                id, name, lang_key, language, lang_code, model,
                                license, ref_audio, ref_text, extra_json, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                lang_key,
                                display_name,
                                lang_key,
                                str(vcfg.get("language", lang_key)),
                                str(vcfg.get("lang_code", lang_key)),
                                str(vcfg.get("model", "")),
                                str(vcfg.get("license", "")),
                                str(vcfg.get("ref_audio", "")),
                                str(vcfg.get("ref_text", "")),
                                json.dumps(extra),
                                now,
                                now,
                            ),
                        )
            conn.commit()
        finally:
            conn.close()


def _row_to_voice(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    extra = json.loads(d.pop("extra_json", "{}") or "{}")
    d["extra"] = extra
    ref_audio = d.get("ref_audio", "")
    ref_path = clone_speak.resolve_path(ref_audio) if ref_audio else None
    d["ref_audio_exists"] = bool(ref_path and ref_path.exists())
    d["non_commercial"] = "NC" in d.get("license", "").upper()
    return d


def list_voices() -> list[dict[str, Any]]:
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute("SELECT * FROM voices ORDER BY created_at ASC").fetchall()
            return [_row_to_voice(r) for r in rows]
        finally:
            conn.close()


def get_voice(voice_id: str) -> dict[str, Any] | None:
    with _lock:
        conn = _connect()
        try:
            row = conn.execute("SELECT * FROM voices WHERE id = ?", (voice_id,)).fetchone()
            return _row_to_voice(row) if row else None
        finally:
            conn.close()


def upsert_voice(
    *,
    voice_id: str | None,
    name: str,
    lang_key: str,
    language: str,
    lang_code: str,
    model: str,
    license_str: str,
    ref_audio: str,
    ref_text: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = _utc_now()
    vid = voice_id or f"voice_{uuid.uuid4().hex[:8]}"
    extra_json = json.dumps(extra or {})
    with _lock:
        conn = _connect()
        try:
            existing = conn.execute("SELECT id, created_at FROM voices WHERE id = ?", (vid,)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE voices SET
                        name = ?, lang_key = ?, language = ?, lang_code = ?,
                        model = ?, license = ?, ref_audio = ?, ref_text = ?,
                        extra_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (name, lang_key, language, lang_code, model, license_str, ref_audio, ref_text, extra_json, now, vid),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO voices (
                        id, name, lang_key, language, lang_code, model,
                        license, ref_audio, ref_text, extra_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (vid, name, lang_key, language, lang_code, model, license_str, ref_audio, ref_text, extra_json, now, now),
                )
            conn.commit()
            row = conn.execute("SELECT * FROM voices WHERE id = ?", (vid,)).fetchone()
            return _row_to_voice(row)
        finally:
            conn.close()


def delete_voice(voice_id: str) -> bool:
    with _lock:
        conn = _connect()
        try:
            cur = conn.execute("DELETE FROM voices WHERE id = ?", (voice_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def voice_to_engine_cfg(voice: dict[str, Any]) -> dict[str, Any]:
    """Convert a DB voice record into the voice_cfg dict expected by clone_speak.py."""
    cfg = dict(voice.get("extra") or {})
    cfg.update(
        {
            "model": voice["model"],
            "license": voice["license"],
            "language": voice["language"],
            "lang_code": voice["lang_code"],
            "ref_audio": voice["ref_audio"],
            "ref_text": voice["ref_text"],
        }
    )
    return cfg


def _row_to_job(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["advanced"] = json.loads(d.pop("advanced_json", "{}") or "{}")
    d["metrics"] = json.loads(d.pop("metrics_json", "{}") or "{}")
    out_p = Path(d["out_path"]) if d.get("out_path") else None
    d["audio_ready"] = bool(d["status"] == "done" and out_p and out_p.exists())
    return d


def create_job(
    *,
    title: str,
    voice: dict[str, Any],
    genre: str,
    style: str,
    speed: float,
    emphasis: float,
    script: str,
    advanced: dict[str, Any] | None = None,
    total_segments: int = 0,
) -> dict[str, Any]:
    job_id = uuid.uuid4().hex[:12]
    now = _utc_now()
    clean_title = title.strip() or (script.strip().splitlines()[0][:60] if script.strip() else f"Job {job_id}")
    with _lock:
        conn = _connect()
        try:
            conn.execute(
                """
                INSERT INTO jobs (
                    id, title, voice_id, voice_name, lang_key, model,
                    genre, style, speed, emphasis, script, advanced_json,
                    status, completed_segments, total_segments, progress_msg, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', 0, ?, 'Queued', ?)
                """,
                (
                    job_id,
                    clean_title,
                    voice["id"],
                    voice["name"],
                    voice["lang_key"],
                    voice["model"],
                    genre,
                    style,
                    float(speed),
                    float(emphasis),
                    script,
                    json.dumps(advanced or {}),
                    int(total_segments),
                    now,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return _row_to_job(row)
        finally:
            conn.close()


def update_job(job_id: str, **fields: Any) -> None:
    if not fields:
        return
    cols: list[str] = []
    vals: list[Any] = []
    for k, v in fields.items():
        if k == "metrics":
            cols.append("metrics_json = ?")
            vals.append(json.dumps(v))
        elif k == "advanced":
            cols.append("advanced_json = ?")
            vals.append(json.dumps(v))
        else:
            cols.append(f"{k} = ?")
            vals.append(v)
    vals.append(job_id)
    with _lock:
        conn = _connect()
        try:
            conn.execute(f"UPDATE jobs SET {', '.join(cols)} WHERE id = ?", vals)
            conn.commit()
        finally:
            conn.close()


def get_job(job_id: str) -> dict[str, Any] | None:
    with _lock:
        conn = _connect()
        try:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return _row_to_job(row) if row else None
        finally:
            conn.close()


def list_jobs(limit: int = 50) -> list[dict[str, Any]]:
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [_row_to_job(r) for r in rows]
        finally:
            conn.close()


def delete_job(job_id: str) -> dict[str, Any] | None:
    job = get_job(job_id)
    if not job:
        return None
    with _lock:
        conn = _connect()
        try:
            conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            conn.commit()
        finally:
            conn.close()
    if job.get("out_path"):
        p = Path(job["out_path"])
        if p.exists():
            try:
                p.unlink()
            except OSError:
                pass
    return job


def get_settings() -> dict[str, Any]:
    out = dict(DEFAULT_SETTINGS)
    with _lock:
        conn = _connect()
        try:
            for row in conn.execute("SELECT key, value FROM settings").fetchall():
                try:
                    out[row["key"]] = json.loads(row["value"])
                except Exception:
                    out[row["key"]] = row["value"]
        finally:
            conn.close()
    return out


def update_settings(patch: dict[str, Any]) -> dict[str, Any]:
    with _lock:
        conn = _connect()
        try:
            for k, v in patch.items():
                if k in DEFAULT_SETTINGS:
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (k, json.dumps(v)),
                    )
            conn.commit()
        finally:
            conn.close()
    return get_settings()
