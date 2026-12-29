/**
 * Split-Screen Transcript, AI Summary Review, Approval & PDF Export Dashboard (Module J).
 */

import { apiFetch, getStoredToken } from "../services/api.js";
import {
  confirmDialog,
  emptyState,
  errorState,
  loadingState,
  openModal,
  renderIcons,
  showToast,
} from "../components/ui.js";
import { escapeHtml, formatDate, formatDateTime, statusBadge } from "../utils/format.js";

function fmtSec(sec) {
  const t = Math.max(0, Math.floor(sec || 0));
  const h = String(Math.floor(t / 3600)).padStart(2, "0");
  const m = String(Math.floor((t % 3600) / 60)).padStart(2, "0");
  const s = String(t % 60).padStart(2, "0");
  return `${h}:${m}:${s}`;
}

function linesToList(val) {
  return String(val || "")
    .split("\n")
    .map((x) => x.trim())
    .filter(Boolean);
}

function listToLines(arr) {
  return Array.isArray(arr) ? arr.join("\n") : "";
}

function renderInlineBold(text) {
  return escapeHtml(text || "").replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
}

function renderStructuredSummaryPreview(sum) {
  if (!sum) return "";
  const bulletList = (arr, emptyText = "None recorded") => {
    if (!Array.isArray(arr) || !arr.length) {
      return `<div class="muted" style="font-size:12.5px">${escapeHtml(emptyText)}</div>`;
    }
    return `<ul style="margin:6px 0 0 18px;padding:0;display:grid;gap:4px">${arr
      .map((item) => `<li>${renderInlineBold(String(item).replace(/^[-*•]\s*/, ""))}</li>`)
      .join("")}</ul>`;
  };
  return `
    <div style="background:var(--bg-subtle);border:1px solid var(--border-subtle);border-radius:8px;padding:14px 16px;margin-bottom:16px;display:grid;gap:12px;font-size:13px;line-height:1.55">
      <div>
        <div style="font-weight:700;margin-bottom:4px">Executive Summary</div>
        <div>${renderInlineBold(sum.executive_summary)}</div>
      </div>
      <div>
        <div style="font-weight:700">Primary Reasons for Resignation</div>
        ${bulletList(sum.resignation_reasons, "Not specified")}
      </div>
      <div>
        <div style="font-weight:700">Detailed Feedback Breakdown</div>
        <ul style="margin:6px 0 0 18px;padding:0;display:grid;gap:4px">
          <li><strong>Compensation &amp; Salary:</strong> ${renderInlineBold(sum.salary_feedback)}</li>
          <li><strong>Career Growth:</strong> ${renderInlineBold(sum.career_growth_feedback)}</li>
          <li><strong>Work Environment:</strong> ${renderInlineBold(sum.work_environment)}</li>
          <li><strong>Management:</strong> ${renderInlineBold(sum.management_feedback)}</li>
          <li><strong>Team &amp; Colleagues:</strong> ${renderInlineBold(sum.team_feedback)}</li>
          <li><strong>Workload &amp; Work-Life Balance:</strong> ${renderInlineBold(sum.work_life_balance)}</li>
          <li><strong>Training &amp; Development:</strong> ${renderInlineBold(sum.training_development_feedback)}</li>
        </ul>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px">
        <div>
          <div style="font-weight:700">Positive Highlights</div>
          ${bulletList(sum.positive_feedback)}
        </div>
        <div>
          <div style="font-weight:700">Concerns &amp; Negative Feedback</div>
          ${bulletList(sum.negative_feedback)}
        </div>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px">
        <div>
          <div style="font-weight:700">Employee Suggestions</div>
          ${bulletList(sum.employee_suggestions)}
        </div>
        <div>
          <div style="font-weight:700">HR Action Items &amp; Recommendations</div>
          ${bulletList(sum.hr_action_items)}
        </div>
      </div>
    </div>
  `;
}

