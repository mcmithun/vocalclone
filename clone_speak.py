#!/usr/bin/env python3
"""Standalone local voice-cloning CLI powered directly by mlx-audio."""

from __future__ import annotations

import argparse
import inspect
import json
import math
import random
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

WORKSPACE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = WORKSPACE_DIR / "voices.json"

STYLE_CHOICES = ("simple", "soft", "tough", "strong", "calm", "energetic", "serious")
SPEED_TAGS = ("slow", "fast")

TAG_PATTERN = re.compile(
    r"""
    \[pause\s+(?P<pause_val>\d+(?:\.\d+)?)\s*(?P<pause_unit>ms|s)\]
    |
    \[(?P<tag>simple|soft|tough|strong|calm|energetic|serious|slow|fast)\]
        (?P<content>.*?)
    \[/(?P=tag)\]
    """,
    re.IGNORECASE | re.DOTALL | re.VERBOSE,
)


@dataclass
class ScriptSegment:
    kind: str  # "speech" or "pause"
    text: str = ""
    style: str = "simple"
    speed_mult: float = 1.0
    pause_sec: float = 0.0


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Configuration file not found: {path}")
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def resolve_path(rel_or_abs: str) -> Path:
    p = Path(rel_or_abs).expanduser()
    if p.is_absolute():
        return p
    return WORKSPACE_DIR / p


def clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def parse_script(
    raw_text: str,
    default_style: str = "simple",
    inline_speed_tags: dict[str, float] | None = None,
) -> list[ScriptSegment]:
    """Parse inline [pause ...] and [style]...[/style] / [slow|fast]...[/slow|fast] tags."""
    speed_map = inline_speed_tags or {"slow": 0.84, "fast": 1.18}
    segments: list[ScriptSegment] = []
    pos = 0

    for match in TAG_PATTERN.finditer(raw_text):
        start, end = match.span()
        if start > pos:
            plain = raw_text[pos:start].strip()
            if plain:
                segments.append(
                    ScriptSegment(kind="speech", text=plain, style=default_style, speed_mult=1.0)
                )

        if match.group("pause_val") is not None:
            val = float(match.group("pause_val"))
            unit = match.group("pause_unit").lower()
            pause_sec = val / 1000.0 if unit == "ms" else val
            if pause_sec > 0:
                segments.append(ScriptSegment(kind="pause", pause_sec=pause_sec))
        else:
            tag = match.group("tag").lower()
            inner = match.group("content").strip()
            if inner:
                if tag in speed_map:
                    segments.append(
                        ScriptSegment(
                            kind="speech",
                            text=inner,
                            style=default_style,
                            speed_mult=float(speed_map[tag]),
                        )
                    )
                else:
                    segments.append(
                        ScriptSegment(kind="speech", text=inner, style=tag, speed_mult=1.0)
                    )
        pos = end

    if pos < len(raw_text):
        tail = raw_text[pos:].strip()
        if tail:
            segments.append(
                ScriptSegment(kind="speech", text=tail, style=default_style, speed_mult=1.0)
            )

    return segments


def resolve_segment_params(
    preset: dict[str, Any],
    cli_speed: float,
    seg_speed_mult: float,
    emphasis: float,
) -> dict[str, Any]:
    """Combine preset defaults with CLI --speed, inline speed tags, and --emphasis (0.0-1.0)."""
    emphasis = clamp(emphasis, 0.0, 1.0)
    emphasis_delta = (emphasis - 0.5) * 2.0  # -1.0 to +1.0

    effective_speed = round(clamp(float(preset["speed"]) * cli_speed * seg_speed_mult, 0.5, 2.0), 3)
    effective_temp = round(clamp(float(preset["temperature"]) + 0.15 * emphasis_delta, 0.25, 1.25), 3)
    effective_exag = round(clamp(float(preset["exaggeration"]) + 0.30 * emphasis_delta, 0.0, 1.0), 3)
    dsp_scale = round(0.4 + 1.2 * emphasis, 3)

    return {
        "instruct": str(preset.get("instruct", "")),
        "svara_tag": str(preset.get("svara_tag", "")),
        "svara_clone_tag": str(preset.get("svara_clone_tag", preset.get("svara_tag", ""))),
        "speed": effective_speed,
        "temperature": effective_temp,
        "exaggeration": effective_exag,
        "dsp": dict(preset.get("dsp", {})),
        "dsp_scale": dsp_scale,
    }


