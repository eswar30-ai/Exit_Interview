/**
 * ExitPulse HR Application Shell:
 * - Clean sidebar matching reference design: Dashboard, Exit Interviews, Queue (plus Admin pages for sole admin)
 * - Global search bar, Queue/Review Notification bell, Profile popover with Change Password
 * - Strictly removes technical runtime/model/token strings from HR views
 * - Mounts animated Groq-powered ExitPulse Assistant widget
 */

import { apiFetch, getStoredToken, setStoredToken, setUnauthorizedHandler } from "./services/api.js";
import { mountChatbot, unmountChatbot } from "./components/chatbot.js";
import { openModal, renderIcons, showToast } from "./components/ui.js";
import { escapeHtml, formatDateTime, statusBadge } from "./utils/format.js";
import { renderLoginPage } from "./pages/login.js";
import { renderDashboardPage } from "./pages/dashboard.js";
import { renderInterviewsPage } from "./pages/interviews.js";
import { renderQueuePage } from "./pages/queue.js";
import {
  renderAuditLogsPage,
  renderSettingsPage,
  renderUsersPage,
} from "./pages/admin.js";

const HR_NAV_ITEMS = [
  { id: "dashboard", label: "Dashboard", icon: "layout-dashboard", section: "Workspace" },
  { id: "interviews", label: "Exit Interviews", icon: "message-square-text", section: "Workspace" },
  { id: "queue", label: "Queue", icon: "clock", section: "Workspace" },
];

const ADMIN_EXTRA_ITEMS = [
  { id: "users", label: "HR User Access", icon: "user-cog", section: "Administration" },
  { id: "settings", label: "Settings", icon: "sliders-horizontal", section: "Administration" },
  { id: "audit", label: "Audit Logs", icon: "shield", section: "Administration" },
];

const PAGE_HEADERS = {
  dashboard: {
    title: "Exit Interview Intelligence",
    subtitle: "Analyze exit interviews, uncover trends, and drive retention actions",
  },
  interviews: {
    title: "Exit Interviews",
    subtitle: "Browse interview records, listen to audio, and review transcripts and summaries",
  },
  queue: {
    title: "Processing Queue",
    subtitle: "Monitor audio files currently analyzing or waiting in sequence",
  },
  users: {
    title: "HR User Access",
    subtitle: "Manage authorized HR Manager access",
  },
  settings: {
    title: "Platform Settings",
    subtitle: "Administrator runtime, retention, and assistant configuration",
  },
  audit: {
    title: "Audit Logs",
    subtitle: "Security and activity trail",
  },
};

