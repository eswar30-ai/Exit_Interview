/**
 * Exit Interview Intelligence Dashboard — Matches reference Mint/Teal Glassmorphism design
 * with Emil Kowalski motion craft, backend-driven filters, and strict non-fabricated visualizations.
 */

import { apiFetch } from "../services/api.js";
import { setAssistantFilterContext } from "../components/chatbot.js";
import { emptyState, errorState, loadingState, openModal, renderIcons } from "../components/ui.js";
import { escapeHtml, formatDate, statusBadge } from "../utils/format.js";

function highlightEvidenceText(text, terms) {
  const safe = escapeHtml(text || "");
  const cleanTerms = (terms || [])
    .map((t) => String(t || "").trim())
    .filter((t) => t.length >= 2)
    .sort((a, b) => b.length - a.length);
  if (!cleanTerms.length) return safe;
  const escaped = cleanTerms.map((t) => escapeHtml(t).replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const re = new RegExp(`(${escaped.join("|")})`, "gi");
  return safe.replace(re, '<mark class="evidence-mark">$1</mark>');
}

async function openEvidenceModal(topic, codes, navigate) {
  const close = openModal({
    title: "HR Attention · Conversation Evidence",
    bodyHtml: loadingState("Finding matching conversations..."),
    footerHtml: `<button type="button" class="btn" data-close-modal>Close</button>`,
  });

  try {
    const qs = new URLSearchParams({ topic });
    if (codes) qs.set("codes", codes);
    const data = await apiFetch(`/dashboard/action-evidence?${qs.toString()}`);

    if (!data.cases?.length) {
      openModal({
        title: "HR Attention · Conversation Evidence",
        bodyHtml: emptyState(
          "No matching conversations found",
          "Completed transcripts for this point will appear here.",
          "message-square"
        ),
        footerHtml: `<button type="button" class="btn" data-close-modal>Close</button>`,
      });
      return;
    }

    let showAllTurns = false;

    const renderCasesHtml = () =>
      data.cases
        .map((c) => {
          const visibleSegs = showAllTurns ? c.segments : c.segments.filter((s) => s.is_match);
          const listToShow = visibleSegs.length ? visibleSegs : c.segments;
          return `
            <div class="evidence-case">
              <div class="evidence-case-head">
                <div>
                  <span class="mono" style="font-weight:700;color:var(--accent)">${escapeHtml(c.interview_code)}</span>
                  <strong style="margin-left:8px">${escapeHtml(c.employee_name)}</strong>
                  <span class="muted" style="font-size:12px;margin-left:6px">(${escapeHtml(c.employee_code)} · ${escapeHtml(c.department)} · ${escapeHtml(c.designation)})</span>
                </div>
                ${
                  navigate
                    ? `<button type="button" class="btn btn-sm" data-jump-iv="${escapeHtml(c.interview_code)}">Open Interview &rarr;</button>`
                    : ""
                }
              </div>
              <div class="evidence-turns">
                ${
                  listToShow.length
                    ? listToShow
                        .map(
                          (seg) => `
                          <div class="evidence-turn ${seg.is_match ? "matched" : ""}">
                            <div class="evidence-turn-meta">
                              <span class="mono muted">[${escapeHtml(seg.timestamp)}]</span>
                              <span class="badge ${seg.speaker_label === "HR" ? "badge-info" : "badge-neutral"}">${escapeHtml(seg.speaker_label)}</span>
                              ${seg.is_match ? `<span class="badge badge-warning">Key Point</span>` : ""}
                            </div>
                            <div class="evidence-turn-text">${highlightEvidenceText(seg.text, seg.matched_terms)}</div>
                          </div>`
                        )
                        .join("")
                    : `<div class="muted" style="font-size:12.5px">No transcript segments stored for this interview.</div>`
                }
              </div>
            </div>`;
        })
        .join("");

    openModal({
      title: `Conversation Evidence (${data.cases.length} ${data.cases.length === 1 ? "Employee" : "Employees"})`,
      bodyHtml: `
        <div style="display:grid;gap:14px">
          <div style="padding:11px 13px;border-radius:10px;background:var(--accent-soft);border:1px solid var(--border-subtle);display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap">
            <div style="font-size:13px"><strong>Point Raised:</strong> ${escapeHtml(data.topic)}</div>
            <button type="button" class="btn btn-sm" id="ev-toggle-all">Show Full Conversations</button>
          </div>
          <div class="evidence-stack" id="ev-cases-wrap">${renderCasesHtml()}</div>
        </div>
      `,
      footerHtml: `<button type="button" class="btn" data-close-modal>Close</button>`,
      onMount: (root, modalClose) => {
        const wrap = root.querySelector("#ev-cases-wrap");
        const toggleBtn = root.querySelector("#ev-toggle-all");

        const bindJumpButtons = () => {
          wrap.querySelectorAll("[data-jump-iv]").forEach((btn) =>
            btn.addEventListener("click", () => {
              const targetCode = btn.dataset.jumpIv;
              modalClose();
              if (navigate) navigate("interviews", { selectedCode: targetCode });
            })
          );
        };

        toggleBtn?.addEventListener("click", () => {
          showAllTurns = !showAllTurns;
          toggleBtn.textContent = showAllTurns ? "Show Highlighted Only" : "Show Full Conversations";
          wrap.innerHTML = renderCasesHtml();
          bindJumpButtons();
        });

        bindJumpButtons();
      },
    });
  } catch (err) {
    close();
    openModal({
      title: "Conversation Evidence",
      narrow: true,
      bodyHtml: errorState(err.message),
      footerHtml: `<button type="button" class="btn" data-close-modal>Close</button>`,
    });
  }
}

function animateCounter(el, target, suffix = "") {
  const end = Number(target);
  if (!Number.isFinite(end)) return;
  const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
  if (reduced || end === 0) {
    el.textContent = `${end}${suffix}`;
    return;
  }
  const duration = 560;
  const startTime = performance.now();
  const isFloat = String(target).includes(".");
  function tick(now) {
    const p = Math.min(1, (now - startTime) / duration);
    const eased = 1 - Math.pow(1 - p, 3);
    const val = isFloat ? (end * eased).toFixed(1) : Math.round(end * eased);
    el.textContent = `${val}${suffix}`;
    if (p < 1) requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);
}

function ensureTooltip() {
  let tip = document.getElementById("chart-tooltip");
  if (!tip) {
    tip = document.createElement("div");
    tip.id = "chart-tooltip";
    tip.className = "chart-tooltip";
    document.body.appendChild(tip);
  }
  return tip;
}

function attachTooltips(root) {
  const tip = ensureTooltip();
  root.querySelectorAll("[data-tip]").forEach((el) => {
    el.addEventListener("mouseenter", (e) => {
      tip.textContent = el.dataset.tip;
      tip.style.opacity = "1";
      tip.style.left = `${Math.min(window.innerWidth - 260, e.clientX + 12)}px`;
      tip.style.top = `${Math.max(12, e.clientY - 36)}px`;
    });
    el.addEventListener("mousemove", (e) => {
      tip.style.left = `${Math.min(window.innerWidth - 260, e.clientX + 12)}px`;
      tip.style.top = `${Math.max(12, e.clientY - 36)}px`;
    });
    el.addEventListener("mouseleave", () => {
      tip.style.opacity = "0";
    });
  });
}

function renderAreaTrendChart(points) {
  if (!points?.length) {
    return emptyState("No interview volume yet", "Timeline updates as exit interviews are recorded.", "trending-up");
  }
  const w = 480;
  const h = 196;
  const padL = 34;
  const padR = 22;
  const padT = 24;
  const padB = 34;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const maxVal = Math.max(4, ...points.map((p) => p.submitted));
  const yTicks = [0, Math.round(maxVal * 0.5), maxVal];

  const coords = points.map((p, i) => {
    const x = points.length === 1 ? w / 2 : padL + (i / (points.length - 1)) * plotW;
    const y = padT + plotH - (p.submitted / maxVal) * (plotH - 6);
    return { x, y, ...p };
  });

  let linePath = "";
  let areaPath = "";
  if (coords.length === 1) {
    const c = coords[0];
    linePath = `M ${padL} ${c.y.toFixed(1)} L ${w - padR} ${c.y.toFixed(1)}`;
    areaPath = `M ${padL} ${c.y.toFixed(1)} L ${w - padR} ${c.y.toFixed(1)} L ${w - padR} ${padT + plotH} L ${padL} ${padT + plotH} Z`;
  } else {
    linePath = coords
      .map((c, idx) => {
        if (idx === 0) return `M ${c.x.toFixed(1)} ${c.y.toFixed(1)}`;
        const prev = coords[idx - 1];
        const mx = ((prev.x + c.x) / 2).toFixed(1);
        return `C ${mx} ${prev.y.toFixed(1)}, ${mx} ${c.y.toFixed(1)}, ${c.x.toFixed(1)} ${c.y.toFixed(1)}`;
      })
      .join(" ");
    areaPath = `${linePath} L ${coords[coords.length - 1].x.toFixed(1)} ${padT + plotH} L ${coords[0].x.toFixed(1)} ${padT + plotH} Z`;
  }

  return `
    <div class="trend-svg-box">
      <svg viewBox="0 0 ${w} ${h}" width="100%" height="196" role="img" aria-label="Interview volume over time">
        <defs>
          <linearGradient id="tealAreaGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#48B7A7" stop-opacity="0.34" />
            <stop offset="100%" stop-color="#E5F4F0" stop-opacity="0.02" />
          </linearGradient>
        </defs>
        ${yTicks
          .map((tick) => {
            const yPos = padT + plotH - (tick / maxVal) * (plotH - 6);
            return `
              <line x1="${padL}" y1="${yPos.toFixed(1)}" x2="${w - padR}" y2="${yPos.toFixed(1)}" stroke="#DFE8E5" stroke-dasharray="${tick === 0 ? "0" : "3 3"}" stroke-width="1" />
              <text x="${padL - 8}" y="${(yPos + 4).toFixed(1)}" text-anchor="end" class="trend-axis-lbl">${tick}</text>
            `;
          })
          .join("")}
        <path d="${areaPath}" fill="url(#tealAreaGrad)" class="svg-fade" />
        <path d="${linePath}" fill="none" stroke="#087E78" stroke-width="2.6" stroke-linecap="round" class="svg-draw" style="--dash-len:760;--dash-target:0" />
        ${coords
          .map(
            (c) => `
          <circle
            cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="4.6"
            fill="#FFFFFF" stroke="#087E78" stroke-width="2.5"
            class="trend-node"
            data-tip="${escapeHtml(c.period)}: ${c.submitted} received (${c.processed} processed)"
          />
          <text x="${c.x.toFixed(1)}" y="${padT + plotH + 20}" text-anchor="middle" class="trend-axis-lbl">${escapeHtml(c.period)}</text>
        `
          )
          .join("")}
      </svg>
    </div>
  `;
}

function renderRankedReasons(drivers, hasProportions) {
  if (!drivers?.length) {
    return emptyState("No resignation reasons yet", "Reasons appear once completed summaries exist.", "list");
  }
  const maxCnt = Math.max(1, ...drivers.map((d) => d.count));

  return `
    ${
      !hasProportions
        ? `<div class="qualitative-note" style="margin-bottom:12px">
            <span>Showing actual cited counts (percentages appear once multiple interviews are aggregated).</span>
          </div>`
        : ""
    }
    <div class="driver-list">
      ${drivers
        .map((d, i) => {
          const widthPct =
            hasProportions && d.share_pct != null
              ? Math.max(8, d.share_pct)
              : Math.max(18, Math.round((d.count / maxCnt) * 100));
          const statText = hasProportions && d.share_pct != null ? `${d.share_pct}%` : `${d.count} cited`;
          return `
            <div class="driver-row" data-open-iv="${escapeHtml(d.sample_codes?.[0] || "")}" data-tip="${escapeHtml(d.label)}: ${d.count} interview(s)">
              <span class="driver-label-col">${escapeHtml(d.label)}</span>
              <div class="bar-track">
                <div class="bar-fill bar-animate" style="--stagger:${i};width:${widthPct}%"></div>
              </div>
              <span class="driver-pct-col">${statText}</span>
            </div>`;
        })
        .join("")}
    </div>
  `;
}

function renderHeatmap(rows, reasons) {
  if (!rows?.length || !reasons?.length) return "";
  return `
    <section class="card viz-card anim-rise" style="--stagger:6">
      <div class="card-header">
        <div>
          <h2 class="card-title"><i data-lucide="grid-2x2" width="16" height="16" class="title-ico"></i>Department &times; Reason Heatmap</h2>
          <div class="card-subtitle">Feedback intensity by department (darker teal indicates higher concentration)</div>
        </div>
      </div>
      <div class="card-body">
        <div class="heatmap-wrap">
          <table class="heatmap-table">
            <thead>
              <tr>
                <th>Department</th>
                ${reasons.map((r) => `<th>${escapeHtml(r)}</th>`).join("")}
              </tr>
            </thead>
            <tbody>
              ${rows
                .map(
                  (row) => `
                  <tr>
                    <td class="hm-dept">${escapeHtml(row.department)}</td>
                    ${row.cells
                      .map((cell) => {
                        const cls = `hm-${cell.intensity.toLowerCase()}`;
                        const label = cell.count > 0 ? cell.intensity : "—";
                        return `<td><span class="hm-cell ${cls}" data-tip="${escapeHtml(row.department)} · ${escapeHtml(cell.reason)}: ${cell.count} mention(s)">${label}</span></td>`;
                      })
                      .join("")}
                  </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  `;
}

function renderDivergingBars(dimensions, positiveTotal = 0, negativeTotal = 0) {
  let active = (dimensions || []).filter((d) => d.positive_count > 0 || d.concern_count > 0);
  if (!active.length && (positiveTotal > 0 || negativeTotal > 0)) {
    active = [
      {
        dimension: "Reported Feedback",
        positive_count: positiveTotal,
        concern_count: negativeTotal,
      },
    ];
  }
  if (!active.length) return "";
  const maxSide = Math.max(1, ...active.map((d) => Math.max(d.positive_count, d.concern_count)));
  return `
    <section class="card viz-card anim-rise" style="--stagger:8">
      <div class="card-header">
        <div>
          <h2 class="card-title"><i data-lucide="git-compare" width="16" height="16" class="title-ico"></i>Positive vs Negative Feedback</h2>
          <div class="card-subtitle">Real praise vs concerns raised per workplace area</div>
        </div>
        <div class="legend-row">
          <span class="legend-dot"><i style="background:#C65D5D"></i>Concerns</span>
          <span class="legend-dot"><i style="background:#087E78"></i>Positive</span>
        </div>
      </div>
      <div class="card-body">
        <div class="diverge-list">
          ${active
            .map((d, i) => {
              const negW = Math.round((d.concern_count / maxSide) * 100);
              const posW = Math.round((d.positive_count / maxSide) * 100);
              return `
                <div class="diverge-row" data-tip="${escapeHtml(d.dimension)}: ${d.positive_count} positive, ${d.concern_count} concern">
                  <span class="diverge-lbl">${escapeHtml(d.dimension)}</span>
                  <div class="diverge-left">
                    <span class="diverge-num">${d.concern_count || ""}</span>
                    <div class="diverge-bar-neg bar-animate" style="--stagger:${i};width:${negW}%"></div>
                  </div>
                  <div class="diverge-axis"></div>
                  <div class="diverge-right">
                    <div class="diverge-bar-pos bar-animate" style="--stagger:${i};width:${posW}%"></div>
                    <span class="diverge-num">${d.positive_count || ""}</span>
                  </div>
                </div>`;
            })
            .join("")}
        </div>
      </div>
    </section>
  `;
}

const STACK_COLORS = ["#087E78", "#48B7A7", "#D39436", "#64748B", "#C65D5D"];

function renderStackedDeptThemes(deptThemes) {
  if (!deptThemes?.length) return "";
  const themeOrder = Array.from(
    new Set(deptThemes.flatMap((d) => d.themes.map((t) => t.theme)))
  ).slice(0, 5);
  const maxTot = Math.max(1, ...deptThemes.map((d) => d.total));

  return `
    <section class="card viz-card anim-rise" style="--stagger:9">
      <div class="card-header">
        <div>
          <h2 class="card-title"><i data-lucide="layers" width="16" height="16" class="title-ico"></i>Feedback Themes by Department</h2>
          <div class="card-subtitle">Stacked volume of key exit themes across departments</div>
        </div>
        <div class="legend-row">
          ${themeOrder
            .map((th, idx) => `<span class="legend-dot"><i style="background:${STACK_COLORS[idx % STACK_COLORS.length]}"></i>${escapeHtml(th)}</span>`)
            .join("")}
        </div>
      </div>
      <div class="card-body">
        <div class="stack-list">
          ${deptThemes
            .map((row, idx) => {
              const barPct = Math.max(18, Math.round((row.total / maxTot) * 100));
              return `
                <div class="stack-row">
                  <span class="stack-dept">${escapeHtml(row.department)}</span>
                  <div class="stack-track">
                    <div class="stack-bar-wrap bar-animate" style="--stagger:${idx};width:${barPct}%">
                      ${row.themes
                        .map((t) => {
                          const colorIdx = Math.max(0, themeOrder.indexOf(t.theme));
                          const segPct = (t.count / Math.max(1, row.total)) * 100;
                          return `<span style="width:${segPct}%;background:${STACK_COLORS[colorIdx % STACK_COLORS.length]}" data-tip="${escapeHtml(row.department)} · ${escapeHtml(t.theme)}: ${t.count}"></span>`;
                        })
                        .join("")}
                    </div>
                  </div>
                  <span class="stack-tot mono">${row.total}</span>
                </div>`;
            })
            .join("")}
        </div>
      </div>
    </section>
  `;
}

export async function renderDashboardPage(container, { navigate, search = "" } = {}) {
  const filters = {
    period_days: "",
    granularity: "monthly",
    bu: "",
    department: "",
    designation: "",
    manager: "",
    reason: "",
    status: "",
    search: search || "",
  };

  setAssistantFilterContext(() => ({
    period_days: filters.period_days ? Number(filters.period_days) : null,
    bu: filters.bu || null,
    department: filters.department || null,
    designation: filters.designation || null,
    manager: filters.manager || null,
    reason: filters.reason || null,
    status: filters.status || null,
  }));

  container.innerHTML = `
    <div class="filter-bar card anim-rise" id="dash-filter-bar">
      <div class="filter-controls">
        <select id="f-period" class="filter-select" aria-label="Time period">
          <option value="">All Time</option>
          <option value="180">Last 6 Months</option>
          <option value="90">Last 90 Days</option>
          <option value="30">Last 30 Days</option>
        </select>
        <select id="f-bu" class="filter-select" aria-label="Business Unit"><option value="">All BUs</option></select>
        <select id="f-dept" class="filter-select" aria-label="Department"><option value="">All Departments</option></select>
        <select id="f-desig" class="filter-select" aria-label="Designation"><option value="">All Designations</option></select>
        <select id="f-mgr" class="filter-select" aria-label="Manager"><option value="">All Managers</option></select>
        <select id="f-reason" class="filter-select" aria-label="Exit Reason"><option value="">All Reasons</option></select>
        <select id="f-status" class="filter-select" aria-label="Status"><option value="">All Statuses</option></select>
      </div>
      <button type="button" class="btn btn-sm" id="f-reset">
        <i data-lucide="rotate-ccw" width="13" height="13"></i>
        <span>Reset</span>
      </button>
    </div>

    <div id="dash-body" class="dash-content">${loadingState("Loading exit interview insights...")}</div>
  `;
  renderIcons();

  const body = container.querySelector("#dash-body");
  const selects = {
    period_days: container.querySelector("#f-period"),
    bu: container.querySelector("#f-bu"),
    department: container.querySelector("#f-dept"),
    designation: container.querySelector("#f-desig"),
    manager: container.querySelector("#f-mgr"),
    reason: container.querySelector("#f-reason"),
    status: container.querySelector("#f-status"),
  };

  function populateSelect(sel, defaultLabel, items, currentValue) {
    const html = [`<option value="">${escapeHtml(defaultLabel)}</option>`];
    for (const val of items || []) {
      html.push(`<option value="${escapeHtml(val)}" ${val === currentValue ? "selected" : ""}>${escapeHtml(val)}</option>`);
    }
    sel.innerHTML = html.join("");
  }

  async function loadAnalytics(animateFilterTransition = false) {
    if (animateFilterTransition) {
      body.classList.add("filtering");
    }
    const qs = new URLSearchParams();
    if (filters.period_days) qs.set("period_days", filters.period_days);
    qs.set("granularity", filters.granularity);
    if (filters.bu) qs.set("bu", filters.bu);
    if (filters.department) qs.set("department", filters.department);
    if (filters.designation) qs.set("designation", filters.designation);
    if (filters.manager) qs.set("manager", filters.manager);
    if (filters.reason) qs.set("reason", filters.reason);
    if (filters.status) qs.set("status", filters.status);
    if (filters.search) qs.set("search", filters.search);

    try {
      const data = await apiFetch(`/dashboard/analytics?${qs.toString()}`);
      const k = data.kpis;
      const opts = data.filter_options || {};

      populateSelect(selects.bu, "All BUs", opts.business_units, filters.bu);
      populateSelect(selects.department, "All Departments", opts.departments, filters.department);
      populateSelect(selects.designation, "All Designations", opts.designations, filters.designation);
      populateSelect(selects.manager, "All Managers", opts.managers, filters.manager);
      populateSelect(selects.reason, "All Reasons", opts.reasons, filters.reason);
      populateSelect(selects.status, "All Statuses", opts.statuses, filters.status);

      const compPct = k.completion_rate_pct ?? 0;
      const rRing = 21;
      const cRing = 2 * Math.PI * rRing;
      const dashTarget = cRing * (1 - compPct / 100);

      const heatmapHtml = renderHeatmap(data.department_heatmap, data.heatmap_reasons);
      const divergingHtml = renderDivergingBars(
        data.dimension_health,
        data.positive_themes_count,
        data.negative_themes_count
      );
      const stackedHtml = renderStackedDeptThemes(data.department_themes);
      const showCohortCharts = Boolean(divergingHtml || stackedHtml);
      const cohortGridClass = divergingHtml && stackedHtml ? "balanced" : "single";

      body.innerHTML = `
        <!-- 4 Clean Executive KPI Cards -->
        <div class="kpi-grid">
          <div class="card kpi-card anim-rise" style="--stagger:0">
            <div class="kpi-row-main">
              <div>
                <div class="kpi-head-sm"><span class="kpi-chip teal"><i data-lucide="users" width="15" height="15"></i></span>Interviews received</div>
                <div class="kpi-value" data-count="${k.total_interviews}">0</div>
              </div>
              ${
                data.submission_trend.length >= 2
                  ? `<svg viewBox="0 0 72 34" width="72" height="34" class="kpi-wave" aria-hidden="true">
                      <path d="M2 28 Q 18 14, 34 22 T 70 8" fill="none" stroke="#48B7A7" stroke-width="2.4" stroke-linecap="round"/>
                    </svg>`
                  : ""
              }
            </div>
          </div>

          <div class="card kpi-card anim-rise" style="--stagger:1">
            <div class="kpi-row-main">
              <div>
                <div class="kpi-head-sm"><span class="kpi-chip teal"><i data-lucide="clipboard-check" width="15" height="15"></i></span>Processed</div>
                <div class="kpi-value" data-count="${k.processed_interviews}">0</div>
              </div>
              ${
                k.total_interviews > 0
                  ? `<div class="kpi-ring-box" data-tip="${k.processed_interviews} of ${k.total_interviews} processed">
                      <svg viewBox="0 0 54 54" width="54" height="54">
                        <circle cx="27" cy="27" r="${rRing}" fill="none" stroke="#E5F4F0" stroke-width="5" />
                        <circle cx="27" cy="27" r="${rRing}" fill="none" stroke="#087E78" stroke-width="5" stroke-linecap="round"
                          transform="rotate(-90 27 27)" class="svg-draw"
                          style="--dash-len:${cRing.toFixed(1)};--dash-target:${dashTarget.toFixed(1)}" />
                      </svg>
                      <span>${Math.round(compPct)}%</span>
                    </div>`
                  : ""
              }
            </div>
          </div>

          <div class="card kpi-card anim-rise" style="--stagger:2">
            <div class="kpi-row-main">
              <div>
                <div class="kpi-head-sm"><span class="kpi-chip amber"><i data-lucide="alert-triangle" width="15" height="15"></i></span>Needs HR review</div>
                <div class="kpi-value" data-count="${k.needs_review_count}">0</div>
              </div>
              <svg viewBox="0 0 72 34" width="72" height="34" class="kpi-wave" aria-hidden="true">
                <path d="M2 24 Q 20 30, 38 18 T 70 12" fill="none" stroke="#D39436" stroke-width="2.2" stroke-linecap="round"/>
              </svg>
            </div>
          </div>

          <div class="card kpi-card anim-rise" style="--stagger:3">
            <div class="kpi-row-main">
              <div style="min-width:0">
                <div class="kpi-head-sm"><span class="kpi-chip teal"><i data-lucide="layers" width="15" height="15"></i></span>Top exit theme</div>
                <div class="kpi-value kpi-value-text">${escapeHtml(k.top_driver_label)}</div>
              </div>
            </div>
          </div>
        </div>

        <!-- Row 1: Area/Line Volume Trend + Ranked Resignation Reasons -->
        <div class="dashboard-grid balanced">
          <section class="card viz-card anim-rise" style="--stagger:4">
            <div class="card-header">
              <div>
                <h2 class="card-title"><i data-lucide="bar-chart-2" width="16" height="16" class="title-ico"></i>Interview Volume Trend</h2>
                <div class="card-subtitle">Number of exit interviews over time</div>
              </div>
              <div class="seg-toggle">
                <button type="button" class="seg-btn ${filters.granularity === "monthly" ? "active" : ""}" data-gran="monthly">Monthly</button>
                <button type="button" class="seg-btn ${filters.granularity === "quarterly" ? "active" : ""}" data-gran="quarterly">Quarterly</button>
              </div>
            </div>
            <div class="card-body">${renderAreaTrendChart(data.submission_trend)}</div>
          </section>

          <section class="card viz-card anim-rise" style="--stagger:5">
            <div class="card-header">
              <div>
                <h2 class="card-title"><i data-lucide="list-checks" width="16" height="16" class="title-ico"></i>Resignation Reasons</h2>
                <div class="card-subtitle">Top reasons from exit interviews</div>
              </div>
            </div>
            <div class="card-body">${renderRankedReasons(data.resignation_drivers, data.has_cohort_proportions)}</div>
          </section>
        </div>

        <!-- Row 2: Department x Reason Heatmap + HR Attention Priority Cards -->
        <div class="dashboard-grid ${heatmapHtml ? "" : "single"}">
          ${heatmapHtml}
          <section class="card viz-card fixed-scroll-card anim-rise" style="--stagger:7">
            <div class="card-header">
              <div>
                <h2 class="card-title"><i data-lucide="target" width="16" height="16" class="title-ico"></i>HR Attention</h2>
                <div class="card-subtitle">Key areas to review with evidence</div>
              </div>
              <span class="badge badge-neutral">${data.improvement_actions.length}</span>
            </div>
            <div class="card-body scroll-panel">
              ${
                data.improvement_actions.length
                  ? `<div class="priority-stack">
                      ${data.improvement_actions
                        .map((act) => {
                          const codesStr = (act.sample_codes || []).join(",");
                          const codeLabel = act.sample_codes?.[0] || "";
                          const ico = act.priority === "High" ? "alert-circle" : "briefcase";
                          const tint = act.priority === "High" ? "amber" : "teal";
                          return `
                            <div class="priority-card" data-evidence-topic="${escapeHtml(act.text)}" data-evidence-codes="${escapeHtml(codesStr)}">
                              <span class="kpi-chip ${tint}"><i data-lucide="${ico}" width="16" height="16"></i></span>
                              <div class="priority-body">
                                <div class="priority-title">${escapeHtml(act.category)} <span class="mono muted">· ${act.sample_codes?.length || act.count} ${(act.sample_codes?.length || act.count) === 1 ? "case" : "cases"}${codeLabel ? ` (${escapeHtml(codeLabel)}${act.sample_codes?.length > 1 ? "+" : ""})` : ""}</span></div>
                                <div class="priority-desc">${escapeHtml(act.text)}</div>
                              </div>
                              <i data-lucide="chevron-right" width="16" height="16" class="muted"></i>
                            </div>`;
                        })
                        .join("")}
                    </div>`
                  : emptyState("No HR action items yet", "Priority cards appear after interviews finish.", "check-circle")
              }
            </div>
          </section>
        </div>

        <!-- Row 3: Diverging Positive/Negative Bars + Stacked Themes by Dept (ONLY when aggregated cohort exists) -->
        ${
          showCohortCharts
            ? `<div class="dashboard-grid ${cohortGridClass}">
                ${divergingHtml}
                ${stackedHtml}
              </div>`
            : ""
        }

        <!-- Row 4: Recent Exit Interviews Table (Fixed Height + Scrollbar) -->
        <section class="card viz-card fixed-scroll-card anim-rise" style="--stagger:10">
          <div class="card-header">
            <div>
              <h2 class="card-title"><i data-lucide="list" width="16" height="16" class="title-ico"></i>Recent Exit Interviews</h2>
              <div class="card-subtitle">Latest interviews and processing status (click any row to inspect audio, transcript &amp; summary)</div>
            </div>
            <button type="button" class="link-btn" id="dash-view-all">View All &rarr;</button>
          </div>
          <div class="table-wrap recent-scroll-panel">
            ${
              data.recent_interviews.length
                ? `<table>
                    <thead>
                      <tr>
                        <th>Interview ID</th>
                        <th>Employee ID</th>
                        <th>Employee</th>
                        <th>Department</th>
                        <th>Designation</th>
                        <th>Resignation Date</th>
                        <th>Last Working Date</th>
                        <th>Language</th>
                        <th>Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      ${data.recent_interviews
                        .map(
                          (m) => `
                          <tr class="clickable-row" data-open-iv="${escapeHtml(m.interview_code)}">
                            <td class="mono" style="color:var(--accent);font-weight:600">${escapeHtml(m.interview_code)}</td>
                            <td>${escapeHtml(m.employee_code)}</td>
                            <td style="font-weight:600">${escapeHtml(m.employee_name)}</td>
                            <td>${escapeHtml(m.department_name)}</td>
                            <td>${escapeHtml(m.designation || "—")}</td>
                            <td>${formatDate(m.resignation_date)}</td>
                            <td>${formatDate(m.last_working_day)}</td>
                            <td>${escapeHtml((m.detected_language || "Pending").toUpperCase())}</td>
                            <td>${statusBadge(m.approval_status === "Needs Review" && m.status === "Processed" ? "Needs Review" : m.status)}</td>
                          </tr>`
                        )
                        .join("")}
                    </tbody>
                  </table>`
                : `<div class="card-body">${emptyState("No interviews match your filters", "Adjust filters or wait for new submissions.", "inbox")}</div>`
            }
          </div>
        </section>
      `;

      body.classList.remove("filtering");
      renderIcons();
      body.querySelectorAll("[data-count]").forEach((el) => animateCounter(el, el.dataset.count));
      attachTooltips(body);

      body.querySelectorAll("[data-gran]").forEach((btn) =>
        btn.addEventListener("click", () => {
          filters.granularity = btn.dataset.gran;
          loadAnalytics(true);
        })
      );

      body.querySelectorAll("[data-evidence-topic]").forEach((el) =>
        el.addEventListener("click", () => {
          openEvidenceModal(el.dataset.evidenceTopic, el.dataset.evidenceCodes || "", navigate);
        })
      );

      body.querySelector("#dash-view-all")?.addEventListener("click", () => {
        if (navigate) navigate("interviews");
      });

      body.querySelectorAll("[data-open-iv]").forEach((el) => {
        const code = el.dataset.openIv;
        if (code && navigate) {
          el.addEventListener("click", () => navigate("interviews", { selectedCode: code }));
        }
      });
    } catch (err) {
      body.classList.remove("filtering");
      body.innerHTML = errorState(err.message);
      renderIcons();
    }
  }

  Object.entries(selects).forEach(([key, sel]) => {
    sel.addEventListener("change", () => {
      filters[key] = sel.value;
      loadAnalytics(true);
    });
  });

  container.querySelector("#f-reset").addEventListener("click", () => {
    filters.period_days = "";
    filters.granularity = "monthly";
    filters.bu = "";
    filters.department = "";
    filters.designation = "";
    filters.manager = "";
    filters.reason = "";
    filters.status = "";
    filters.search = "";
    selects.period_days.value = "";
    loadAnalytics(true);
  });

  await loadAnalytics(false);
}
