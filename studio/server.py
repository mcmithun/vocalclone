"""FastAPI server for MyVoice Studio — Web UI + HTTP API for Hermes/Docker & local agents."""

from __future__ import annotations

import os
import re
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import clone_speak
from studio import db, director
from studio.worker import worker

STATIC_DIR = Path(__file__).resolve().parent / "static"

MODEL_CATALOG: list[dict[str, Any]] = [
    {
        "model": "mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16",
        "label": "Qwen3-TTS 1.7B (English — High Quality)",
        "lang_key": "en",
        "language": "English",
        "lang_code": "english",
        "license": "Apache-2.0",
        "extra": {
            "min_temperature": 0.72,
            "retry_on_cutoff": True,
            "cutoff_tail_rms": 0.035,
            "max_cutoff_retries": 2,
        },
    },
    {
        "model": "mlx-community/Qwen3-TTS-12Hz-0.6B-Base-bf16",
        "label": "Qwen3-TTS 0.6B (English — Faster / Lighter)",
        "lang_key": "en",
        "language": "English",
        "lang_code": "english",
        "license": "Apache-2.0",
        "extra": {
            "min_temperature": 0.72,
            "retry_on_cutoff": True,
            "cutoff_tail_rms": 0.035,
            "max_cutoff_retries": 2,
        },
    },
    {
        "model": "mlx-community/OmniVoice-8bit",
        "label": "OmniVoice 8-bit (Malayalam / Multilingual — Non-Commercial)",
        "lang_key": "ml",
        "language": "Malayalam",
        "lang_code": "ml",
        "license": "CC-BY-NC-4.0 (weights) / Apache-2.0 (code)",
        "extra": {
            "use_ref_audio": True,
            "trim_trailing_silence": True,
            "duration_scale": 0.88,
        },
    },
]


def _load_base_config() -> dict[str, Any]:
    cfg_path = clone_speak.CONFIG_PATH
    if not cfg_path.exists():
        cfg_path = clone_speak.WORKSPACE_DIR / "voices.example.json"
    return clone_speak.load_config(cfg_path)


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return slug[:32] or "voice"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    worker.start()
    yield
    worker.stop()


app = FastAPI(
    title="MyVoice Studio",
    description="Local Apple Silicon MLX Voice Cloning Studio & HTTP API",
    version="1.0.0",
    lifespan=lifespan,
)


# ── Pydantic Models ──────────────────────────────────────────────────────────


class SplitRequest(BaseModel):
    script: str
    max_words: int = Field(default=18, ge=8, le=40)
    style: str = "simple"
    speed: float = 1.0
    emphasis: float = 0.5


class DirectRequest(BaseModel):
    raw_text: str
    genre: str = "news_anchor"
    language: str = "English"
    extra_instructions: str = ""


class JobCreateRequest(BaseModel):
    title: str = ""
    voice_id: str = "en"
    script: str
    genre: str = "custom"
    style: str | None = None
    speed: float | None = None
    emphasis: float | None = None
    auto_split: bool = False
    advanced: dict[str, Any] = Field(default_factory=dict)


class SettingsUpdateRequest(BaseModel):
    idle_unload_minutes: int | None = Field(default=None, ge=0, le=240)
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None


class LLMProbeRequest(BaseModel):
    base_url: str = ""
    api_key: str = ""
    model: str = ""


# ── Health & Model Lifecycle ─────────────────────────────────────────────────


@app.get("/api/health")
def api_health() -> dict[str, Any]:
    metal_ok = False
    try:
        import mlx.core as mx

        metal_ok = bool(mx.metal.is_available())
    except Exception:
        metal_ok = False
    return {
        "ok": True,
        "metal_available": metal_ok,
        "worker": worker.get_status(),
        "voices_count": len(db.list_voices()),
    }


@app.post("/api/model/unload")
def api_unload_model() -> dict[str, Any]:
    status = worker.get_status()
    if status["busy"]:
        raise HTTPException(status_code=409, detail="Worker is currently rendering a job; wait until it finishes.")
    unloaded = worker.unload_model()
    return {"unloaded": unloaded, "worker": worker.get_status()}


# ── Presets & Models ─────────────────────────────────────────────────────────


@app.get("/api/presets")
def api_presets() -> dict[str, Any]:
    cfg = _load_base_config()
    return {
        "genres": list(director.GENRES.values()),
        "styles": cfg.get("presets", {}),
        "inline_speed_tags": cfg.get("inline_speed_tags", {"slow": 0.84, "fast": 1.18}),
        "models": MODEL_CATALOG,
        "audio": cfg.get("audio", {}),
    }


# ── Voice Library ────────────────────────────────────────────────────────────


@app.get("/api/voices")
def api_list_voices() -> dict[str, Any]:
    return {"voices": db.list_voices()}


