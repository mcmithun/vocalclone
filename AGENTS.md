# AGENTS.md — Operating Guide for `~/src/aiapps/myvoice`

This workspace is a standalone local voice-cloning CLI on macOS (Apple Silicon) powered directly by `mlx-audio`. Follow these rules whenever generating audio, authoring scripts, or maintaining this directory.

## 1. Environment & Runtime Rules
- **Python interpreter:** Always use `~/src/aiapps/myvoice/.venv/bin/python` (Python 3.12). Never use system `python3`.
- **Stack constraint:** Keep this workspace pure `mlx-audio` on Metal GPU. Do **not** install PyTorch, VoiceStudio, or unrelated dependencies into `.venv`.
- **Hugging Face downloads:** Prefix any command that downloads uncached HF weights with `HF_HUB_DISABLE_XET=1` to avoid `hf-xet` CAS decode failures.
- **No unsolicited symlinks:** Do not create symlinks or config hooks into external agent directories unless explicitly asked by the user.

## 2. Voice Profiles & Licensing Guardrails
Configured in `voices.json`:
- `--lang en` → `mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16` (**Apache 2.0** — commercial-safe).
- `--lang ml` → `mlx-community/OmniVoice-8bit` (**CC-BY-NC-4.0 weights** / Apache 2.0 code — personal/non-commercial only; remind the user before using it for commercial or monetized content).
- **8-bit loader:** `clone_speak.py` includes `load_tts_model()` to transparently dequantize `omnivoice-rowwise` `.weight.scales` checkpoints. Do not remove this path unless `mlx-audio` natively loads `mlx-community/OmniVoice-8bit`.

## 3. Standard Execution Workflow
1. **Validate scripts first with `--dry-run`:**
   ```bash
   ~/src/aiapps/myvoice/.venv/bin/python ~/src/aiapps/myvoice/clone_speak.py \
     --lang en --script-file /path/to/script.txt --dry-run
   ```
2. **Render from a script file:**
   ```bash
   ~/src/aiapps/myvoice/.venv/bin/python ~/src/aiapps/myvoice/clone_speak.py \
     --lang en --script-file /path/to/script.txt --out ~/src/aiapps/myvoice/output/out.wav
   ```
3. **Render inline text:**
   ```bash
   ~/src/aiapps/myvoice/.venv/bin/python ~/src/aiapps/myvoice/clone_speak.py \
     --lang ml --style simple --emphasis 0.5 \
     --text "നിങ്ങളുടെ വാചകം ഇവിടെ." --out ~/src/aiapps/myvoice/output/out.wav
   ```
4. **Long-form runtime expectations (M5 Pro, 64 GB):**
   - English (`en`): ~2.2× real-time → **7–10 min** for 15–20 min audio.
   - Malayalam (`ml`): ~2.5–3× real-time → **5–8 min** for 15–20 min audio.
   - Do not time out or terminate long renders prematurely while GPU progress is active.

## 4. Script Authoring Rules
- **Supported inline tags:**
  - Pauses: `[pause 500ms]`, `[pause 1.5s]`
  - Styles: `[simple]...[/simple]`, `[soft]...[/soft]`, `[tough]...[/tough]`, `[strong]...[/strong]`, `[calm]...[/calm]`, `[energetic]...[/energetic]`, `[serious]...[/serious]`
  - Speed overrides: `[slow]...[/slow]`, `[fast]...[/fast]`
- **No nested tags:** Keep every `[tag]...[/tag]` flat (do not nest one tag inside another).
- **Clean punctuation:** End sentences with `.`, `!`, `?`, or `।` so `split_into_sentences()` (160-character chunks) splits cleanly on natural boundaries.

## 5. Reference Audio & Config Safety
- **Backup before prepping:** Never overwrite `ref_samples/ref_en.wav` or `ref_samples/ref_ml.wav` in place. Keep raw originals backed up (e.g. `ref_*_raw.m4a`) before running:
  ```bash
  ~/src/aiapps/myvoice/.venv/bin/python ~/src/aiapps/myvoice/clone_speak.py \
    --prep-ref /path/to/raw_audio.m4a --lang en
  ```
- **Sync transcripts:** Whenever `ref_en.wav` or `ref_ml.wav` is replaced, update its verbatim `ref_text` in `voices.json` to match the recording word-for-word.
- **Tuning modulation:** Adjust `instruct`, `speed`, `temperature`, `exaggeration`, and `dsp` in `voices.json` rather than hardcoding values in `clone_speak.py`.

## 6. Post-Render Verification
After generating a `.wav`, verify it before handing it off:
```bash
~/src/aiapps/myvoice/.venv/bin/python -c "import soundfile as sf, numpy as np; x, sr = sf.read('/path/to/out.wav'); print(f'dur={len(x)/sr:.2f}s sr={sr} peak={np.max(np.abs(x)):.3f} rms={np.sqrt(np.mean(x**2)):.3f} nan={np.isnan(x).any()}')"
```
Confirm `sr == 24000`, `nan == False`, `rms > 0.01`, `peak <= 0.90`, and `dur` is proportional to the script length.

## 7. MyVoice Studio Server & Public Repo Safety
- **Launch Studio server:** `~/src/aiapps/myvoice/start_studio.sh` (serves Web UI + HTTP API at `http://127.0.0.1:8765`, reachable from Docker via `http://host.docker.internal:8765`).
- **Keep private assets out of git:** `.gitignore` excludes `ref_samples/*.wav|m4a`, `output/`, `scripts/`, `data/`, `voices.json`, and `.env`. Never force-add personal voice recordings or rendered audio to git.
