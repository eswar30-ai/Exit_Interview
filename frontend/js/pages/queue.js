/**
 * Audio Processing Queue tab: shows queued and actively processing submissions
 * cleanly without exposing internal task IDs, raw tokens, or hardware diagnostics.
 */

import { apiFetch } from "../services/api.js";
import { emptyState, errorState, loadingState, renderIcons } from "../components/ui.js";
import { escapeHtml, formatDateTime, statusBadge } from "../utils/format.js";

export async function renderQueuePage(container, { navigate } = {}) {
  let timerId = null;

  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1>Processing Queue</h1>
        <p>Track audio files currently being analyzed or waiting in line.</p>
      </div>
      <div class="toolbar-group">
        <button type="button" class="btn" id="q-refresh-btn">
          <i data-lucide="refresh-cw" width="15" height="15"></i>
          <span>Refresh</span>
        </button>
      </div>
    </div>

    <div class="kpi-grid kpi-grid-3" id="q-kpis"></div>
    <div class="card anim-rise">
      <div class="card-header">
        <div>
          <h2 class="card-title">Active &amp; Waiting Audio Queue</h2>
          <div class="card-subtitle">Submissions are processed in order of arrival</div>
        </div>
      </div>
      <div id="q-body">${loadingState("Loading queue status...")}</div>
    </div>
  `;
  renderIcons();

  const kpiWrap = container.querySelector("#q-kpis");
  const body = container.querySelector("#q-body");

  async function loadQueue() {
    if (!document.body.contains(body)) {
      if (timerId) clearInterval(timerId);
      return;
    }
    try {
      const data = await apiFetch("/interviews/queue");
      kpiWrap.innerHTML = `
        <div class="card kpi-card anim-rise" style="--stagger:0">
          <div class="kpi-label">Currently Processing</div>
          <div class="kpi-value" style="color:var(--accent)">${data.active_count}</div>
          <div class="kpi-foot">Active interview analysis</div>
        </div>
        <div class="card kpi-card anim-rise" style="--stagger:1">
          <div class="kpi-label">Waiting in Queue</div>
          <div class="kpi-value" style="color:var(--warning)">${data.waiting_count}</div>
          <div class="kpi-foot">Scheduled next in order</div>
        </div>
        <div class="card kpi-card anim-rise" style="--stagger:2">
          <div class="kpi-label">Attention Needed</div>
          <div class="kpi-value" style="color:${data.failed_count > 0 ? "var(--danger)" : "var(--text-primary)"}">${data.failed_count}</div>
          <div class="kpi-foot">Failed items requiring review</div>
        </div>
      `;

      if (!data.items.length) {
        body.innerHTML = emptyState(
          "No audio files in queue",
          "All submitted exit interview recordings have finished processing.",
          "check-circle-2"
        );
        renderIcons();
        return;
      }

      body.innerHTML = `
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Position</th>
                <th>Interview ID</th>
                <th>Employee</th>
                <th>Department</th>
                <th>Language</th>
                <th>Audio</th>
                <th>Submitted At</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              ${data.items
                .map((item) => {
                  const posLabel =
                    item.status === "Processing"
                      ? `<span class="badge badge-info">In Progress</span>`
                      : item.status === "Failed"
                      ? `<span class="badge badge-danger">—</span>`
                      : `<span class="mono">#${item.queue_position}</span>`;
                  return `
                    <tr class="clickable-row" data-open-iv="${escapeHtml(item.interview_code)}">
                      <td>${posLabel}</td>
                      <td class="mono" style="color:var(--accent);font-weight:600">${escapeHtml(item.interview_code)}</td>
                      <td>
                        <div style="font-weight:600">${escapeHtml(item.employee_name)}</div>
                        <div class="muted" style="font-size:12px">${escapeHtml(item.employee_code)} · ${escapeHtml(item.designation)}</div>
                      </td>
                      <td>${escapeHtml(item.department)}</td>
                      <td>${escapeHtml((item.detected_language || item.preferred_language || "Auto").toUpperCase())}</td>
                      <td>${item.has_audio ? "Available" : "Missing"}</td>
                      <td>${formatDateTime(item.submitted_at)}</td>
                      <td>${statusBadge(item.status)}</td>
                    </tr>`;
                })
                .join("")}
            </tbody>
          </table>
        </div>
      `;

      body.querySelectorAll("[data-open-iv]").forEach((row) =>
        row.addEventListener("click", () => {
          if (navigate) navigate("interviews", { selectedCode: row.dataset.openIv });
        })
      );
    } catch (err) {
      body.innerHTML = errorState(err.message);
      renderIcons();
    }
  }

  container.querySelector("#q-refresh-btn")?.addEventListener("click", loadQueue);
  await loadQueue();
  timerId = setInterval(loadQueue, 10000);
}
