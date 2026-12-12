# MyVoice Studio (`~/src/aiapps/myvoice`)

Standalone local **Apple Silicon MLX Voice Cloning Studio, HTTP API Server, and CLI** powered directly by `mlx-audio` on Metal GPU (no PyTorch, no Node.js build step).

## Features
- **Web Voice Studio (`http://127.0.0.1:8765`):** Genre presets (`News Anchor`, `Podcast Host`, `Explainer`, `Storytelling`), clickable inline modulation tag toolbar, rule-based ≤18-word sentence auto-splitter, dry-run preview, optional BYOK LLM Script Director (Ollama / OpenAI / Gemini / OpenRouter), two-tier Simple + Advanced/Pro controls, and persistent **Takes & Queue** history with built-in audio playback.
- **Multi-Voice Library:** Create unlimited named voice profiles, upload audio or record directly from your browser mic (auto-cleaned via `ffmpeg` to 24 kHz mono PCM-16 WAV), edit verbatim transcripts, and view model license badges.
- **Docker / Agent HTTP API:** Async FIFO GPU job queue reachable from Dockerized agents (like Hermes) at `http://host.docker.internal:8765/api/jobs`, with warm MLX model caching and 15-minute auto-idle memory unload.
- **Deterministic CLI (`clone_speak.py`):** Full command-line voice cloning with inline tags, cutoff auto-retry, and `--dry-run`.

## Models, Licenses & Speed (M5 Pro, 64 GB)

| Profile (`--lang`) | Model | License | Measured Speed | Est. 15–20 min Render |
| --- | --- | --- | --- | --- |
| `en` (English) | `mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16` | **Apache 2.0** (commercial-safe) | ~2.2× real-time (`35.4s` in ~16s) | ~7–10 min |
| `ml` (Malayalam) | `mlx-community/OmniVoice-8bit` | **CC-BY-NC-4.0** weights / Apache 2.0 code *(non-commercial)* | ~2.5–3× real-time (`27.8s` in ~11s) | ~5–8 min |

> **Licensing note:**
> - `en` (`Qwen3-TTS-12Hz-1.7B-Base-bf16`) is **Apache 2.0** and safe for commercial / monetized YouTube use.
> - `ml` (`OmniVoice-8bit`) weights are **CC-BY-NC-4.0** (free for personal/non-commercial use; no paid commercial license is offered for the weights).

---

## Fresh Setup (Public Clone)

Requires **macOS on Apple Silicon**, **Python 3.12**, **`uv`**, and **`ffmpeg`** (`brew install ffmpeg`).

```bash
git clone <your-repo-url> myvoice
cd myvoice
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python mlx-audio soundfile numpy scipy fastapi uvicorn python-multipart requests
cp voices.example.json voices.json
./start_studio.sh
```

Open **http://127.0.0.1:8765** in your browser. Go to **Voice Library** to record or upload a 10–20s reference sample and paste its verbatim transcript.

---

## Launching the Studio Server

```bash
~/src/aiapps/myvoice/start_studio.sh
```
- Web UI: `http://127.0.0.1:8765`
- API docs (OpenAPI): `http://127.0.0.1:8765/docs`
- Override host/port: `MYVOICE_PORT=9000 ./start_studio.sh`

### Connecting Hermes (in Docker)
Docker containers on macOS cannot access Apple Silicon's Metal GPU directly, so Hermes talks to the macOS host server over `http://host.docker.internal:8765`:

1. Copy [`integrations/hermes/SKILL.md`](integrations/hermes/SKILL.md) into your Hermes mapped skills folder.
2. Start `./start_studio.sh` on your Mac.
3. Hermes submits jobs to `POST http://host.docker.internal:8765/api/jobs`, polls `GET /api/jobs/{id}`, and downloads the 24 kHz WAV from `GET /api/jobs/{id}/audio`.

---

## Workspace Layout

```text
myvoice/
├── .venv/                       # Isolated Python 3.12 venv (mlx-audio, fastapi, uvicorn)
├── clone_speak.py               # Standalone CLI + reusable MLX render engine
├── start_studio.sh              # One-command Studio server launcher
├── voices.example.json          # Sanitized public config template
├── studio/
│   ├── server.py                # FastAPI REST API + static SPA server
│   ├── worker.py                # Single-slot FIFO GPU queue + warm model cache + idle unloader
│   ├── db.py                    # SQLite persistence (data/studio.db — gitignored)
│   ├── director.py              # Genre presets, <=18-word auto-splitter, optional BYOK LLM client
│   └── static/                  # Zero-build HTML/CSS/JS Voice Studio UI
├── integrations/
│   └── hermes/SKILL.md          # Ready-to-copy Docker agent skill
├── .agents/skills/voice-script/ # Local host agent skill
├── ref_samples/                 # Reference WAVs (gitignored) + RECORDING_GUIDE.md
└── output/                      # Rendered WAVs & Studio takes (gitignored)
```

---

## CLI Quick Reference

### 1. Prepare a Reference Voice Recording
```bash
~/src/aiapps/myvoice/.venv/bin/python ~/src/aiapps/myvoice/clone_speak.py \
  --prep-ref /path/to/recording.m4a --lang en
```

### 2. Validate & Render a Script File
```bash
# Dry-run
~/src/aiapps/myvoice/.venv/bin/python ~/src/aiapps/myvoice/clone_speak.py \
  --lang en --script-file ~/src/aiapps/myvoice/showcase_en.txt --dry-run

# Render
~/src/aiapps/myvoice/.venv/bin/python ~/src/aiapps/myvoice/clone_speak.py \
  --lang en --script-file ~/src/aiapps/myvoice/showcase_en.txt \
  --out ~/src/aiapps/myvoice/output/showcase_en.wav
```

### Inline Script Modulation Tags
- **Pauses:** `[pause 500ms]`, `[pause 1.5s]`
- **Tone presets:** `[simple]...[/simple]`, `[soft]...[/soft]`, `[tough]...[/tough]`, `[strong]...[/strong]`, `[calm]...[/calm]`, `[energetic]...[/energetic]`, `[serious]...[/serious]`
- **Pace overrides:** `[slow]...[/slow]` (`0.84×`), `[fast]...[/fast]` (`1.18×`)

## Troubleshooting
- **Hugging Face download errors (`hf-xet` CAS decode error):** Prefix the command with `HF_HUB_DISABLE_XET=1`.
- **OmniVoice-8bit loading:** `clone_speak.py` includes a built-in `omnivoice-rowwise` 8-bit dequantizing loader (`load_tts_model`) so `mlx-community/OmniVoice-8bit` works seamlessly with `mlx-audio 0.6.10`.
