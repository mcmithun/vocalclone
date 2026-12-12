---
name: voice-script
description: >-
  Format raw English or Malayalam text (news articles, notes, blog posts, or narration drafts)
  into a directed voice-over script with inline tone/speed/pause tags for ~/src/aiapps/myvoice/clone_speak.py,
  validate it with --dry-run, render the cloned voice WAV, and verify the audio output.
  Use whenever the user pastes text to read aloud, asks to narrate an article, or wants a script formatted for voice cloning.
---

# Voice Script Director & Renderer (`~/src/aiapps/myvoice`)

Follow this workflow whenever converting raw text into cloned-voice audio with `clone_speak.py`.

## 1. Identify Language, Genre, and License Guardrail
- **English (`--lang en`):** Uses `mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16` (**Apache 2.0** — commercial-safe).
- **Malayalam (`--lang ml`):** Uses `mlx-community/OmniVoice-8bit` (**CC-BY-NC-4.0 weights** — personal/non-commercial only; remind the user before commercial or monetized use).
- Pick the delivery genre from the user's request or content: **News Bulletin**, **Explainer / Documentary**, **YouTube / Energetic**, or **Story / Dramatic**.

## 2. Clean Raw Text for Spoken Delivery
Transform print/web text into natural spoken prose **without altering facts, names, quotes, or numbers**:
- Remove markdown syntax, bullet symbols, URLs, hashtags, and stray line breaks.
- Smooth abrupt print headlines and colons (e.g., `At Yemen, Fighting escalates...:` -> `Turning to Yemen, where fighting is escalating...`).
- Expand awkward symbols for speech (`&` -> `and`, `%` -> `percent`, `/` -> `or` / `per`).
- **Keep sentences concise (target <= 18 words / ~110 characters):** Print news often stacks 22–35 word multi-clause sentences, which sound breathless aloud and can cause autoregressive TTS early-EOS cutoffs. Split any sentence over ~18 words into two natural spoken sentences (or add a brief `[pause 250ms]`–`[pause 350ms]` at a clause boundary) while keeping every fact intact.
- End every sentence cleanly with `.`, `!`, `?`, or `।` so `clone_speak.py`'s sentence splitter breaks on natural boundaries.

## 3. Add Flat Inline Modulation Tags
**Critical rule:** Never nest tags (`[serious][slow]...[/slow][/serious]` is invalid). Keep every `[tag]...[/tag]` flat and separated by spaces or newlines.

### Supported Tags
- **Styles:** `[simple]`, `[soft]`, `[tough]`, `[strong]`, `[calm]`, `[energetic]`, `[serious]`
- **Pace:** `[slow]` (`0.84x`), `[fast]` (`1.18x`)
- **Pauses:** `[pause 350ms]`, `[pause 500ms]`, `[pause 900ms]`, `[pause 1.5s]`

### Genre Tagging Patterns
- **News / Bulletin:**
  - Lead & factual body: `[serious]...[/serious]`
  - Section headers / key escalations: `[strong]...[/strong]`
  - Critical figures / casualty counts / key quotes: `[slow]...[/slow]`
  - Pauses: `[pause 400ms]`–`[pause 500ms]` between paragraphs, `[pause 800ms]`–`[pause 1s]` between distinct stories.
- **Explainer / Documentary:**
  - Base narration: `[simple]...[/simple]` or `[calm]...[/calm]`
  - Key takeaways: `[strong]...[/strong]`
  - Reflective moments: `[soft]...[/soft]`
  - Pauses: `[pause 500ms]`–`[pause 700ms]` between sections.
- **YouTube / Energetic:**
  - Hook & transitions: `[energetic]...[/energetic]`
  - Punchy momentum lines: `[fast]...[/fast]`
  - Callouts: `[strong]...[/strong]`
  - Pauses: `[pause 300ms]`–`[pause 500ms]`.
- **Story / Dramatic:**
  - Mix `[calm]`, `[soft]`, `[tough]`, `[slow]`, and `[pause 700ms]`–`[pause 1.2s]` for dramatic beats.

## 4. Save, Validate, Render, and Verify
1. **Save the formatted script** to `~/src/aiapps/myvoice/scripts/<slug>_<lang>.txt`.
2. **Validate parsing with `--dry-run`:**
   ```bash
   ~/src/aiapps/myvoice/.venv/bin/python ~/src/aiapps/myvoice/clone_speak.py \
     --lang en \
     --script-file ~/src/aiapps/myvoice/scripts/<slug>_<lang>.txt \
     --dry-run
   ```
   Confirm every segment parsed cleanly with no stray brackets or unclosed tags.
3. **Render the WAV** (do not time out long renders; M5 Pro runs ~2.2x real-time for `en`, ~2.5–3x for `ml`):
   ```bash
   ~/src/aiapps/myvoice/.venv/bin/python ~/src/aiapps/myvoice/clone_speak.py \
     --lang en \
     --script-file ~/src/aiapps/myvoice/scripts/<slug>_<lang>.txt \
     --out ~/src/aiapps/myvoice/output/<slug>_<lang>.wav
   ```
4. **Verify the output WAV** before handing it off:
   ```bash
   ~/src/aiapps/myvoice/.venv/bin/python -c "import soundfile as sf, numpy as np; x, sr = sf.read('~/src/aiapps/myvoice/output/<slug>_<lang>.wav'); print(f'dur={len(x)/sr:.2f}s sr={sr} peak={np.max(np.abs(x)):.3f} rms={np.sqrt(np.mean(x**2)):.3f} nan={np.isnan(x).any()}')"
   ```
   Confirm `sr == 24000`, `nan == False`, `rms > 0.01`, `peak <= 0.90`, and duration matches the script length.
