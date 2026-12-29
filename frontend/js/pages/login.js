/**
 * Login page component — Cream Light Pure-Depth Glassmorphism with smooth exit transition.
 */

import { apiFetch, setStoredToken } from "../services/api.js";
import { renderIcons, showToast } from "../components/ui.js";
import { escapeHtml } from "../utils/format.js";

export function renderLoginPage(container, onSuccess) {
  container.innerHTML = `
    <div class="login-shell" id="login-shell">
      <div class="login-card">
        <div class="login-kicker">
          <i data-lucide="sparkles" width="13" height="13"></i>
          <span>Private HR Insights</span>
        </div>

        <div class="login-brand">
          <div class="login-brand-badge">
            <img src="/assets/logo.svg" alt="ExitPulse HR logo" />
          </div>
          <div>
            <h1>ExitPulse HR</h1>
            <p>Exit Interview Summaries &amp; Trends</p>
          </div>
        </div>

        <form id="login-form" novalidate>
          <div class="form-field" style="margin-bottom:14px">
            <label for="login-email">Work Email</label>
            <input id="login-email" name="email" type="email" class="input" placeholder="hr@company.com" autocomplete="username" required />
          </div>
          <div class="form-field" style="margin-bottom:16px">
            <label for="login-password">Password</label>
            <input id="login-password" name="password" type="password" class="input" placeholder="Enter your password" autocomplete="current-password" required />
          </div>
          <div id="login-error" class="form-error" hidden></div>
          <button type="submit" id="login-submit" class="btn btn-primary" style="width:100%;margin-top:10px;height:40px">
            <i data-lucide="log-in" width="16" height="16"></i>
            <span>Sign In</span>
          </button>
        </form>

        <div class="privacy-pill">
          <i data-lucide="shield-check" width="16" height="16"></i>
          <span>All audio files and reports stay private inside your company server.</span>
        </div>
      </div>
    </div>
  `;

  renderIcons();

  const shell = container.querySelector("#login-shell");
  const form = container.querySelector("#login-form");
  const errBox = container.querySelector("#login-error");
  const submitBtn = container.querySelector("#login-submit");

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    errBox.hidden = true;
    const email = form.email.value.trim();
    const password = form.password.value;
    if (!email || !password) {
      errBox.textContent = "Please enter both email and password.";
      errBox.hidden = false;
      return;
    }

    submitBtn.disabled = true;
    submitBtn.querySelector("span").textContent = "Signing in...";
    try {
      const result = await apiFetch("/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      setStoredToken(result.access_token);
      showToast(`Welcome back, ${result.user.full_name}`, "success");
      shell.classList.add("leaving");
      setTimeout(() => onSuccess(result.user), 240);
    } catch (err) {
      errBox.innerHTML = escapeHtml(err.message || "Sign-in failed.");
      errBox.hidden = false;
      submitBtn.disabled = false;
      submitBtn.querySelector("span").textContent = "Sign In";
    }
  });
}
