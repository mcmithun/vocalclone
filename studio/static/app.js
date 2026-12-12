(() => {
  const state = {
    voices: [],
    genres: [],
    models: [],
    jobs: [],
    selectedGenre: "news_anchor",
    mediaRecorder: null,
    recordedChunks: [],
    recordedBlob: null,
    pollTimer: null,
  };

  const $ = (id) => document.getElementById(id);

  function toast(message, isError = false) {
    const region = $("toast-region");
    const el = document.createElement("div");
    el.className = `toast${isError ? " error" : ""}`;
    el.textContent = message;
    region.appendChild(el);
    setTimeout(() => el.remove(), 4200);
  }

  async function api(path, options = {}) {
    const resp = await fetch(path, options);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.detail || `Request failed (${resp.status})`);
    }
    return data;
  }

  // ── Tabs ──────────────────────────────────────────────────────────────────

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.tab;
      document.querySelectorAll(".tab-btn").forEach((b) => {
        const active = b.dataset.tab === target;
        b.classList.toggle("active", active);
        b.setAttribute("aria-selected", String(active));
      });
      document.querySelectorAll(".tab-panel").forEach((p) => {
        p.classList.toggle("active", p.id === `panel-${target}`);
      });
    });
  });

  // ── Script Stats & Tag Toolbar ────────────────────────────────────────────

  function updateScriptStats() {
    const text = $("script-editor").value.trim();
    const words = text ? text.split(/\s+/).length : 0;
    const estSec = Math.round(words / 2.4);
    $("script-stats").textContent = `${words} words · ~${estSec}s est`;
  }

  $("script-editor").addEventListener("input", updateScriptStats);

  document.querySelectorAll(".tag-toolbar .tag-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const ta = $("script-editor");
      const start = ta.selectionStart;
      const end = ta.selectionEnd;
      const val = ta.value;
      if (chip.dataset.pause) {
        const insert = `[pause ${chip.dataset.pause}]`;
        ta.value = val.slice(0, start) + insert + val.slice(end);
        ta.selectionStart = ta.selectionEnd = start + insert.length;
      } else if (chip.dataset.tag) {
        const tag = chip.dataset.tag;
        const selected = val.slice(start, end) || "Your line here.";
        const wrapped = `[${tag}]${selected}[/${tag}]`;
        ta.value = val.slice(0, start) + wrapped + val.slice(end);
        ta.selectionStart = start + tag.length + 2;
        ta.selectionEnd = start + tag.length + 2 + selected.length;
      }
      ta.focus();
      updateScriptStats();
    });
  });

  // ── Sliders ───────────────────────────────────────────────────────────────

  $("speed-slider").addEventListener("input", (e) => {
    $("speed-val").textContent = `${Number(e.target.value).toFixed(2)}×`;
  });

  $("emphasis-slider").addEventListener("input", (e) => {
    $("emphasis-val").textContent = Number(e.target.value).toFixed(2);
  });

  // ── Genres & Presets ──────────────────────────────────────────────────────

  function renderGenres() {
    const strip = $("genre-pills");
    strip.innerHTML = "";
    state.genres.forEach((g) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `genre-pill${g.id === state.selectedGenre ? " active" : ""}`;
      btn.textContent = g.label;
      btn.title = g.description;
      btn.addEventListener("click", () => {
        state.selectedGenre = g.id;
        $("style-select").value = g.default_style;
        $("speed-slider").value = g.default_speed;
        $("speed-val").textContent = `${Number(g.default_speed).toFixed(2)}×`;
        $("emphasis-slider").value = g.default_emphasis;
        $("emphasis-val").textContent = Number(g.default_emphasis).toFixed(2);
        renderGenres();
      });
      strip.appendChild(btn);
    });
  }

  // ── Voices ────────────────────────────────────────────────────────────────

  function updateSelectedVoiceBadge() {
    const vid = $("voice-select").value;
    const voice = state.voices.find((v) => v.id === vid);
    const badge = $("voice-license-badge");
    const notice = $("nc-notice");
    if (!voice) return;
    badge.textContent = voice.license || "Custom";
    badge.classList.toggle("badge-warn", Boolean(voice.non_commercial));
    notice.classList.toggle("hidden", !voice.non_commercial);
  }

  $("voice-select").addEventListener("change", updateSelectedVoiceBadge);

  function renderVoices() {
    const sel = $("voice-select");
    const prev = sel.value;
    sel.innerHTML = "";
    state.voices.forEach((v) => {
      const opt = document.createElement("option");
      opt.value = v.id;
      opt.textContent = `${v.name} (${v.language})${v.ref_audio_exists ? "" : " — no ref audio"}`;
      sel.appendChild(opt);
    });
    if (prev && state.voices.some((v) => v.id === prev)) {
      sel.value = prev;
    }
    updateSelectedVoiceBadge();

    const cards = $("voice-cards");
    cards.innerHTML = "";
    if (!state.voices.length) {
      cards.innerHTML = '<p class="empty-state">No voice profiles yet. Create one on the right.</p>';
      return;
    }
    state.voices.forEach((v) => {
      const card = document.createElement("div");
      card.className = "voice-card";
      card.innerHTML = `
        <div class="job-top">
          <div>
            <h3 class="job-title">${escapeHtml(v.name)}</h3>
            <div class="job-meta">${escapeHtml(v.language)} · ${escapeHtml(v.model)}</div>
          </div>
          <span class="badge${v.non_commercial ? " badge-warn" : ""}">${escapeHtml(v.license || "Custom")}</span>
        </div>
        ${
          v.ref_audio_exists
            ? `<audio class="audio-player" controls src="/api/voices/${encodeURIComponent(v.id)}/ref-audio?t=${Date.now()}"></audio>`
            : `<p class="mono-meta">Reference audio missing — upload or record a clip.</p>`
        }
        <p class="help-text">${escapeHtml(v.ref_text || "No transcript set.")}</p>
        <div class="job-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-edit="${escapeHtml(v.id)}">Edit</button>
          <button type="button" class="btn btn-ghost btn-sm" data-del="${escapeHtml(v.id)}">Delete</button>
        </div>
      `;
      card.querySelector("[data-edit]").addEventListener("click", () => populateVoiceForm(v));
      card.querySelector("[data-del]").addEventListener("click", async () => {
        if (!confirm(`Delete voice profile "${v.name}"?`)) return;
        try {
          await api(`/api/voices/${encodeURIComponent(v.id)}`, { method: "DELETE" });
          toast(`Deleted "${v.name}"`);
          await loadVoices();
        } catch (err) {
          toast(err.message, true);
        }
      });
      cards.appendChild(card);
    });
  }

  function populateVoiceForm(v) {
    $("voice-form-title").textContent = `Edit Voice: ${v.name}`;
    $("vf-id").value = v.id;
    $("vf-name").value = v.name;
    $("vf-lang-key").value = v.lang_key;
    $("vf-language").value = v.language;
    $("vf-lang-code").value = v.lang_code;
    $("vf-model").value = v.model;
    $("vf-license").value = v.license;
    $("vf-ref-text").value = v.ref_text || "";
    $("vf-audio-file").value = "";
    state.recordedBlob = null;
    $("mic-preview").classList.add("hidden");
    $("mic-status").textContent = v.ref_audio_exists
      ? "Existing reference WAV kept unless you upload or record a new clip."
      : "";
  }

  function resetVoiceForm() {
    $("voice-form-title").textContent = "Create / Edit Voice Profile";
    $("voice-form").reset();
    $("vf-id").value = "";
    state.recordedBlob = null;
    $("mic-preview").classList.add("hidden");
    $("mic-status").textContent = "";
    applyModelCatalogPreset(0);
  }

  function applyModelCatalogPreset(idx) {
    const m = state.models[idx];
    if (!m) return;
    $("vf-lang-key").value = m.lang_key;
    $("vf-language").value = m.language;
    $("vf-lang-code").value = m.lang_code;
    $("vf-model").value = m.model;
    $("vf-license").value = m.license;
  }

  $("vf-model-preset").addEventListener("change", (e) => {
    applyModelCatalogPreset(Number(e.target.value));
  });

  $("btn-new-voice").addEventListener("click", resetVoiceForm);
  $("btn-reset-voice-form").addEventListener("click", resetVoiceForm);

  // ── Browser Microphone Recorder ───────────────────────────────────────────

  $("btn-mic-record").addEventListener("click", async () => {
    const btn = $("btn-mic-record");
    if (state.mediaRecorder && state.mediaRecorder.state === "recording") {
      state.mediaRecorder.stop();
      btn.classList.remove("recording");
      btn.textContent = "Record Mic";
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      state.recordedChunks = [];
      const mr = new MediaRecorder(stream);
      state.mediaRecorder = mr;
      mr.ondataavailable = (ev) => {
        if (ev.data.size > 0) state.recordedChunks.push(ev.data);
      };
      mr.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(state.recordedChunks, { type: mr.mimeType || "audio/webm" });
        state.recordedBlob = blob;
        const preview = $("mic-preview");
        preview.src = URL.createObjectURL(blob);
        preview.classList.remove("hidden");
        $("mic-status").textContent = `Recorded ${(blob.size / 1024).toFixed(1)} KB — will be cleaned to 24kHz WAV on save.`;
      };
      mr.start();
      btn.classList.add("recording");
      btn.textContent = "Stop Recording";
      $("mic-status").textContent = "Recording... speak clearly for 10–15 seconds.";
    } catch (err) {
      toast(`Microphone access failed: ${err.message}`, true);
    }
  });

  $("voice-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData();
    fd.append("voice_id", $("vf-id").value);
    fd.append("name", $("vf-name").value);
    fd.append("lang_key", $("vf-lang-key").value);
    fd.append("language", $("vf-language").value);
    fd.append("lang_code", $("vf-lang-code").value);
    fd.append("model", $("vf-model").value);
    fd.append("license_str", $("vf-license").value);
    fd.append("ref_text", $("vf-ref-text").value);

    const fileInput = $("vf-audio-file");
    if (fileInput.files && fileInput.files[0]) {
      fd.append("audio_file", fileInput.files[0]);
    } else if (state.recordedBlob) {
      fd.append("audio_file", state.recordedBlob, "mic_recording.webm");
    }

    try {
      const res = await api("/api/voices", { method: "POST", body: fd });
      toast(`Saved voice "${res.voice.name}"`);
      resetVoiceForm();
      await loadVoices();
    } catch (err) {
      toast(err.message, true);
    }
  });

  // ── Script Actions (Auto-Split, Preview, LLM Director) ────────────────────

  function renderSegmentPreview(data) {
    $("preview-card").classList.remove("hidden");
    $("preview-summary").textContent =
      `${data.segment_count} segments` +
      (data.long_sentence_warnings
        ? ` · ${data.long_sentence_warnings} sentence(s) over 18 words (click Auto-Split to fix)`
        : " · All sentences within safe length");
    const list = $("segment-list");
    list.innerHTML = "";
    data.segments.forEach((seg) => {
      const li = document.createElement("li");
      li.className = `segment-item${seg.long_sentence_warning ? " warn" : ""}`;
      if (seg.kind === "pause") {
        li.textContent = `[PAUSE] ${seg.pause_sec.toFixed(2)}s`;
      } else {
        li.textContent = `[${seg.style}] ${seg.speed}× · temp ${seg.temperature} · ${seg.text}`;
      }
      list.appendChild(li);
    });
  }

  $("btn-auto-split").addEventListener("click", async () => {
    const script = $("script-editor").value.trim();
    if (!script) return toast("Paste or write a script first.", true);
    try {
      const data = await api("/api/script/split", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          script,
          style: $("style-select").value,
          speed: Number($("speed-slider").value),
          emphasis: Number($("emphasis-slider").value),
        }),
      });
      $("script-editor").value = data.script;
      updateScriptStats();
      renderSegmentPreview(data);
      toast("Script cleaned and split to ≤18 words per sentence.");
    } catch (err) {
      toast(err.message, true);
    }
  });

  $("btn-preview-segments").addEventListener("click", async () => {
    const script = $("script-editor").value.trim();
    if (!script) return toast("Paste or write a script first.", true);
    try {
      const data = await api("/api/script/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          script,
          style: $("style-select").value,
          speed: Number($("speed-slider").value),
          emphasis: Number($("emphasis-slider").value),
        }),
      });
      renderSegmentPreview(data);
    } catch (err) {
      toast(err.message, true);
    }
  });

  $("btn-close-preview").addEventListener("click", () => {
    $("preview-card").classList.add("hidden");
  });

  $("btn-direct-llm").addEventListener("click", async () => {
    const raw = $("script-editor").value.trim();
    if (!raw) return toast("Enter raw text or notes to direct.", true);
    const voice = state.voices.find((v) => v.id === $("voice-select").value);
    const btn = $("btn-direct-llm");
    btn.disabled = true;
    btn.textContent = "Formatting...";
    try {
      const data = await api("/api/script/direct", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          raw_text: raw,
          genre: state.selectedGenre,
          language: voice ? voice.language : "English",
          extra_instructions: $("director-notes").value,
        }),
      });
      $("script-editor").value = data.script;
      updateScriptStats();
      // Immediately preview parsed segments right below the editor
      const prev = await api("/api/script/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          script: data.script,
          style: $("style-select").value,
          speed: Number($("speed-slider").value),
          emphasis: Number($("emphasis-slider").value),
        }),
      });
      renderSegmentPreview(prev);
      toast("Script formatted with LLM — review segments below or click Render.");
    } catch (err) {
      toast(err.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = "Format with LLM";
    }
  });

  // ── Render Job Submission & History ───────────────────────────────────────

  function collectAdvanced() {
    const adv = {
      seed: Number($("adv-seed").value || 42),
      crossfade_ms: Number($("adv-crossfade").value || 15),
      max_sentence_chars: Number($("adv-max-chars").value || 160),
      retry_on_cutoff: $("adv-retry").checked,
      no_dsp: $("adv-nodsp").checked,
    };
    if ($("adv-temp").value !== "") adv.temperature = Number($("adv-temp").value);
    const dsp = {};
    if ($("adv-gain").value !== "") dsp.gain_db = Number($("adv-gain").value);
    if ($("adv-comp").value !== "") dsp.compression = Number($("adv-comp").value);
    if ($("adv-tilt").value !== "") dsp.tilt_db = Number($("adv-tilt").value);
    if (Object.keys(dsp).length) adv.dsp = dsp;
    return adv;
  }

  $("btn-render").addEventListener("click", async () => {
    const script = $("script-editor").value.trim();
    if (!script) return toast("Script cannot be empty.", true);
    const btn = $("btn-render");
    btn.disabled = true;
    try {
      const res = await api("/api/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: $("job-title").value.trim(),
          voice_id: $("voice-select").value,
          genre: state.selectedGenre,
          style: $("style-select").value,
          speed: Number($("speed-slider").value),
          emphasis: Number($("emphasis-slider").value),
          script,
          auto_split: $("chk-auto-split").checked,
          advanced: collectAdvanced(),
        }),
      });
      toast(`Queued take "${res.job.title}"`);
      await refreshJobsAndHealth();
    } catch (err) {
      toast(err.message, true);
    } finally {
      btn.disabled = false;
    }
  });

  function renderJobs() {
    const list = $("jobs-list");
    $("queue-meta").textContent = `${state.jobs.length} take${state.jobs.length === 1 ? "" : "s"}`;
    if (!state.jobs.length) {
      list.innerHTML = '<p class="empty-state">No takes rendered yet. Write or paste a script and click Render Voice Take.</p>';
      return;
    }
    // Avoid rebuilding <audio> elements that are currently playing
    const activePlayingIds = new Set();
    list.querySelectorAll("audio").forEach((a) => {
      if (!a.paused) activePlayingIds.add(a.dataset.jobId);
    });
    if (activePlayingIds.size > 0) return;

    list.innerHTML = "";
    state.jobs.forEach((job) => {
      const card = document.createElement("div");
      card.className = "job-card";
      const pct = job.total_segments
        ? Math.min(100, Math.round((job.completed_segments / job.total_segments) * 100))
        : 0;
      const statusBadge =
        job.status === "done"
          ? `<span class="badge">${job.metrics?.duration_sec ?? "?"}s WAV</span>`
          : job.status === "failed"
          ? `<span class="badge badge-warn">Failed</span>`
          : `<span class="badge">${escapeHtml(job.status)}</span>`;

      const metricsLine =
        job.status === "done" && job.metrics
          ? `dur ${job.metrics.duration_sec}s · rms ${job.metrics.rms} · peak ${job.metrics.peak}`
          : job.progress_msg;

      card.innerHTML = `
        <div class="job-top">
          <h3 class="job-title">${escapeHtml(job.title)}</h3>
          ${statusBadge}
        </div>
        <div class="job-meta">${escapeHtml(job.voice_name)} · ${escapeHtml(job.style)} · ${Number(job.speed).toFixed(2)}× · ${escapeHtml(metricsLine)}</div>
        ${
          job.status === "running" || job.status === "queued"
            ? `<div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>`
            : ""
        }
        ${
          job.audio_ready
            ? `<audio class="audio-player" data-job-id="${escapeHtml(job.id)}" controls src="/api/jobs/${encodeURIComponent(job.id)}/audio"></audio>`
            : ""
        }
        <div class="job-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-load="${escapeHtml(job.id)}">Load into Editor</button>
          ${
            job.audio_ready
              ? `<a class="btn btn-ghost btn-sm" href="/api/jobs/${encodeURIComponent(job.id)}/audio" download>Download WAV</a>`
              : ""
          }
          <button type="button" class="btn btn-ghost btn-sm" data-del-job="${escapeHtml(job.id)}">Delete</button>
        </div>
      `;
      card.querySelector("[data-load]").addEventListener("click", () => {
        $("job-title").value = job.title;
        $("script-editor").value = job.script;
        if (state.voices.some((v) => v.id === job.voice_id)) $("voice-select").value = job.voice_id;
        $("style-select").value = job.style;
        $("speed-slider").value = job.speed;
        $("speed-val").textContent = `${Number(job.speed).toFixed(2)}×`;
        $("emphasis-slider").value = job.emphasis;
        $("emphasis-val").textContent = Number(job.emphasis).toFixed(2);
        updateSelectedVoiceBadge();
        updateScriptStats();
        toast(`Loaded "${job.title}" into editor.`);
      });
      card.querySelector("[data-del-job]").addEventListener("click", async () => {
        try {
          await api(`/api/jobs/${encodeURIComponent(job.id)}`, { method: "DELETE" });
          await refreshJobsAndHealth();
        } catch (err) {
          toast(err.message, true);
        }
      });
      list.appendChild(card);
    });
  }

  // ── Settings & Hardware Status ────────────────────────────────────────────

  document.querySelectorAll(".llm-presets .tag-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      const presets = {
        "llama-swap": { url: "http://localhost:8080/v1", model: "" },
        ollama: { url: "http://localhost:11434/v1", model: "llama3.2" },
        openai: { url: "https://api.openai.com/v1", model: "gpt-4o-mini" },
        gemini: { url: "https://generativelanguage.googleapis.com/v1beta/openai", model: "gemini-2.5-flash" },
        openrouter: { url: "https://openrouter.ai/api/v1", model: "google/gemini-2.5-flash" },
      };
      const p = presets[btn.dataset.llm];
      if (!p) return;
      $("set-llm-url").value = p.url;
      if (p.model) $("set-llm-model").value = p.model;
    });
  });

  function showLlmStatus(message, isError = false) {
    const el = $("llm-test-status");
    el.textContent = message;
    el.classList.remove("hidden");
    el.classList.toggle("error", isError);
  }

  $("set-llm-model-select").addEventListener("change", (e) => {
    if (e.target.value) $("set-llm-model").value = e.target.value;
  });

  $("btn-fetch-models").addEventListener("click", async () => {
    const btn = $("btn-fetch-models");
    btn.disabled = true;
    btn.textContent = "Fetching...";
    try {
      const res = await api("/api/llm/models", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          base_url: $("set-llm-url").value.trim(),
          api_key: $("set-llm-key").value.trim(),
        }),
      });
      const sel = $("set-llm-model-select");
      sel.innerHTML = "";
      if (res.models && res.models.length) {
        res.models.forEach((m) => {
          const opt = document.createElement("option");
          opt.value = m;
          opt.textContent = m;
          sel.appendChild(opt);
        });
        $("fetched-models-wrap").classList.remove("hidden");
        const cur = $("set-llm-model").value.trim();
        if (cur && res.models.includes(cur)) {
          sel.value = cur;
        } else {
          $("set-llm-model").value = res.models[0];
        }
        showLlmStatus(`Connected · ${res.count} model(s) found (${res.latency_ms}ms) — no weights loaded yet.`);
      } else {
        $("fetched-models-wrap").classList.add("hidden");
        showLlmStatus(`Connected (${res.latency_ms}ms), but /models returned an empty list.`);
      }
    } catch (err) {
      showLlmStatus(err.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = "Fetch Models";
    }
  });

  $("btn-test-llm").addEventListener("click", async () => {
    const btn = $("btn-test-llm");
    btn.disabled = true;
    btn.textContent = "Testing...";
    showLlmStatus("Pinging selected model (llama-swap may take a few seconds to swap weights)...");
    try {
      const res = await api("/api/llm/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          base_url: $("set-llm-url").value.trim(),
          api_key: $("set-llm-key").value.trim(),
          model: $("set-llm-model").value.trim(),
        }),
      });
      showLlmStatus(`Model OK · ${res.model} · ${res.latency_ms}ms · Reply: "${res.reply}"`);
    } catch (err) {
      showLlmStatus(err.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = "Test Selected Model";
    }
  });

  $("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const payload = {
        idle_unload_minutes: Number($("set-idle").value),
        llm_base_url: $("set-llm-url").value,
        llm_model: $("set-llm-model").value,
      };
      if ($("set-llm-key").value) payload.llm_api_key = $("set-llm-key").value;
      const res = await api("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      $("set-llm-key").value = "";
      $("key-status").textContent = res.has_api_key ? "(saved)" : "";
      updateActiveLlmBadge(res);
      toast("Settings saved.");
    } catch (err) {
      toast(err.message, true);
    }
  });

  $("btn-unload-model").addEventListener("click", async () => {
    try {
      const res = await api("/api/model/unload", { method: "POST" });
      toast(res.unloaded ? "MLX model unloaded from memory." : "No model currently loaded.");
      await refreshJobsAndHealth();
    } catch (err) {
      toast(err.message, true);
    }
  });

  function updateHardwareBar(health) {
    const led = $("gpu-led");
    const w = health.worker || {};
    led.className = `brand-led ${w.busy ? "busy" : health.metal_available ? "online" : ""}`;
    const shortModel = w.loaded_model ? w.loaded_model.split("/").pop() : "Idle";
    $("loaded-model-name").textContent = w.busy ? `Rendering · ${shortModel}` : shortModel;
    $("btn-unload-model").disabled = !w.loaded_model || Boolean(w.busy);
  }

  function escapeHtml(str) {
    return String(str)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  async function loadVoices() {
    const data = await api("/api/voices");
    state.voices = data.voices || [];
    renderVoices();
  }

  function updateActiveLlmBadge(s) {
    const el = $("active-llm-badge");
    if (!el) return;
    el.textContent = s.llm_base_url && s.llm_model ? `LLM: ${s.llm_model}` : "LLM: Not configured";
  }

  async function loadSettings() {
    const s = await api("/api/settings");
    $("set-idle").value = s.idle_unload_minutes ?? 15;
    $("set-llm-url").value = s.llm_base_url || "";
    $("set-llm-model").value = s.llm_model || "";
    $("key-status").textContent = s.has_api_key ? "(saved)" : "";
    updateActiveLlmBadge(s);
  }

  async function refreshJobsAndHealth() {
    try {
      const [jobsData, health] = await Promise.all([api("/api/jobs?limit=30"), api("/api/health")]);
      state.jobs = jobsData.jobs || [];
      renderJobs();
      updateHardwareBar(health);
    } catch {
      // ignore transient poll errors
    }
  }

  async function bootstrap() {
    try {
      const presets = await api("/api/presets");
      state.genres = presets.genres || [];
      state.models = presets.models || [];
      const modelSel = $("vf-model-preset");
      modelSel.innerHTML = "";
      state.models.forEach((m, i) => {
        const opt = document.createElement("option");
        opt.value = String(i);
        opt.textContent = m.label;
        modelSel.appendChild(opt);
      });
      applyModelCatalogPreset(0);
      renderGenres();
      await Promise.all([loadVoices(), loadSettings(), refreshJobsAndHealth()]);
      updateScriptStats();
      state.pollTimer = setInterval(refreshJobsAndHealth, 2500);
    } catch (err) {
      toast(`Failed to connect to MyVoice Studio API: ${err.message}`, true);
    }
  }

  bootstrap();
})();
