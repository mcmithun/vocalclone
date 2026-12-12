"""Single-slot FIFO GPU worker with warm MLX model caching and idle auto-unload."""

from __future__ import annotations

import gc
import queue
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import clone_speak
from studio import db


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class StudioWorker:
    def __init__(self) -> None:
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._state_lock = threading.Lock()
        self._model_lock = threading.Lock()
        self._stop_event = threading.Event()

        self._cached_model_id: str | None = None
        self._cached_model: Any | None = None
        self._last_used_ts: float = 0.0
        self._current_job_id: str | None = None
        self._worker_thread: threading.Thread | None = None
        self._watchdog_thread: threading.Thread | None = None

    def start(self) -> None:
        if self._worker_thread and self._worker_thread.is_alive():
            return
        self._stop_event.clear()
        self._worker_thread = threading.Thread(target=self._run_loop, name="myvoice-gpu-worker", daemon=True)
        self._watchdog_thread = threading.Thread(target=self._idle_watchdog, name="myvoice-idle-watchdog", daemon=True)
        self._worker_thread.start()
        self._watchdog_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._queue.put(None)
        self.unload_model()

    def enqueue(self, job_id: str) -> None:
        self._queue.put(job_id)

    def get_status(self) -> dict[str, Any]:
        with self._state_lock:
            idle_sec = round(time.time() - self._last_used_ts, 1) if self._cached_model_id and self._last_used_ts else 0.0
            return {
                "loaded_model": self._cached_model_id,
                "busy": self._current_job_id is not None,
                "current_job_id": self._current_job_id,
                "queue_depth": self._queue.qsize(),
                "idle_seconds": idle_sec if self._current_job_id is None else 0.0,
            }

    def unload_model(self) -> bool:
        """Unload cached MLX model from unified memory if worker is idle."""
        with self._model_lock:
            if self._cached_model is None:
                return False
            self._cached_model = None
            self._cached_model_id = None
            self._last_used_ts = 0.0
            gc.collect()
            try:
                import mlx.core as mx

                if hasattr(mx, "clear_cache"):
                    mx.clear_cache()
                elif hasattr(mx, "metal") and hasattr(mx.metal, "clear_cache"):
                    mx.metal.clear_cache()
            except Exception:
                pass
            return True

    def _get_or_load_model(self, model_id: str, job_id: str, total_segments: int) -> Any:
        with self._model_lock:
            if self._cached_model is not None and self._cached_model_id == model_id:
                self._last_used_ts = time.time()
                return self._cached_model

            if self._cached_model is not None:
                db.update_job(job_id, progress_msg=f"Unloading {self._cached_model_id}...")
                self._cached_model = None
                self._cached_model_id = None
                gc.collect()
                try:
                    import mlx.core as mx

                    if hasattr(mx, "clear_cache"):
                        mx.clear_cache()
                except Exception:
                    pass

            db.update_job(
                job_id,
                completed_segments=0,
                total_segments=total_segments,
                progress_msg=f"Loading MLX model {model_id}...",
            )
            model = clone_speak.load_tts_model(model_id)
            self._cached_model = model
            self._cached_model_id = model_id
            self._last_used_ts = time.time()
            return model

    def _idle_watchdog(self) -> None:
        while not self._stop_event.wait(30.0):
            settings = db.get_settings()
            timeout_min = float(settings.get("idle_unload_minutes", 15) or 0)
            if timeout_min <= 0:
                continue
            with self._state_lock:
                busy = self._current_job_id is not None
                has_model = self._cached_model_id is not None
                last_used = self._last_used_ts
            if (not busy) and has_model and last_used > 0 and (time.time() - last_used) >= timeout_min * 60.0:
                self.unload_model()

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                job_id = self._queue.get(timeout=1.0)
            except queue.Empty:
                continue
            if job_id is None:
                break

            with self._state_lock:
                self._current_job_id = job_id

            try:
                self._process_job(job_id)
            except Exception as exc:
                db.update_job(
                    job_id,
                    status="failed",
                    error=str(exc),
                    progress_msg=f"Failed: {exc}",
                    finished_at=_utc_now(),
                )
            finally:
                with self._state_lock:
                    self._current_job_id = None
                    self._last_used_ts = time.time()
                self._queue.task_done()

    def _process_job(self, job_id: str) -> None:
        job = db.get_job(job_id)
        if not job:
            return

        voice = db.get_voice(job["voice_id"])
        if not voice:
            raise ValueError(f"Voice profile not found: {job['voice_id']}")

        cfg_path = clone_speak.CONFIG_PATH
        if not cfg_path.exists():
            cfg_path = clone_speak.WORKSPACE_DIR / "voices.example.json"
        base_cfg = clone_speak.load_config(cfg_path)
        presets = base_cfg["presets"]
        audio_cfg = base_cfg.get("audio", {})
        inline_speed_tags = base_cfg.get("inline_speed_tags")

        voice_cfg = db.voice_to_engine_cfg(voice)
        adv = job.get("advanced") or {}
        model_id = str(adv.get("model") or voice_cfg["model"])
        seed = int(adv.get("seed") if adv.get("seed") is not None else audio_cfg.get("seed", 42))
        use_dsp = not bool(adv.get("no_dsp", False))

        segments = clone_speak.parse_script(
            job["script"],
            default_style=job["style"],
            inline_speed_tags=inline_speed_tags,
        )
        total_segments = len(segments)

        db.update_job(
            job_id,
            status="running",
            started_at=_utc_now(),
            total_segments=total_segments,
            completed_segments=0,
            progress_msg="Preparing model...",
        )

        model = self._get_or_load_model(model_id, job_id, total_segments)

        out_path = db.JOBS_OUT_DIR / f"{job_id}.wav"

        def on_progress(done_segs: int, tot_segs: int, msg: str) -> None:
            db.update_job(
                job_id,
                completed_segments=done_segs,
                total_segments=tot_segs,
                progress_msg=msg,
            )

        metrics = clone_speak.render_script(
            raw_text=job["script"],
            voice_cfg=voice_cfg,
            presets=presets,
            out_path=out_path,
            model=model,
            model_id=model_id,
            default_style=job["style"],
            speed=float(job["speed"]),
            emphasis=float(job["emphasis"]),
            sample_rate=int(audio_cfg.get("sample_rate", 24000)),
            crossfade_ms=float(audio_cfg.get("crossfade_ms", 15.0)),
            peak_limit_db=float(audio_cfg.get("peak_limit_db", -1.0)),
            seed=seed,
            use_dsp=use_dsp,
            inline_speed_tags=inline_speed_tags,
            advanced=adv,
            progress_callback=on_progress,
        )

        db.update_job(
            job_id,
            status="done",
            completed_segments=total_segments,
            total_segments=total_segments,
            progress_msg="Done",
            out_path=str(out_path),
            metrics=metrics,
            finished_at=_utc_now(),
        )


worker = StudioWorker()
