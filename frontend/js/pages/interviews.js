/**
 * Audio Intake & Uploaded Exit Interviews page.
 */

import { apiFetch } from "../services/api.js";
import {
  confirmDialog,
  emptyState,
  errorState,
  loadingState,
  openModal,
  renderIcons,
  showToast,
} from "../components/ui.js";
import { escapeHtml, formatDateTime, statusBadge } from "../utils/format.js";

const STATUS_OPTIONS = ["Pending", "Queued", "Processing", "Processed", "Failed"];

export async function renderInterviewsPage(
  container,
  { user, navigate, initialSearch = "", openUpload = false }
) {
  const canManage = ["admin", "hr"].includes(user.role?.name);
  const state = {
    search: initialSearch || "",
    status: "",
    page: 1,
    pageSize: 12,
    languages: [],
  };

  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1>Audio Intake &amp; AI Processing</h1>
        <p>Upload interview audio files or review API-submitted recordings and structured AI summaries.</p>
      </div>
      ${
        canManage
          ? `<button type="button" class="btn btn-primary" id="iv-upload-btn">
              <i data-lucide="upload" width="15" height="15"></i>
              <span>Upload Audio &amp; Analyze</span>
            </button>`
          : ""
      }
    </div>

    <div class="card anim-rise">
      <div class="toolbar">
        <div class="toolbar-group" style="flex:1">
          <input id="iv-search" class="input" style="min-width:240px;flex:1;max-width:340px" placeholder="Search by submission code or label..." value="${escapeHtml(state.search)}" />
          <select id="iv-status" class="select">
            <option value="">All Statuses</option>
            ${STATUS_OPTIONS.map((s) => `<option value="${s}">${s}</option>`).join("")}
          </select>
        </div>
        <button type="button" class="btn btn-sm" id="iv-reset">Reset</button>
      </div>
      <div id="iv-table-region">${loadingState("Loading interview submissions...")}</div>
    </div>
  `;
  renderIcons();

  const tableRegion = container.querySelector("#iv-table-region");
  const searchInput = container.querySelector("#iv-search");
  const statusSelect = container.querySelector("#iv-status");

  async function loadLookups() {
    state.languages = (await apiFetch("/languages")) || [];
  }

  function openUploadAudioModal() {
    openModal({
      title: "Upload Interview Audio & Extract Summary",
      bodyHtml: `
        <form id="up-form" class="form-grid" novalidate>
          <div class="form-field full">
            <label for="up-file">Audio File (.wav, .mp3, .ogg, .m4a, .webm, .flac) *</label>
            <input id="up-file" name="audio_file" type="file" accept=".wav,.mp3,.ogg,.opus,.m4a,.webm,.flac,.aac,audio/*" class="input" style="padding:6px" required />
          </div>
          <div class="form-field">
            <label for="up-label">Submission Label (Optional)</label>
            <input id="up-label" name="employee_name" class="input" placeholder="e.g. Engineering Exit Call" />
          </div>
          <div class="form-field">
            <label for="up-lang">Language</label>
            <select id="up-lang" name="language" class="select">
              ${state.languages
                .map((l) => `<option value="${escapeHtml(l.code)}">${escapeHtml(l.name)}</option>`)
                .join("")}
            </select>
          </div>
          <div class="form-field full">
            <label for="up-notes">Notes / Context (Optional)</label>
            <input id="up-notes" name="notes" class="input" placeholder="Team source or interview context..." />
          </div>
          <div class="form-field full">
            <label style="display:flex;align-items:center;gap:8px;cursor:pointer">
              <input type="checkbox" name="translate_to_english" checked />
              <span>Translate non-English speech to English</span>
            </label>
          </div>
          <div id="up-err" class="form-error full" hidden></div>
        </form>
      `,
      footerHtml: `
        <button type="button" class="btn" data-close-modal>Cancel</button>
        <button type="button" class="btn btn-primary" id="up-submit">Process &amp; Summarize</button>
      `,
      onMount: (root, close) => {
        const form = root.querySelector("#up-form");
        const errBox = root.querySelector("#up-err");
        const btn = root.querySelector("#up-submit");
        btn.addEventListener("click", async () => {
          errBox.hidden = true;
          const file = form.audio_file.files?.[0];
          if (!file) {
            errBox.textContent = "Please choose an audio file.";
            errBox.hidden = false;
            return;
          }
          const fd = new FormData();
          fd.append("audio_file", file);
          if (form.employee_name.value.trim()) fd.append("employee_name", form.employee_name.value.trim());
          if (form.notes.value.trim()) fd.append("notes", form.notes.value.trim());
          fd.append("language", form.language.value);
          fd.append("translate_to_english", String(form.translate_to_english.checked));

          btn.disabled = true;
          btn.textContent = "Processing...";
          try {
            const res = await apiFetch("/intake/audio", { method: "POST", body: fd });
            close();
            showToast(`Processed ${res.interview_code} (Summary: ${res.summary_status || res.status}).`, "success");
            await loadInterviews();
          } catch (err) {
            errBox.textContent = err.message;
            errBox.hidden = false;
          } finally {
            btn.disabled = false;
            btn.textContent = "Process & Summarize";
          }
        });
      },
    });
  }

  async function loadInterviews() {
    tableRegion.innerHTML = loadingState("Loading interviews...");
    const params = new URLSearchParams({
      page: String(state.page),
      page_size: String(state.pageSize),
    });
    if (state.search.trim()) params.set("search", state.search.trim());
    if (state.status) params.set("status", state.status);

    try {
      const data = await apiFetch(`/interviews?${params.toString()}`);
      if (!data.items.length) {
        tableRegion.innerHTML = emptyState(
          "No interview audio uploaded yet",
          "Click 'Upload Audio & Analyze' or submit an audio file via POST /api/intake/audio.",
          "file-audio"
        );
        renderIcons();
        return;
      }

      tableRegion.innerHTML = `
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Submission Code</th>
                <th>Label / Context</th>
                <th>Audio File</th>
                <th>Language</th>
                <th>Submitted</th>
                <th>Status</th>
                <th style="text-align:right">Actions</th>
              </tr>
            </thead>
            <tbody>
              ${data.items
                .map((iv) => {
                  const rec = iv.recordings?.[iv.recordings.length - 1];
                  const dur = rec?.duration_seconds ? `${Math.round(rec.duration_seconds)}s` : "—";
                  return `
                    <tr>
                      <td class="mono">${escapeHtml(iv.interview_code)}</td>
                      <td>
                        <div style="font-weight:500">${escapeHtml(iv.employee.name)}</div>
                        <div class="muted" style="font-size:12px">${escapeHtml(iv.notes || "Audio submission")}</div>
                      </td>
                      <td>
                        <div>${escapeHtml(rec?.source_filename || rec?.format || "—")}</div>
                        <div class="muted" style="font-size:12px">${dur}</div>
                      </td>
                      <td>${escapeHtml(iv.preferred_language || "auto")}</td>
                      <td>${formatDateTime(iv.created_at)}</td>
                      <td>${statusBadge(iv.status)}</td>
                      <td style="text-align:right;white-space:nowrap">
                        <button type="button" class="btn btn-sm" data-transcript="${escapeHtml(iv.interview_code)}">Transcript</button>
                        <button type="button" class="btn btn-sm btn-primary" data-report="${escapeHtml(iv.interview_code)}">AI Report</button>
                        ${
                          canManage && ["Failed", "Pending", "Processed"].includes(iv.status)
                            ? `<button type="button" class="btn btn-sm" data-reprocess="${iv.id}">Reprocess</button>`
                            : ""
                        }
                        ${
                          canManage
                            ? `<button type="button" class="btn btn-sm btn-danger" data-archive="${iv.id}">Archive</button>`
                            : ""
                        }
                      </td>
                    </tr>`;
                })
                .join("")}
            </tbody>
          </table>
        </div>
      `;

      tableRegion.querySelectorAll("[data-transcript]").forEach((btn) =>
        btn.addEventListener("click", () => navigate("transcripts", { interviewCode: btn.dataset.transcript }))
      );
      tableRegion.querySelectorAll("[data-report]").forEach((btn) =>
        btn.addEventListener("click", () => navigate("reports", { interviewCode: btn.dataset.report }))
      );
      tableRegion.querySelectorAll("[data-reprocess]").forEach((btn) =>
        btn.addEventListener("click", async () => {
          try {
            const res = await apiFetch(`/interviews/${btn.dataset.reprocess}/transcribe`, { method: "POST" });
            showToast(`Queued audio pipeline (${res.status}).`, "success");
            loadInterviews();
          } catch (err) {
            showToast(err.message, "error");
          }
        })
      );
      tableRegion.querySelectorAll("[data-archive]").forEach((btn) =>
        btn.addEventListener("click", async () => {
          const item = data.items.find((i) => i.id === Number(btn.dataset.archive));
          const ok = await confirmDialog({
            title: `Archive ${item?.interview_code || "Interview"}`,
            message: "Archive this uploaded interview record?",
            confirmLabel: "Archive",
            danger: true,
          });
          if (!ok) return;
          try {
            await apiFetch(`/interviews/${btn.dataset.archive}`, { method: "DELETE" });
            showToast("Interview archived.", "success");
            loadInterviews();
          } catch (err) {
            showToast(err.message, "error");
          }
        })
      );
      renderIcons();
    } catch (err) {
      tableRegion.innerHTML = errorState(err.message);
      renderIcons();
    }
  }

  let timer = null;
  searchInput.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      state.search = searchInput.value;
      state.page = 1;
      loadInterviews();
    }, 250);
  });
  statusSelect.addEventListener("change", () => {
    state.status = statusSelect.value;
    state.page = 1;
    loadInterviews();
  });
  container.querySelector("#iv-reset").addEventListener("click", () => {
    state.search = "";
    state.status = "";
    searchInput.value = "";
    statusSelect.value = "";
    loadInterviews();
  });
  container.querySelector("#iv-upload-btn")?.addEventListener("click", openUploadAudioModal);

  await loadLookups();
  await loadInterviews();
  if (openUpload && canManage) {
    openUploadAudioModal();
  }
}
