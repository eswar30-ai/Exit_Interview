/**
 * Safe HTML escaping, date formatting, and status badge helpers.
 */

export function escapeHtml(value) {
  if (value === null || value === undefined) return "";
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function formatDate(value) {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return escapeHtml(value);
  return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

export function formatDateTime(value) {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return escapeHtml(value);
  return d.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

const STATUS_CLASS = {
  Pending: "badge-neutral",
  Scheduled: "badge-info",
  Waiting: "badge-warning",
  "In Progress": "badge-info",
  Completed: "badge-success",
  Processed: "badge-success",
  Approved: "badge-success",
  Draft: "badge-warning",
  Processing: "badge-warning",
  Cancelled: "badge-neutral",
  Failed: "badge-danger",
};

export function statusBadge(status) {
  const cls = STATUS_CLASS[status] || "badge-neutral";
  return `<span class="badge ${cls}">${escapeHtml(status || "Unknown")}</span>`;
}
