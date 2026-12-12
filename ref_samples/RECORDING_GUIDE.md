# Reference Voice Recording Guide

Record one clean 10–15 second reference clip per language (`ref_en.wav` and `ref_ml.wav`). The better your reference recording, the cleaner and more natural your cloned voice will sound.

## Recording Checklist
- **Room:** Quiet room with minimal echo (soft furnishings or a closet/curtain behind you helps). Turn off fans/AC.
- **Microphone:** Hold or place the mic 15–20 cm from your mouth, slightly off-axis to avoid plosive pops ("p"/"b").
- **Delivery:** Speak in your natural, relaxed conversational voice—steady pace, clear articulation, no whispering or shouting.
- **Format:** Any format (`m4a`, `mp3`, `wav`, `aiff`, Voice Memos) works—`clone_speak.py --prep-ref` will trim silence, normalize loudness, and convert it to clean 24kHz mono WAV.

---

## English Reference Script (`ref_en.wav`)
Read this exact passage (already matched to `voices.en.ref_text` in `voices.json`):

> Hello, this is my natural speaking voice recorded in a quiet room. I speak clearly at a comfortable pace so the model can capture my tone, rhythm, and warmth accurately.

Prep command:
```bash
~/src/aiapps/myvoice/.venv/bin/python ~/src/aiapps/myvoice/clone_speak.py --prep-ref /path/to/raw_english.m4a --lang en
```

---

## Malayalam Reference Script (`ref_ml.wav`)
Read this exact passage (already matched to `voices.ml.ref_text` in `voices.json`):

> നമസ്കാരം, ഇത് ശാന്തമായ ഒരു മുറിയിൽ റെക്കോർഡ് ചെയ്ത എന്റെ സ്വാഭാവിക ശബ്ദമാണ്. എന്റെ ഉച്ചാരണവും താളവും കൃത്യമായി മനസ്സിലാക്കാൻ ഞാൻ വ്യക്തമായി സംസാരിക്കുന്നു.

Prep command:
```bash
~/src/aiapps/myvoice/.venv/bin/python ~/src/aiapps/myvoice/clone_speak.py --prep-ref /path/to/raw_malayalam.m4a --lang ml
```

---

## Optional: Per-Style Reference Clips (Maximum Modulation Realism)
`clone_speak.py` automatically checks for style-specific reference files matching `ref_samples/ref_<lang>_<style>.wav` (for example `ref_en_soft.wav`, `ref_en_strong.wav`, `ref_en_tough.wav`) and falls back to `ref_samples/ref_<lang>.wav` if they don't exist.

To prep a style-specific clip:
```bash
~/src/aiapps/myvoice/.venv/bin/python ~/src/aiapps/myvoice/clone_speak.py \
  --prep-ref /path/to/raw_english_soft.m4a \
  --lang en \
  --prep-out ~/src/aiapps/myvoice/ref_samples/ref_en_soft.wav
```
