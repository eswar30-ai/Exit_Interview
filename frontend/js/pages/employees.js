/**
 * Employee & Resignation Management page (Module B).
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
import { escapeHtml, formatDate, statusBadge } from "../utils/format.js";

const STATUS_OPTIONS = [
  "Pending",
  "Scheduled",
  "Waiting",
  "In Progress",
  "Completed",
  "Cancelled",
  "Processing",
  "Processed",
  "Failed",
];

export async function renderEmployeesPage(container, { user, navigate, initialSearch = "", openAdd = false }) {
  const canEdit = ["admin", "hr"].includes(user.role?.name);
  const state = {
    search: initialSearch,
    departmentId: "",
    status: "",
    page: 1,
    pageSize: 10,
    departments: [],
  };

  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1>Employees &amp; Resignations</h1>
        <p>Maintain employee profiles, resignation timelines, and exit interview readiness.</p>
      </div>
      ${
        canEdit
          ? `<button type="button" class="btn btn-primary" id="emp-add-btn">
              <i data-lucide="user-plus" width="15" height="15"></i>
              <span>Add Employee / Resignation</span>
            </button>`
          : ""
      }
    </div>

    <div class="card">
      <div class="toolbar">
        <div class="toolbar-group" style="flex:1">
          <input id="emp-search" class="input" style="min-width:240px;flex:1;max-width:340px" placeholder="Search by name, ID, email, manager..." value="${escapeHtml(state.search)}" />
          <select id="emp-dept-filter" class="select">
            <option value="">All Departments</option>
          </select>
          <select id="emp-status-filter" class="select">
            <option value="">All Statuses</option>
            ${STATUS_OPTIONS.map((s) => `<option value="${s}">${s}</option>`).join("")}
          </select>
        </div>
        <button type="button" class="btn btn-sm" id="emp-reset-filters">Reset</button>
      </div>

      <div id="emp-table-region">${loadingState("Loading employees...")}</div>
    </div>
    <div id="emp-drawer-root"></div>
  `;
  renderIcons();

  const searchInput = container.querySelector("#emp-search");
  const deptSelect = container.querySelector("#emp-dept-filter");
  const statusSelect = container.querySelector("#emp-status-filter");
  const tableRegion = container.querySelector("#emp-table-region");
  const drawerRoot = container.querySelector("#emp-drawer-root");

  async function loadDepartments() {
    state.departments = await apiFetch("/departments");
    deptSelect.innerHTML = `<option value="">All Departments</option>${state.departments
      .map((d) => `<option value="${d.id}">${escapeHtml(d.name)}</option>`)
      .join("")}`;
  }

  async function loadEmployees() {
    tableRegion.innerHTML = loadingState("Fetching employee records...");
    const params = new URLSearchParams({
      page: String(state.page),
      page_size: String(state.pageSize),
    });
    if (state.search.trim()) params.set("search", state.search.trim());
    if (state.departmentId) params.set("department_id", state.departmentId);
    if (state.status) params.set("interview_status", state.status);

    try {
      const data = await apiFetch(`/employees?${params.toString()}`);
      if (!data.items.length) {
        tableRegion.innerHTML = emptyState(
          "No matching employees",
          "Try adjusting filters or register a new resigned employee.",
          "users"
        );
        renderIcons();
        return;
      }

      const totalPages = Math.max(1, Math.ceil(data.total / (data.page_size || state.pageSize)));
      tableRegion.innerHTML = `
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Employee ID</th>
                <th>Name &amp; Role</th>
                <th>Department</th>
                <th>Resignation</th>
                <th>Last Working Day</th>
                <th>Interview Status</th>
                <th style="text-align:right">Actions</th>
              </tr>
            </thead>
            <tbody>
              ${data.items
                .map(
                  (emp) => `
                  <tr data-emp-id="${emp.id}">
                    <td class="mono">${escapeHtml(emp.employee_code)}</td>
                    <td>
                      <div style="font-weight:500">${escapeHtml(emp.full_name)}</div>
                      <div class="muted" style="font-size:12px">${escapeHtml(emp.designation)} · ${escapeHtml(emp.email)}</div>
                    </td>
                    <td>${escapeHtml(emp.department?.name || "—")}</td>
                    <td>${formatDate(emp.resignation_date)}</td>
                    <td>${formatDate(emp.last_working_day)}</td>
                    <td>${statusBadge(emp.interview_status)}</td>
                    <td style="text-align:right;white-space:nowrap">
                      <button type="button" class="btn btn-sm" data-view="${emp.id}">View</button>
                      ${
                        canEdit
                          ? `<button type="button" class="btn btn-sm" data-edit="${emp.id}">Edit</button>
                             <button type="button" class="btn btn-sm btn-danger" data-delete="${emp.id}">Archive</button>`
                          : ""
                      }
                    </td>
                  </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
        <div class="pagination">
          <span>Showing ${(state.page - 1) * state.pageSize + 1}–${Math.min(state.page * state.pageSize, data.total)} of ${data.total}</span>
          <div class="toolbar-group">
            <button type="button" class="btn btn-sm" id="emp-prev" ${state.page <= 1 ? "disabled" : ""}>Previous</button>
            <span>Page ${state.page} of ${totalPages}</span>
            <button type="button" class="btn btn-sm" id="emp-next" ${state.page >= totalPages ? "disabled" : ""}>Next</button>
          </div>
        </div>
      `;

      tableRegion.querySelectorAll("[data-view]").forEach((btn) =>
        btn.addEventListener("click", () => openProfileDrawer(Number(btn.dataset.view)))
      );
      tableRegion.querySelectorAll("[data-edit]").forEach((btn) =>
        btn.addEventListener("click", () => {
          const item = data.items.find((e) => e.id === Number(btn.dataset.edit));
          if (item) openEmployeeFormModal(item);
        })
      );
      tableRegion.querySelectorAll("[data-delete]").forEach((btn) =>
        btn.addEventListener("click", () => handleDelete(Number(btn.dataset.delete), data.items))
      );
      tableRegion.querySelector("#emp-prev")?.addEventListener("click", () => {
        if (state.page > 1) {
          state.page -= 1;
          loadEmployees();
        }
      });
      tableRegion.querySelector("#emp-next")?.addEventListener("click", () => {
        if (state.page < totalPages) {
          state.page += 1;
          loadEmployees();
        }
      });
      renderIcons();
    } catch (err) {
      tableRegion.innerHTML = errorState(err.message);
      renderIcons();
    }
  }

  async function openProfileDrawer(employeeId) {
    try {
      const emp = await apiFetch(`/employees/${employeeId}`);
      drawerRoot.innerHTML = `
        <div class="drawer-backdrop" role="dialog" aria-modal="true" aria-label="Employee Profile">
          <div class="drawer-panel">
            <div class="modal-header">
              <div>
                <h2>${escapeHtml(emp.full_name)}</h2>
                <div class="mono muted">${escapeHtml(emp.employee_code)}</div>
              </div>
              <button type="button" class="icon-btn" id="drawer-close" aria-label="Close profile">
                <i data-lucide="x" width="16" height="16"></i>
              </button>
            </div>
            <div class="modal-body" style="flex:1">
              <div style="margin-bottom:16px">${statusBadge(emp.interview_status)}</div>
              <div class="detail-list">
                <div class="detail-label">Email</div><div>${escapeHtml(emp.email)}</div>
                <div class="detail-label">Phone</div><div>${escapeHtml(emp.phone || "—")}</div>
                <div class="detail-label">Department</div><div>${escapeHtml(emp.department?.name || "—")}</div>
                <div class="detail-label">Designation</div><div>${escapeHtml(emp.designation)}</div>
                <div class="detail-label">Manager</div><div>${escapeHtml(emp.reporting_manager || "—")}</div>
                <div class="detail-label">Date of Joining</div><div>${formatDate(emp.date_of_joining)}</div>
                <div class="detail-label">Resignation Date</div><div>${formatDate(emp.resignation_date)}</div>
                <div class="detail-label">Last Working Day</div><div>${formatDate(emp.last_working_day)}</div>
                <div class="detail-label">Reason</div><div>${escapeHtml(emp.resignation_reason || "Not provided")}</div>
              </div>
            </div>
            <div class="modal-footer">
              ${canEdit ? `<button type="button" class="btn" id="drawer-edit">Edit Details</button>` : ""}
              <button type="button" class="btn btn-primary" id="drawer-upload">Upload Interview Audio</button>
            </div>
          </div>
        </div>
      `;
      renderIcons();
      const close = () => {
        drawerRoot.innerHTML = "";
      };
      drawerRoot.querySelector("#drawer-close").addEventListener("click", close);
      drawerRoot.querySelector(".drawer-backdrop").addEventListener("click", (e) => {
        if (e.target === e.currentTarget) close();
      });
      drawerRoot.querySelector("#drawer-edit")?.addEventListener("click", () => {
        close();
        openEmployeeFormModal(emp);
      });
      drawerRoot.querySelector("#drawer-upload").addEventListener("click", () => {
        close();
        navigate("interviews", { employeeCode: emp.employee_code, openUpload: true });
      });
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function openEmployeeFormModal(existing = null) {
    const isEdit = Boolean(existing);
    openModal({
      title: isEdit ? `Edit Employee · ${existing.employee_code}` : "Add Employee & Resignation",
      bodyHtml: `
        <form id="emp-form" class="form-grid" novalidate>
          <div class="form-field">
            <label for="f-code">Employee ID *</label>
            <input id="f-code" name="employee_code" class="input" placeholder="EMP-1024" value="${escapeHtml(existing?.employee_code || "")}" required />
          </div>
          <div class="form-field">
            <label for="f-name">Employee Name *</label>
            <input id="f-name" name="full_name" class="input" placeholder="Priya Sharma" value="${escapeHtml(existing?.full_name || "")}" required />
          </div>
          <div class="form-field">
            <label for="f-email">Work Email *</label>
            <input id="f-email" name="email" type="email" class="input" placeholder="priya@company.com" value="${escapeHtml(existing?.email || "")}" required />
          </div>
          <div class="form-field">
            <label for="f-phone">Phone</label>
            <input id="f-phone" name="phone" class="input" placeholder="+91 9876543210" value="${escapeHtml(existing?.phone || "")}" />
          </div>
          <div class="form-field">
            <label for="f-dept">Department *</label>
            <select id="f-dept" name="department_id" class="select" required>
              ${state.departments
                .map(
                  (d) => `<option value="${d.id}" ${existing?.department_id === d.id ? "selected" : ""}>${escapeHtml(d.name)}</option>`
                )
                .join("")}
            </select>
          </div>
          <div class="form-field">
            <label for="f-desig">Designation *</label>
            <input id="f-desig" name="designation" class="input" placeholder="Senior Software Engineer" value="${escapeHtml(existing?.designation || "")}" required />
          </div>
          <div class="form-field">
            <label for="f-mgr">Reporting Manager</label>
            <input id="f-mgr" name="reporting_manager" class="input" placeholder="Anand Rao" value="${escapeHtml(existing?.reporting_manager || "")}" />
          </div>
          <div class="form-field">
            <label for="f-status">Interview Status</label>
            <select id="f-status" name="interview_status" class="select">
              ${STATUS_OPTIONS.map(
                (s) => `<option value="${s}" ${(existing?.interview_status || "Pending") === s ? "selected" : ""}>${s}</option>`
              ).join("")}
            </select>
          </div>
          <div class="form-field">
            <label for="f-doj">Date of Joining *</label>
            <input id="f-doj" name="date_of_joining" type="date" class="input" value="${escapeHtml(existing?.date_of_joining || "")}" required />
          </div>
          <div class="form-field">
            <label for="f-resig">Resignation Date</label>
            <input id="f-resig" name="resignation_date" type="date" class="input" value="${escapeHtml(existing?.resignation_date || "")}" />
          </div>
          <div class="form-field">
            <label for="f-lwd">Last Working Day</label>
            <input id="f-lwd" name="last_working_day" type="date" class="input" value="${escapeHtml(existing?.last_working_day || "")}" />
          </div>
          <div class="form-field full">
            <label for="f-reason">Resignation Reason</label>
            <textarea id="f-reason" name="resignation_reason" class="textarea" placeholder="Career growth, relocation, compensation...">${escapeHtml(existing?.resignation_reason || "")}</textarea>
          </div>
          <div id="emp-form-error" class="form-error full" hidden></div>
        </form>
      `,
      footerHtml: `
        <button type="button" class="btn" data-close-modal>Cancel</button>
        <button type="button" class="btn btn-primary" id="emp-save-btn">${isEdit ? "Save Changes" : "Save Employee"}</button>
      `,
      onMount: (root, close) => {
        const form = root.querySelector("#emp-form");
        const errBox = root.querySelector("#emp-form-error");
        const saveBtn = root.querySelector("#emp-save-btn");

        saveBtn.addEventListener("click", async () => {
          errBox.hidden = true;
          const payload = {
            employee_code: form.employee_code.value.trim(),
            full_name: form.full_name.value.trim(),
            email: form.email.value.trim(),
            phone: form.phone.value.trim() || null,
            department_id: Number(form.department_id.value),
            designation: form.designation.value.trim(),
            reporting_manager: form.reporting_manager.value.trim() || null,
            date_of_joining: form.date_of_joining.value || null,
            resignation_date: form.resignation_date.value || null,
            last_working_day: form.last_working_day.value || null,
            resignation_reason: form.resignation_reason.value.trim() || null,
            interview_status: form.interview_status.value,
          };

          if (!payload.employee_code || !payload.full_name || !payload.email || !payload.designation || !payload.date_of_joining) {
            errBox.textContent = "Please fill in all required fields marked with *.";
            errBox.hidden = false;
            return;
          }

          saveBtn.disabled = true;
          try {
            if (isEdit) {
              await apiFetch(`/employees/${existing.id}`, {
                method: "PUT",
                body: JSON.stringify(payload),
              });
              showToast("Employee details updated.", "success");
            } else {
              await apiFetch("/employees", {
                method: "POST",
                body: JSON.stringify(payload),
              });
              showToast("Employee registered successfully.", "success");
            }
            close();
            await loadEmployees();
          } catch (err) {
            errBox.textContent = err.message;
            errBox.hidden = false;
          } finally {
            saveBtn.disabled = false;
          }
        });
      },
    });
  }

  async function handleDelete(employeeId, items) {
    const emp = items.find((e) => e.id === employeeId);
    const ok = await confirmDialog({
      title: "Archive Employee Record",
      message: `Archive ${emp ? emp.full_name : "this employee"}? Historical audit records are preserved.`,
      confirmLabel: "Archive",
      danger: true,
    });
    if (!ok) return;
    try {
      await apiFetch(`/employees/${employeeId}`, { method: "DELETE" });
      showToast("Employee archived.", "success");
      await loadEmployees();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  let searchTimer = null;
  searchInput.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.search = searchInput.value;
      state.page = 1;
      loadEmployees();
    }, 250);
  });
  deptSelect.addEventListener("change", () => {
    state.departmentId = deptSelect.value;
    state.page = 1;
    loadEmployees();
  });
  statusSelect.addEventListener("change", () => {
    state.status = statusSelect.value;
    state.page = 1;
    loadEmployees();
  });
  container.querySelector("#emp-reset-filters").addEventListener("click", () => {
    state.search = "";
    state.departmentId = "";
    state.status = "";
    state.page = 1;
    searchInput.value = "";
    deptSelect.value = "";
    statusSelect.value = "";
    loadEmployees();
  });
  container.querySelector("#emp-add-btn")?.addEventListener("click", () => openEmployeeFormModal(null));

  await loadDepartments();
  await loadEmployees();
  if (openAdd && canEdit) {
    openEmployeeFormModal(null);
  }
}
