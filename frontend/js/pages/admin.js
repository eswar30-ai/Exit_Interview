/**
 * Admin pages: User Management, Platform Settings, and Audit Logs.
 */

import { apiFetch } from "../services/api.js";
import { emptyState, errorState, loadingState, openModal, renderIcons, showToast } from "../components/ui.js";
import { escapeHtml, formatDateTime, statusBadge } from "../utils/format.js";

export async function renderUsersPage(container, { user }) {
  const isAdmin = user.role?.name === "admin";
  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1>HR Manager Access</h1>
        <p>Manage who can sign in as an HR Manager to view the dashboard.</p>
      </div>
      ${
        isAdmin
          ? `<button type="button" class="btn btn-primary" id="usr-add-btn">
              <i data-lucide="user-plus" width="15" height="15"></i>
              <span>Grant HR Access</span>
            </button>`
          : ""
      }
    </div>
    <div class="card anim-rise" id="usr-body">${loadingState("Loading users...")}</div>
  `;
  renderIcons();

  const body = container.querySelector("#usr-body");

  async function load() {
    try {
      const users = await apiFetch("/users");
      body.innerHTML = `
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>Email</th>
                <th>Role</th>
                <th>Status</th>
                <th>Last Login</th>
                ${isAdmin ? '<th style="text-align:right">Actions</th>' : ""}
              </tr>
            </thead>
            <tbody>
              ${users
                .map(
                  (u) => `
                  <tr>
                    <td style="font-weight:500">${escapeHtml(u.full_name)}</td>
                    <td>${escapeHtml(u.email)}</td>
                    <td><span class="badge badge-info">${escapeHtml(u.role?.name)}</span></td>
                    <td>${statusBadge(u.is_active ? "Completed" : "Cancelled").replace("Completed", "Active").replace("Cancelled", "Inactive")}</td>
                    <td>${formatDateTime(u.last_login_at)}</td>
                    ${
                      isAdmin
                        ? `<td style="text-align:right">
                            ${
                              u.role?.name === "admin"
                                ? `<span class="badge badge-neutral">Primary Admin</span>`
                                : `<button type="button" class="btn btn-sm" data-toggle="${u.id}" data-active="${u.is_active}">
                                    ${u.is_active ? "Revoke Access" : "Grant Access"}
                                  </button>`
                            }
                          </td>`
                        : ""
                    }
                  </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      `;
      body.querySelectorAll("[data-toggle]").forEach((btn) =>
        btn.addEventListener("click", async () => {
          const targetId = Number(btn.dataset.toggle);
          const nextActive = btn.dataset.active !== "true";
          try {
            await apiFetch(`/users/${targetId}`, {
              method: "PUT",
              body: JSON.stringify({ is_active: nextActive }),
            });
            showToast("User status updated.", "success");
            load();
          } catch (err) {
            showToast(err.message, "error");
          }
        })
      );
    } catch (err) {
      body.innerHTML = errorState(err.message);
      renderIcons();
    }
  }

  container.querySelector("#usr-add-btn")?.addEventListener("click", () => {
    openModal({
      title: "Grant HR Manager Access",
      narrow: true,
      bodyHtml: `
        <form id="usr-form" class="form-grid" style="grid-template-columns:1fr" novalidate>
          <div class="form-field">
            <label for="u-name">Full Name *</label>
            <input id="u-name" name="full_name" class="input" required />
          </div>
          <div class="form-field">
            <label for="u-email">Work Email *</label>
            <input id="u-email" name="email" type="email" class="input" required />
          </div>
          <div class="form-field">
            <label>Assigned Role</label>
            <input class="input" value="HR Manager (Dashboard Access Only)" disabled />
            <input type="hidden" name="role_name" value="hr" />
          </div>
          <div class="form-field">
            <label for="u-pass">Temporary Password (min 8 chars) *</label>
            <input id="u-pass" name="password" type="password" class="input" required />
          </div>
          <div id="usr-err" class="form-error" hidden></div>
        </form>
      `,
      footerHtml: `
        <button type="button" class="btn" data-close-modal>Cancel</button>
        <button type="button" class="btn btn-primary" id="usr-save">Create HR User</button>
      `,
      onMount: (root, close) => {
        const form = root.querySelector("#usr-form");
        const errBox = root.querySelector("#usr-err");
        root.querySelector("#usr-save").addEventListener("click", async () => {
          errBox.hidden = true;
          try {
            await apiFetch("/users", {
              method: "POST",
              body: JSON.stringify({
                full_name: form.full_name.value.trim(),
                email: form.email.value.trim(),
                role_name: form.role_name.value,
                password: form.password.value,
              }),
            });
            showToast("User created.", "success");
            close();
            load();
          } catch (err) {
            errBox.textContent = err.message;
            errBox.hidden = false;
          }
        });
      },
    });
  });

  await load();
}