@app.post("/api/voices")
async def api_save_voice(
    voice_id: str = Form(default=""),
    name: str = Form(...),
    lang_key: str = Form(default="en"),
    language: str = Form(default="English"),
    lang_code: str = Form(default="english"),
    model: str = Form(default="mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16"),
    license_str: str = Form(default="Apache-2.0"),
    ref_text: str = Form(default=""),
    audio_file: UploadFile | None = File(default=None),
) -> dict[str, Any]:
    clean_name = name.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="Voice name is required.")

    existing = db.get_voice(voice_id.strip()) if voice_id.strip() else None
    vid = existing["id"] if existing else f"{_slugify(clean_name)}_{lang_key.strip().lower()[:6]}"
    if not existing and db.get_voice(vid):
        vid = None  # let db generate unique id

    ref_audio_rel = existing["ref_audio"] if existing else ""
    extra = dict(existing.get("extra") or {}) if existing else {}

    # Seed sensible model defaults for new voices
    if not existing:
        for cat in MODEL_CATALOG:
            if cat["model"] == model:
                extra = dict(cat["extra"])
                break

    # Save & prep uploaded or mic-recorded reference audio
    if audio_file is not None and audio_file.filename:
        raw_bytes = await audio_file.read()
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Uploaded audio file is empty.")
        suffix = Path(audio_file.filename).suffix or ".webm"
        target_slug = vid or _slugify(clean_name)
        target_wav = clone_speak.WORKSPACE_DIR / "ref_samples" / f"ref_{target_slug}.wav"
        with tempfile.TemporaryDirectory() as tmpdir:
            raw_path = Path(tmpdir) / f"upload{suffix}"
            raw_path.write_bytes(raw_bytes)
            try:
                clone_speak.prep_reference_audio(raw_path, lang_key, out_path=target_wav)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"ffmpeg reference prep failed: {exc}") from exc
        ref_audio_rel = str(target_wav.relative_to(clone_speak.WORKSPACE_DIR))

    saved = db.upsert_voice(
        voice_id=vid,
        name=clean_name,
        lang_key=lang_key.strip().lower() or "en",
        language=language.strip() or "English",
        lang_code=lang_code.strip() or "english",
        model=model.strip(),
        license_str=license_str.strip(),
        ref_audio=ref_audio_rel,
        ref_text=ref_text.strip(),
        extra=extra,
    )
    return {"voice": saved}


@app.delete("/api/voices/{voice_id}")
def api_delete_voice(voice_id: str) -> dict[str, Any]:
    if not db.delete_voice(voice_id):
        raise HTTPException(status_code=404, detail="Voice profile not found.")
    return {"deleted": True, "id": voice_id}


@app.get("/api/voices/{voice_id}/ref-audio")
def api_voice_ref_audio(voice_id: str) -> FileResponse:
    voice = db.get_voice(voice_id)
    if not voice or not voice.get("ref_audio"):
        raise HTTPException(status_code=404, detail="Reference audio not found.")
    p = clone_speak.resolve_path(voice["ref_audio"])
    if not p.exists():
        raise HTTPException(status_code=404, detail="Reference audio file missing on disk.")
    return FileResponse(str(p), media_type="audio/wav", filename=p.name)


# ── Script Director & Dry-Run ────────────────────────────────────────────────


@app.post("/api/script/split")
def api_script_split(req: SplitRequest) -> dict[str, Any]:
    cfg = _load_base_config()
    split_text = director.auto_split_script(req.script, max_words=req.max_words)
    segments = director.preview_dry_run(
        split_text,
        default_style=req.style,
        speed=req.speed,
        emphasis=req.emphasis,
        presets=cfg["presets"],
        inline_speed_tags=cfg.get("inline_speed_tags"),
    )
    return {
        "script": split_text,
        "segments": segments,
        "segment_count": len(segments),
        "long_sentence_warnings": sum(1 for s in segments if s.get("long_sentence_warning")),
    }


@app.post("/api/script/preview")
def api_script_preview(req: SplitRequest) -> dict[str, Any]:
    cfg = _load_base_config()
    segments = director.preview_dry_run(
        req.script,
        default_style=req.style,
        speed=req.speed,
        emphasis=req.emphasis,
        presets=cfg["presets"],
        inline_speed_tags=cfg.get("inline_speed_tags"),
    )
    return {
        "segments": segments,
        "segment_count": len(segments),
        "long_sentence_warnings": sum(1 for s in segments if s.get("long_sentence_warning")),
    }


@app.post("/api/script/direct")
def api_script_direct(req: DirectRequest) -> dict[str, Any]:
    if not req.raw_text.strip():
        raise HTTPException(status_code=400, detail="Input text is empty.")
    settings = db.get_settings()
    try:
        directed = director.direct_script_with_llm(
            raw_text=req.raw_text,
            genre_id=req.genre,
            language=req.language,
            settings=settings,
            extra_instructions=req.extra_instructions,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"LLM Director request failed: {exc}") from exc
    return {"script": directed}


# ── Render Jobs ──────────────────────────────────────────────────────────────


