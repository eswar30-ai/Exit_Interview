/**
 * Safe HTML escaping, IST timezone normalization (`Asia/Kolkata`), and status badge helpers.
 */

const APP_TIME_ZONE = "Asia/Kolkata";

export function escapeHtml(value) {
  if (value === null || value === undefined) return "";
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function parseApiTimestamp(value) {
  if (!value) return null;
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : value;
  const raw = String(value).trim();
  if (!raw) return null;
  // Date-only YYYY-MM-DD should stay calendar date without shifting by timezone
  if (/^\d{4}-\d{2}-\d{2}$/.test(raw)) {
    const [y, m, d] = raw.split("-").map(Number);
    return new Date(Date.UTC(y, m - 1, d, 0, 0, 0));
  }
  // If ISO datetime lacks offset (e.g. from MySQL DATETIME), treat as UTC before converting to IST
  const normalized =
    raw.includes("T") && !/(?:Z|[+-]\d{2}:?\d{2})$/i.test(raw)
      ? `${raw}Z`
      : raw.includes(" ") && !raw.includes("T") && !/(?:Z|[+-]\d{2}:?\d{2})$/i.test(raw)
      ? `${raw.replace(" ", "T")}Z`
      : raw;
  const dt = new Date(normalized);
  return Number.isNaN(dt.getTime()) ? null : dt;
}

export function formatDate(value) {
  if (!value) return "—";
  if (/^\d{4}-\d{2}-\d{2}$/.test(String(value).trim())) {
    const dt = parseApiTimestamp(value);
    return dt
      ? dt.toLocaleDateString("en-IN", { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" })
      : escapeHtml(value);
  }
  const dt = parseApiTimestamp(value);
  if (!dt) return escapeHtml(value);
  return dt.toLocaleDateString("en-IN", {
    year: "numeric",
    month: "short",
    day: "numeric",
    timeZone: APP_TIME_ZONE,
  });
}

export function formatDateTime(value) {
  if (!value) return "—";
  const dt = parseApiTimestamp(value);
  if (!dt) return escapeHtml(value);
  return `${dt.toLocaleString("en-IN", {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: true,
    timeZone: APP_TIME_ZONE,
  })} IST`;
}

export function formatSeconds(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const hrs = Math.floor(s / 3600);
  const mins = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  const mm = String(mins).padStart(2, "0");
  const ss = String(rem).padStart(2, "0");
  return hrs > 0 ? `${String(hrs).padStart(2, "0")}:${mm}:${ss}` : `${mm}:${ss}`;
}

const STATUS_CLASS = {
  Pending: "badge-neutral",
  Queued: "badge-info",
  Scheduled: "badge-info",
  Waiting: "badge-warning",
  "In Progress": "badge-info",
  Completed: "badge-success",
  Processed: "badge-success",
  Approved: "badge-success",
  Draft: "badge-warning",
  "Needs Review": "badge-warning",
  Processing: "badge-info",
  Cancelled: "badge-neutral",
  Failed: "badge-danger",
};

export function statusBadge(status) {
  const label = status === "Draft" ? "Needs Review" : status || "Unknown";
  const cls = STATUS_CLASS[label] || STATUS_CLASS[status] || "badge-neutral";
  return `<span class="badge ${cls}">${escapeHtml(label)}</span>`;
}