export async function renderSettingsPage(container, { user }) {
  const isAdmin = user.role?.name === "admin";
  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1>Platform Settings</h1>
        <p>Local AI runtime, audio-only recording enforcement, and retention policies.</p>
      </div>
    </div>
    <div class="card"><div class="card-body" id="set-body">${loadingState("Loading settings...")}</div></div>
  `;
  renderIcons();

  const body = container.querySelector("#set-body");
  try {
    const s = await apiFetch("/settings");
    body.innerHTML = `
      <form id="set-form" class="form-grid" novalidate>
        <div class="form-field">
          <label for="s-company">Company / Organization Name</label>
          <input id="s-company" name="company_name" class="input" value="${escapeHtml(s.company_name)}" ${!isAdmin ? "disabled" : ""} />
        </div>
        <div class="form-field">
          <label for="s-stt">Primary Speech-to-Text Engine</label>
          <select id="s-stt" name="stt_provider" class="select" ${!isAdmin ? "disabled" : ""}>
            <option value="faster_whisper" ${s.stt_provider === "faster_whisper" ? "selected" : ""}>FasterWhisper (local)</option>
            <option value="indic_conformer" ${s.stt_provider === "indic_conformer" ? "selected" : ""}>AI4Bharat IndicConformer</option>
            <option value="sravaani" ${s.stt_provider === "sravaani" ? "selected" : ""}>SraVaani</option>
          </select>
        </div>
        <div class="form-field">
          <label for="s-ret">Recording Retention (Days)</label>
          <input id="s-ret" name="recording_retention_days" type="number" min="7" max="3650" class="input" value="${s.recording_retention_days}" ${!isAdmin ? "disabled" : ""} />
        </div>
        <div class="form-field">
          <label>Max Audio Upload Size</label>
          <input class="input" value="${s.max_audio_upload_mb} MB" disabled />
        </div>
        <div class="form-field full">
          <label>System Diagnostics (Administrator Only)</label>
          <input class="input" value="Timezone: ${escapeHtml(s.app_timezone || "Asia/Kolkata")} · Summarization: ${escapeHtml(s.ollama_model)} · Translation: ${escapeHtml(s.indictrans2_model)} · Queue: ${s.gpu_serial_queue ? "Serialized" : "Standard"}" disabled />
        </div>
        <div class="form-field">
          <label>HR Assistant Primary Key (${escapeHtml(s.groq_model_1 || "Primary")})</label>
          <input class="input" value="${s.groq_primary_configured ? "Configured" : "Not Configured"}" disabled />
        </div>
        <div class="form-field">
          <label>HR Assistant Fallback Key (${escapeHtml(s.groq_model_2 || "Fallback")})</label>
          <input class="input" value="${s.groq_fallback_configured ? "Configured" : "Not Configured"}" disabled />
        </div>
        <div class="form-field full">
          <label style="display:flex;align-items:center;gap:8px;cursor:pointer">
            <input type="checkbox" name="translation_enabled" ${s.translation_enabled ? "checked" : ""} ${!isAdmin ? "disabled" : ""} />
            <span>Enable optional English translation via local IndicTrans2</span>
          </label>
        </div>
        ${
          isAdmin
            ? `<div class="form-field full" style="flex-direction:row;justify-content:flex-end">
                <button type="submit" class="btn btn-primary">Save Settings</button>
              </div>`
            : ""
        }
      </form>
    `;

    body.querySelector("#set-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!isAdmin) return;
      const form = e.currentTarget;
      try {
        await apiFetch("/settings", {
          method: "PUT",
          body: JSON.stringify({
            company_name: form.company_name.value.trim(),
            stt_provider: form.stt_provider.value,
            recording_retention_days: Number(form.recording_retention_days.value),
            translation_enabled: form.translation_enabled.checked,
          }),
        });
        showToast("Platform settings saved.", "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  } catch (err) {
    body.innerHTML = errorState(err.message);
    renderIcons();
  }
}

export async function renderAuditLogsPage(container) {
  let page = 1;
  let search = "";

  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1>Audit Logs</h1>
        <p>Immutable security trail of logins, employee changes, and administrative actions.</p>
      </div>
    </div>
    <div class="card">
      <div class="toolbar">
        <input id="aud-search" class="input" style="min-width:260px" placeholder="Filter by actor email, action, or resource..." />
      </div>
      <div id="aud-body">${loadingState("Loading audit logs...")}</div>
    </div>
  `;

  const body = container.querySelector("#aud-body");
  const input = container.querySelector("#aud-search");

  async function load() {
    try {
      const q = search.trim() ? `&search=${encodeURIComponent(search.trim())}` : "";
      const data = await apiFetch(`/audit-logs?page=${page}&page_size=20${q}`);
      if (!data.items.length) {
        body.innerHTML = emptyState("No audit events found", "Recorded actions will appear here.", "shield");
        renderIcons();
        return;
      }
      body.innerHTML = `
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Timestamp</th>
                <th>Actor</th>
                <th>Action</th>
                <th>Resource</th>
                <th>IP Address</th>
              </tr>
            </thead>
            <tbody>
              ${data.items
                .map(
                  (log) => `
                  <tr>
                    <td>${formatDateTime(log.created_at)}</td>
                    <td>${escapeHtml(log.actor_email || "System")}</td>
                    <td class="mono">${escapeHtml(log.action)}</td>
                    <td>${escapeHtml(log.resource_type)}${log.resource_id ? ` #${escapeHtml(log.resource_id)}` : ""}</td>
                    <td class="mono muted">${escapeHtml(log.ip_address || "—")}</td>
                  </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
        <div class="pagination">
          <span>Total events: ${data.total}</span>
          <div class="toolbar-group">
            <button type="button" class="btn btn-sm" id="aud-prev" ${page <= 1 ? "disabled" : ""}>Previous</button>
            <button type="button" class="btn btn-sm" id="aud-next" ${page * 20 >= data.total ? "disabled" : ""}>Next</button>
          </div>
        </div>
      `;
      body.querySelector("#aud-prev")?.addEventListener("click", () => {
        page -= 1;
        load();
      });
      body.querySelector("#aud-next")?.addEventListener("click", () => {
        page += 1;
        load();
      });
    } catch (err) {
      body.innerHTML = errorState(err.message);
      renderIcons();
    }
  }

  let timer = null;
  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      search = input.value;
      page = 1;
      load();
    }, 250);
  });

  await load();
}

export function renderUpcomingModulePage(container, { title, description, phase, icon }) {
  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1>${escapeHtml(title)}</h1>
        <p>${escapeHtml(description)}</p>
      </div>
      <span class="badge badge-info">Scheduled for ${escapeHtml(phase)}</span>
    </div>
    <div class="card">
      ${emptyState(
        `${title} is queued for ${phase}`,
        "Database tables and security foundations are already migrated and ready for this module.",
        icon
      )}
    </div>
  `;
  renderIcons();
}