def prep_reference_audio(raw_audio: Path, lang: str, out_path: Path | None = None) -> Path:
    """Trim dead silence, loudness-normalize, and convert to clean 24kHz mono PCM-16 WAV."""
    if not raw_audio.exists():
        raise FileNotFoundError(f"Raw reference audio not found: {raw_audio}")
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg not found in PATH. Install it with: brew install ffmpeg")

    target = out_path or (WORKSPACE_DIR / "ref_samples" / f"ref_{lang}.wav")
    target.parent.mkdir(parents=True, exist_ok=True)

    af_chain = (
        "silenceremove=start_periods=1:start_silence=0.15:start_threshold=-45dB,"
        "areverse,"
        "silenceremove=start_periods=1:start_silence=0.15:start_threshold=-45dB,"
        "areverse,"
        "loudnorm=I=-16:TP=-1.5:LRA=11"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(raw_audio),
        "-ac",
        "1",
        "-ar",
        "24000",
        "-af",
        af_chain,
        "-c:a",
        "pcm_s16le",
        str(target),
    ]
    subprocess.run(cmd, check=True)
    info = sf.info(str(target))
    print(
        f"[prep-ref] Ready: {target} "
        f"({info.duration:.2f}s, {info.samplerate}Hz, {info.channels}ch, {info.subtype})"
    )
    return target


def apply_atempo_ffmpeg(audio: np.ndarray, sr: int, speed: float) -> np.ndarray:
    """Pitch-preserving time stretch via ffmpeg atempo for models without native speed control."""
    if abs(speed - 1.0) <= 0.02 or shutil.which("ffmpeg") is None:
        return audio

    # Chain atempo filters if outside ffmpeg's 0.5..2.0 single-stage bounds
    factors: list[float] = []
    remaining = speed
    while remaining > 2.0:
        factors.append(2.0)
        remaining /= 2.0
    while remaining < 0.5:
        factors.append(0.5)
        remaining /= 0.5
    factors.append(remaining)
    filter_str = ",".join(f"atempo={f:.4f}" for f in factors)

    with tempfile.TemporaryDirectory() as tmpdir:
        in_wav = Path(tmpdir) / "in.wav"
        out_wav = Path(tmpdir) / "out.wav"
        sf.write(str(in_wav), audio.astype(np.float32), sr, subtype="PCM_16")
        cmd = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(in_wav),
            "-af",
            filter_str,
            "-ar",
            str(sr),
            "-ac",
            "1",
            str(out_wav),
        ]
        subprocess.run(cmd, check=True)
        stretched, _ = sf.read(str(out_wav), dtype="float32")
        return np.asarray(stretched, dtype=np.float32).reshape(-1)


def apply_dsp(
    audio: np.ndarray,
    sr: int,
    dsp_cfg: dict[str, Any],
    scale: float = 1.0,
) -> np.ndarray:
    """Apply subtle, click-free tone tilt, soft-knee compression, and gain trim."""
    if audio.size == 0 or not dsp_cfg or scale <= 0.0:
        return audio.astype(np.float32, copy=False)

    y = audio.astype(np.float32, copy=True)

    # 1. Gentle first-order spectral tilt (warmth < 0, presence > 0)
    tilt_db = float(dsp_cfg.get("tilt_db", 0.0)) * scale
    if abs(tilt_db) > 0.05:
        # Simple 1-pole high-pass / low-pass blend around ~1.2kHz
        alpha = math.exp(-2.0 * math.pi * 1200.0 / float(sr))
        low = np.empty_like(y)
        acc = 0.0
        for i in range(y.shape[0]):
            acc = (1.0 - alpha) * float(y[i]) + alpha * acc
            low[i] = acc
        high = y - low
        high_gain = 10.0 ** (tilt_db / 20.0)
        low_gain = 10.0 ** (-tilt_db / 40.0)
        y = low * low_gain + high * high_gain

    # 2. Soft-knee dynamic compression for presence/punch
    comp = clamp(float(dsp_cfg.get("compression", 0.0)) * scale, 0.0, 0.85)
    if comp > 0.02:
        drive = 1.0 + 1.8 * comp
        compressed = np.tanh(y * drive) / math.tanh(drive)
        y = (1.0 - comp * 0.65) * y + (comp * 0.65) * compressed

    # 3. Gain trim
    gain_db = float(dsp_cfg.get("gain_db", 0.0)) * scale
    if abs(gain_db) > 0.05:
        y *= 10.0 ** (gain_db / 20.0)

    return y.astype(np.float32, copy=False)


