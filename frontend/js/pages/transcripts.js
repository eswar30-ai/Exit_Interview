/**
 * Multilingual Transcripts & Translation workspace (Modules F, G, H).
 */

import { apiFetch, getStoredToken } from "../services/api.js";
import { emptyState, errorState, loadingState, openModal, renderIcons, showToast } from "../components/ui.js";
import { escapeHtml, statusBadge } from "../utils/format.js";

function fmtSec(sec) {
  const t = Math.max(0, Math.floor(sec || 0));
  const h = String(Math.floor(t / 3600)).padStart(2, "0");
  const m = String(Math.floor((t % 3600) / 60)).padStart(2, "0");
  const s = String(t % 60).padStart(2, "0");
  return `${h}:${m}:${s}`;
}

export async function renderTranscriptsPage(container, { user, initialInterviewCode = null }) {
  const canEdit = ["admin", "hr"].includes(user.role?.name);
  const state = {
    interviews: [],
    selectedCode: initialInterviewCode,
    speaker: "",
    search: "",
    viewMode: "side", // original | english | side
    audioUrl: null,
  };

  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1>Multilingual Transcripts</h1>
        <p>Inspect speaker-attributed Indian-language transcripts, jump to audio timestamps, and review English translations.</p>
      </div>
      <div class="toolbar-group">
        <button type="button" class="btn" id="tr-caps-btn">
          <i data-lucide="cpu" width="15" height="15"></i>
          <span>STT Engines</span>
        </button>
        ${
          canEdit
            ? `<button type="button" class="btn btn-primary" id="tr-translate-btn">
                <i data-lucide="languages" width="15" height="15"></i>
                <span>Translate to English</span>
              </button>`
            : ""
        }
      </div>
    </div>

    <div class="card anim-rise" style="margin-bottom:16px">
      <div class="toolbar">
        <div class="toolbar-group" style="flex:1">
          <select id="tr-interview" class="select" style="min-width:240px"></select>
          <input id="tr-search" class="input" style="min-width:200px;flex:1;max-width:300px" placeholder="Search transcript..." />
          <select id="tr-speaker" class="select">
            <option value="">All Speakers</option>
            <option value="HR">HR</option>
            <option value="EMPLOYEE">EMPLOYEE</option>
            <option value="UNKNOWN">UNKNOWN</option>
          </select>
          <select id="tr-view-mode" class="select">
            <option value="side">Side-by-Side (Original + English)</option>
            <option value="original">Original Language Only</option>
            <option value="english">English Translation Only</option>
          </select>
        </div>
      </div>
      <div class="card-body" id="tr-audio-bar" style="padding:12px 18px;border-bottom:1px solid var(--border-subtle)">
        <span class="muted" style="font-size:12.5px">Select an interview to load its private audio recording and transcript.</span>
      </div>
      <div id="tr-body">${loadingState("Loading interviews...")}</div>
    </div>
  `;
  renderIcons();

  const ivSelect = container.querySelector("#tr-interview");
  const searchInput = container.querySelector("#tr-search");
  const speakerSelect = container.querySelector("#tr-speaker");
  const viewSelect = container.querySelector("#tr-view-mode");
  const audioBar = container.querySelector("#tr-audio-bar");
  const body = container.querySelector("#tr-body");

  async function loadAudioPlayer(code) {
    if (state.audioUrl) {
      URL.revokeObjectURL(state.audioUrl);
      state.audioUrl = null;
    }
    try {
      const recMeta = await apiFetch(`/interviews/${encodeURIComponent(code)}/recording`);
      const recs = recMeta.recordings || [];
      if (!recs.length) {
        audioBar.innerHTML = `<span class="muted" style="font-size:12.5px">No audio recording stored for this interview yet.</span>`;
        return;
      }
      const primary = recs[recs.length - 1];
      const resp = await fetch(primary.stream_url, {
        headers: { Authorization: `Bearer ${getStoredToken()}` },
      });
      if (!resp.ok) {
        audioBar.innerHTML = `<span class="muted" style="font-size:12.5px">Recording metadata present (${escapeHtml(primary.status)}), audio stream unavailable locally.</span>`;
        return;
      }
      const blob = await resp.blob();
      state.audioUrl = URL.createObjectURL(blob);
      audioBar.innerHTML = `
        <div style="display:flex;align-items:center;gap:14px;flex-wrap:wrap">
          <span class="badge badge-info">Audio · ${escapeHtml(primary.source_filename || primary.format)}</span>
          <audio id="tr-audio" controls style="flex:1;min-width:260px;height:36px" src="${state.audioUrl}"></audio>
        </div>
      `;
    } catch {
      audioBar.innerHTML = `<span class="muted" style="font-size:12.5px">Audio player unavailable.</span>`;
    }
  }

  async function loadTranscript() {
    if (!state.selectedCode) {
      body.innerHTML = emptyState("No exit interviews found", "Schedule and process an interview first.", "captions");
      renderIcons();
      return;
    }
    body.innerHTML = loadingState("Loading transcript segments...");
    try {
      const qs = new URLSearchParams();
      if (state.speaker) qs.set("speaker", state.speaker);
      if (state.search.trim()) qs.set("search", state.search.trim());
      const data = await apiFetch(`/interviews/${encodeURIComponent(state.selectedCode)}/transcript?${qs.toString()}`);

      if (!data.segments.length) {
        body.innerHTML = emptyState(
          "No transcript segments available",
          `Interview status: ${data.interview_status}. Process audio after recording completion.`,
          "captions"
        );
        renderIcons();
        return;
      }

      body.innerHTML = `
        <div style="padding:12px 18px;border-bottom:1px solid var(--border-subtle);display:flex;gap:12px;align-items:center;flex-wrap:wrap;font-size:12.5px">
          ${statusBadge(data.interview_status)}
          <span>Language: <strong>${escapeHtml(data.detected_language || "unknown")}</strong></span>
          <span>Engine: <span class="mono">${escapeHtml(data.stt_provider || "—")}</span> (${escapeHtml(data.model_name || "—")})</span>
          <span>Segments: <strong>${data.segments.length}</strong></span>
        </div>
        ${(() => {
          const voiceLabels = Array.from(
            new Set(data.segments.map((s) => s.speaker_label).filter((l) => /^SPEAKER_\d{2}$/.test(l)))
          ).sort();
          if (!canEdit || !voiceLabels.length) return "";
          return `
            <div style="padding:12px 18px;border-bottom:1px solid var(--border-subtle);background:var(--bg-subtle);display:flex;gap:10px;align-items:center;flex-wrap:wrap;font-size:12.5px">
              <strong>Detected Voices:</strong>
              ${voiceLabels
                .map(
                  (lbl, i) => `
                  <label style="display:inline-flex;align-items:center;gap:6px">
                    <span class="badge ${i === 0 ? "badge-info" : i === 1 ? "badge-success" : "badge-warning"}">${escapeHtml(lbl)}</span>
                    <select class="select" data-voice-map="${escapeHtml(lbl)}" style="padding:4px 8px;font-size:12px">
                      <option value="${lbl}">${escapeHtml(lbl)}</option>
                      <option value="HR" ${i === 0 ? "selected" : ""}>HR</option>
                      <option value="EMPLOYEE" ${i === 1 ? "selected" : ""}>EMPLOYEE</option>
                      <option value="UNKNOWN">UNKNOWN</option>
                    </select>
                  </label>`
                )
                .join("")}
              <button type="button" class="btn btn-sm btn-primary" id="tr-apply-voices">Apply Speaker Roles</button>
            </div>`;
        })()}
        <div class="card-body">
          <div class="list-stack">
            ${data.segments
              .map((seg) => {
                const spCls =
                  seg.speaker_label === "HR" || seg.speaker_label === "SPEAKER_00"
                    ? "badge-info"
                    : seg.speaker_label === "EMPLOYEE" || seg.speaker_label === "SPEAKER_01"
                    ? "badge-success"
                    : seg.speaker_label === "SPEAKER_02"
                    ? "badge-warning"
                    : "badge-neutral";
                return `
                  <div class="list-row" style="align-items:flex-start;flex-direction:column;gap:8px">
                    <div style="width:100%;display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
                      <div style="display:flex;align-items:center;gap:8px">
                        <button type="button" class="btn btn-sm mono" data-seek="${seg.start_time_sec}" title="Jump audio to timestamp">
                          [${fmtSec(seg.start_time_sec)} - ${fmtSec(seg.end_time_sec)}]
                        </button>
                        <span class="badge ${spCls}">${escapeHtml(seg.speaker_label)}</span>
                        <span class="muted" style="font-size:12px">${escapeHtml(seg.original_language)}${seg.confidence ? ` · ${Math.round(seg.confidence * 100)}%` : ""}</span>
                        ${seg.is_edited ? `<span class="badge badge-warning">Edited</span>` : ""}
                      </div>
                      ${canEdit ? `<button type="button" class="btn btn-sm" data-edit-seg="${seg.id}">Edit</button>` : ""}
                    </div>
                    ${
                      state.viewMode === "side"
                        ? `<div style="width:100%;display:grid;grid-template-columns:1fr 1fr;gap:12px">
                            <div>
                              <div class="muted" style="font-size:11px;margin-bottom:2px">ORIGINAL</div>
                              <div>${escapeHtml(seg.display_text)}</div>
                            </div>
                            <div style="border-left:1px solid var(--border-subtle);padding-left:12px">
                              <div class="muted" style="font-size:11px;margin-bottom:2px">ENGLISH TRANSLATION</div>
                              <div>${seg.translated_text ? escapeHtml(seg.translated_text) : '<span class="muted">Not translated</span>'}</div>
                            </div>
                          </div>`
                        : state.viewMode === "english"
                        ? `<div>${seg.translated_text ? escapeHtml(seg.translated_text) : escapeHtml(seg.display_text)}</div>`
                        : `<div>${escapeHtml(seg.display_text)}</div>`
                    }
                  </div>`;
              })
              .join("")}
          </div>
        </div>
      `;

      const baseSpeakers = ["HR", "EMPLOYEE", "UNKNOWN"];
      const dynamicSpeakers = Array.from(
        new Set([...baseSpeakers, ...data.segments.map((s) => s.speaker_label)])
      );
      const prevSpeakerVal = state.speaker;
      speakerSelect.innerHTML = [
        `<option value="">All Speakers</option>`,
        ...dynamicSpeakers.map(
          (sp) =>
            `<option value="${escapeHtml(sp)}" ${sp === prevSpeakerVal ? "selected" : ""}>${escapeHtml(sp)}</option>`
        ),
      ].join("");

      body.querySelector("#tr-apply-voices")?.addEventListener("click", async () => {
        const mapping = {};
        body.querySelectorAll("[data-voice-map]").forEach((sel) => {
          mapping[sel.dataset.voiceMap] = sel.value;
        });
        try {
          const res = await apiFetch(`/interviews/${encodeURIComponent(state.selectedCode)}/speakers/assign`, {
            method: "POST",
            body: JSON.stringify({ mapping }),
          });
          showToast(`Updated ${res.updated_count} segment speaker labels.`, "success");
          state.speaker = "";
          loadTranscript();
        } catch (err) {
          showToast(err.message, "error");
        }
      });

      body.querySelectorAll("[data-seek]").forEach((btn) =>
        btn.addEventListener("click", () => {
          const audio = document.getElementById("tr-audio");
          if (!audio) {
            showToast("Audio stream is not loaded.", "error");
            return;
          }
          audio.currentTime = Number(btn.dataset.seek || 0);
          audio.play().catch(() => {});
        })
      );

      body.querySelectorAll("[data-edit-seg]").forEach((btn) =>
        btn.addEventListener("click", () => {
          const seg = data.segments.find((s) => s.id === Number(btn.dataset.editSeg));
          if (!seg) return;
          openModal({
            title: `Edit Segment · [${fmtSec(seg.start_time_sec)}]`,
            narrow: true,
            bodyHtml: `
              <form id="seg-edit-form" class="form-grid" style="grid-template-columns:1fr">
                <div class="form-field">
                  <label>Original Immutable Transcript</label>
                  <div style="padding:8px 10px;background:var(--bg-subtle);border-radius:6px;font-size:12.5px">${escapeHtml(seg.original_text)}</div>
                </div>
                <div class="form-field">
                  <label for="seg-speaker">Speaker</label>
                  <select id="seg-speaker" name="speaker_label" class="select">
                    <option value="HR" ${seg.speaker_label === "HR" ? "selected" : ""}>HR</option>
                    <option value="EMPLOYEE" ${seg.speaker_label === "EMPLOYEE" ? "selected" : ""}>EMPLOYEE</option>
                    <option value="SPEAKER_00" ${seg.speaker_label === "SPEAKER_00" ? "selected" : ""}>SPEAKER_00</option>
                    <option value="SPEAKER_01" ${seg.speaker_label === "SPEAKER_01" ? "selected" : ""}>SPEAKER_01</option>
                    <option value="SPEAKER_02" ${seg.speaker_label === "SPEAKER_02" ? "selected" : ""}>SPEAKER_02</option>
                    <option value="UNKNOWN" ${seg.speaker_label === "UNKNOWN" ? "selected" : ""}>UNKNOWN</option>
                  </select>
                </div>
                <div class="form-field">
                  <label for="seg-text">Edited Text</label>
                  <textarea id="seg-text" name="edited_text" class="textarea">${escapeHtml(seg.display_text)}</textarea>
                </div>
              </form>
            `,
            footerHtml: `
              <button type="button" class="btn" data-close-modal>Cancel</button>
              <button type="button" class="btn btn-primary" id="seg-save">Save Correction</button>
            `,
            onMount: (root, close) => {
              root.querySelector("#seg-save").addEventListener("click", async () => {
                const form = root.querySelector("#seg-edit-form");
                try {
                  await apiFetch(`/transcripts/${seg.id}`, {
                    method: "PUT",
                    body: JSON.stringify({
                      speaker_label: form.speaker_label.value,
                      edited_text: form.edited_text.value.trim(),
                    }),
                  });
                  showToast("Segment updated (original preserved).", "success");
                  close();
                  loadTranscript();
                } catch (err) {
                  showToast(err.message, "error");
                }
              });
            },
          });
        })
      );
      renderIcons();
    } catch (err) {
      body.innerHTML = errorState(err.message);
      renderIcons();
    }
  }

  container.querySelector("#tr-caps-btn").addEventListener("click", async () => {
    try {
      const caps = await apiFetch("/stt/capabilities");
      openModal({
        title: "Local STT Adapter Status",
        bodyHtml: `
          <div class="list-stack">
            ${caps
              .map(
                (c) => `
                <div class="list-row" style="flex-direction:column;align-items:flex-start;gap:4px">
                  <div style="width:100%;display:flex;justify-content:space-between;align-items:center">
                    <strong>${escapeHtml(c.provider)} · <span class="mono">${escapeHtml(c.model_name)}</span></strong>
                    ${statusBadge(c.operational ? "Completed" : "Draft").replace("Completed", "Operational").replace("Draft", "Not Configured")}
                  </div>
                  <div class="muted" style="font-size:12px">License: ${escapeHtml(c.license)} · Languages (${c.supported_languages.length}): ${escapeHtml(c.supported_languages.join(", "))}</div>
                  <div style="font-size:12.5px">${escapeHtml(c.notes)}</div>
                </div>`
              )
              .join("")}
          </div>
        `,
      });
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  container.querySelector("#tr-translate-btn")?.addEventListener("click", async () => {
    if (!state.selectedCode) return;
    try {
      const res = await apiFetch(`/interviews/${encodeURIComponent(state.selectedCode)}/translate`, {
        method: "POST",
        body: JSON.stringify({}),
      });
      showToast(`Translation status: ${res.status} (${res.translated_count} segments).`, "success");
      loadTranscript();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  ivSelect.addEventListener("change", async () => {
    state.selectedCode = ivSelect.value;
    await loadAudioPlayer(state.selectedCode);
    await loadTranscript();
  });
  speakerSelect.addEventListener("change", () => {
    state.speaker = speakerSelect.value;
    loadTranscript();
  });
  viewSelect.addEventListener("change", () => {
    state.viewMode = viewSelect.value;
    loadTranscript();
  });
  let searchTimer = null;
  searchInput.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.search = searchInput.value;
      loadTranscript();
    }, 250);
  });

  try {
    const ivList = await apiFetch("/interviews?page=1&page_size=50");
    state.interviews = ivList.items || [];
    if (!state.interviews.length) {
      ivSelect.innerHTML = `<option value="">No interviews</option>`;
      body.innerHTML = emptyState("No exit interviews found", "Schedule and conduct an interview first.", "captions");
      renderIcons();
      return;
    }
    if (!state.selectedCode) {
      state.selectedCode = state.interviews[0].interview_code;
    }
    ivSelect.innerHTML = state.interviews
      .map(
        (iv) =>
          `<option value="${escapeHtml(iv.interview_code)}" ${iv.interview_code === state.selectedCode ? "selected" : ""}>${escapeHtml(iv.interview_code)} — ${escapeHtml(iv.employee.name)} (${escapeHtml(iv.status)})</option>`
      )
      .join("");
    await loadAudioPlayer(state.selectedCode);
    await loadTranscript();
  } catch (err) {
    body.innerHTML = errorState(err.message);
    renderIcons();
  }
}
