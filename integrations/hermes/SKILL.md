---
name: myvoice-studio-docker
description: >-
  Generate cloned English or Malayalam voice-over audio from inside a Dockerized
  agent (such as Hermes) by formatting raw text into a directed script and calling
  the macOS host's MyVoice Studio HTTP API at http://host.docker.internal:8765.
---

# MyVoice Studio (Hermes Docker Skill)

Use this skill whenever the user asks to narrate text, produce a news/podcast audio clip,
or generate a voice-over from inside Docker on macOS.

## Host Endpoint
- Base URL: `http://host.docker.internal:8765`
- Health check: `curl -s http://host.docker.internal:8765/api/health`
- List voices: `curl -s http://host.docker.internal:8765/api/voices`

## Licensing Guardrail
- `voice_id: "en"` (`Qwen3-TTS-12Hz-1.7B-Base-bf16`) → **Apache 2.0** (commercial-safe).
- `voice_id: "ml"` (`OmniVoice-8bit`) → **CC-BY-NC-4.0 weights** (personal/non-commercial only — remind the user before commercial or monetized use).

## Step 1: Format the Script
Before submitting to `/api/jobs`:
1. Remove markdown (`**`, `#`, bullets) and expand symbols (`&` → `and`, `%` → `percent`).
2. Keep every individual sentence **at or under 18 words** (split long multi-clause sentences into two crisp sentences so TTS never drops trailing words).
3. Use flat inline tags only (never nest tags):
   - Styles: `[simple]`, `[soft]`, `[tough]`, `[strong]`, `[calm]`, `[energetic]`, `[serious]`
   - Speed: `[slow]`, `[fast]`
   - Pauses: `[pause 500ms]`, `[pause 800ms]`, `[pause 1.2s]`

## Step 2: Submit an Async Render Job
```bash
JOB_JSON=$(curl -s -X POST http://host.docker.internal:8765/api/jobs \
  -H "Content-Type: application/json" \
  -d '{
    "title": "Evening Update",
    "voice_id": "en",
    "genre": "news_anchor",
    "auto_split": true,
    "script": "[strong]Breaking news.[/strong] [pause 600ms] [serious]Your formatted script goes here.[/serious]"
  }')
JOB_ID=$(echo "$JOB_JSON" | python3 -c "import sys, json; print(json.load(sys.stdin)['job']['id'])")
```

## Step 3: Poll Until Done (Long Scripts Take 5–10 Min)
```bash
while true; do
  STATUS=$(curl -s "http://host.docker.internal:8765/api/jobs/${JOB_ID}" \
    | python3 -c "import sys, json; j=json.load(sys.stdin)['job']; print(j['status'], j['completed_segments'], j['total_segments'], j.get('error',''))")
  echo "$STATUS"
  case "$STATUS" in
    done*) break ;;
    failed*) exit 1 ;;
  esac
  sleep 5
done
```

## Step 4: Download the Finished 24 kHz WAV
```bash
curl -s -o /workspace/output_${JOB_ID}.wav "http://host.docker.internal:8765/api/jobs/${JOB_ID}/audio"
```
Confirm the downloaded file is non-empty and share its path with the user.
