"""Genre presets, offline rule-based sentence splitter, and optional BYOK LLM script director."""

from __future__ import annotations

import re
from typing import Any

import requests

import clone_speak

GENRES: dict[str, dict[str, Any]] = {
    "news_anchor": {
        "id": "news_anchor",
        "label": "News Anchor",
        "description": "Measured, authoritative broadcast delivery with crisp pauses between items.",
        "default_style": "serious",
        "default_speed": 0.96,
        "default_emphasis": 0.48,
        "director_hint": (
            "Format as a crisp TV/radio news bulletin. Use [strong] for breaking headlines, "
            "[serious] for facts and casualty/conflict figures, [calm] for transitions, and "
            "[pause 600ms] to [pause 900ms] between stories."
        ),
    },
    "podcast": {
        "id": "podcast",
        "label": "Podcast Host",
        "description": "Warm, conversational, engaging pacing with natural breath pauses.",
        "default_style": "simple",
        "default_speed": 1.02,
        "default_emphasis": 0.55,
        "director_hint": (
            "Format as a lively, conversational solo podcast episode. Use [energetic] for the intro hook, "
            "[simple] for conversational commentary, [soft] for personal reflections, [strong] for takeaways, "
            "and [pause 500ms] to [pause 700ms] between beats."
        ),
    },
    "explainer": {
        "id": "explainer",
        "label": "Explainer / Video",
        "description": "Clear, structured, easy-to-follow narration for tutorials and YouTube.",
        "default_style": "calm",
        "default_speed": 0.98,
        "default_emphasis": 0.45,
        "director_hint": (
            "Format as a clear YouTube explainer narration. Use [energetic] for the opening hook, "
            "[calm] for step-by-step explanations, [strong] for key conclusions, and [pause 600ms] "
            "before each new section."
        ),
    },
    "storytelling": {
        "id": "storytelling",
        "label": "Storytelling",
        "description": "Expressive, cinematic cadence shifting between soft reflection and bold peaks.",
        "default_style": "soft",
        "default_speed": 0.92,
        "default_emphasis": 0.65,
        "director_hint": (
            "Format as cinematic storytelling. Use [soft] for quiet atmospheric scenes, [slow] for "
            "suspenseful lines, [tough] or [strong] for dramatic turning points, and [pause 800ms] "
            "to [pause 1.2s] for dramatic beats."
        ),
    },
    "custom": {
        "id": "custom",
        "label": "Custom",
        "description": "Manual control over tone, speed, emphasis, and inline tags.",
        "default_style": "simple",
        "default_speed": 1.0,
        "default_emphasis": 0.5,
        "director_hint": (
            "Format cleanly for natural speech using flat [style]...[/style] and [pause ...] tags."
        ),
    },
}

_CLAUSE_SPLIT_RE = re.compile(
    r"(?:,\s+(?=(?:and|but|while|which|where|when|because|although|though|after|before|including|targeting)\b)|;\s+|:\s+|\s+—\s+|\s+-\s+)",
    re.IGNORECASE,
)


def _clean_plain_text(text: str) -> str:
    """Strip markdown artifacts while keeping natural speech punctuation."""
    t = re.sub(r"^\s{0,3}#{1,6}\s+", "", text, flags=re.MULTILINE)
    t = re.sub(r"\*\*(.*?)\*\*", r"\1", t)
    t = re.sub(r"\*(.*?)\*", r"\1", t)
    t = re.sub(r"`([^`]+)`", r"\1", t)
    t = re.sub(r"^\s*[-*•]\s+", "", t, flags=re.MULTILINE)
    t = t.replace(" & ", " and ")
    t = re.sub(r"[ \t]+", " ", t)
    return t.strip()


