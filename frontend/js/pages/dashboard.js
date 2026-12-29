/**
 * Executive Exit Insights Dashboard — Futuristic Cream Glassmorphism UI
 * Simple, plain English + animated telemetry gauges, 7-axis Radar, smooth SVG Area Trend,
 * glowing Rank Bars, and equal-height scrollable Action Plan & Case Brief cards.
 */

import { apiFetch, getStoredToken } from "../services/api.js";
import { emptyState, errorState, loadingState, openModal, renderIcons, showToast } from "../components/ui.js";
import { escapeHtml, formatDateTime, statusBadge } from "../utils/format.js";

function pulseColor(score) {
  if (score >= 70) return "#15803d";
  if (score >= 45) return "#c26d0a";
  return "#c82333";
}

function pulseLabel(score) {
  if (score >= 70) return "Good";
  if (score >= 45) return "Fair";
  return "Needs Care";
}

function shortDimName(name) {
  const map = {
    "Compensation & Salary": "Pay",
    "Career Growth": "Growth",
    "Work Environment": "Culture",
    "Management Support": "Managers",
    "Team Collaboration": "Team",
    "Work-Life Balance": "Balance",
    "Training & Development": "Training",
  };
  return map[name] || name.split(" ")[0];
}

function animateCounter(el, target, suffix = "") {
  const end = Number(target) || 0;
  const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
  if (reduced || end === 0) {
    el.textContent = `${end}${suffix}`;
    return;
  }
  const duration = 720;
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
      tip.style.left = `${Math.min(window.innerWidth - 250, e.clientX + 12)}px`;
      tip.style.top = `${Math.max(12, e.clientY - 36)}px`;
    });
    el.addEventListener("mousemove", (e) => {
      tip.style.left = `${Math.min(window.innerWidth - 250, e.clientX + 12)}px`;
      tip.style.top = `${Math.max(12, e.clientY - 36)}px`;
    });
    el.addEventListener("mouseleave", () => {
      tip.style.opacity = "0";
    });
  });
}

function renderInlineBold(text) {
  return escapeHtml(text || "").replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
}