@app.post("/api/jobs")
def api_create_job(req: JobCreateRequest) -> dict[str, Any]:
    if not req.script.strip():
        raise HTTPException(status_code=400, detail="Script text cannot be empty.")

    voice = db.get_voice(req.voice_id)
    if not voice:
        raise HTTPException(status_code=404, detail=f"Voice profile '{req.voice_id}' not found.")
    if not voice.get("ref_audio_exists"):
        raise HTTPException(
            status_code=400,
            detail=f"Reference audio is missing for voice '{voice['name']}'. Upload or record a reference clip in the Voice Library first.",
        )

    genre_cfg = director.GENRES.get(req.genre, director.GENRES["custom"])
    style = req.style or genre_cfg["default_style"]
    speed = float(req.speed if req.speed is not None else genre_cfg["default_speed"])
    emphasis = float(req.emphasis if req.emphasis is not None else genre_cfg["default_emphasis"])

    script_text = director.auto_split_script(req.script) if req.auto_split else req.script.strip()
    cfg = _load_base_config()
    segments = clone_speak.parse_script(
        script_text,
        default_style=style,
        inline_speed_tags=cfg.get("inline_speed_tags"),
    )
    if not segments:
        raise HTTPException(status_code=400, detail="No speakable segments found after parsing tags.")

    job = db.create_job(
        title=req.title,
        voice=voice,
        genre=req.genre,
        style=style,
        speed=speed,
        emphasis=emphasis,
        script=script_text,
        advanced=req.advanced,
        total_segments=len(segments),
    )
    worker.enqueue(job["id"])
    return {"job": job}


@app.get("/api/jobs")
def api_list_jobs(limit: int = 50) -> dict[str, Any]:
    return {"jobs": db.list_jobs(limit=limit), "worker": worker.get_status()}


@app.get("/api/jobs/{job_id}")
def api_get_job(job_id: str) -> dict[str, Any]:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    return {"job": job, "worker": worker.get_status()}


@app.get("/api/jobs/{job_id}/audio")
def api_get_job_audio(job_id: str) -> FileResponse:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    if job["status"] != "done" or not job.get("out_path"):
        raise HTTPException(status_code=409, detail=f"Job audio not ready (status={job['status']}).")
    p = Path(job["out_path"])
    if not p.exists():
        raise HTTPException(status_code=404, detail="Rendered WAV file missing on disk.")
    dl_name = f"{_slugify(job['title'])}_{job['id']}.wav"
    return FileResponse(str(p), media_type="audio/wav", filename=dl_name)


@app.delete("/api/jobs/{job_id}")
def api_delete_job(job_id: str) -> dict[str, Any]:
    deleted = db.delete_job(job_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Job not found.")
    return {"deleted": True, "id": job_id}


# ── Settings ─────────────────────────────────────────────────────────────────


@app.get("/api/settings")
def api_get_settings() -> dict[str, Any]:
    s = db.get_settings()
    return {
        "idle_unload_minutes": s.get("idle_unload_minutes", 15),
        "llm_base_url": s.get("llm_base_url", ""),
        "llm_model": s.get("llm_model", ""),
        "has_api_key": bool(str(s.get("llm_api_key", "")).strip()),
    }


@app.put("/api/settings")
def api_put_settings(req: SettingsUpdateRequest) -> dict[str, Any]:
    patch: dict[str, Any] = {}
    if req.idle_unload_minutes is not None:
        patch["idle_unload_minutes"] = req.idle_unload_minutes
    if req.llm_base_url is not None:
        patch["llm_base_url"] = req.llm_base_url.strip()
    if req.llm_model is not None:
        patch["llm_model"] = req.llm_model.strip()
    if req.llm_api_key is not None and req.llm_api_key != "":
        patch["llm_api_key"] = req.llm_api_key.strip()
    db.update_settings(patch)
    return api_get_settings()


@app.post("/api/llm/models")
def api_llm_models(req: LLMProbeRequest) -> dict[str, Any]:
    saved = db.get_settings()
    base_url = req.base_url.strip() or str(saved.get("llm_base_url", ""))
    api_key = req.api_key.strip() or str(saved.get("llm_api_key", ""))
    try:
        return director.fetch_llm_models(base_url=base_url, api_key=api_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not fetch /models: {exc}") from exc


@app.post("/api/llm/test")
def api_llm_test(req: LLMProbeRequest) -> dict[str, Any]:
    saved = db.get_settings()
    base_url = req.base_url.strip() or str(saved.get("llm_base_url", ""))
    api_key = req.api_key.strip() or str(saved.get("llm_api_key", ""))
    model = req.model.strip() or str(saved.get("llm_model", ""))
    try:
        return director.test_llm_model(base_url=base_url, model=model, api_key=api_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Model test failed: {exc}") from exc


# ── Static Frontend SPA ──────────────────────────────────────────────────────

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def serve_index() -> FileResponse:
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Studio UI not built yet.")
    return FileResponse(str(index_path), media_type="text/html")


def main() -> None:
    host = os.environ.get("MYVOICE_HOST", "127.0.0.1")
    port = int(os.environ.get("MYVOICE_PORT", "8765"))
    uvicorn.run("studio.server:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    main()