def _split_long_sentence(sentence: str, max_words: int = 18) -> list[str]:
    """Split a single sentence > max_words at natural clause boundaries."""
    words = sentence.split()
    if len(words) <= max_words:
        return [sentence]

    # Try splitting at natural clause boundaries first
    parts = [p.strip() for p in _CLAUSE_SPLIT_RE.split(sentence) if p.strip()]
    if len(parts) > 1:
        merged: list[str] = []
        buf = ""
        for part in parts:
            cand = f"{buf}, {part}" if buf else part
            if len(cand.split()) <= max_words:
                buf = cand
            else:
                if buf:
                    merged.append(_ensure_terminal_punct(buf))
                buf = _capitalize_if_ascii(part)
        if buf:
            merged.append(_ensure_terminal_punct(buf))
        # Recursively ensure no chunk still exceeds max_words
        out: list[str] = []
        for m in merged:
            if len(m.split()) > max_words:
                out.extend(_split_by_comma_or_midpoint(m, max_words))
            else:
                out.append(m)
        return out

    return _split_by_comma_or_midpoint(sentence, max_words)


def _split_by_comma_or_midpoint(sentence: str, max_words: int) -> list[str]:
    words = sentence.split()
    if len(words) <= max_words:
        return [sentence]

    # Look for a comma near the middle
    mid = len(words) // 2
    best_idx = -1
    best_dist = 999
    for i, w in enumerate(words):
        if w.endswith(",") and 4 <= i <= len(words) - 4:
            dist = abs(i - mid)
            if dist < best_dist:
                best_dist = dist
                best_idx = i

    if best_idx != -1:
        left = " ".join(words[: best_idx + 1]).rstrip(",")
        right = " ".join(words[best_idx + 1 :])
        return _split_by_comma_or_midpoint(_ensure_terminal_punct(left), max_words) + _split_by_comma_or_midpoint(
            _capitalize_if_ascii(right), max_words
        )

    # Fallback: clean midpoint split
    left = " ".join(words[:mid])
    right = " ".join(words[mid:])
    return [
        _ensure_terminal_punct(left),
        _ensure_terminal_punct(_capitalize_if_ascii(right)),
    ]


def _ensure_terminal_punct(s: str) -> str:
    s = s.strip().rstrip(",;:")
    if not s:
        return s
    if s[-1] not in ".!?।":
        return s + "."
    return s


def _capitalize_if_ascii(s: str) -> str:
    s = s.strip()
    if s and "a" <= s[0] <= "z":
        return s[0].upper() + s[1:]
    return s


def _split_speech_block(text: str, max_words: int = 18) -> str:
    cleaned = _clean_plain_text(text)
    if not cleaned:
        return ""
    raw_sentences = [s.strip() for s in re.split(r"(?<=[.!?।])\s+", cleaned) if s.strip()]
    out_sentences: list[str] = []
    for sent in raw_sentences:
        out_sentences.extend(_split_long_sentence(sent, max_words=max_words))
    return " ".join(out_sentences)


def auto_split_script(raw_text: str, max_words: int = 18) -> str:
    """Offline rule-based splitter: keeps inline tags intact and splits sentences > max_words."""
    out_parts: list[str] = []
    pos = 0

    for match in clone_speak.TAG_PATTERN.finditer(raw_text):
        start, end = match.span()
        if start > pos:
            plain = raw_text[pos:start].strip()
            if plain:
                out_parts.append(_split_speech_block(plain, max_words=max_words))

        if match.group("pause_val") is not None:
            out_parts.append(match.group(0))
        else:
            tag = match.group("tag").lower()
            inner = _split_speech_block(match.group("content"), max_words=max_words)
            if inner:
                out_parts.append(f"[{tag}]{inner}[/{tag}]")
        pos = end

    if pos < len(raw_text):
        tail = raw_text[pos:].strip()
        if tail:
            out_parts.append(_split_speech_block(tail, max_words=max_words))

    return "\n\n".join(p for p in out_parts if p)


