/**
 * Role-scoped SPA shell:
 * - HR Manager (`hr`): Executive Dashboard ONLY (no sidebar, no search bar, no web audio upload).
 * - System Administrator (`admin`): Dashboard, HR User Access, Settings, and Audit Logs.
 * - Includes Change Password modal for all authenticated users.
 */

import { apiFetch, getStoredToken, setStoredToken, setUnauthorizedHandler } from "./services/api.js";
import { openModal, renderIcons, showToast } from "./components/ui.js";
import { escapeHtml } from "./utils/format.js";
import { renderLoginPage } from "./pages/login.js";
import { renderDashboardPage } from "./pages/dashboard.js";
import {
  renderAuditLogsPage,
  renderSettingsPage,
  renderUsersPage,
} from "./pages/admin.js";

const ADMIN_NAV_ITEMS = [
  { id: "dashboard", label: "Dashboard", icon: "layout-dashboard", section: "Analytics" },
  { id: "users", label: "HR User Access", icon: "user-cog", section: "Administration" },
  { id: "settings", label: "Settings", icon: "sliders-horizontal", section: "Administration" },
  { id: "audit", label: "Audit Logs", icon: "shield", section: "Administration" },
];

const appState = {
  user: null,
  route: "dashboard",
  routeParams: {},
  shellEntered: false,
};

const rootEl = document.getElementById("app-root");

function initials(name) {
  return (name || "HR")
    .split(/\s+/)
    .slice(0, 2)
    .map((p) => p[0]?.toUpperCase() || "")
    .join("");
}

function isSystemAdmin(user) {
  return user?.role?.name === "admin";
}

function navigate(route, params = {}) {
  if (!isSystemAdmin(appState.user)) {
    appState.route = "dashboard";
  } else {
    appState.route = ADMIN_NAV_ITEMS.some((n) => n.id === route) ? route : "dashboard";
  }
  appState.routeParams = params;
  renderShell();
}

function openChangePasswordModal() {
  openModal({
    title: "Change Password",
    narrow: true,
    bodyHtml: `
      <form id="pw-change-form" class="form-grid" style="grid-template-columns:1fr" novalidate>
        <div class="form-field">
          <label for="pw-cur">Current Password *</label>
          <input id="pw-cur" name="current_password" type="password" class="input" autocomplete="current-password" required />
        </div>
        <div class="form-field">
          <label for="pw-new">New Password (min 8 characters) *</label>
          <input id="pw-new" name="new_password" type="password" class="input" autocomplete="new-password" required />
        </div>
        <div class="form-field">
          <label for="pw-conf">Confirm New Password *</label>
          <input id="pw-conf" name="confirm_password" type="password" class="input" autocomplete="new-password" required />
        </div>
        <div id="pw-err" class="form-error" hidden></div>
      </form>
    `,
    footerHtml: `
      <button type="button" class="btn" data-close-modal>Cancel</button>
      <button type="button" class="btn btn-primary" id="pw-submit">Update Password</button>
    `,
    onMount: (root, close) => {
      const form = root.querySelector("#pw-change-form");
      const errBox = root.querySelector("#pw-err");
      const btn = root.querySelector("#pw-submit");
      btn.addEventListener("click", async () => {
        errBox.hidden = true;
        const current_password = form.current_password.value;
        const new_password = form.new_password.value;
        const confirm_password = form.confirm_password.value;
        if (!current_password || !new_password) {
          errBox.textContent = "Please fill in all password fields.";
          errBox.hidden = false;
          return;
        }
        if (new_password.length < 8) {
          errBox.textContent = "New password must be at least 8 characters.";
          errBox.hidden = false;
          return;
        }
        if (new_password !== confirm_password) {
          errBox.textContent = "New password and confirmation do not match.";
          errBox.hidden = false;
          return;
        }
        btn.disabled = true;
        try {
          await apiFetch("/auth/change-password", {
            method: "POST",
            body: JSON.stringify({ current_password, new_password }),
          });
          showToast("Password updated successfully.", "success");
          close();
        } catch (err) {
          errBox.textContent = err.message || "Unable to update password.";
          errBox.hidden = false;
        } finally {
          btn.disabled = false;
        }
      });
    },
  });
}

