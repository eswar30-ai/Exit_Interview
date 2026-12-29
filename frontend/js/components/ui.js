/**
 * Shared UI helpers: Lucide icon hydration, toasts, confirmation modals, and state views.
 */

import { escapeHtml } from "../utils/format.js";

export function renderIcons() {
  if (window.lucide && typeof window.lucide.createIcons === "function") {
    window.lucide.createIcons();
  }
}

export function showToast(message, variant = "default") {
  const root = document.getElementById("toast-root");
  if (!root) return;
  const el = document.createElement("div");
  el.className = `toast ${variant}`;
  el.innerHTML = `<span>${escapeHtml(message)}</span>`;
  root.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, 3600);
}

export function loadingState(text = "Loading...") {
  return `
    <div class="state-box">
      <div class="spinner" aria-hidden="true"></div>
      <p>${escapeHtml(text)}</p>
    </div>
  `;
}

export function emptyState(title, subtitle, icon = "inbox") {
  return `
    <div class="state-box">
      <i data-lucide="${escapeHtml(icon)}" width="24" height="24"></i>
      <h3>${escapeHtml(title)}</h3>
      <p>${escapeHtml(subtitle)}</p>
    </div>
  `;
}

export function errorState(message) {
  return `
    <div class="state-box">
      <i data-lucide="alert-circle" width="24" height="24"></i>
      <h3>Unable to load data</h3>
      <p>${escapeHtml(message)}</p>
    </div>
  `;
}

export function openModal({ title, bodyHtml, footerHtml = "", narrow = false, onMount = null }) {
  const root = document.getElementById("modal-root");
  root.innerHTML = `
    <div class="modal-backdrop" role="dialog" aria-modal="true" aria-label="${escapeHtml(title)}">
      <div class="modal-panel ${narrow ? "narrow" : ""}">
        <div class="modal-header">
          <h2>${escapeHtml(title)}</h2>
          <button type="button" class="icon-btn" data-close-modal aria-label="Close">
            <i data-lucide="x" width="16" height="16"></i>
          </button>
        </div>
        <div class="modal-body">${bodyHtml}</div>
        ${footerHtml ? `<div class="modal-footer">${footerHtml}</div>` : ""}
      </div>
    </div>
  `;
  const close = () => {
    root.innerHTML = "";
  };
  root.querySelectorAll("[data-close-modal]").forEach((btn) => btn.addEventListener("click", close));
  root.querySelector(".modal-backdrop").addEventListener("click", (e) => {
    if (e.target === e.currentTarget) close();
  });
  renderIcons();
  if (onMount) onMount(root, close);
  return close;
}

export function confirmDialog({ title, message, confirmLabel = "Confirm", danger = false }) {
  return new Promise((resolve) => {
    openModal({
      title,
      narrow: true,
      bodyHtml: `<p style="margin:0;color:var(--text-secondary)">${escapeHtml(message)}</p>`,
      footerHtml: `
        <button type="button" class="btn" data-cancel>Cancel</button>
        <button type="button" class="btn ${danger ? "btn-danger" : "btn-primary"}" data-confirm>${escapeHtml(confirmLabel)}</button>
      `,
      onMount: (root, close) => {
        root.querySelector("[data-cancel]").addEventListener("click", () => {
          close();
          resolve(false);
        });
        root.querySelector("[data-confirm]").addEventListener("click", () => {
          close();
          resolve(true);
        });
      },
    });
  });
}