def preview_dry_run(
    raw_text: str,
    *,
    default_style: str,
    speed: float,
    emphasis: float,
    presets: dict[str, Any],
    inline_speed_tags: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """Return a structured dry-run breakdown of segments for UI preview."""
    segments = clone_speak.parse_script(
        raw_text,
        default_style=default_style,
        inline_speed_tags=inline_speed_tags,
    )
    items: list[dict[str, Any]] = []
    for idx, seg in enumerate(segments, 1):
        if seg.kind == "pause":
            items.append({"index": idx, "kind": "pause", "pause_sec": seg.pause_sec})
        else:
            preset = presets.get(seg.style) or presets["simple"]
            params = clone_speak.resolve_segment_params(preset, speed, seg.speed_mult, emphasis)
            word_count = len(seg.text.split())
            max_sent_words = max(
                (len(s.split()) for s in re.split(r"(?<=[.!?।])\s+", seg.text) if s.strip()),
                default=0,
            )
            items.append(
                {
                    "index": idx,
                    "kind": "speech",
                    "style": seg.style,
                    "speed": params["speed"],
                    "temperature": params["temperature"],
                    "text": seg.text,
                    "word_count": word_count,
                    "max_sentence_words": max_sent_words,
                    "long_sentence_warning": max_sent_words > 18,
                }
            )
    return items


_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>\s*", re.IGNORECASE | re.DOTALL)


def _strip_think_and_fences(content: str) -> str:
    """Strip <think>...</think> reasoning blocks and accidental markdown code fences."""
    cleaned = _THINK_BLOCK_RE.sub("", content).strip()
    cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", cleaned)
    cleaned = re.sub(r"\n?```$", "", cleaned)
    return cleaned.strip()


def _llm_headers(api_key: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"
    return headers


def fetch_llm_models(*, base_url: str, api_key: str = "") -> dict[str, Any]:
    """Instant GET /models check (ideal for llama-swap without triggering a model swap)."""
    import time

    url = base_url.strip().rstrip("/")
    if not url:
        raise ValueError("Enter a Base URL first (e.g. http://localhost:8080/v1 for llama-swap).")
    endpoint = url if url.endswith("/models") else f"{url}/models"
    t0 = time.perf_counter()
    resp = requests.get(endpoint, headers=_llm_headers(api_key), timeout=15)
    resp.raise_for_status()
    latency_ms = round((time.perf_counter() - t0) * 1000)
    payload = resp.json()
    raw_items = payload.get("data", []) if isinstance(payload, dict) else []
    model_ids = sorted(
        {str(item.get("id", "")).strip() for item in raw_items if isinstance(item, dict) and item.get("id")}
    )
    return {"ok": True, "models": model_ids, "count": len(model_ids), "latency_ms": latency_ms}


def test_llm_model(*, base_url: str, model: str, api_key: str = "") -> dict[str, Any]:
    """Send a tiny chat completion ping to verify the selected model loads and responds."""
    import time

    url = base_url.strip().rstrip("/")
    model_id = model.strip()
    if not url or not model_id:
        raise ValueError("Base URL and Model Name are required to test the model.")
    endpoint = url if url.endswith("/chat/completions") else f"{url}/chat/completions"
    t0 = time.perf_counter()
    resp = requests.post(
        endpoint,
        headers=_llm_headers(api_key),
        json={
            "model": model_id,
            "temperature": 0.0,
            "max_tokens": 24,
            "messages": [
                {"role": "system", "content": "Reply with the single word OK."},
                {"role": "user", "content": "Ping"},
            ],
        },
        timeout=120,
    )
    resp.raise_for_status()
    latency_ms = round((time.perf_counter() - t0) * 1000)
    data = resp.json()
    raw_reply = str(data["choices"][0]["message"].get("content") or "")
    reply = _strip_think_and_fences(raw_reply) or "(empty)"
    return {"ok": True, "model": model_id, "reply": reply[:80], "latency_ms": latency_ms}


def direct_script_with_llm(
    *,
    raw_text: str,
    genre_id: str,
    language: str,
    settings: dict[str, Any],
    extra_instructions: str = "",
) -> str:
    """Use a BYOK OpenAI-compatible LLM endpoint to format raw text into a directed voice script."""
    base_url = str(settings.get("llm_base_url", "")).strip().rstrip("/")
    api_key = str(settings.get("llm_api_key", "")).strip()
    model = str(settings.get("llm_model", "")).strip()

    if not base_url or not model:
        raise ValueError(
            "LLM Director is not configured. Add an OpenAI-compatible Base URL and Model in Settings "
            "(e.g. llama-swap http://localhost:8080/v1, Ollama, OpenAI, Gemini, or OpenRouter)."
        )

    genre = GENRES.get(genre_id, GENRES["custom"])
    is_ml = "malayalam" in language.lower() or language.lower() == "ml"

    few_shot = (
        "EXAMPLE (Malayalam):\n"
        "[strong]ഇന്നത്തെ പ്രധാന വാർത്തകളിലേക്ക് സ്വാഗതം.[/strong]\n"
        "[pause 600ms]\n"
        "[serious]കേരളത്തിലെ വിവിധ ജില്ലകളിൽ കനത്ത മഴ തുടരുകയാണ്. "
        "തീരദേശ മേഖലകളിൽ ജാഗ്രതാ നിർദ്ദേശം നൽകിയിട്ടുണ്ട്.[/serious]\n"
        "[pause 700ms]\n"
        "[calm]കൂടുതൽ വിവരങ്ങൾ അടുത്ത ബുള്ളറ്റിനിൽ.[/calm]"
        if is_ml
        else "EXAMPLE (English):\n"
        "[strong]Good evening. Here are tonight's top headlines.[/strong]\n"
        "[pause 700ms]\n"
        "[serious]Government forces carried out 48 air raids to the west of the city. "
        "The strikes targeted Houthi positions and equipment.[/serious]\n"
        "[pause 600ms]\n"
        "[calm]More updates as the situation develops.[/calm]"
    )

    system_prompt = (
        "You are an expert voice-over script director following the MyVoice voice-script specification.\n"
        "Convert the user's raw text, notes, or article into a clean, ready-to-narrate voice script.\n\n"
        "STRICT FORMATTING RULES:\n"
        "1. Allowed tags ONLY:\n"
        "   - Tone: [simple], [soft], [tough], [strong], [calm], [energetic], [serious]\n"
        "   - Pace: [slow], [fast]\n"
        "   - Silence: [pause 400ms], [pause 500ms], [pause 600ms], [pause 800ms], [pause 1s], [pause 1.5s]\n"
        "2. FLAT TAGS ONLY: Never nest one tag inside another. Close every [tag] with [/tag] before opening the next.\n"
        "3. SENTENCE LENGTH CAP (CRITICAL): Every individual sentence MUST be 18 words or fewer (~110 chars). "
        "Split any long or multi-clause sentence into two crisp sentences so TTS never drops trailing words.\n"
        "4. SPOKEN-TEXT CLEANUP: Remove markdown (**bold**, #, bullets, URLs). Expand symbols (& -> and, % -> percent, "
        "$10M -> ten million dollars). Preserve natural punctuation (. ! ? or ।) at the end of every sentence.\n"
        "5. PACING: Insert [pause 500ms]–[pause 800ms] between topics or major tone shifts. Do not overuse tags on every phrase.\n"
        f"6. LANGUAGE: Write the script naturally in {language}. Do not translate unless asked.\n"
        f"7. GENRE ({genre['label']}): {genre['director_hint']}\n"
        "8. OUTPUT ONLY the final directed script — zero preamble, zero explanations, zero markdown code fences.\n\n"
        f"{few_shot}"
    )

    user_msg = raw_text.strip()
    if extra_instructions.strip():
        user_msg = f"Direction notes: {extra_instructions.strip()}\n\nSource text:\n{user_msg}"

    endpoint = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
    resp = requests.post(
        endpoint,
        headers=_llm_headers(api_key),
        json={
            "model": model,
            "temperature": 0.35,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_msg},
            ],
        },
        timeout=180,
    )
    resp.raise_for_status()
    data = resp.json()
    content = str(data["choices"][0]["message"].get("content") or "")
    return _strip_think_and_fences(content)
