/**
 * Exit Interviews workspace: searchable interview list + audio player, transcription, AI summary & PDF export.
 * Strictly omits model identifiers, GPU details, raw tokens, and internal processing URLs from HR view.
 */

import { apiFetch, getStoredToken } from "../services/api.js";
import { emptyState, errorState, loadingState, renderIcons, showToast } from "../components/ui.js";
import { escapeHtml, formatDate, formatDateTime, formatSeconds, statusBadge } from "../utils/format.js";

function renderInlineBold(text) {
  return escapeHtml(text || "").replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
}

function renderList(items) {
  if (!items?.length) return `<span class="muted">Not discussed</span>`;
  return `<ul class="clean-bullets">${items
    .map((x) => `<li>${renderInlineBold(String(x).replace(/^[-*•]\s*/, ""))}</li>`)
    .join("")}</ul>`;
}

export async function renderInterviewsPage(container, ctx = {}) {
  let search = ctx.initialSearch || "";
  let statusFilter = "";
  let selectedCode = ctx.selectedCode || null;
  let activeAudioUrl = null;
  let audioObjectUrl = null;

  const revokeAudioUrl = () => {
    if (audioObjectUrl) {
      URL.revokeObjectURL(audioObjectUrl);
      audioObjectUrl = null;
    }
  };

  container.innerHTML = `
    <div class="iv-workspace">
      <div class="card iv-list-pane">
        <div class="iv-pane-head">
          <div class="iv-search-box">
            <i data-lucide="search" width="15" height="15"></i>
            <input id="iv-search" class="input" placeholder="Search ID, employee..." value="${escapeHtml(search)}" />
          </div>
          <select id="iv-status-filter" class="select" aria-label="Filter by status">
            <option value="">All Statuses</option>
            <option value="Processed">Processed</option>
            <option value="Processing">Processing</option>
            <option value="Queued">Queued</option>
            <option value="Failed">Failed</option>
          </select>
        </div>
        <div class="iv-list-scroll" id="iv-list-body">${loadingState("Loading interviews...")}</div>
      </div>

      <div class="card iv-detail-pane" id="iv-detail-body">
        ${emptyState("Select an Exit Interview", "Choose an interview from the list to view summary, audio playback, and transcription.", "file-text")}
      </div>
    </div>
  `;
  renderIcons();

  const listBody = container.querySelector("#iv-list-body");
  const detailBody = container.querySelector("#iv-detail-body");
  const searchInput = container.querySelector("#iv-search");
  const statusSelect = container.querySelector("#iv-status-filter");

  async function loadAudioIntoPlayer(code, recId) {
    const audioEl = detailBody.querySelector("#iv-audio-player");
    const statusNote = detailBody.querySelector("#iv-audio-status");
    if (!audioEl) return;
    revokeAudioUrl();
    if (statusNote) statusNote.textContent = "Loading audio stream...";
    try {
      const url = `/api/interviews/${encodeURIComponent(code)}/recording/stream${recId ? `?recording_id=${recId}` : ""}`;
      const resp = await fetch(url, {
        headers: { Authorization: `Bearer ${getStoredToken()}` },
      });
      if (!resp.ok) throw new Error("Audio unavailable");
      const blob = await resp.blob();
      audioObjectUrl = URL.createObjectURL(blob);
      audioEl.src = audioObjectUrl;
      activeAudioUrl = audioObjectUrl;
      if (statusNote) statusNote.textContent = "Audio ready — click any transcript timestamp to jump.";
    } catch {
      if (statusNote) statusNote.textContent = "Audio stream unavailable.";
    }
  }

  async function loadDetail(code) {
    selectedCode = code;
    container.querySelectorAll(".iv-list-item").forEach((el) => {
      el.classList.toggle("active", el.dataset.code === code);
    });
    detailBody.innerHTML = loadingState("Loading interview details...");

    try {
      const report = await apiFetch(`/interviews/${encodeURIComponent(code)}/report`);
      const emp = report.employee || {};
      const iv = report.interview || {};
      const s = report.effective_summary || report.ai_summary;
      const segs = report.segments || [];
      const recs = report.recordings || [];
      const hasAudio = recs.length > 0;
      const hasSummary = Boolean(s);
      const hasTranslation = segs.some((seg) => Boolean(seg.translated_text));

      let activeTab = hasSummary ? "summary" : "transcript";
      let langMode = hasTranslation ? "translated" : "original";
      let speakerFilter = "ALL";
      let transcriptSearch = "";

      detailBody.innerHTML = `
        <div class="iv-detail-head">
          <div>
            <div class="iv-title-line">
              <span class="mono iv-code-pill">${escapeHtml(iv.interview_code)}</span>
              <h2>${escapeHtml(emp.full_name || "Employee")}</h2>
              ${statusBadge(iv.status)}
              ${hasSummary ? statusBadge(report.approval_status) : ""}
            </div>
            <div class="iv-meta-chips">
              <span><strong>ID:</strong> ${escapeHtml(emp.employee_code)}</span>
              ${emp.business_unit ? `<span><strong>BU:</strong> ${escapeHtml(emp.business_unit)}</span>` : ""}
              <span><strong>Dept:</strong> ${escapeHtml(emp.department)}</span>
              <span><strong>Role:</strong> ${escapeHtml(emp.designation)}</span>
              ${emp.reporting_manager ? `<span><strong>Manager:</strong> ${escapeHtml(emp.reporting_manager)}</span>` : ""}
              <span><strong>Resigned:</strong> ${formatDate(emp.resignation_date)}</span>
              <span><strong>Last Day:</strong> ${formatDate(emp.last_working_day)}</span>
            </div>
          </div>

          <div class="iv-head-actions">
            ${
              hasSummary
                ? `<button type="button" class="btn btn-primary" id="iv-dl-pdf">
                    <i data-lucide="download" width="15" height="15"></i>
                    <span>Download PDF</span>
                  </button>`
                : ""
            }
          </div>
        </div>

        <div class="iv-availability-bar">
          <span class="avail-pill"><i data-lucide="globe" width="14" height="14"></i> Language: <strong>${escapeHtml((iv.detected_language || iv.preferred_language || "Detecting").toUpperCase())}</strong></span>
          <span class="avail-pill"><i data-lucide="volume-2" width="14" height="14"></i> Audio: <strong>${hasAudio ? "Available" : "Not Available"}</strong></span>
          <span class="avail-pill"><i data-lucide="file-check-2" width="14" height="14"></i> Report: <strong>${hasSummary ? "Ready" : iv.status}</strong></span>
          <span class="avail-pill"><i data-lucide="clock" width="14" height="14"></i> Submitted: <strong>${formatDateTime(iv.submitted_at)}</strong></span>
        </div>

        ${
          hasAudio
            ? `<div class="iv-audio-bar">
                <audio id="iv-audio-player" controls preload="metadata"></audio>
                <span class="muted" id="iv-audio-status" style="font-size:12px">Preparing audio...</span>
              </div>`
            : ""
        }

        <div class="iv-subtabs">
          <button type="button" class="subtab-btn ${activeTab === "summary" ? "active" : ""}" data-subtab="summary">
            <i data-lucide="sparkles" width="14" height="14"></i>
            <span>AI Summary</span>
          </button>
          <button type="button" class="subtab-btn ${activeTab === "transcript" ? "active" : ""}" data-subtab="transcript">
            <i data-lucide="message-square-text" width="14" height="14"></i>
            <span>Transcription (${segs.length})</span>
          </button>
        </div>

        <div class="iv-detail-scroll" id="iv-tab-content"></div>
      `;
      renderIcons();

      if (hasAudio) {
        loadAudioIntoPlayer(code, recs[0]?.id);
      }

      detailBody.querySelector("#iv-dl-pdf")?.addEventListener("click", async () => {
        try {
          const resp = await fetch(`/api/interviews/${encodeURIComponent(code)}/report/pdf`, {
            headers: { Authorization: `Bearer ${getStoredToken()}` },
          });
          if (!resp.ok) throw new Error("Unable to download PDF report.");
          const blob = await resp.blob();
          const url = URL.createObjectURL(blob);
          const a = document.createElement("a");
          a.href = url;
          a.download = `${code}_Exit_Interview_Report.pdf`;
          a.click();
          URL.revokeObjectURL(url);
        } catch (err) {
          showToast(err.message, "error");
        }
      });

      const tabContainer = detailBody.querySelector("#iv-tab-content");

      function renderSubTab() {
        detailBody.querySelectorAll("[data-subtab]").forEach((btn) => {
          btn.classList.toggle("active", btn.dataset.subtab === activeTab);
        });

        if (activeTab === "summary") {
          if (!s) {
            tabContainer.innerHTML = emptyState("AI Summary Not Ready Yet", `Current status: ${iv.status}. Check back shortly.`, "clock");
            renderIcons();
            return;
          }
          tabContainer.innerHTML = `
            <div class="sum-layout">
              <div class="sum-exec-box">
                <div class="sum-sec-label">Executive Summary</div>
                <p>${renderInlineBold(s.executive_summary)}</p>
              </div>

              <div class="sum-two-col">
                <div class="sum-block">
                  <div class="sum-sec-label">Reasons for Leaving</div>
                  ${renderList(s.resignation_reasons)}
                </div>
                <div class="sum-block">
                  <div class="sum-sec-label">Recommended HR Actions</div>
                  ${renderList(s.hr_action_items)}
                </div>
              </div>

              <div class="sum-two-col">
                <div class="sum-block good-tint">
                  <div class="sum-sec-label" style="color:var(--success)">Positive Feedback</div>
                  ${renderList(s.positive_feedback)}
                </div>
                <div class="sum-block warn-tint">
                  <div class="sum-sec-label" style="color:var(--danger)">Concerns &amp; Friction</div>
                  ${renderList(s.negative_feedback)}
                </div>
              </div>

              <div class="sum-feedback-grid">
                <div><strong>Compensation &amp; Benefits:</strong> ${renderInlineBold(s.salary_feedback)}</div>
                <div><strong>Career Growth:</strong> ${renderInlineBold(s.career_growth_feedback)}</div>
                <div><strong>Work Culture:</strong> ${renderInlineBold(s.work_environment)}</div>
                <div><strong>Management:</strong> ${renderInlineBold(s.management_feedback)}</div>
                <div><strong>Team &amp; Colleagues:</strong> ${renderInlineBold(s.team_feedback)}</div>
                <div><strong>Work-Life Balance:</strong> ${renderInlineBold(s.work_life_balance)}</div>
              </div>

              ${
                s.important_quotes?.length
                  ? `<div class="sum-block">
                      <div class="sum-sec-label">Key Employee Quotes</div>
                      <div class="quotes-stack">
                        ${s.important_quotes
                          .map(
                            (q) => `
                            <blockquote class="quote-item">
                              <span class="mono muted">[${escapeHtml(q.timestamp)}] ${escapeHtml(q.speaker)}</span>
                              <p>"${escapeHtml(q.quote)}"</p>
                            </blockquote>`
                          )
                          .join("")}
                      </div>
                    </div>`
                  : ""
              }

              <div class="sum-block">
                <div class="sum-sec-label">HR Review &amp; Approval</div>
                <div class="form-field" style="margin-bottom:10px">
                  <label for="hr-obs-input">HR Notes / Observations</label>
                  <textarea id="hr-obs-input" class="textarea" placeholder="Add review notes before approving...">${escapeHtml(report.hr_observations || "")}</textarea>
                </div>
                <div style="display:flex;gap:10px;justify-content:flex-end;flex-wrap:wrap">
                  <button type="button" class="btn" id="iv-save-notes">Save Notes</button>
                  <button type="button" class="btn btn-primary" id="iv-approve-btn" ${report.approval_status === "Approved" ? "disabled" : ""}>
                    ${report.approval_status === "Approved" ? "Approved" : "Approve Report"}
                  </button>
                </div>
              </div>
            </div>
          `;

          tabContainer.querySelector("#iv-save-notes")?.addEventListener("click", async () => {
            const notesVal = tabContainer.querySelector("#hr-obs-input").value.trim();
            try {
              await apiFetch(`/interviews/${encodeURIComponent(code)}/summary`, {
                method: "PUT",
                body: JSON.stringify({ hr_observations: notesVal }),
              });
              showToast("Review notes saved.", "success");
            } catch (err) {
              showToast(err.message, "error");
            }
          });

          tabContainer.querySelector("#iv-approve-btn")?.addEventListener("click", async () => {
            const notesVal = tabContainer.querySelector("#hr-obs-input").value.trim();
            try {
              await apiFetch(`/interviews/${encodeURIComponent(code)}/approve`, {
                method: "POST",
                body: JSON.stringify({ hr_observations: notesVal || undefined }),
              });
              showToast("Exit interview report approved.", "success");
              loadDetail(code);
            } catch (err) {
              showToast(err.message, "error");
            }
          });
        } else {
          if (!segs.length) {
            tabContainer.innerHTML = emptyState("No Transcription Available", `Current status: ${iv.status}.`, "message-square");
            renderIcons();
            return;
          }

          const speakers = Array.from(new Set(segs.map((x) => x.speaker_label)));
          const filteredSegs = segs.filter((seg) => {
            if (speakerFilter !== "ALL" && seg.speaker_label !== speakerFilter) return false;
            const txt = langMode === "translated" && seg.translated_text ? seg.translated_text : seg.display_text;
            if (transcriptSearch && !txt.toLowerCase().includes(transcriptSearch.toLowerCase())) return false;
            return true;
          });

          tabContainer.innerHTML = `
            <div class="tr-toolbar">
              <div class="toolbar-group">
                <input id="tr-search" class="input" style="min-width:200px" placeholder="Search transcript..." value="${escapeHtml(transcriptSearch)}" />
                <select id="tr-speaker" class="select">
                  <option value="ALL">All Speakers</option>
                  ${speakers.map((sp) => `<option value="${escapeHtml(sp)}" ${speakerFilter === sp ? "selected" : ""}>${escapeHtml(sp)}</option>`).join("")}
                </select>
              </div>
              ${
                hasTranslation
                  ? `<div class="seg-toggle">
                      <button type="button" class="seg-btn ${langMode === "translated" ? "active" : ""}" data-langmode="translated">English</button>
                      <button type="button" class="seg-btn ${langMode === "original" ? "active" : ""}" data-langmode="original">Original</button>
                    </div>`
                  : ""
              }
            </div>
            <div class="tr-segments">
              ${
                filteredSegs.length
                  ? filteredSegs
                      .map((seg) => {
                        const mainTxt =
                          langMode === "translated" && seg.translated_text ? seg.translated_text : seg.display_text;
                        const spCls = seg.speaker_label === "HR" ? "sp-hr" : "sp-emp";
                        return `
                          <div class="tr-row">
                            <div class="tr-row-top">
                              <button type="button" class="tr-time-btn mono" data-seek="${seg.start_time_sec}" title="Jump audio to ${formatSeconds(seg.start_time_sec)}">
                                ${formatSeconds(seg.start_time_sec)}
                              </button>
                              <span class="badge ${spCls === "sp-hr" ? "badge-info" : "badge-neutral"}">${escapeHtml(seg.speaker_label)}</span>
                              <span class="muted" style="font-size:11px;text-transform:uppercase">${escapeHtml(seg.original_language)}</span>
                            </div>
                            <div class="tr-row-text">${escapeHtml(mainTxt)}</div>
                          </div>`;
                      })
                      .join("")
                  : emptyState("No matching lines", "Try another search term or speaker filter.", "search")
              }
            </div>
          `;
          renderIcons();

          tabContainer.querySelector("#tr-search")?.addEventListener("input", (e) => {
            transcriptSearch = e.target.value;
            renderSubTab();
          });
          tabContainer.querySelector("#tr-speaker")?.addEventListener("change", (e) => {
            speakerFilter = e.target.value;
            renderSubTab();
          });
          tabContainer.querySelectorAll("[data-langmode]").forEach((btn) =>
            btn.addEventListener("click", () => {
              langMode = btn.dataset.langmode;
              renderSubTab();
            })
          );
          tabContainer.querySelectorAll("[data-seek]").forEach((btn) =>
            btn.addEventListener("click", () => {
              const player = detailBody.querySelector("#iv-audio-player");
              if (player && activeAudioUrl) {
                player.currentTime = Number(btn.dataset.seek) || 0;
                player.play().catch(() => {});
              } else {
                showToast("Audio stream is not loaded.", "error");
              }
            })
          );
        }
      }

      detailBody.querySelectorAll("[data-subtab]").forEach((btn) =>
        btn.addEventListener("click", () => {
          activeTab = btn.dataset.subtab;
          renderSubTab();
        })
      );

      renderSubTab();
    } catch (err) {
      detailBody.innerHTML = errorState(err.message);
      renderIcons();
    }
  }

  async function loadList() {
    listBody.innerHTML = loadingState("Loading interviews...");
    try {
      const params = new URLSearchParams({ page: "1", page_size: "50" });
      if (search.trim()) params.set("search", search.trim());
      if (statusFilter) params.set("status", statusFilter);
      const data = await apiFetch(`/interviews?${params.toString()}`);

      if (!data.items.length) {
        listBody.innerHTML = emptyState("No interviews found", "No submissions match your search criteria.", "inbox");
        renderIcons();
        return;
      }

      listBody.innerHTML = data.items
        .map(
          (item, idx) => `
          <button type="button" class="iv-list-item ${selectedCode === item.interview_code ? "active" : ""}" data-code="${escapeHtml(item.interview_code)}" style="--stagger:${Math.min(idx, 8)}">
            <div class="iv-item-top">
              <span class="mono" style="font-weight:600;color:var(--accent)">${escapeHtml(item.interview_code)}</span>
              ${statusBadge(item.status)}
            </div>
            <div class="iv-item-name">${escapeHtml(item.employee.name)} <span class="muted">(${escapeHtml(item.employee.code || "-")})</span></div>
            <div class="iv-item-sub">
              <span>${escapeHtml(item.employee.department || "General")} · ${escapeHtml(item.employee.designation || "Staff")}</span>
            </div>
            <div class="iv-item-foot">
              <span>${item.detected_language ? escapeHtml(item.detected_language.toUpperCase()) : "Pending"}</span>
              <span>${formatDateTime(item.created_at)}</span>
            </div>
          </button>`
        )
        .join("");

      listBody.querySelectorAll(".iv-list-item").forEach((btn) =>
        btn.addEventListener("click", () => loadDetail(btn.dataset.code))
      );

      if (!selectedCode && data.items[0]) {
        loadDetail(data.items[0].interview_code);
      } else if (selectedCode && data.items.some((i) => i.interview_code === selectedCode)) {
        loadDetail(selectedCode);
      }
    } catch (err) {
      listBody.innerHTML = errorState(err.message);
      renderIcons();
    }
  }

  let timer = null;
  searchInput.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      search = searchInput.value;
      loadList();
    }, 220);
  });
  statusSelect.addEventListener("change", () => {
    statusFilter = statusSelect.value;
    loadList();
  });

  await loadList();
}