async function openCaseSummaryModal(code) {
  if (!code) return;
  openModal({
    title: `Exit Summary · ${code}`,
    bodyHtml: loadingState("Loading AI report..."),
  });
  try {
    const report = await apiFetch(`/interviews/${encodeURIComponent(code)}/report`);
    const emp = report.employee || {};
    const s = report.effective_summary || report.ai_summary;
    if (!s) throw new Error("Summary not ready yet.");
    const bullets = (arr) =>
      arr?.length
        ? `<ul style="margin:4px 0 0 18px;padding:0;display:grid;gap:4px">${arr
            .map((x) => `<li>${renderInlineBold(String(x).replace(/^[-*•]\s*/, ""))}</li>`)
            .join("")}</ul>`
        : `<span class="muted">None noted</span>`;

    openModal({
      title: `Exit Summary · ${code}`,
      bodyHtml: `
        <div style="display:grid;gap:14px;font-size:13px;line-height:1.55">
          <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px">
            <span><strong>${escapeHtml(emp.full_name || "Employee")}</strong> <span class="mono muted">(${escapeHtml(emp.employee_code || "-")})</span></span>
            ${statusBadge(report.approval_status)}
          </div>
          <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:8px 12px;padding:10px 12px;border-radius:11px;background:rgba(255,255,255,0.66);border:1px solid var(--border-subtle);font-size:12px">
            <div><span class="muted">BU:</span> <strong>${escapeHtml(emp.business_unit || "—")}</strong></div>
            <div><span class="muted">Department:</span> <strong>${escapeHtml(emp.department || "—")}</strong></div>
            <div><span class="muted">Role:</span> <strong>${escapeHtml(emp.designation || "—")}</strong></div>
            <div><span class="muted">Manager:</span> <strong>${escapeHtml(emp.reporting_manager || "—")}</strong></div>
            <div><span class="muted">CTC:</span> <strong>${escapeHtml(emp.ctc || "—")}</strong></div>
            <div><span class="muted">Joined:</span> <strong>${escapeHtml(emp.date_of_joining || "—")}</strong></div>
            <div><span class="muted">Resigned:</span> <strong>${escapeHtml(emp.resignation_date || "—")}</strong></div>
            <div><span class="muted">Last Day:</span> <strong>${escapeHtml(emp.last_working_day || "—")}</strong></div>
          </div>
          <div style="padding:12px 14px;border-radius:12px;background:rgba(246,238,225,0.65);border:1px solid var(--border-subtle)">
            <div style="font-weight:700;margin-bottom:4px">Summary</div>
            <div>${renderInlineBold(s.executive_summary)}</div>
          </div>
          <div>
            <div style="font-weight:700">Main Reasons for Leaving</div>
            ${bullets(s.resignation_reasons)}
          </div>
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px">
            <div>
              <div style="font-weight:700">What Went Well</div>
              ${bullets(s.positive_feedback)}
            </div>
            <div>
              <div style="font-weight:700">Concerns Raised</div>
              ${bullets(s.negative_feedback)}
            </div>
          </div>
          <div>
            <div style="font-weight:700">Suggested Actions for HR</div>
            ${bullets(s.hr_action_items)}
          </div>
        </div>
      `,
      footerHtml: `
        <button type="button" class="btn" data-close-modal>Close</button>
        <button type="button" class="btn btn-primary" id="case-pdf-dl">
          <i data-lucide="download" width="15" height="15"></i>
          <span>Download PDF</span>
        </button>
      `,
      onMount: (root) => {
        root.querySelector("#case-pdf-dl")?.addEventListener("click", async () => {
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
      },
    });
  } catch (err) {
    openModal({
      title: `Report · ${code}`,
      narrow: true,
      bodyHtml: errorState(err.message),
      footerHtml: `<button type="button" class="btn" data-close-modal>Close</button>`,
    });
  }
}

function renderSemiGauge(score) {
  const clamped = Math.max(0, Math.min(100, Number(score) || 0));
  const r = 42;
  const halfCirc = Math.PI * r;
  const dashOffset = halfCirc * (1 - clamped / 100);
  const color = pulseColor(clamped);
  return `
    <div class="semi-gauge">
      <svg viewBox="0 0 108 62" width="108" height="62" aria-hidden="true">
        <defs>
          <linearGradient id="pulseArcGrad" x1="0%" y1="0%" x2="100%" y2="0%">
            <stop offset="0%" stop-color="#dc2626" />
            <stop offset="50%" stop-color="#d97706" />
            <stop offset="100%" stop-color="#15803d" />
          </linearGradient>
        </defs>
        <path d="M 12 54 A 42 42 0 0 1 96 54" fill="none" stroke="rgba(168,148,120,0.22)" stroke-width="9" stroke-linecap="round" />
        <path
          d="M 12 54 A 42 42 0 0 1 96 54"
          fill="none"
          stroke="${color}"
          stroke-width="9"
          stroke-linecap="round"
          class="svg-draw"
          style="--dash-len:${halfCirc.toFixed(1)};--dash-target:${dashOffset.toFixed(1)}"
        />
      </svg>
    </div>
  `;
}

function renderMiniRing(pct, color = "#2251cf") {
  const clamped = Math.max(0, Math.min(100, Number(pct) || 0));
  const r = 18;
  const circ = 2 * Math.PI * r;
  const offset = circ * (1 - clamped / 100);
  return `
    <div class="mini-ring">
      <svg viewBox="0 0 46 46" width="46" height="46" aria-hidden="true">
        <circle cx="23" cy="23" r="${r}" fill="none" stroke="rgba(168,148,120,0.22)" stroke-width="4.5" />
        <circle
          cx="23" cy="23" r="${r}"
          fill="none"
          stroke="${color}"
          stroke-width="4.5"
          stroke-linecap="round"
          transform="rotate(-90 23 23)"
          class="svg-draw"
          style="--dash-len:${circ.toFixed(1)};--dash-target:${offset.toFixed(1)}"
        />
      </svg>
      <span>${Math.round(clamped)}%</span>
    </div>
  `;
}

function renderRadarChart(dimensions) {
  if (!dimensions?.length) {
    return emptyState("No scores yet", "Scores appear once interviews finish.", "radar");
  }
  const count = dimensions.length;
  const cx = 148;
  const cy = 126;
  const maxR = 82;
  const angleStep = (Math.PI * 2) / count;
  const startAngle = -Math.PI / 2;

  const ptAt = (idx, ratio) => {
    const a = startAngle + idx * angleStep;
    return [cx + Math.cos(a) * maxR * ratio, cy + Math.sin(a) * maxR * ratio];
  };

  const rings = [0.25, 0.5, 0.75, 1].map((r) => {
    const pts = dimensions.map((_, i) => ptAt(i, r).map((v) => v.toFixed(1)).join(",")).join(" ");
    return `<polygon points="${pts}" fill="none" stroke="rgba(142,122,96,0.22)" stroke-width="1" />`;
  });

  const spokes = dimensions.map((_, i) => {
    const [x, y] = ptAt(i, 1);
    return `<line x1="${cx}" y1="${cy}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" stroke="rgba(142,122,96,0.2)" stroke-width="1" stroke-dasharray="3 3" />`;
  });

  const polyPts = dimensions
    .map((d, i) => {
      const hasData = d.positive_count + d.concern_count + d.neutral_count > 0;
      const ratio = hasData ? Math.max(0.14, d.health_score / 100) : 0.08;
      return ptAt(i, ratio).map((v) => v.toFixed(1)).join(",");
    })
    .join(" ");

  const nodes = dimensions
    .map((d, i) => {
      const hasData = d.positive_count + d.concern_count + d.neutral_count > 0;
      const ratio = hasData ? Math.max(0.14, d.health_score / 100) : 0.08;
      const [nx, ny] = ptAt(i, ratio);
      const [lx, ly] = ptAt(i, 1.24);
      const col = hasData ? pulseColor(d.health_score) : "#94a3b8";
      return `
        <text x="${lx.toFixed(1)}" y="${(ly + 3).toFixed(1)}" text-anchor="middle" class="radar-axis-label">${escapeHtml(shortDimName(d.dimension))}</text>
        <circle
          cx="${nx.toFixed(1)}" cy="${ny.toFixed(1)}" r="4.8"
          fill="${col}" stroke="#fffdf9" stroke-width="2"
          class="radar-node"
          data-tip="${escapeHtml(d.dimension)}: ${hasData ? `${d.health_score}/100` : "Not discussed yet"} (${d.positive_count} good, ${d.concern_count} concern)"
        />
      `;
    })
    .join("");

  const sortedSide = [...dimensions].sort((a, b) => {
    const aHas = a.positive_count + a.concern_count + a.neutral_count > 0;
    const bHas = b.positive_count + b.concern_count + b.neutral_count > 0;
    if (aHas !== bHas) return aHas ? -1 : 1;
    return a.health_score - b.health_score;
  });

  return `
    <div class="radar-layout">
      <div class="radar-svg-wrap">
        <svg viewBox="0 0 296 254" class="radar-svg" role="img" aria-label="7 area workplace score radar">
          <defs>
            <linearGradient id="radarFillGrad" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="rgba(34, 81, 207, 0.34)" />
              <stop offset="100%" stop-color="rgba(14, 165, 233, 0.18)" />
            </linearGradient>
          </defs>
          ${rings.join("")}
          ${spokes.join("")}
          <polygon points="${polyPts}" fill="url(#radarFillGrad)" stroke="#2251cf" stroke-width="2.2" stroke-linejoin="round" class="radar-poly" />
          ${nodes}
        </svg>
      </div>
      <div class="radar-scores-col">
        ${sortedSide
          .map((d) => {
            const hasData = d.positive_count + d.concern_count + d.neutral_count > 0;
            const col = hasData ? pulseColor(d.health_score) : "var(--text-muted)";
            return `
              <div class="radar-score-pill" data-tip="${escapeHtml(d.dimension)}: ${d.positive_count} good · ${d.concern_count} concern">
                <span class="radar-score-name"><i style="background:${col}"></i>${escapeHtml(shortDimName(d.dimension))}</span>
                <strong style="color:${col}">${hasData ? d.health_score : "—"}</strong>
              </div>`;
          })
          .join("")}
      </div>
    </div>
  `;
}

function renderSmoothTrendChart(points) {
  if (!points.length) {
    return emptyState("No trend data yet", "Monthly counts appear here once interviews arrive.", "trending-up");
  }
  const w = 460;
  const h = 188;
  const padL = 26;
  const padR = 26;
  const padT = 28;
  const padB = 34;
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const maxVal = Math.max(1, ...points.map((p) => p.submitted));

  const coords = points.map((p, i) => {
    const x = points.length === 1 ? w / 2 : padL + (i / (points.length - 1)) * plotW;
    const y = padT + plotH - (p.submitted / maxVal) * (plotH - 8);
    return { x, y, ...p };
  });

  // Build smooth path; if single point, draw clean horizon wave through the node
  let linePath = "";
  let areaPath = "";
  if (coords.length === 1) {
    const c = coords[0];
    linePath = `M ${padL} ${padT + plotH} Q ${(padL + c.x) / 2} ${c.y + 24}, ${c.x} ${c.y} Q ${(c.x + w - padR) / 2} ${c.y + 24}, ${w - padR} ${padT + plotH}`;
    areaPath = `${linePath} L ${w - padR} ${padT + plotH} L ${padL} ${padT + plotH} Z`;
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
      <svg viewBox="0 0 ${w} ${h}" width="100%" height="188" role="img" aria-label="Exit interviews over time">
        <defs>
          <linearGradient id="trendAreaGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#2251cf" stop-opacity="0.30" />
            <stop offset="100%" stop-color="#2251cf" stop-opacity="0.01" />
          </linearGradient>
        </defs>
        <line x1="${padL}" y1="${padT + plotH}" x2="${w - padR}" y2="${padT + plotH}" stroke="rgba(142,122,96,0.28)" stroke-width="1" />
        <line x1="${padL}" y1="${padT + plotH * 0.5}" x2="${w - padR}" y2="${padT + plotH * 0.5}" stroke="rgba(142,122,96,0.16)" stroke-dasharray="4 4" stroke-width="1" />
        <path d="${areaPath}" fill="url(#trendAreaGrad)" class="svg-fade" />
        <path d="${linePath}" fill="none" stroke="#2251cf" stroke-width="2.8" stroke-linecap="round" class="svg-draw" style="--dash-len:720;--dash-target:0" />
        ${coords
          .map(
            (c) => `
          <line x1="${c.x.toFixed(1)}" y1="${c.y.toFixed(1)}" x2="${c.x.toFixed(1)}" y2="${padT + plotH}" stroke="rgba(34,81,207,0.22)" stroke-dasharray="3 3" />
          <text x="${c.x.toFixed(1)}" y="${(c.y - 10).toFixed(1)}" text-anchor="middle" class="trend-val-lbl">${c.submitted}</text>
          <circle
            cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="5.5"
            fill="#2251cf" stroke="#fffdf9" stroke-width="2.4"
            class="trend-node"
            data-tip="${escapeHtml(c.period)}: ${c.submitted} interview(s), ${c.processed} finished"
          />
          <text x="${c.x.toFixed(1)}" y="${padT + plotH + 20}" text-anchor="middle" class="trend-axis-lbl">${escapeHtml(c.period)}</text>
        `
          )
          .join("")}
      </svg>
    </div>
  `;
}

function renderSentimentSplitChart(posCount, negCount, dimHealth) {
  const total = posCount + negCount;
  if (total === 0) {
    return emptyState("No feedback split yet", "Good vs concern balance updates once summaries finish.", "pie-chart");
  }
  const posPct = Math.round((posCount / total) * 100);
  const negPct = 100 - posPct;
  const r = 56;
  const c = 2 * Math.PI * r;
  const posLen = (posPct / 100) * c;
  const negLen = c - posLen;

  const discussed = dimHealth.filter((d) => d.positive_count + d.concern_count + d.neutral_count > 0);
  const sortedDesc = [...discussed].sort((a, b) => b.health_score - a.health_score);
  const topStrength = sortedDesc[0];
  const topRisk = sortedDesc[sortedDesc.length - 1];

  return `
    <div class="donut-wrap">
      <div class="donut-svg-box">
        <svg viewBox="0 0 158 158" width="158" height="158" role="img" aria-label="Good feedback vs concern split">
          <defs>
            <linearGradient id="goodGrad" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="#15803d" />
              <stop offset="100%" stop-color="#22c55e" />
            </linearGradient>
            <linearGradient id="riskGrad" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="#dc2626" />
              <stop offset="100%" stop-color="#f87171" />
            </linearGradient>
          </defs>
          <circle cx="79" cy="79" r="${r}" fill="none" stroke="rgba(180,165,142,0.22)" stroke-width="17" />
          <circle
            cx="79" cy="79" r="${r}"
            fill="none"
            stroke="url(#goodGrad)"
            stroke-width="17"
            stroke-linecap="round"
            transform="rotate(-90 79 79)"
            class="svg-draw"
            style="--dash-len:${c.toFixed(1)};--dash-target:${(c - posLen).toFixed(1)}"
            data-tip="Good points: ${posCount} (${posPct}%)"
          />
          <circle
            cx="79" cy="79" r="${r}"
            fill="none"
            stroke="url(#riskGrad)"
            stroke-width="17"
            stroke-dasharray="${negLen.toFixed(1)} ${c.toFixed(1)}"
            stroke-dashoffset="${(-posLen).toFixed(1)}"
            transform="rotate(-90 79 79)"
            class="svg-fade"
            data-tip="Concerns: ${negCount} (${negPct}%)"
          />
        </svg>
        <div class="donut-center">
          <strong>${posPct}%</strong>
          <span>Good Split</span>
        </div>
      </div>
      <div class="split-list">
        <div class="split-item" data-tip="${posCount} positive points shared by leaving staff">
          <span class="legend-dot"><i style="background:#16a34a"></i><strong>What Staff Liked</strong></span>
          <strong>${posCount} (${posPct}%)</strong>
        </div>
        <div class="split-item" data-tip="${negCount} concerns raised by leaving staff">
          <span class="legend-dot"><i style="background:#dc2626"></i><strong>Concerns Raised</strong></span>
          <strong>${negCount} (${negPct}%)</strong>
        </div>
        ${
          topStrength
            ? `<div class="split-item split-highlight-good">
                <span class="muted">Strongest Area</span>
                <strong style="color:#15803d">${escapeHtml(shortDimName(topStrength.dimension))} · ${topStrength.health_score}</strong>
              </div>`
            : ""
        }
        ${
          topRisk
            ? `<div class="split-item split-highlight-risk">
                <span class="muted">Needs Care Most</span>
                <strong style="color:#c82333">${escapeHtml(shortDimName(topRisk.dimension))} · ${topRisk.health_score}</strong>
              </div>`
            : ""
        }
      </div>
    </div>
  `;
}

export async function renderDashboardPage(container) {
  container.innerHTML = `
    <div class="page-header">
      <div>
        <h1>Exit Interview Insights</h1>
        <p>Clear answers on why people leave, what works well, and what to improve.</p>
      </div>
      <div class="toolbar-group">
        <button type="button" class="btn" id="dash-refresh">
          <i data-lucide="refresh-cw" width="15" height="15"></i>
          <span>Refresh</span>
        </button>
      </div>
    </div>
    <div id="dash-body">${loadingState("Loading dashboard insights...")}</div>
  `;
  renderIcons();

  container.querySelector("#dash-refresh").addEventListener("click", () => renderDashboardPage(container));

  const body = container.querySelector("#dash-body");
  try {
    const data = await apiFetch("/dashboard/analytics");
    const k = data.kpis;
    const p = data.executive_pillars;
    const topTwoDrivers = (data.resignation_drivers || []).slice(0, 2);
    const firstAction = data.improvement_actions?.[0];
    const langs = (data.language_distribution || []).slice(0, 4);

    body.innerHTML = `
      <!-- 4 Futuristic KPI Telemetry Cards -->
      <div class="kpi-grid">
        <div class="card kpi-card anim-rise" style="--stagger:0">
          <div class="kpi-flex">
            <div>
              <span class="kpi-label">Interviews Done</span>
              <div class="kpi-value"><span data-count="${k.processed_interviews}">0</span> <span class="muted" style="font-size:15px;font-weight:500">/ ${k.total_interviews}</span></div>
              <div class="kpi-foot">${k.pending_ai_processing ? `${k.pending_ai_processing} waiting right now` : "All interviews finished"}</div>
            </div>
            ${renderMiniRing(k.completion_rate_pct, "#2251cf")}
          </div>
        </div>

        <div class="card kpi-card anim-rise" style="--stagger:1">
          <div class="kpi-top">
            <span class="kpi-label">Top Reason for Leaving</span>
            <span class="kpi-icon-chip" style="color:var(--warning)"><i data-lucide="trending-down" width="15" height="15"></i></span>
          </div>
          <div class="kpi-value" style="font-size:clamp(16px,1.65vw,19px);margin-top:8px">${escapeHtml(k.top_driver_label)}</div>
          <div class="kpi-mini-bar"><span class="bar-animate" style="width:${Math.min(100, Math.max(8, k.top_driver_pct))}%"></span></div>
          <div class="kpi-foot"><strong data-count="${k.top_driver_pct}" data-suffix="%">0%</strong> of all reasons</div>
        </div>

        <div class="card kpi-card anim-rise" style="--stagger:2">
          <div class="kpi-flex" style="align-items:flex-end">
            <div>
              <span class="kpi-label">Company Score</span>
              <div class="kpi-value" style="color:${pulseColor(k.overall_pulse_score)}"><span data-count="${k.overall_pulse_score}">0</span><span class="muted" style="font-size:14px;font-weight:500"> / 100</span></div>
              <div class="kpi-foot">Mood: <strong style="color:${pulseColor(k.overall_pulse_score)}">${pulseLabel(k.overall_pulse_score)}</strong></div>
            </div>
            ${renderSemiGauge(k.overall_pulse_score)}
          </div>
        </div>

        <div class="card kpi-card anim-rise" style="--stagger:3">
          <div class="kpi-top">
            <span class="kpi-label">Ideas to Improve</span>
            <span class="kpi-icon-chip" style="color:var(--success)"><i data-lucide="lightbulb" width="15" height="15"></i></span>
          </div>
          <div class="kpi-value" data-count="${k.action_items_total}">0</div>
          <div class="kpi-foot">${k.approved_reports} report(s) signed off by HR</div>
        </div>
      </div>

      <!-- Futuristic Main Points Showcase: What · Why · What To Improve -->
      <div class="hud-pillars-grid">
        <div class="card hud-card hud-what anim-rise" style="--stagger:4">
          <div class="hud-top-row">
            <span class="hud-step">01 · WHAT IS HAPPENING</span>
            <span class="hud-badge hud-badge-blue">${k.completion_rate_pct}% Done</span>
          </div>
          <p class="hud-main-text">${escapeHtml(p.what_summary)}</p>
          <div class="hud-chip-row">
            ${
              langs.length
                ? langs.map((l) => `<span class="hud-mini-chip">${escapeHtml(l.language)} · ${l.share_pct}%</span>`).join("")
                : `<span class="hud-mini-chip">Waiting for audio</span>`
            }
          </div>
        </div>

        <div class="card hud-card hud-why anim-rise" style="--stagger:5">
          <div class="hud-top-row">
            <span class="hud-step">02 · WHY PEOPLE LEAVE</span>
            <span class="hud-badge hud-badge-amber">${topTwoDrivers[0] ? `${topTwoDrivers[0].share_pct}% Top` : "Pending"}</span>
          </div>
          <p class="hud-main-text">${escapeHtml(p.why_summary)}</p>
          <div class="hud-chip-row">
            ${
              topTwoDrivers.length
                ? topTwoDrivers
                    .map(
                      (d) =>
                        `<span class="hud-mini-chip" data-open-case="${escapeHtml(d.sample_codes?.[0] || "")}" style="cursor:pointer">${escapeHtml(d.label)} · ${d.share_pct}%</span>`
                    )
                    .join("")
                : `<span class="hud-mini-chip">No reasons yet</span>`
            }
          </div>
        </div>

        <div class="card hud-card hud-improve anim-rise" style="--stagger:6">
          <div class="hud-top-row">
            <span class="hud-step">03 · WHAT TO IMPROVE</span>
            ${
              firstAction?.sample_codes?.[0]
                ? `<button type="button" class="hud-link-btn" data-open-case="${escapeHtml(firstAction.sample_codes[0])}">Open Report &rarr;</button>`
                : `<span class="hud-badge hud-badge-green">Action Focus</span>`
            }
          </div>
          <p class="hud-main-text">${escapeHtml(p.improve_summary)}</p>
          <div class="hud-chip-row">
            <span class="hud-mini-chip">${k.action_items_total} total suggestion(s)</span>
            <span class="hud-mini-chip">${k.approved_reports} approved</span>
          </div>
        </div>
      </div>

      <!-- Row 1: Ranked Exit Reasons + Interactive 7-Area Radar -->
      <div class="dashboard-grid">
        <section class="card viz-card anim-rise" style="--stagger:7">
          <div class="card-header">
            <div>
              <h2 class="card-title">Why Employees Leave</h2>
              <div class="card-subtitle">Most common reasons shared in exit talks (click any bar for a sample report)</div>
            </div>
          </div>
          <div class="card-body">
            ${
              data.resignation_drivers.length
                ? `<div class="driver-list">
                    ${data.resignation_drivers
                      .map((d, i) => {
                        const firstCode = d.sample_codes?.[0] || "";
                        return `
                          <div class="driver-row" data-open-case="${escapeHtml(firstCode)}" data-tip="${escapeHtml(d.label)}: ${d.count} exit(s) (${d.share_pct}%)">
                            <div class="driver-meta">
                              <span class="driver-name"><span class="rank-pill">0${i + 1}</span>${escapeHtml(d.label)}</span>
                              <span class="driver-stat">${d.count} exits · <strong>${d.share_pct}%</strong></span>
                            </div>
                            <div class="bar-track">
                              <div class="bar-fill bar-glow-fill bar-animate" style="--stagger:${i};width:${Math.max(10, d.share_pct)}%"><span class="bar-node"></span></div>
                            </div>
                          </div>`;
                      })
                      .join("")}
                  </div>`
                : emptyState("No exit reasons yet", "Reasons appear here once interviews finish.", "bar-chart-2")
            }
          </div>
        </section>

        <section class="card viz-card anim-rise" style="--stagger:8">
          <div class="card-header">
            <div>
              <h2 class="card-title">Workplace Score by Area</h2>
              <div class="card-subtitle">7 key work areas scored from 0 to 100 (hover points for details)</div>
            </div>
          </div>
          <div class="card-body">${renderRadarChart(data.dimension_health)}</div>
        </section>
      </div>

      <!-- Row 2: Smooth Area Exit Trend + Glowing Good vs Concern Ring -->
      <div class="dashboard-grid balanced">
        <section class="card viz-card anim-rise" style="--stagger:9">
          <div class="card-header">
            <div>
              <h2 class="card-title">Exit Interviews Over Time</h2>
              <div class="card-subtitle">How many exit talks happened in each period</div>
            </div>
          </div>
          <div class="card-body">${renderSmoothTrendChart(data.submission_trend)}</div>
        </section>

        <section class="card viz-card anim-rise" style="--stagger:10">
          <div class="card-header">
            <div>
              <h2 class="card-title">Good Feedback vs Concerns</h2>
              <div class="card-subtitle">What staff praised compared to what upset them</div>
            </div>
          </div>
          <div class="card-body">${renderSentimentSplitChart(data.positive_themes_count, data.negative_themes_count, data.dimension_health)}</div>
        </section>
      </div>

      <!-- Row 3: Fixed-Height Scrollable Action Plan & Recent Interviews -->
      <div class="dashboard-grid balanced">
        <section class="card viz-card fixed-scroll-card anim-rise" style="--stagger:11">
          <div class="card-header">
            <div>
              <h2 class="card-title">What To Improve · Action Plan</h2>
              <div class="card-subtitle">Scroll to view all ranked steps (click an item to read the report)</div>
            </div>
            <span class="badge badge-neutral">${data.improvement_actions.length} items</span>
          </div>
          <div class="card-body scroll-panel">
            ${
              data.improvement_actions.length
                ? `<div class="list-stack">
                    ${data.improvement_actions
                      .map((act) => {
                        const cls =
                          act.category === "HR Action"
                            ? "badge-info"
                            : act.category === "Attention Area"
                            ? "badge-warning"
                            : "badge-success";
                        const targetCode = act.sample_codes?.[0] || "";
                        return `
                          <div class="list-row" style="cursor:${targetCode ? "pointer" : "default"}" ${targetCode ? `data-open-case="${escapeHtml(targetCode)}"` : ""}>
                            <div style="min-width:0;flex:1">
                              <div style="display:flex;align-items:center;gap:8px;margin-bottom:3px;flex-wrap:wrap">
                                <span class="badge ${cls}">${escapeHtml(act.category)}</span>
                                ${targetCode ? `<span class="mono muted">${escapeHtml(targetCode)}</span>` : ""}
                              </div>
                              <div style="font-size:13px;color:var(--text-primary)">${escapeHtml(act.text)}</div>
                            </div>
                            <span class="badge badge-neutral">${act.count}&times;</span>
                          </div>`;
                      })
                      .join("")}
                  </div>`
                : emptyState("No ideas yet", "Steps for HR appear here after interviews finish.", "lightbulb")
            }
          </div>
        </section>

        <section class="card viz-card fixed-scroll-card anim-rise" style="--stagger:12">
          <div class="card-header">
            <div>
              <h2 class="card-title">Recent Exit Interviews</h2>
              <div class="card-subtitle">Scroll to browse recent cases (click any done case for PDF)</div>
            </div>
            <span class="badge badge-neutral">${data.recent_interviews.length} shown</span>
          </div>
          <div class="card-body scroll-panel">
            ${
              data.recent_interviews.length
                ? `<div class="list-stack">
                    ${data.recent_interviews
                      .map(
                        (m) => `
                        <div class="list-row" style="cursor:${m.status === "Processed" ? "pointer" : "default"}" ${m.status === "Processed" ? `data-open-case="${escapeHtml(m.interview_code)}"` : ""}>
                          <div>
                            <div style="font-weight:600"><span class="mono">${escapeHtml(m.interview_code)}</span> &middot; ${escapeHtml(m.employee_name)}</div>
                            <div class="muted" style="font-size:12px">${formatDateTime(m.created_at)}</div>
                          </div>
                          ${statusBadge(m.status)}
                        </div>`
                      )
                      .join("")}
                  </div>`
                : emptyState("No interviews yet", "Cases appear here once sent to the system.", "file-text")
            }
          </div>
        </section>
      </div>
    `;

    renderIcons();
    body.querySelectorAll("[data-count]").forEach((el) => animateCounter(el, el.dataset.count, el.dataset.suffix || ""));
    attachTooltips(body);
    body.querySelectorAll("[data-open-case]").forEach((el) => {
      const code = el.dataset.openCase;
      if (code) el.addEventListener("click", () => openCaseSummaryModal(code));
    });
  } catch (err) {
    body.innerHTML = errorState(err.message);
    renderIcons();
  }
}