export async function renderReportsPage(container, { user, initialInterviewCode = null }) {
  const canEdit = ["admin", "hr"].includes(user.role?.name);
  const state = {
    interviews: [],
    selectedCode: initialInterviewCode,
    report: null,
    speakerFilter: "",
    searchText: "",
    langMode: "both", // both | original | english
    audioUrl: null,
  };

  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1>AI Reports &amp; HR Review</h1>
        <p>Split-screen transcript verification, local Qwen3 structured summary editing, approval, and PDF export.</p>
      </div>
      <div class="toolbar-group">
        <select id="rep-interview-select" class="select" style="min-width:250px"></select>
        ${
          canEdit
            ? `<button type="button" class="btn" id="rep-summarize-btn">
                <i data-lucide="sparkles" width="15" height="15"></i>
                <span>Generate AI Summary</span>
              </button>`
            : ""
        }
        <button type="button" class="btn btn-primary" id="rep-pdf-btn">
          <i data-lucide="download" width="15" height="15"></i>
          <span>Export PDF</span>
        </button>
      </div>
    </div>

    <div id="rep-body">${loadingState("Loading interview reports...")}</div>
  `;
  renderIcons();

  const ivSelect = container.querySelector("#rep-interview-select");
  const body = container.querySelector("#rep-body");

  async function loadAudio(report) {
    if (state.audioUrl) {
      URL.revokeObjectURL(state.audioUrl);
      state.audioUrl = null;
    }
    const audioWrap = document.getElementById("rep-audio-wrap");
    if (!audioWrap) return;
    if (!report.recordings?.length) {
      audioWrap.innerHTML = `<span class="muted" style="font-size:12px">No audio recording stored.</span>`;
      return;
    }
    const primary = report.recordings[report.recordings.length - 1];
    try {
      const resp = await fetch(primary.stream_url, {
        headers: { Authorization: `Bearer ${getStoredToken()}` },
      });
      if (!resp.ok) {
        audioWrap.innerHTML = `<span class="muted" style="font-size:12px">Recording metadata (${escapeHtml(primary.status)}) — local audio stream not found.</span>`;
        return;
      }
      const blob = await resp.blob();
      state.audioUrl = URL.createObjectURL(blob);
      audioWrap.innerHTML = `<audio id="rep-audio" controls style="width:100%;height:34px" src="${state.audioUrl}"></audio>`;
    } catch {
      audioWrap.innerHTML = `<span class="muted" style="font-size:12px">Audio player unavailable.</span>`;
    }
  }

  function renderTranscriptPane(report) {
    const listEl = document.getElementById("rep-seg-list");
    if (!listEl) return;
    const term = state.searchText.trim().toLowerCase();
    const filtered = (report.segments || []).filter((s) => {
      if (state.speakerFilter && s.speaker_label !== state.speakerFilter) return false;
      if (!term) return true;
      return (
        (s.display_text || "").toLowerCase().includes(term) ||
        (s.original_text || "").toLowerCase().includes(term) ||
        (s.translated_text || "").toLowerCase().includes(term)
      );
    });

    if (!filtered.length) {
      listEl.innerHTML = emptyState("No transcript segments match", "Try clearing filters or process the recording first.", "captions");
      renderIcons();
      return;
    }

    listEl.innerHTML = filtered
      .map((seg) => {
        const spCls = seg.speaker_label === "HR" ? "badge-info" : seg.speaker_label === "EMPLOYEE" ? "badge-success" : "badge-neutral";
        return `
          <div class="list-row" style="flex-direction:column;align-items:stretch;gap:6px">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
              <div style="display:flex;align-items:center;gap:6px">
                <button type="button" class="btn btn-sm mono" data-seek="${seg.start_time_sec}">[${fmtSec(seg.start_time_sec)}]</button>
                <span class="badge ${spCls}">${escapeHtml(seg.speaker_label)}</span>
                <span class="muted" style="font-size:11.5px">${escapeHtml(seg.original_language)}</span>
                ${seg.is_edited ? `<span class="badge badge-warning">Edited</span>` : ""}
              </div>
              ${canEdit ? `<button type="button" class="btn btn-sm" data-edit-seg="${seg.id}">Edit</button>` : ""}
            </div>
            ${
              state.langMode === "english"
                ? `<div>${escapeHtml(seg.translated_text || seg.display_text)}</div>`
                : state.langMode === "original"
                ? `<div>${escapeHtml(seg.display_text)}</div>`
                : `<div>${escapeHtml(seg.display_text)}</div>
                   ${seg.translated_text ? `<div class="muted" style="font-size:12.5px;border-left:2px solid var(--border-strong);padding-left:8px">${escapeHtml(seg.translated_text)}</div>` : ""}`
            }
          </div>`;
      })
      .join("");

    listEl.querySelectorAll("[data-seek]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const audio = document.getElementById("rep-audio");
        if (!audio) {
          showToast("Audio stream unavailable.", "error");
          return;
        }
        audio.currentTime = Number(btn.dataset.seek || 0);
        audio.play().catch(() => {});
      })
    );

    listEl.querySelectorAll("[data-edit-seg]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const seg = report.segments.find((s) => s.id === Number(btn.dataset.editSeg));
        if (!seg) return;
        openModal({
          title: `Edit Transcript · [${fmtSec(seg.start_time_sec)}]`,
          narrow: true,
          bodyHtml: `
            <form id="rep-seg-form" class="form-grid" style="grid-template-columns:1fr">
              <div class="form-field">
                <label>Original Text (Preserved)</label>
                <div style="padding:8px;background:var(--bg-subtle);border-radius:6px;font-size:12px">${escapeHtml(seg.original_text)}</div>
              </div>
              <div class="form-field">
                <label>Speaker</label>
                  <select name="speaker_label" class="select">
                    <option value="HR" ${seg.speaker_label === "HR" ? "selected" : ""}>HR</option>
                    <option value="EMPLOYEE" ${seg.speaker_label === "EMPLOYEE" ? "selected" : ""}>EMPLOYEE</option>
                    <option value="SPEAKER_00" ${seg.speaker_label === "SPEAKER_00" ? "selected" : ""}>SPEAKER_00</option>
                    <option value="SPEAKER_01" ${seg.speaker_label === "SPEAKER_01" ? "selected" : ""}>SPEAKER_01</option>
                    <option value="SPEAKER_02" ${seg.speaker_label === "SPEAKER_02" ? "selected" : ""}>SPEAKER_02</option>
                    <option value="UNKNOWN" ${seg.speaker_label === "UNKNOWN" ? "selected" : ""}>UNKNOWN</option>
                  </select>
              </div>
              <div class="form-field">
                <label>Corrected Text</label>
                <textarea name="edited_text" class="textarea">${escapeHtml(seg.display_text)}</textarea>
              </div>
            </form>
          `,
          footerHtml: `
            <button type="button" class="btn" data-close-modal>Cancel</button>
            <button type="button" class="btn btn-primary" id="rep-seg-save">Save</button>
          `,
          onMount: (root, close) => {
            root.querySelector("#rep-seg-save").addEventListener("click", async () => {
              const f = root.querySelector("#rep-seg-form");
              try {
                await apiFetch(`/transcripts/${seg.id}`, {
                  method: "PUT",
                  body: JSON.stringify({
                    speaker_label: f.speaker_label.value,
                    edited_text: f.edited_text.value.trim(),
                  }),
                });
                close();
                showToast("Transcript correction saved.", "success");
                loadReport();
              } catch (err) {
                showToast(err.message, "error");
              }
            });
          },
        });
      })
    );
  }

  async function loadReport() {
    if (!state.selectedCode) {
      body.innerHTML = emptyState("No exit interviews found", "Schedule and conduct an interview first.", "file-text");
      renderIcons();
      return;
    }
    body.innerHTML = loadingState("Loading interview report...");
    try {
      const r = await apiFetch(`/interviews/${encodeURIComponent(state.selectedCode)}/report`);
      state.report = r;
      const sum = r.effective_summary;
      const emp = r.employee;
      const iv = r.interview;

      body.innerHTML = `
        <div class="card" style="margin-bottom:16px">
          <div class="card-body" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px">
            <div>
              <div class="muted" style="font-size:11.5px">SUBMISSION</div>
              <div style="font-weight:600"><span class="mono">${escapeHtml(iv.interview_code)}</span> · ${escapeHtml(emp.full_name)}</div>
              <div class="muted" style="font-size:12px">${formatDateTime(iv.submitted_at)}</div>
            </div>
            <div>
              <div class="muted" style="font-size:11.5px">AUDIO &amp; LANGUAGE</div>
              <div style="font-weight:600">${escapeHtml(iv.detected_language || iv.preferred_language || "auto")}</div>
              <div class="muted" style="font-size:12px">${iv.processed_at ? `Processed ${formatDateTime(iv.processed_at)}` : "Pending"}</div>
            </div>
            <div>
              <div class="muted" style="font-size:11.5px">REPORT APPROVAL</div>
              <div style="margin-top:2px">${statusBadge(r.approval_status)}</div>
              <div class="muted" style="font-size:12px">${r.approved_at ? `Approved ${formatDateTime(r.approved_at)}` : "Awaiting HR approval"}</div>
            </div>
          </div>
        </div>

        <div style="display:grid;grid-template-columns:1fr 1.15fr;gap:16px;align-items:start" class="report-split">
          <section class="card">
            <div class="card-header">
              <h2 class="card-title">Audio &amp; Speaker Transcript</h2>
              <span class="muted" style="font-size:12px">${(r.segments || []).length} segments</span>
            </div>
            <div class="card-body" style="border-bottom:1px solid var(--border-subtle)" id="rep-audio-wrap"></div>
            <div class="toolbar">
              <input id="rep-seg-search" class="input" style="flex:1;min-width:140px" placeholder="Search transcript..." value="${escapeHtml(state.searchText)}" />
              <select id="rep-seg-speaker" class="select">
                <option value="">All Speakers</option>
                <option value="HR">HR</option>
                <option value="EMPLOYEE">EMPLOYEE</option>
                <option value="SPEAKER_00">SPEAKER_00</option>
                <option value="SPEAKER_01">SPEAKER_01</option>
                <option value="SPEAKER_02">SPEAKER_02</option>
              </select>
              <select id="rep-seg-lang" class="select">
                <option value="both" ${state.langMode === "both" ? "selected" : ""}>Original + English</option>
                <option value="original" ${state.langMode === "original" ? "selected" : ""}>Original</option>
                <option value="english" ${state.langMode === "english" ? "selected" : ""}>English</option>
              </select>
            </div>
            <div class="card-body" style="max-height:760px;overflow-y:auto">
              <div id="rep-seg-list" class="list-stack"></div>
            </div>
          </section>

          <section class="card">
            <div class="card-header">
              <div>
                <h2 class="card-title">AI Exit Interview Summary &amp; HR Review</h2>
                <div class="muted" style="font-size:12px">${r.summary_model ? `Model: ${escapeHtml(r.summary_model)}` : "No AI summary generated yet"}</div>
              </div>
              ${statusBadge(r.approval_status)}
            </div>
            <div class="card-body">
              ${
                !sum
                  ? emptyState(
                      "AI Summary Pending",
                      "Click 'Generate AI Summary' above to analyze the transcript using local Qwen3.",
                      "sparkles"
                    )
                  : `${renderStructuredSummaryPreview(sum)}
                    <form id="rep-sum-form" class="form-grid">
                      <div class="form-field full">
                        <label>Executive Summary</label>
                        <textarea name="executive_summary" class="textarea" ${!canEdit ? "disabled" : ""}>${escapeHtml(sum.executive_summary)}</textarea>
                      </div>
                      <div class="form-field full">
                        <label>Primary Reasons for Resignation (one per line)</label>
                        <textarea name="resignation_reasons" class="textarea" ${!canEdit ? "disabled" : ""}>${escapeHtml(listToLines(sum.resignation_reasons))}</textarea>
                      </div>
                      <div class="form-field">
                        <label>Compensation &amp; Salary Feedback</label>
                        <textarea name="salary_feedback" class="textarea" ${!canEdit ? "disabled" : ""}>${escapeHtml(sum.salary_feedback)}</textarea>
                      </div>
                      <div class="form-field">
                        <label>Career Growth Feedback</label>
                        <textarea name="career_growth_feedback" class="textarea" ${!canEdit ? "disabled" : ""}>${escapeHtml(sum.career_growth_feedback)}</textarea>
                      </div>
                      <div class="form-field">
                        <label>Work Environment</label>
                        <textarea name="work_environment" class="textarea" ${!canEdit ? "disabled" : ""}>${escapeHtml(sum.work_environment)}</textarea>
                      </div>
                      <div class="form-field">
                        <label>Management Feedback</label>
                        <textarea name="management_feedback" class="textarea" ${!canEdit ? "disabled" : ""}>${escapeHtml(sum.management_feedback)}</textarea>
                      </div>
                      <div class="form-field">
                        <label>Team &amp; Colleagues</label>
                        <textarea name="team_feedback" class="textarea" ${!canEdit ? "disabled" : ""}>${escapeHtml(sum.team_feedback)}</textarea>
                      </div>
                      <div class="form-field">
                        <label>Workload &amp; Work-Life Balance</label>
                        <textarea name="work_life_balance" class="textarea" ${!canEdit ? "disabled" : ""}>${escapeHtml(sum.work_life_balance)}</textarea>
                      </div>
                      <div class="form-field full">
                        <label>Training &amp; Development Feedback</label>
                        <textarea name="training_development_feedback" class="textarea" ${!canEdit ? "disabled" : ""}>${escapeHtml(sum.training_development_feedback)}</textarea>
                      </div>
                      <div class="form-field">
                        <label>Positive Feedback (one per line)</label>
                        <textarea name="positive_feedback" class="textarea" ${!canEdit ? "disabled" : ""}>${escapeHtml(listToLines(sum.positive_feedback))}</textarea>
                      </div>
                      <div class="form-field">
                        <label>Negative Feedback (one per line)</label>
                        <textarea name="negative_feedback" class="textarea" ${!canEdit ? "disabled" : ""}>${escapeHtml(listToLines(sum.negative_feedback))}</textarea>
                      </div>
                      <div class="form-field">
                        <label>Employee Suggestions (one per line)</label>
                        <textarea name="employee_suggestions" class="textarea" ${!canEdit ? "disabled" : ""}>${escapeHtml(listToLines(sum.employee_suggestions))}</textarea>
                      </div>
                      <div class="form-field">
                        <label>Key Discussion Points (one per line)</label>
                        <textarea name="key_discussion_points" class="textarea" ${!canEdit ? "disabled" : ""}>${escapeHtml(listToLines(sum.key_discussion_points))}</textarea>
                      </div>
                      <div class="form-field">
                        <label>Areas Requiring HR Attention (one per line)</label>
                        <textarea name="areas_requiring_hr_attention" class="textarea" ${!canEdit ? "disabled" : ""}>${escapeHtml(listToLines(sum.areas_requiring_hr_attention))}</textarea>
                      </div>
                      <div class="form-field">
                        <label>Actionable Recommendations (one per line)</label>
                        <textarea name="hr_action_items" class="textarea" ${!canEdit ? "disabled" : ""}>${escapeHtml(listToLines(sum.hr_action_items))}</textarea>
                      </div>
                      <div class="form-field full">
                        <label>Important Timestamped Quotes</label>
                        <div class="list-stack">
                          ${
                            sum.important_quotes?.length
                              ? sum.important_quotes
                                  .map(
                                    (q) =>
                                      `<div class="list-row"><span class="mono">[${escapeHtml(q.timestamp)}] ${escapeHtml(q.speaker)}</span><span>“${escapeHtml(q.quote)}”</span></div>`
                                  )
                                  .join("")
                              : `<span class="muted" style="font-size:12px">No direct quotes extracted.</span>`
                          }
                        </div>
                      </div>
                      <div class="form-field full">
                        <label>Not Discussed / Conflicting Statements</label>
                        <div class="muted" style="font-size:12.5px">
                          <strong>Not Discussed:</strong> ${escapeHtml((sum.not_discussed || []).join(", ") || "None")}
                          <br/>
                          <strong>Conflicting / Unclear:</strong> ${escapeHtml((sum.conflicting_or_unclear_statements || []).join("; ") || "None")}
                        </div>
                      </div>
                      <div class="form-field full">
                        <label>HR Observations</label>
                        <textarea name="hr_observations" class="textarea" placeholder="Add internal HR context or notes..." ${!canEdit ? "disabled" : ""}>${escapeHtml(r.hr_observations || "")}</textarea>
                      </div>
                      <div class="form-field full">
                        <label>HR Corrections</label>
                        <textarea name="hr_corrections" class="textarea" placeholder="Note any clarifications or corrections..." ${!canEdit ? "disabled" : ""}>${escapeHtml(r.hr_corrections || "")}</textarea>
                      </div>
                    </form>
                    ${
                      canEdit
                        ? `<div style="margin-top:16px;display:flex;justify-content:flex-end;gap:10px;flex-wrap:wrap">
                            <button type="button" class="btn" id="rep-save-btn">Save Changes</button>
                            <button type="button" class="btn btn-primary" id="rep-approve-btn">${r.approval_status === "Approved" ? "Re-Approve Report" : "Approve Final Report"}</button>
                          </div>`
                        : ""
                    }`
              }
            </div>
          </section>
        </div>
      `;

      renderIcons();
      renderTranscriptPane(r);
      loadAudio(r);

      body.querySelector("#rep-seg-search")?.addEventListener("input", (e) => {
        state.searchText = e.target.value;
        renderTranscriptPane(r);
      });
      body.querySelector("#rep-seg-speaker")?.addEventListener("change", (e) => {
        state.speakerFilter = e.target.value;
        renderTranscriptPane(r);
      });
      body.querySelector("#rep-seg-lang")?.addEventListener("change", (e) => {
        state.langMode = e.target.value;
        renderTranscriptPane(r);
      });

      function buildSummaryPayload(form) {
        return {
          edited_summary: {
            executive_summary: form.executive_summary.value.trim(),
            resignation_reasons: linesToList(form.resignation_reasons.value),
            salary_feedback: form.salary_feedback.value.trim(),
            career_growth_feedback: form.career_growth_feedback.value.trim(),
            work_environment: form.work_environment.value.trim(),
            management_feedback: form.management_feedback.value.trim(),
            team_feedback: form.team_feedback.value.trim(),
            work_life_balance: form.work_life_balance.value.trim(),
            training_development_feedback: form.training_development_feedback.value.trim(),
            positive_feedback: linesToList(form.positive_feedback.value),
            negative_feedback: linesToList(form.negative_feedback.value),
            employee_suggestions: linesToList(form.employee_suggestions.value),
            key_discussion_points: linesToList(form.key_discussion_points.value),
            areas_requiring_hr_attention: linesToList(form.areas_requiring_hr_attention.value),
            hr_action_items: linesToList(form.hr_action_items.value),
            important_quotes: sum?.important_quotes || [],
            conflicting_or_unclear_statements: sum?.conflicting_or_unclear_statements || [],
            not_discussed: sum?.not_discussed || [],
          },
          hr_observations: form.hr_observations.value.trim() || null,
          hr_corrections: form.hr_corrections.value.trim() || null,
        };
      }

      body.querySelector("#rep-save-btn")?.addEventListener("click", async () => {
        const form = body.querySelector("#rep-sum-form");
        try {
          await apiFetch(`/interviews/${encodeURIComponent(state.selectedCode)}/summary`, {
            method: "PUT",
            body: JSON.stringify(buildSummaryPayload(form)),
          });
          showToast("Summary & HR observations saved.", "success");
          loadReport();
        } catch (err) {
          showToast(err.message, "error");
        }
      });

      body.querySelector("#rep-approve-btn")?.addEventListener("click", async () => {
        const ok = await confirmDialog({
          title: `Approve Report · ${state.selectedCode}`,
          message: "Save your edits, mark this exit interview report Approved, and generate the archived PDF?",
          confirmLabel: "Approve Report",
        });
        if (!ok) return;
        const form = body.querySelector("#rep-sum-form");
        try {
          const payload = buildSummaryPayload(form);
          await apiFetch(`/interviews/${encodeURIComponent(state.selectedCode)}/summary`, {
            method: "PUT",
            body: JSON.stringify(payload),
          });
          await apiFetch(`/interviews/${encodeURIComponent(state.selectedCode)}/approve`, {
            method: "POST",
            body: JSON.stringify({
              hr_observations: payload.hr_observations,
              hr_corrections: payload.hr_corrections,
            }),
          });
          showToast("Exit interview report approved.", "success");
          loadReport();
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    } catch (err) {
      body.innerHTML = errorState(err.message);
      renderIcons();
    }
  }

  container.querySelector("#rep-summarize-btn")?.addEventListener("click", async () => {
    if (!state.selectedCode) return;
    const btn = container.querySelector("#rep-summarize-btn");
    btn.disabled = true;
    showToast("Generating structured AI summary via local Qwen3...");
    try {
      await apiFetch(`/interviews/${encodeURIComponent(state.selectedCode)}/summarize`, {
        method: "POST",
      });
      showToast("AI summary generated.", "success");
      await loadReport();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  container.querySelector("#rep-pdf-btn").addEventListener("click", async () => {
    if (!state.selectedCode) return;
    try {
      const resp = await fetch(`/api/interviews/${encodeURIComponent(state.selectedCode)}/report/pdf`, {
        headers: { Authorization: `Bearer ${getStoredToken()}` },
      });
      if (!resp.ok) throw new Error("Failed to export PDF.");
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${state.selectedCode}_Exit_Interview_Report.pdf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      showToast("PDF report downloaded.", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  ivSelect.addEventListener("change", () => {
    state.selectedCode = ivSelect.value;
    loadReport();
  });

  try {
    const list = await apiFetch("/interviews?page=1&page_size=50");
    state.interviews = list.items || [];
    if (!state.interviews.length) {
      ivSelect.innerHTML = `<option value="">No interviews</option>`;
      body.innerHTML = emptyState("No exit interviews found", "Schedule and conduct an interview first.", "file-text");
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
    await loadReport();
  } catch (err) {
    body.innerHTML = errorState(err.message);
    renderIcons();
  }
}