def split_into_sentences(text: str, max_chars: int = 160) -> list[str]:
    """Split long paragraphs into natural sentences for stable TTS generation."""
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]

    parts = [p.strip() for p in re.split(r"(?<=[.!?।])\s+", cleaned) if p.strip()]
    grouped: list[str] = []
    buf = ""
    for part in parts:
        if not buf:
            buf = part
        elif len(buf) + 1 + len(part) <= max_chars:
            buf = f"{buf} {part}"
        else:
            grouped.append(buf)
            buf = part
    if buf:
        grouped.append(buf)
    return grouped


def tail_rms(audio: np.ndarray, sr: int, tail_ms: float = 100.0) -> float:
    """Measure RMS energy of the last tail_ms milliseconds to detect mid-word EOS cutoffs."""
    if audio.size == 0:
        return 0.0
    n = min(audio.size, max(1, int(round(sr * tail_ms / 1000.0))))
    tail = audio[-n:]
    return float(np.sqrt(np.mean(tail * tail)))


def trim_trailing_silence(
    audio: np.ndarray,
    sr: int,
    rms_threshold: float = 0.008,
    window_ms: float = 50.0,
    keep_tail_ms: float = 120.0,
) -> np.ndarray:
    """Trim dead trailing silence after speech while keeping a natural tail."""
    if audio.size == 0:
        return audio
    win = max(1, int(round(sr * window_ms / 1000.0)))
    n_wins = audio.size // win
    if n_wins <= 1:
        return audio

    last_active = 0
    for idx in range(n_wins - 1, -1, -1):
        chunk = audio[idx * win : (idx + 1) * win]
        if float(np.sqrt(np.mean(chunk * chunk))) >= rms_threshold:
            last_active = (idx + 1) * win
            break

    if last_active == 0:
        return audio
    tail = int(round(sr * keep_tail_ms / 1000.0))
    end = min(audio.size, last_active + tail)
    return audio[:end].astype(np.float32, copy=False)


def apply_edge_fade(audio: np.ndarray, sr: int, fade_ms: float = 5.0) -> np.ndarray:
    """Apply tiny edge fades so silence transitions never click."""
    n = int(round(sr * fade_ms / 1000.0))
    if n <= 1 or audio.size < 2 * n:
        return audio
    out = audio.copy()
    ramp = 0.5 * (1.0 - np.cos(np.pi * np.linspace(0.0, 1.0, n, dtype=np.float32)))
    out[:n] *= ramp
    out[-n:] *= ramp[::-1]
    return out


