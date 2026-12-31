/**
 * Animated ExitPulse HR Assistant floating bot + slide-up glass drawer.
 * Uses Groq dual-key/model fallback on the backend; never exposes keys or model names in the UI.
 */

import { apiFetch } from "../services/api.js";
import { escapeHtml } from "../utils/format.js";

let botMounted = false;
let chatHistory = [];
let getActiveFilters = () => ({});

function renderBotMarkdown(text) {
  const lines = escapeHtml(text || "").split(/\r?\n/);
  const html = [];
  let inList = false;
  for (const raw of lines) {
    const line = raw.trim();
    if (!line) {
      if (inList) {
        html.push("</ul>");
        inList = false;
      }
      continue;
    }
    const formatted = line.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
    if (/^[-*•]\s+/.test(formatted)) {
      if (!inList) {
        html.push('<ul class="bot-list">');
        inList = true;
      }
      html.push(`<li>${formatted.replace(/^[-*•]\s+/, "")}</li>`);
    } else {
      if (inList) {
        html.push("</ul>");
        inList = false;
      }
      html.push(`<p>${formatted}</p>`);
    }
  }
  if (inList) html.push("</ul>");
  return html.join("");
}

export function setAssistantFilterContext(getter) {
  if (typeof getter === "function") getActiveFilters = getter;
}

export function unmountChatbot() {
  document.getElementById("hr-bot-root")?.remove();
  botMounted = false;
  chatHistory = [];
}

export function mountChatbot() {
  if (botMounted || document.getElementById("hr-bot-root")) return;
  botMounted = true;

  const wrapper = document.createElement("div");
  wrapper.id = "hr-bot-root";
  wrapper.className = "bot-root";
  wrapper.innerHTML = `
    <section class="bot-drawer card" id="bot-drawer" hidden aria-label="ExitPulse HR Assistant">
      <div class="bot-drawer-header">
        <div class="bot-title-wrap">
          <div class="bot-mini-avatar" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none">
              <line x1="4" y1="10" x2="4" y2="14" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/>
              <line x1="8" y1="6" x2="8" y2="18" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/>
              <line x1="12" y1="4" x2="12" y2="20" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/>
              <line x1="16" y1="7" x2="16" y2="17" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/>
              <line x1="20" y1="10" x2="20" y2="14" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/>
            </svg>
          </div>
          <div>
            <div class="bot-header-title">ExitPulse Assistant</div>
            <div class="bot-header-sub">Ask about retention trends &amp; exit feedback</div>
          </div>
        </div>
        <button type="button" class="icon-btn" id="bot-close-btn" aria-label="Close assistant">
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M18 6L6 18M6 6l12 12"/>
          </svg>
        </button>
      </div>

      <div class="bot-messages" id="bot-messages">
        <div class="bot-msg assistant">
          <p>Hi! Ask me anything about resignation reasons, department hotspots, or HR action priorities.</p>
        </div>
      </div>

      <div class="bot-prompts" id="bot-prompts">
        <button type="button" class="bot-prompt-chip" data-ask="What are the top reasons employees leave?">Top exit reasons?</button>
        <button type="button" class="bot-prompt-chip" data-ask="Which department needs urgent HR attention?">Department hotspots?</button>
        <button type="button" class="bot-prompt-chip" data-ask="Summarize key HR action items">HR actions?</button>
      </div>

      <form class="bot-input-row" id="bot-form">
        <input id="bot-input" class="input" placeholder="Ask about attrition trends, themes..." autocomplete="off" />
        <button type="submit" class="btn btn-primary" id="bot-send-btn" aria-label="Send message">
          <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
            <line x1="22" y1="2" x2="11" y2="13"/>
            <polygon points="22 2 15 22 11 13 2 9 22 2"/>
          </svg>
        </button>
      </form>
    </section>

    <button type="button" class="bot-fab" id="bot-fab" aria-label="Open ExitPulse Assistant" aria-expanded="false">
      <span class="bot-fab-halo" aria-hidden="true"></span>
      <span class="bot-fab-ring" aria-hidden="true">
        <svg viewBox="0 0 32 32" width="28" height="28" fill="none" class="bot-wave-svg">
          <line x1="6" y1="13" x2="6" y2="19" class="bw-bar b1"/>
          <line x1="11" y1="9" x2="11" y2="23" class="bw-bar b2"/>
          <line x1="16" y1="6" x2="16" y2="26" class="bw-bar b3"/>
          <line x1="21" y1="10" x2="21" y2="22" class="bw-bar b4"/>
          <line x1="26" y1="13" x2="26" y2="19" class="bw-bar b5"/>
        </svg>
      </span>
      <span class="bot-live-dot" aria-hidden="true"></span>
    </button>
  `;
  document.body.appendChild(wrapper);

  const fab = wrapper.querySelector("#bot-fab");
  const drawer = wrapper.querySelector("#bot-drawer");
  const closeBtn = wrapper.querySelector("#bot-close-btn");
  const msgList = wrapper.querySelector("#bot-messages");
  const form = wrapper.querySelector("#bot-form");
  const input = wrapper.querySelector("#bot-input");
  const sendBtn = wrapper.querySelector("#bot-send-btn");

  const toggleDrawer = (open) => {
    const next = typeof open === "boolean" ? open : drawer.hidden;
    drawer.hidden = !next;
    fab.setAttribute("aria-expanded", next ? "true" : "false");
    if (next) {
      drawer.classList.remove("closing");
      input.focus();
    }
  };

  fab.addEventListener("click", () => toggleDrawer());
  closeBtn.addEventListener("click", () => toggleDrawer(false));

  const appendBubble = (role, contentHtml) => {
    const item = document.createElement("div");
    item.className = `bot-msg ${role}`;
    item.innerHTML = contentHtml;
    msgList.appendChild(item);
    msgList.scrollTop = msgList.scrollHeight;
    return item;
  };

  async function sendQuestion(text) {
    const q = (text || "").trim();
    if (!q) return;
    input.value = "";
    appendBubble("user", `<p>${escapeHtml(q)}</p>`);
    const typing = appendBubble("assistant", `<div class="bot-typing"><span></span><span></span><span></span></div>`);
    sendBtn.disabled = true;

    try {
      const filters = getActiveFilters() || {};
      const res = await apiFetch("/assistant/chat", {
        method: "POST",
        body: JSON.stringify({
          message: q,
          history: chatHistory.slice(-8),
          filters,
        }),
      });
      typing.innerHTML = renderBotMarkdown(res.reply);
      chatHistory.push({ role: "user", content: q }, { role: "assistant", content: res.reply });
    } catch (err) {
      typing.innerHTML = `<p style="color:var(--danger)">${escapeHtml(err.message || "Assistant is currently unavailable.")}</p>`;
    } finally {
      sendBtn.disabled = false;
      msgList.scrollTop = msgList.scrollHeight;
    }
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    sendQuestion(input.value);
  });

  wrapper.querySelectorAll("[data-ask]").forEach((btn) =>
    btn.addEventListener("click", () => sendQuestion(btn.dataset.ask))
  );
}