const appState = {
  user: null,
  route: "dashboard",
  routeParams: {},
  shellEntered: false,
  globalSearch: "",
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

function allowedNavItems(user) {
  return isSystemAdmin(user) ? [...HR_NAV_ITEMS, ...ADMIN_EXTRA_ITEMS] : HR_NAV_ITEMS;
}

function navigate(route, params = {}) {
  const items = allowedNavItems(appState.user);
  appState.route = items.some((n) => n.id === route) ? route : "dashboard";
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
  unmountChatbot();
  setStoredToken(null);
  appState.user = null;
  appState.shellEntered = false;
  renderAuthOrApp();
}

function renderShell() {
  const user = appState.user;
  if (!user) {
    unmountChatbot();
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
  const navItems = allowedNavItems(user);
  if (!navItems.some((n) => n.id === appState.route)) {
    appState.route = "dashboard";
  }

  const animateShell = !appState.shellEntered;
  appState.shellEntered = true;
  const hdr = PAGE_HEADERS[appState.route] || PAGE_HEADERS.dashboard;
  const sections = adminMode ? ["Workspace", "Administration"] : ["Workspace"];

  const navHtml = sections
    .map((sec) => {
      const items = navItems.filter((i) => i.section === sec);
      return `
        ${adminMode ? `<div class="nav-section-label">${sec}</div>` : ""}
        ${items
          .map(
            (item) => `
            <button type="button" class="nav-item ${appState.route === item.id ? "active" : ""}" data-route="${item.id}">
              <span class="nav-item-left">
                <i data-lucide="${item.icon}" width="17" height="17"></i>
                <span>${escapeHtml(item.label)}</span>
              </span>
            </button>`
          )
          .join("")}
      `;
    })
    .join("");

  rootEl.innerHTML = `
    <div class="app-shell ${animateShell ? "shell-enter" : ""}">
      <div class="sidebar-backdrop" id="sidebar-backdrop"></div>
      <aside class="sidebar" id="sidebar">
        <div class="sidebar-header">
          <img src="/assets/logo.svg" alt="ExitPulse HR" />
          <div class="sidebar-title">ExitPulse HR</div>
        </div>
        <nav class="sidebar-nav" aria-label="Main navigation">${navHtml}</nav>
      </aside>

      <div class="main-area">
        <header class="topbar">
          <div class="topbar-left">
            <button type="button" class="icon-btn mobile-menu-btn" id="mobile-menu-btn" aria-label="Toggle navigation">
              <i data-lucide="menu" width="18" height="18"></i>
            </button>
            <div class="topbar-heading">
              <h1>${escapeHtml(hdr.title)}</h1>
              <p>${escapeHtml(hdr.subtitle)}</p>
            </div>
          </div>

          <div class="topbar-right">
            <form class="topbar-search" id="global-search-form" role="search">
              <i data-lucide="search" width="15" height="15"></i>
              <input id="global-search-input" placeholder="Search by Interview ID, Employee ID, Name..." value="${escapeHtml(appState.globalSearch)}" />
            </form>

            <button type="button" class="icon-btn" id="notif-btn" aria-label="Notifications">
              <i data-lucide="bell" width="17" height="17"></i>
              <span class="dot-indicator" id="notif-dot" hidden></span>
            </button>

            <button type="button" class="profile-btn" id="profile-btn" aria-expanded="false">
              <span class="avatar">${escapeHtml(initials(user.full_name))}</span>
              <span class="profile-meta">
                <div class="profile-name">${escapeHtml(user.full_name)}</div>
                <div class="profile-role">${adminMode ? "System Administrator" : "HR Manager"}</div>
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
  mountChatbot();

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

  rootEl.querySelector("#global-search-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    appState.globalSearch = rootEl.querySelector("#global-search-input").value.trim();
    navigate("interviews", { initialSearch: appState.globalSearch });
  });

  const popover = rootEl.querySelector("#topbar-popover");

  // Quietly check queue notifications dot
  apiFetch("/interviews/queue")
    .then((q) => {
      const dot = rootEl.querySelector("#notif-dot");
      if (dot && (q.active_count + q.waiting_count + q.failed_count > 0)) {
        dot.hidden = false;
      }
    })
    .catch(() => {});

  rootEl.querySelector("#notif-btn").addEventListener("click", async (e) => {
    e.stopPropagation();
    const isSame = popover.dataset.mode === "notif" && !popover.hidden;
    if (isSame) {
      popover.hidden = true;
      return;
    }
    popover.dataset.mode = "notif";
    popover.innerHTML = `<div class="popover-header"><strong>Queue Updates</strong></div><div style="padding:10px" class="muted">Checking...</div>`;
    popover.hidden = false;
    try {
      const q = await apiFetch("/interviews/queue");
      if (!q.items.length) {
        popover.innerHTML = `<div class="popover-header"><strong>Notifications</strong></div><div style="padding:10px;font-size:12.5px" class="muted">No interviews currently waiting in queue.</div>`;
      } else {
        popover.innerHTML = `
          <div class="popover-header"><strong>Queue Status (${q.items.length})</strong></div>
          ${q.items
            .slice(0, 5)
            .map(
              (item) => `
              <button type="button" class="popover-item" data-jump-q>
                <div style="flex:1;min-width:0">
                  <div style="font-weight:600">${escapeHtml(item.interview_code)} · ${escapeHtml(item.employee_name)}</div>
                  <div class="muted" style="font-size:11.5px">${formatDateTime(item.submitted_at)}</div>
                </div>
                ${statusBadge(item.status)}
              </button>`
            )
            .join("")}
        `;
        popover.querySelectorAll("[data-jump-q]").forEach((b) =>
          b.addEventListener("click", () => {
            popover.hidden = true;
            navigate("queue");
          })
        );
      }
    } catch {
      popover.innerHTML = `<div style="padding:10px" class="muted">Unable to load notifications.</div>`;
    }
  });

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
  const ctx = { user: appState.user, navigate, ...appState.routeParams };

  switch (appState.route) {
    case "dashboard":
      renderDashboardPage(target, ctx);
      break;
    case "interviews":
      renderInterviewsPage(target, ctx);
      break;
    case "queue":
      renderQueuePage(target, ctx);
      break;
    case "users":
      if (isSystemAdmin(appState.user)) renderUsersPage(target, ctx);
      else renderDashboardPage(target, ctx);
      break;
    case "settings":
      if (isSystemAdmin(appState.user)) renderSettingsPage(target, ctx);
      else renderDashboardPage(target, ctx);
      break;
    case "audit":
      if (isSystemAdmin(appState.user)) renderAuditLogsPage(target);
      else renderDashboardPage(target, ctx);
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