def crossfade_concat(a: np.ndarray, b: np.ndarray, sr: int, crossfade_ms: float = 15.0) -> np.ndarray:
    """Concatenate two mono float32 waveforms with a raised-cosine crossfade."""
    if a.size == 0:
        return b
    if b.size == 0:
        return a
    xfade = int(round(sr * crossfade_ms / 1000.0))
    xfade = min(xfade, a.size // 2, b.size // 2)
    if xfade <= 1:
        return np.concatenate([a, b])

    t = np.linspace(0.0, 1.0, xfade, dtype=np.float32)
    fade_out = 0.5 * (1.0 + np.cos(np.pi * t))
    fade_in = 0.5 * (1.0 - np.cos(np.pi * t))
    blended = a[-xfade:] * fade_out + b[:xfade] * fade_in
    return np.concatenate([a[:-xfade], blended, b[xfade:]])


def stitch_segments(
    rendered: list[tuple[str, np.ndarray]],
    sr: int,
    crossfade_ms: float = 15.0,
    peak_limit_db: float = -1.0,
) -> np.ndarray:
    """Stitch speech and pause chunks with 15ms crossfades between adjacent speech segments."""
    if not rendered:
        return np.zeros(0, dtype=np.float32)

    out = np.zeros(0, dtype=np.float32)
    prev_kind: str | None = None

    for kind, chunk in rendered:
        if chunk.size == 0:
            continue
        if kind == "speech":
            clean = apply_edge_fade(chunk, sr, fade_ms=5.0)
            if prev_kind == "speech":
                out = crossfade_concat(out, clean, sr, crossfade_ms=crossfade_ms)
            else:
                out = np.concatenate([out, clean]) if out.size else clean
        else:
            out = np.concatenate([out, chunk]) if out.size else chunk
        prev_kind = kind

    # Peak safety limiter to avoid digital clipping
    peak = float(np.max(np.abs(out))) if out.size else 0.0
    limit = 10.0 ** (peak_limit_db / 20.0)
    if peak > limit and peak > 0.0:
        out = out * (limit / peak)

    return out.astype(np.float32, copy=False)


def resample_if_needed(audio: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if src_sr == dst_sr or audio.size == 0:
        return audio.astype(np.float32, copy=False)
    from scipy.signal import resample_poly

    g = math.gcd(src_sr, dst_sr)
    return resample_poly(audio, dst_sr // g, src_sr // g).astype(np.float32, copy=False)


def set_deterministic_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    try:
        import mlx.core as mx

        mx.random.seed(seed)
    except Exception:
        pass


def resolve_ref_audio_for_style(voice_cfg: dict[str, Any], style: str) -> Path:
    pattern = voice_cfg.get("style_ref_pattern")
    if pattern:
        candidate = resolve_path(pattern.format(style=style))
        if candidate.exists():
            return candidate
    return resolve_path(voice_cfg["ref_audio"])


def generate_speech_chunk(
    model: Any,
    text: str,
    ref_audio: Path,
    ref_text: str,
    voice_cfg: dict[str, Any],
    params: dict[str, Any],
    target_sr: int,
    use_dsp: bool = True,
    seed: int = 42,
) -> np.ndarray:
    """Invoke model.generate() dynamically using only explicitly supported parameters."""
    sig = inspect.signature(model.generate)
    explicit_params = {
        name
        for name, p in sig.parameters.items()
        if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }

    use_ref_audio = bool(voice_cfg.get("use_ref_audio", True))
    sentences = split_into_sentences(text, max_chars=int(voice_cfg.get("max_sentence_chars", 160)))
    if not sentences:
        return np.zeros(0, dtype=np.float32)

    all_sentence_chunks: list[np.ndarray] = []
    model_sr = getattr(model, "sample_rate", target_sr)

    retry_on_cutoff = bool(voice_cfg.get("retry_on_cutoff", False))
    cutoff_tail_rms = float(voice_cfg.get("cutoff_tail_rms", 0.035))
    max_cutoff_retries = int(voice_cfg.get("max_cutoff_retries", 2)) if retry_on_cutoff else 0

    for sent_idx, sent in enumerate(sentences):
        prompt_text = sent
        for src_word, dst_word in voice_cfg.get("pronunciation_map", {}).items():
            prompt_text = prompt_text.replace(src_word, dst_word)
        tag_field = str(voice_cfg.get("svara_tag_field", "svara_tag"))
        if voice_cfg.get("append_svara_tag") and params.get(tag_field):
            prompt_text = f"{prompt_text} {params[tag_field]}"

        kwargs: dict[str, Any] = {"text": prompt_text}
        if use_ref_audio:
            if "ref_audio" in explicit_params:
                kwargs["ref_audio"] = str(ref_audio)
            if "ref_text" in explicit_params and ref_text:
                kwargs["ref_text"] = ref_text
            if "ref_audio_max_duration_s" in explicit_params:
                try:
                    ref_dur = float(sf.info(str(ref_audio)).duration)
                    kwargs["ref_audio_max_duration_s"] = max(10.0, math.ceil(ref_dur) + 1.0)
                except Exception:
                    kwargs["ref_audio_max_duration_s"] = 30.0
        elif "voice" in explicit_params and voice_cfg.get("voice"):
            kwargs["voice"] = str(voice_cfg["voice"])
        if "temperature" in explicit_params:
            temp = params["temperature"]
            if voice_cfg.get("min_temperature") is not None:
                temp = max(temp, float(voice_cfg["min_temperature"]))
            if voice_cfg.get("max_temperature") is not None:
                temp = min(temp, float(voice_cfg["max_temperature"]))
            kwargs["temperature"] = temp
        if "speed" in explicit_params:
            kwargs["speed"] = params["speed"]
        if "instruct" in explicit_params and params["instruct"]:
            kwargs["instruct"] = params["instruct"]
        if "exaggeration" in explicit_params:
            kwargs["exaggeration"] = params["exaggeration"]
        if "lang_code" in explicit_params and voice_cfg.get("lang_code"):
            kwargs["lang_code"] = voice_cfg["lang_code"]
        elif "language" in explicit_params and voice_cfg.get("language"):
            kwargs["language"] = voice_cfg["language"]
        if "verbose" in explicit_params:
            kwargs["verbose"] = False
        if "duration_s" in explicit_params and voice_cfg.get("duration_scale") is not None:
            try:
                from mlx_audio.tts.models.omnivoice.duration import RuleDurationEstimator

                est = RuleDurationEstimator()
                raw_tok = est.estimate_duration(prompt_text, "Nice to meet you.", 25)
                kwargs["duration_s"] = max(0.8, (raw_tok / 25.0) * float(voice_cfg["duration_scale"]))
            except Exception:
                pass
        if "max_tokens" in explicit_params and voice_cfg.get("tokens_per_char"):
            tpc = int(voice_cfg["tokens_per_char"])
            lo = int(voice_cfg.get("min_max_tokens", 600))
            hi = int(voice_cfg.get("max_tokens_cap", 1800))
            kwargs["max_tokens"] = int(clamp(len(sent) * tpc, lo, hi))
        if voice_cfg.get("repetition_penalty") is not None:
            kwargs["repetition_penalty"] = float(voice_cfg["repetition_penalty"])

        best_audio: np.ndarray | None = None
        best_tail = float("inf")

        for attempt in range(max_cutoff_retries + 1):
            if attempt > 0:
                set_deterministic_seed(seed + sent_idx * 31 + attempt * 1009)
            chunks: list[np.ndarray] = []
            for result in model.generate(**kwargs):
                arr = np.asarray(result.audio, dtype=np.float32).reshape(-1)
                res_sr = getattr(result, "sample_rate", model_sr) or model_sr
                if res_sr != target_sr:
                    arr = resample_if_needed(arr, int(res_sr), target_sr)
                if arr.size > 0:
                    chunks.append(arr)

            if not chunks:
                continue

            cand = np.concatenate(chunks)
            cand_tail = tail_rms(cand, target_sr, tail_ms=100.0)
            if cand_tail < best_tail:
                best_tail = cand_tail
                best_audio = cand

            if not retry_on_cutoff or cand_tail <= cutoff_tail_rms:
                break
            if attempt < max_cutoff_retries:
                print(
                    f"    [retry] Possible early cutoff (tail_rms={cand_tail:.4f} > {cutoff_tail_rms}) "
                    f"on sentence {sent_idx + 1} — retrying ({attempt + 2}/{max_cutoff_retries + 1})"
                )

        if best_audio is None:
            continue

        sent_audio = best_audio
        if voice_cfg.get("trim_trailing_silence"):
            sent_audio = trim_trailing_silence(sent_audio, target_sr)
        all_sentence_chunks.append(sent_audio)

    if not all_sentence_chunks:
        return np.zeros(0, dtype=np.float32)

    if len(all_sentence_chunks) == 1:
        audio = all_sentence_chunks[0]
    else:
        breath = np.zeros(int(round(target_sr * 0.18)), dtype=np.float32)
        pieces: list[np.ndarray] = []
        for idx, sc in enumerate(all_sentence_chunks):
            pieces.append(apply_edge_fade(sc, target_sr, fade_ms=5.0))
            if idx < len(all_sentence_chunks) - 1:
                pieces.append(breath)
        audio = np.concatenate(pieces)

    # Apply pitch-preserving speed adjustment if model doesn't natively support `speed`
    if "speed" not in explicit_params and abs(params["speed"] - 1.0) > 0.02:
        audio = apply_atempo_ffmpeg(audio, target_sr, params["speed"])

    # Hybrid DSP shaping: full scale if model lacks native instruct/exaggeration, subtle polish otherwise
    if use_dsp:
        native_style = ("instruct" in explicit_params) or ("exaggeration" in explicit_params)
        eff_scale = params["dsp_scale"] * (0.45 if native_style else 1.0)
        audio = apply_dsp(audio, target_sr, params["dsp"], scale=eff_scale)

    return audio


def build_arg_parser(voice_choices: list[str] | None = None) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Standalone local voice-cloning CLI powered by mlx-audio.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--lang",
        choices=voice_choices or ["en", "ml"],
        required=True,
        help="Target voice profile key from voices.json.",
    )
    text_group = parser.add_mutually_exclusive_group()
    text_group.add_argument("--text", type=str, help="Inline text (supports modulation and pause tags).")
    text_group.add_argument("--script-file", type=Path, help="Path to a .txt script with inline tags.")
    parser.add_argument(
        "--style",
        choices=list(STYLE_CHOICES),
        default="simple",
        help="Default modulation preset for untagged text.",
    )
    parser.add_argument("--speed", type=float, default=1.0, help="Global speed multiplier override.")
    parser.add_argument(
        "--emphasis",
        type=float,
        default=0.5,
        help="Expressiveness control (0.0 to 1.0) scaling temperature, exaggeration, and DSP.",
    )
    parser.add_argument(
        "--prep-ref",
        type=Path,
        help="Prepare a raw audio recording (silence trim, loudness norm, 24kHz mono WAV) and exit.",
    )
    parser.add_argument(
        "--prep-out",
        type=Path,
        help="Optional custom output path for --prep-ref (e.g. ref_samples/ref_en_soft.wav).",
    )
    parser.add_argument("--out", type=Path, help="Output .wav file path.")
    parser.add_argument("--model", type=str, help="Optional Hugging Face model ID override.")
    parser.add_argument("--seed", type=int, help="Deterministic RNG seed (overrides voices.json).")
    parser.add_argument("--no-dsp", action="store_true", help="Disable subtle DSP tone/dynamics shaping.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse script and print segment modulation plan without loading MLX weights.",
    )
    return parser


def load_tts_model(model_id: str) -> Any:
    """Load an mlx-audio TTS model, with transparent support for omnivoice-rowwise 8-bit checkpoints."""
    from mlx_audio.tts.utils import load_model
    from mlx_audio.utils import get_model_path

    model_path = get_model_path(model_id)
    manifest_path = model_path / "mlx_manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        quant = manifest.get("quantization", {})
        if quant.get("format") == "omnivoice-rowwise":
            import mlx.core as mx
            from mlx_audio.tts.models.omnivoice.config import OmniVoiceConfig
            from mlx_audio.tts.models.omnivoice.omnivoice import Model as OmniVoiceModel

            cfg_dict = json.loads((model_path / "config.json").read_text(encoding="utf-8"))
            model_cfg = OmniVoiceConfig.from_dict(cfg_dict)
            model = OmniVoiceModel(model_cfg)

            raw_weights: dict[str, mx.array] = {}
            for sf_file in sorted(model_path.glob("*.safetensors")):
                raw_weights.update(mx.load(str(sf_file)))

            quant_tensors = quant.get("tensors", {})
            dequant: dict[str, mx.array] = {}
            for k, v in raw_weights.items():
                if k.endswith(".scales"):
                    continue
                if k in quant_tensors and f"{k}.scales" in raw_weights:
                    scales = raw_weights[f"{k}.scales"]
                    target_shape = tuple(quant_tensors[k]["shape"])
                    dequant[k] = (v.astype(mx.float16) * scales[..., None]).reshape(target_shape)
                else:
                    dequant[k] = v

            weights = model.sanitize(dequant)
            model.load_weights(list(weights.items()), strict=True)
            model = OmniVoiceModel.post_load_hook(model, model_path)
            mx.eval(model.parameters())
            model.eval()
            return model

    return load_model(model_id)


def verify_wav(wav_path: Path) -> dict[str, Any]:
    """Read a rendered WAV and return quality/health metrics."""
    x, sr = sf.read(str(wav_path), dtype="float32")
    x = np.asarray(x, dtype=np.float32).reshape(-1)
    dur = float(x.size / sr) if sr else 0.0
    peak = float(np.max(np.abs(x))) if x.size else 0.0
    rms = float(np.sqrt(np.mean(x * x))) if x.size else 0.0
    has_nan = bool(np.isnan(x).any())
    ok = (sr == 24000) and (not has_nan) and (rms > 0.01) and (peak <= 0.92) and (dur > 0.05)
    return {
        "duration_sec": round(dur, 2),
        "sample_rate": int(sr),
        "peak": round(peak, 4),
        "rms": round(rms, 4),
        "has_nan": has_nan,
        "ok": ok,
    }


def render_script(
    *,
    raw_text: str,
    voice_cfg: dict[str, Any],
    presets: dict[str, Any],
    out_path: Path,
    model: Any | None = None,
    model_id: str | None = None,
    default_style: str = "simple",
    speed: float = 1.0,
    emphasis: float = 0.5,
    sample_rate: int = 24000,
    crossfade_ms: float = 15.0,
    peak_limit_db: float = -1.0,
    seed: int = 42,
    use_dsp: bool = True,
    inline_speed_tags: dict[str, float] | None = None,
    advanced: dict[str, Any] | None = None,
    progress_callback: Any | None = None,
) -> dict[str, Any]:
    """Render a tagged script to WAV using a provided (or newly loaded) MLX model."""
    adv = advanced or {}
    eff_voice_cfg = dict(voice_cfg)
    if adv.get("max_sentence_chars") is not None:
        eff_voice_cfg["max_sentence_chars"] = int(adv["max_sentence_chars"])
    if adv.get("retry_on_cutoff") is not None:
        eff_voice_cfg["retry_on_cutoff"] = bool(adv["retry_on_cutoff"])

    segments = parse_script(
        raw_text,
        default_style=default_style,
        inline_speed_tags=inline_speed_tags,
    )
    if not segments:
        raise ValueError("No speakable segments found in input.")

    use_ref_audio = bool(eff_voice_cfg.get("use_ref_audio", True))
    default_ref = resolve_path(eff_voice_cfg["ref_audio"])
    if use_ref_audio and not default_ref.exists():
        raise FileNotFoundError(f"Reference audio missing: {default_ref}")

    set_deterministic_seed(seed)

    if model is None:
        target_model_id = model_id or eff_voice_cfg["model"]
        if progress_callback:
            progress_callback(0, len(segments), f"Loading model {target_model_id}...")
        model = load_tts_model(target_model_id)

    ref_text = str(eff_voice_cfg.get("ref_text", "")).strip()
    temp_override = adv.get("temperature")
    dsp_override = adv.get("dsp")
    eff_crossfade = float(adv.get("crossfade_ms", crossfade_ms))

    rendered: list[tuple[str, np.ndarray]] = []
    total = len(segments)
    for idx, seg in enumerate(segments, 1):
        if seg.kind == "pause":
            n_samples = int(round(seg.pause_sec * sample_rate))
            if progress_callback:
                progress_callback(idx - 1, total, f"Segment {idx}/{total}: pause {seg.pause_sec:.2f}s")
            rendered.append(("pause", np.zeros(n_samples, dtype=np.float32)))
            if progress_callback:
                progress_callback(idx, total, f"Completed segment {idx}/{total}")
            continue

        preset = presets.get(seg.style) or presets["simple"]
        params = resolve_segment_params(preset, speed, seg.speed_mult, emphasis)
        if temp_override is not None:
            params["temperature"] = clamp(float(temp_override), 0.25, 1.25)
        if isinstance(dsp_override, dict):
            merged_dsp = dict(params["dsp"])
            for k in ("gain_db", "compression", "tilt_db"):
                if dsp_override.get(k) is not None:
                    merged_dsp[k] = float(dsp_override[k])
            params["dsp"] = merged_dsp

        ref_path = resolve_ref_audio_for_style(eff_voice_cfg, seg.style)
        if progress_callback:
            preview = seg.text[:48] + ("..." if len(seg.text) > 48 else "")
            progress_callback(idx - 1, total, f"Rendering {idx}/{total} [{seg.style}]: {preview}")

        set_deterministic_seed(seed + idx)
        chunk = generate_speech_chunk(
            model=model,
            text=seg.text,
            ref_audio=ref_path,
            ref_text=ref_text,
            voice_cfg=eff_voice_cfg,
            params=params,
            target_sr=sample_rate,
            use_dsp=use_dsp,
            seed=seed + idx,
        )
        rendered.append(("speech", chunk))
        if progress_callback:
            progress_callback(idx, total, f"Completed segment {idx}/{total}")

    if progress_callback:
        progress_callback(total, total, "Stitching and normalizing audio...")

    final_audio = stitch_segments(
        rendered,
        sr=sample_rate,
        crossfade_ms=eff_crossfade,
        peak_limit_db=peak_limit_db,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out_path), final_audio, sample_rate, subtype="PCM_16")
    metrics = verify_wav(out_path)
    metrics["segments"] = total
    metrics["out_path"] = str(out_path)
    return metrics


def main(argv: list[str] | None = None) -> int:
    cfg = load_config()
    parser = build_arg_parser(list(cfg.get("voices", {}).keys()))
    args = parser.parse_args(argv)

    if args.prep_ref is not None:
        prep_reference_audio(args.prep_ref.expanduser(), args.lang, args.prep_out)
        return 0

    if not args.text and not args.script_file:
        parser.error("Provide --text, --script-file, or --prep-ref.")

    if args.script_file is not None:
        script_path = args.script_file.expanduser()
        if not script_path.exists():
            raise FileNotFoundError(f"Script file not found: {script_path}")
        raw_text = script_path.read_text(encoding="utf-8")
    else:
        raw_text = args.text

    voice_cfg = cfg["voices"][args.lang]
    presets = cfg["presets"]
    audio_cfg = cfg.get("audio", {})
    sample_rate = int(audio_cfg.get("sample_rate", 24000))
    crossfade_ms = float(audio_cfg.get("crossfade_ms", 15.0))
    peak_limit_db = float(audio_cfg.get("peak_limit_db", -1.0))
    seed = int(args.seed if args.seed is not None else audio_cfg.get("seed", 42))
    model_id = args.model or voice_cfg["model"]

    segments = parse_script(
        raw_text,
        default_style=args.style,
        inline_speed_tags=cfg.get("inline_speed_tags"),
    )
    if not segments:
        print("No speakable segments found in input.", file=sys.stderr)
        return 1

    if args.out:
        out_path = args.out.expanduser()
    else:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = WORKSPACE_DIR / "output" / f"{args.lang}_{args.style}_{stamp}.wav"

    if args.dry_run:
        print(f"[dry-run] lang={args.lang} model={model_id} sr={sample_rate}Hz crossfade={crossfade_ms}ms seed={seed}")
        for idx, seg in enumerate(segments, 1):
            if seg.kind == "pause":
                print(f"  {idx:02d}. [PAUSE] {seg.pause_sec:.3f}s ({int(round(seg.pause_sec * sample_rate))} samples)")
            else:
                params = resolve_segment_params(presets[seg.style], args.speed, seg.speed_mult, args.emphasis)
                ref_path = resolve_ref_audio_for_style(voice_cfg, seg.style)
                print(
                    f"  {idx:02d}. [SPEECH:{seg.style}] speed={params['speed']} "
                    f"temp={params['temperature']} exag={params['exaggeration']} "
                    f"ref={ref_path.name} text={seg.text!r}"
                )
        print(f"[dry-run] output -> {out_path}")
        return 0

    use_ref_audio = bool(voice_cfg.get("use_ref_audio", True))
    default_ref = resolve_path(voice_cfg["ref_audio"])
    if use_ref_audio and not default_ref.exists():
        print(
            f"Reference audio missing: {default_ref}\n"
            f"Prep your recording first:\n"
            f"  ~/src/aiapps/myvoice/.venv/bin/python ~/src/aiapps/myvoice/clone_speak.py "
            f"--prep-ref /path/to/your_recording.m4a --lang {args.lang}",
            file=sys.stderr,
        )
        return 2

    set_deterministic_seed(seed)

    print(f"[mlx-audio] Loading model: {model_id} ...")
    model = load_tts_model(model_id)
    ref_text = str(voice_cfg.get("ref_text", "")).strip()

    rendered: list[tuple[str, np.ndarray]] = []
    for idx, seg in enumerate(segments, 1):
        if seg.kind == "pause":
            n_samples = int(round(seg.pause_sec * sample_rate))
            print(f"  [{idx}/{len(segments)}] Pause {seg.pause_sec:.2f}s")
            rendered.append(("pause", np.zeros(n_samples, dtype=np.float32)))
            continue

        preset = presets[seg.style]
        params = resolve_segment_params(preset, args.speed, seg.speed_mult, args.emphasis)
        ref_path = resolve_ref_audio_for_style(voice_cfg, seg.style)
        print(
            f"  [{idx}/{len(segments)}] Style={seg.style} speed={params['speed']} "
            f"temp={params['temperature']} ref={ref_path.name}"
        )
        # Re-seed per segment deterministically for reproducible renders
        set_deterministic_seed(seed + idx)
        chunk = generate_speech_chunk(
            model=model,
            text=seg.text,
            ref_audio=ref_path,
            ref_text=ref_text,
            voice_cfg=voice_cfg,
            params=params,
            target_sr=sample_rate,
            use_dsp=not args.no_dsp,
            seed=seed + idx,
        )
        rendered.append(("speech", chunk))

    final_audio = stitch_segments(
        rendered,
        sr=sample_rate,
        crossfade_ms=crossfade_ms,
        peak_limit_db=peak_limit_db,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out_path), final_audio, sample_rate, subtype="PCM_16")
    duration = final_audio.size / float(sample_rate) if sample_rate else 0.0
    print(f"[done] Wrote {out_path} ({duration:.2f}s, {sample_rate}Hz mono PCM_16)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