async function handleLogout() {
  try {
    await apiFetch("/auth/logout", { method: "POST" });
  } catch {
    // Ignore logout network error when clearing client session
  }
  setStoredToken(null);
  appState.user = null;
  appState.shellEntered = false;
  renderAuthOrApp();
}

function renderShell() {
  const user = appState.user;
  if (!user) {
    appState.shellEntered = false;
    renderLoginPage(rootEl, (loggedInUser) => {
      appState.user = loggedInUser;
      appState.route = "dashboard";
      appState.shellEntered = false;
      renderShell();
    });
    return;
  }

  const adminMode = isSystemAdmin(user);
  if (!adminMode) {
    appState.route = "dashboard";
  }
  const animateShell = !appState.shellEntered;
  appState.shellEntered = true;

  let sidebarHtml = "";
  if (adminMode) {
    const sections = ["Analytics", "Administration"];
    const navHtml = sections
      .map((sec) => {
        const items = ADMIN_NAV_ITEMS.filter((i) => i.section === sec);
        return `
          <div class="nav-section-label">${sec}</div>
          ${items
            .map(
              (item) => `
              <button type="button" class="nav-item ${appState.route === item.id ? "active" : ""}" data-route="${item.id}">
                <span class="nav-item-left">
                  <i data-lucide="${item.icon}" width="16" height="16"></i>
                  <span>${escapeHtml(item.label)}</span>
                </span>
              </button>`
            )
            .join("")}
        `;
      })
      .join("");

    sidebarHtml = `
      <div class="sidebar-backdrop" id="sidebar-backdrop"></div>
      <aside class="sidebar" id="sidebar">
        <div class="sidebar-header">
          <img src="/assets/logo.svg" alt="Logo" />
          <div>
            <div class="sidebar-title">ExitPulse HR</div>
            <div class="sidebar-subtitle">System Administration</div>
          </div>
        </div>
        <nav class="sidebar-nav" aria-label="Main navigation">${navHtml}</nav>
        <div class="sidebar-footer">
          <div style="font-weight:600;color:var(--text-secondary)">Private On-Premise Server</div>
          <div>Local AI processing enabled</div>
        </div>
      </aside>
    `;
  }

  rootEl.innerHTML = `
    <div class="app-shell ${animateShell ? "shell-enter" : ""}">
      ${sidebarHtml}

      <div class="main-area ${adminMode ? "" : "no-sidebar"}">
        <header class="topbar">
          <div class="topbar-left">
            ${
              adminMode
                ? `<button type="button" class="icon-btn mobile-menu-btn" id="mobile-menu-btn" aria-label="Toggle navigation">
                    <i data-lucide="menu" width="17" height="17"></i>
                  </button>`
                : ""
            }
            <div class="topbar-brand">
              ${!adminMode ? `<img src="/assets/logo.svg" alt="ExitPulse HR" />` : ""}
              <div>
                <div class="topbar-brand-title">${adminMode ? "ExitPulse HR · Admin" : "ExitPulse HR"}</div>
                <div class="topbar-brand-sub">${adminMode ? "System Administrator" : "Exit Interview Insights"}</div>
              </div>
            </div>
          </div>

          <div class="topbar-right">
            <button type="button" class="profile-btn" id="profile-btn" aria-expanded="false">
              <span class="avatar">${escapeHtml(initials(user.full_name))}</span>
              <span class="profile-meta">
                <div class="profile-name">${escapeHtml(user.full_name)}</div>
                <div class="profile-role">${adminMode ? "System Admin" : "HR Manager"}</div>
              </span>
              <i data-lucide="chevron-down" width="14" height="14"></i>
            </button>
            <div id="topbar-popover" class="popover" hidden></div>
          </div>
        </header>

        <main class="page-content" id="page-content"></main>
      </div>
    </div>
  `;

  renderIcons();

  if (adminMode) {
    const sidebar = rootEl.querySelector("#sidebar");
    const sidebarBackdrop = rootEl.querySelector("#sidebar-backdrop");
    const closeDrawer = () => {
      sidebar?.classList.remove("open");
      sidebarBackdrop?.classList.remove("open");
    };
    rootEl.querySelector("#mobile-menu-btn")?.addEventListener("click", () => {
      sidebar?.classList.toggle("open");
      sidebarBackdrop?.classList.toggle("open");
    });
    sidebarBackdrop?.addEventListener("click", closeDrawer);

    rootEl.querySelectorAll("[data-route]").forEach((btn) =>
      btn.addEventListener("click", () => {
        closeDrawer();
        navigate(btn.dataset.route);
      })
    );
  }

  const popover = rootEl.querySelector("#topbar-popover");
  rootEl.querySelector("#profile-btn").addEventListener("click", (e) => {
    e.stopPropagation();
    const isSame = popover.dataset.mode === "profile" && !popover.hidden;
    if (isSame) {
      popover.hidden = true;
      return;
    }
    popover.dataset.mode = "profile";
    popover.innerHTML = `
      <div class="popover-header">
        <div style="font-weight:600;font-size:13px">${escapeHtml(user.full_name)}</div>
        <div class="muted" style="font-size:12px">${escapeHtml(user.email)}</div>
      </div>
      <button type="button" class="popover-item" id="pop-change-pw">
        <i data-lucide="key-round" width="15" height="15"></i>
        <span>Change Password</span>
      </button>
      ${
        adminMode
          ? `<button type="button" class="popover-item" id="pop-settings">
              <i data-lucide="sliders-horizontal" width="15" height="15"></i>
              <span>Platform Settings</span>
            </button>`
          : ""
      }
      <button type="button" class="popover-item" id="pop-logout" style="color:var(--danger)">
        <i data-lucide="log-out" width="15" height="15"></i>
        <span>Sign out</span>
      </button>
    `;
    popover.hidden = false;
    renderIcons();
    popover.querySelector("#pop-change-pw").addEventListener("click", () => {
      popover.hidden = true;
      openChangePasswordModal();
    });
    popover.querySelector("#pop-settings")?.addEventListener("click", () => {
      popover.hidden = true;
      navigate("settings");
    });
    popover.querySelector("#pop-logout").addEventListener("click", handleLogout);
  });

  renderCurrentPage();
}

function renderCurrentPage() {
  const target = rootEl.querySelector("#page-content");
  const ctx = { user: appState.user, navigate };

  if (!isSystemAdmin(appState.user)) {
    renderDashboardPage(target, ctx);
    return;
  }

  switch (appState.route) {
    case "dashboard":
      renderDashboardPage(target, ctx);
      break;
    case "users":
      renderUsersPage(target, ctx);
      break;
    case "settings":
      renderSettingsPage(target, ctx);
      break;
    case "audit":
      renderAuditLogsPage(target);
      break;
    default:
      renderDashboardPage(target, ctx);
  }
}

async function renderAuthOrApp() {
  const token = getStoredToken();
  if (!token) {
    appState.user = null;
    renderShell();
    return;
  }
  try {
    appState.user = await apiFetch("/auth/me");
    renderShell();
  } catch {
    setStoredToken(null);
    appState.user = null;
    renderShell();
  }
}

setUnauthorizedHandler(() => {
  setStoredToken(null);
  appState.user = null;
  appState.shellEntered = false;
  showToast("Session expired. Please sign in again.", "error");
  renderShell();
});

document.addEventListener("click", (e) => {
  const popover = document.getElementById("topbar-popover");
  if (popover && !popover.hidden && !popover.contains(e.target)) {
    popover.hidden = true;
  }
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    const modalRoot = document.getElementById("modal-root");
    if (modalRoot?.innerHTML) modalRoot.innerHTML = "";
  }
});

renderAuthOrApp();
