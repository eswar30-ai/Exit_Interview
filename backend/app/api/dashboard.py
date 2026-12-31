"""HR Dashboard KPI, filtered analytics, heatmap, and summary endpoints."""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
import re

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.database.base import ensure_utc, to_app_timezone, utcnow
from app.database.session import get_db
from app.models.audit import AuditLog
from app.models.employee import Employee
from app.models.interview import ExitInterview
from app.models.nlp import AISummary, HRReview, TranscriptSegment, TranscriptionJob, Translation
from app.models.user import User
from app.schemas.dashboard import (
    ActionEvidenceResponse,
    ActionInsightItem,
    AnalyticsKPIs,
    AnalyticsTopicCount,
    DashboardActivityItem,
    DashboardAnalyticsResponse,
    DashboardFilterOptions,
    DashboardInterviewItem,
    DashboardKPIs,
    DashboardSummaryResponse,
    DepartmentHeatmapRow,
    DepartmentThemeBar,
    DimensionHealthItem,
    EvidenceCaseItem,
    EvidenceSegmentItem,
    ExecutivePillars,
    HeatmapCell,
    LanguageCountItem,
    RecentReportItem,
    StackedThemeItem,
    StatusCount,
    TrendPoint,
)
from app.services.diarization.speaker_mapper import format_timestamp

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


@router.get("/summary", response_model=DashboardSummaryResponse)
def get_dashboard_summary(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DashboardSummaryResponse:
    """Return HR dashboard KPIs, status distribution, recent interviews, and recent reports."""
    total_resigned = (
        db.scalar(
            select(func.count(Employee.id)).where(
                Employee.deleted_at.is_(None),
                Employee.resignation_date.is_not(None),
            )
        )
        or 0
    )

    total_interviews = (
        db.scalar(
            select(func.count(ExitInterview.id)).where(
                ExitInterview.deleted_at.is_(None),
            )
        )
        or 0
    )

    processed_count = (
        db.scalar(
            select(func.count(ExitInterview.id)).where(
                ExitInterview.deleted_at.is_(None),
                ExitInterview.status == "Processed",
            )
        )
        or 0
    )

    pending_ai = (
        db.scalar(
            select(func.count(ExitInterview.id)).where(
                ExitInterview.deleted_at.is_(None),
                ExitInterview.status.in_(["Pending", "Queued", "Processing"]),
            )
        )
        or 0
    )

    failed_jobs = (
        db.scalar(
            select(func.count(TranscriptionJob.id)).where(TranscriptionJob.status == "Failed")
        )
        or 0
    )
    failed_interviews = (
        db.scalar(
            select(func.count(ExitInterview.id)).where(
                ExitInterview.deleted_at.is_(None),
                ExitInterview.status == "Failed",
            )
        )
        or 0
    )

    approved_count = (
        db.scalar(
            select(func.count(HRReview.id))
            .join(ExitInterview, HRReview.interview_id == ExitInterview.id)
            .where(ExitInterview.deleted_at.is_(None), HRReview.approval_status == "Approved")
        )
        or 0
    )

    status_rows = db.execute(
        select(ExitInterview.status, func.count(ExitInterview.id))
        .where(ExitInterview.deleted_at.is_(None))
        .group_by(ExitInterview.status)
    ).all()
    status_breakdown = [StatusCount(status=row[0], count=row[1]) for row in status_rows]

    recent_iv_rows = (
        db.scalars(
            select(ExitInterview)
            .options(joinedload(ExitInterview.employee).joinedload(Employee.department))
            .where(ExitInterview.deleted_at.is_(None))
            .order_by(ExitInterview.created_at.desc(), ExitInterview.id.desc())
            .limit(6)
        )
        .all()
    )

    recent_interviews = [
        DashboardInterviewItem(
            id=iv.id,
            interview_code=iv.interview_code,
            employee_name=iv.employee.full_name,
            employee_code=iv.employee.employee_code,
            department_name=iv.employee.department.name,
            business_unit=iv.employee.business_unit,
            designation=iv.employee.designation,
            reporting_manager=iv.employee.reporting_manager,
            resignation_date=iv.employee.resignation_date,
            last_working_day=iv.employee.last_working_day,
            created_at=iv.created_at,
            status=iv.status,
        )
        for iv in recent_iv_rows
    ]

    recent_reviews = db.execute(
        select(HRReview, ExitInterview)
        .join(ExitInterview, HRReview.interview_id == ExitInterview.id)
        .options(joinedload(ExitInterview.employee).joinedload(Employee.department))
        .where(ExitInterview.deleted_at.is_(None))
        .order_by(HRReview.updated_at.desc())
        .limit(6)
    ).all()

    recent_reports = [
        RecentReportItem(
            interview_id=iv.id,
            interview_code=iv.interview_code,
            employee_name=iv.employee.full_name,
            department_name=iv.employee.department.name,
            approval_status=review.approval_status,
            updated_at=review.updated_at,
        )
        for review, iv in recent_reviews
    ]

    activity_rows = (
        db.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(8)).all()
    )
    recent_activity = [
        DashboardActivityItem(
            id=item.id,
            actor_email=item.actor_email,
            action=item.action,
            resource_type=item.resource_type,
            resource_id=item.resource_id,
            created_at=item.created_at,
        )
        for item in activity_rows
    ]

    return DashboardSummaryResponse(
        kpis=DashboardKPIs(
            total_resigned_employees=total_resigned,
            total_interviews=total_interviews,
            processed_interviews=processed_count,
            needs_review_count=max(0, processed_count - approved_count),
            pending_ai_processing=pending_ai,
            failed_processing_jobs=max(failed_jobs, failed_interviews),
        ),
        status_breakdown=status_breakdown,
        recent_interviews=recent_interviews,
        recent_reports=recent_reports,
        recent_activity=recent_activity,
    )


_BOLD_PREFIX_RE = re.compile(r"^\*\*(.+?):\*\*\s*")
_LEADING_MARK_RE = re.compile(r"^(?:[-•]+|\*(?!\*))\s*")

_DRIVER_BUCKETS: list[tuple[str, tuple[str, ...]]] = [
    ("Compensation & Benefits", ("salary", "compensation", "pay", "hike", "package", "bonus", "wages", "offer", "ctc", "lpa", "benefit")),
    ("Career Growth", ("growth", "career", "promotion", "advancement", "learning", "upskill", "role clarity", "opportunity")),
    ("Work-Life Balance", ("work-life", "work life", "balance", "hours", "six day", "6-day", "shift", "overtime", "burnout", "remote", "wfh", "flexibility")),
    ("Management", ("manager", "management", "leadership", "lead", "supervisor", "micromanag", "recognition")),
    ("Work Culture", ("environment", "culture", "policy", "strict", "break", "commute", "office", "tooling", "facility")),
    ("Relocation & Personal", ("relocat", "family", "personal", "health", "higher studies", "city")),
]

_POSITIVE_CUES = (
    "satisfied", "good", "supportive", "positive", "happy", "helpful", "enjoyed",
    "collaborative", "strong", "balanced", "transparent", "appreciate", "friendly",
    "great", "growth", "fair", "encouraging", "smooth", "flexible", "excellent",
    "cooperative", "respectful", "healthy", "decent", "comfortable",
)
_CONCERN_CUES = (
    "dissatisfied", "unsatisfied", "not satisfied", "less", "low", "lower", "below", "lag",
    "strict", "concern", "lack", "limited", "issue", "problem", "slow", "insufficient",
    "unfair", "overwork", "workload", "heavy", "pressure", "stress", "burnout", "frustrat",
    "rigid", "unclear", "gap", "no clarity", "comparing", "six days", "6 days",
    "long hours", "demanding", "underpaid", "inadequate", "poor", "challenging",
)

_PLACEHOLDER_VALUES = {
    "",
    "not discussed",
    "none",
    "n/a",
    "na",
    "not applicable",
    "not specified",
    "not mentioned",
    "no action items",
    "none recorded",
    "none reported",
    "none mentioned",
}


def _is_placeholder_text(raw: str) -> bool:
    norm = _LEADING_MARK_RE.sub("", str(raw or "").strip()).replace("**", "").strip().rstrip(".").lower()
    return norm in _PLACEHOLDER_VALUES or norm.startswith("not discussed")


def _clean_topic_label(raw: str) -> str:
    text = _LEADING_MARK_RE.sub("", str(raw or "").strip()).strip()
    m = _BOLD_PREFIX_RE.match(text)
    if m:
        return m.group(1).strip()
    text = text.replace("**", "").strip()
    if ":" in text and len(text.split(":", 1)[0]) <= 48:
        return text.split(":", 1)[0].strip()
    words = text.split()
    return " ".join(words[:6]) + ("…" if len(words) > 6 else "")


def _bucket_driver_label(raw: str) -> str:
    low = str(raw or "").lower()
    for bucket, cues in _DRIVER_BUCKETS:
        if any(cue in low for cue in cues):
            return bucket
    return _clean_topic_label(raw) or "Others"


def _classify_dimension_sentiment(text: str) -> str:
    clean = str(text or "").strip().lower()
    if not clean or clean in {"not discussed", "n/a", "none", "not mentioned"}:
        return "not_discussed"
    pos_hits = sum(1 for c in _POSITIVE_CUES if c in clean)
    neg_hits = sum(1 for c in _CONCERN_CUES if c in clean)
    if neg_hits > pos_hits:
        return "concern"
    if pos_hits > neg_hits:
        return "positive"
    if neg_hits > 0:
        return "concern"
    return "neutral"


def compute_dashboard_analytics(
    db: Session,
    *,
    period_days: int | None = None,
    granularity: str = "monthly",
    bu: str | None = None,
    department: str | None = None,
    designation: str | None = None,
    manager: str | None = None,
    reason: str | None = None,
    status_filter: str | None = None,
    search: str | None = None,
) -> DashboardAnalyticsResponse:
    """Compute filtered executive analytics without fabricating scores for sparse data."""
    settings = get_settings()
    tz_name = settings.APP_TIMEZONE

    all_interviews = (
        db.scalars(
            select(ExitInterview)
            .options(
                joinedload(ExitInterview.employee).joinedload(Employee.department),
                joinedload(ExitInterview.recordings),
            )
            .where(ExitInterview.deleted_at.is_(None))
            .order_by(ExitInterview.created_at.asc(), ExitInterview.id.asc())
        )
        .unique()
        .all()
    )

    all_ids = [iv.id for iv in all_interviews]
    summaries = (
        db.scalars(
            select(AISummary).where(
                AISummary.interview_id.in_(all_ids) if all_ids else False,
                AISummary.status == "Completed",
            )
        ).all()
        if all_ids
        else []
    )
    reviews = (
        db.scalars(select(HRReview).where(HRReview.interview_id.in_(all_ids))).all()
        if all_ids
        else []
    )
    latest_jobs = (
        db.scalars(
            select(TranscriptionJob)
            .where(TranscriptionJob.interview_id.in_(all_ids))
            .order_by(TranscriptionJob.id.desc())
        ).all()
        if all_ids
        else []
    )

    summary_by_iv = {s.interview_id: s for s in summaries}
    review_by_iv = {r.interview_id: r for r in reviews}
    job_by_iv: dict[int, TranscriptionJob] = {}
    for job in latest_jobs:
        if job.interview_id not in job_by_iv:
            job_by_iv[job.interview_id] = job

    def _effective_payload(iv_id: int) -> dict:
        rev = review_by_iv.get(iv_id)
        s = summary_by_iv.get(iv_id)
        raw = (rev.edited_summary_json if rev and rev.edited_summary_json else (s.structured_json if s else None)) or {}
        return raw if isinstance(raw, dict) else {}

    def _reasons_for(iv_id: int) -> list[str]:
        payload = _effective_payload(iv_id)
        buckets: list[str] = []
        for raw_reason in payload.get("resignation_reasons") or []:
            if _is_placeholder_text(str(raw_reason)):
                continue
            b = _bucket_driver_label(str(raw_reason))
            if not _is_placeholder_text(b) and b not in buckets:
                buckets.append(b)
        return buckets

    # Build global filter option lists from all available interviews
    bu_opts = sorted({iv.employee.business_unit for iv in all_interviews if iv.employee.business_unit})
    dept_opts = sorted({iv.employee.department.name for iv in all_interviews if iv.employee.department})
    desig_opts = sorted({iv.employee.designation for iv in all_interviews if iv.employee.designation})
    mgr_opts = sorted({iv.employee.reporting_manager for iv in all_interviews if iv.employee.reporting_manager})
    reason_opts_set: set[str] = set()
    for iv in all_interviews:
        reason_opts_set.update(_reasons_for(iv.id))
    status_opts = sorted({iv.status for iv in all_interviews})

    cutoff = utcnow() - timedelta(days=period_days) if period_days else None
    search_q = (search or "").strip().lower()

    # Apply dashboard filters
    filtered: list[ExitInterview] = []
    for iv in all_interviews:
        emp = iv.employee
        if cutoff is not None:
            iv_utc = ensure_utc(iv.created_at)
            if iv_utc is not None and iv_utc < cutoff:
                continue
        if bu and (emp.business_unit or "").strip().lower() != bu.strip().lower():
            continue
        if department and (emp.department.name if emp.department else "").strip().lower() != department.strip().lower():
            continue
        if designation and (emp.designation or "").strip().lower() != designation.strip().lower():
            continue
        if manager and (emp.reporting_manager or "").strip().lower() != manager.strip().lower():
            continue
        if status_filter and iv.status.strip().lower() != status_filter.strip().lower():
            continue
        if reason and reason.strip().lower() not in {r.lower() for r in _reasons_for(iv.id)}:
            continue
        if search_q:
            haystack = " ".join(
                filter(
                    None,
                    [
                        iv.interview_code,
                        emp.employee_code,
                        emp.full_name,
                        emp.department.name if emp.department else None,
                        emp.designation,
                    ],
                )
            ).lower()
            if search_q not in haystack:
                continue
        filtered.append(iv)

    total_interviews = len(filtered)
    processed_count = sum(1 for iv in filtered if iv.status == "Processed")
    pending_ai = sum(1 for iv in filtered if iv.status in {"Pending", "Queued", "Processing"})
    failed_total = sum(1 for iv in filtered if iv.status == "Failed")

    approved_reports = sum(
        1
        for iv in filtered
        if (review_by_iv.get(iv.id) is not None and review_by_iv[iv.id].approval_status == "Approved")
    )
    needs_review_count = max(0, processed_count - approved_reports)
    completion_rate = round((processed_count / total_interviews) * 100.0, 1) if total_interviews else None

    driver_counts: dict[str, int] = defaultdict(int)
    driver_codes: dict[str, list[str]] = defaultdict(list)
    dept_driver_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))

    dim_fields: list[tuple[str, str]] = [
        ("Compensation & Salary", "salary_feedback"),
        ("Career Growth", "career_growth_feedback"),
        ("Work Culture", "work_environment"),
        ("Management", "management_feedback"),
        ("Team", "team_feedback"),
        ("Work-Life Balance", "work_life_balance"),
        ("Training", "training_development_feedback"),
    ]
    dim_stats: dict[str, dict[str, int]] = {
        label: {"positive": 0, "concern": 0, "neutral": 0, "not_discussed": 0}
        for label, _ in dim_fields
    }

    action_groups: dict[tuple[str, str], dict] = {}
    positive_themes_count = 0
    negative_themes_count = 0
    summarized_count = 0

    for iv in filtered:
        payload = _effective_payload(iv.id)
        if not payload:
            continue
        summarized_count += 1
        code = iv.interview_code
        dept_name = iv.employee.department.name if iv.employee.department else "General"

        for bucket in _reasons_for(iv.id):
            driver_counts[bucket] += 1
            dept_driver_counts[dept_name][bucket] += 1
            if code not in driver_codes[bucket]:
                driver_codes[bucket].append(code)

        for label, field_key in dim_fields:
            sentiment = _classify_dimension_sentiment(str(payload.get(field_key) or ""))
            dim_stats[label][sentiment] += 1

        positive_themes_count += sum(
            1 for item in (payload.get("positive_feedback") or []) if not _is_placeholder_text(str(item))
        )
        negative_themes_count += sum(
            1 for item in (payload.get("negative_feedback") or []) if not _is_placeholder_text(str(item))
        )

        for category, json_key, priority_rank in (
            ("Attention Area", "areas_requiring_hr_attention", "High"),
            ("HR Action", "hr_action_items", "Medium"),
            ("Employee Idea", "employee_suggestions", "Standard"),
        ):
            for raw_item in payload.get(json_key) or []:
                cleaned = _LEADING_MARK_RE.sub("", str(raw_item or "").strip()).replace("**", "").strip()
                if _is_placeholder_text(cleaned):
                    continue
                norm_key = (category, _clean_topic_label(cleaned).lower())
                entry = action_groups.get(norm_key)
                if entry is None:
                    action_groups[norm_key] = {
                        "category": category,
                        "priority": priority_rank,
                        "text": cleaned,
                        "count": 1,
                        "codes": [code],
                    }
                else:
                    entry["count"] += 1
                    if code not in entry["codes"]:
                        entry["codes"].append(code)

    # Strict rule: never fabricate artificial 50/50 percentages or sentiment scores for 1 interview.
    has_cohort_proportions = summarized_count >= 2
    has_sentiment_scores = summarized_count >= 2 and (positive_themes_count + negative_themes_count) > 0

    total_driver_mentions = sum(driver_counts.values())
    resignation_drivers = [
        AnalyticsTopicCount(
            label=label,
            count=cnt,
            share_pct=round((cnt / total_driver_mentions) * 100.0, 1) if (has_cohort_proportions and total_driver_mentions > 0) else None,
            sample_codes=driver_codes[label][:4],
        )
        for label, cnt in sorted(driver_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:7]
    ]

    dimension_health: list[DimensionHealthItem] = []
    scored_dims: list[int] = []
    for label, _ in dim_fields:
        st = dim_stats[label]
        discussed = st["positive"] + st["concern"] + st["neutral"]
        if has_sentiment_scores and discussed > 0:
            score = round(((st["positive"] * 100 + st["neutral"] * 55 + st["concern"] * 15) / discussed))
            scored_dims.append(score)
        else:
            score = None
        dimension_health.append(
            DimensionHealthItem(
                dimension=label,
                positive_count=st["positive"],
                concern_count=st["concern"],
                neutral_count=st["neutral"],
                not_discussed_count=st["not_discussed"],
                health_score=score,
            )
        )
    overall_pulse = round(sum(scored_dims) / len(scored_dims)) if (has_sentiment_scores and scored_dims) else None

    # Department x Reason Heatmap + Stacked Feedback Themes by Department
    top_reasons = [d.label for d in resignation_drivers[:5]]
    max_cell = max(
        (cnt for dept_map in dept_driver_counts.values() for r, cnt in dept_map.items() if r in top_reasons),
        default=0,
    )
    department_heatmap: list[DepartmentHeatmapRow] = []
    department_themes: list[DepartmentThemeBar] = []

    for dept_name in sorted(dept_driver_counts.keys()):
        d_map = dept_driver_counts[dept_name]
        cells: list[HeatmapCell] = []
        for r_label in top_reasons:
            cnt = d_map.get(r_label, 0)
            if cnt <= 0:
                level = "None"
            elif max_cell <= 1 or cnt >= max(2, round(max_cell * 0.7)):
                level = "High"
            elif cnt >= max(1, round(max_cell * 0.4)):
                level = "Medium"
            else:
                level = "Low"
            cells.append(HeatmapCell(reason=r_label, count=cnt, intensity=level))
        department_heatmap.append(DepartmentHeatmapRow(department=dept_name, cells=cells))

        themes = [
            StackedThemeItem(theme=r_label, count=cnt)
            for r_label, cnt in sorted(d_map.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
            if cnt > 0
        ]
        if themes:
            department_themes.append(
                DepartmentThemeBar(
                    department=dept_name,
                    total=sum(t.count for t in themes),
                    themes=themes,
                )
            )

    # Language mix (filtered)
    lang_counts: dict[str, int] = defaultdict(int)
    for iv in filtered:
        job = job_by_iv.get(iv.id)
        if not job or job.status != "Completed":
            continue
        for part in str(job.detected_language or "unknown").split(","):
            code_norm = part.strip().upper()
            if code_norm and code_norm != "UNKNOWN":
                lang_counts[code_norm] += 1
    total_lang_hits = max(1, sum(lang_counts.values()))
    language_distribution = [
        LanguageCountItem(
            language=lang,
            count=cnt,
            share_pct=round((cnt / total_lang_hits) * 100.0, 1),
        )
        for lang, cnt in sorted(lang_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:6]
    ]

    # Monthly / Quarterly volume trend in configured APP_TIMEZONE
    trend_buckets: dict[str, dict[str, int]] = {}
    q_mode = (granularity or "monthly").strip().lower() == "quarterly"
    for iv in filtered:
        local_dt = to_app_timezone(iv.created_at, tz_name)
        if q_mode:
            q_num = (local_dt.month - 1) // 3 + 1
            period = f"Q{q_num} {local_dt.year}"
        else:
            period = local_dt.strftime("%b %Y")
        if period not in trend_buckets:
            trend_buckets[period] = {"submitted": 0, "processed": 0}
        trend_buckets[period]["submitted"] += 1
        if iv.status == "Processed":
            trend_buckets[period]["processed"] += 1
    submission_trend = [
        TrendPoint(period=p, submitted=v["submitted"], processed=v["processed"])
        for p, v in list(trend_buckets.items())[-12:]
    ]

    sorted_actions = sorted(
        action_groups.values(),
        key=lambda item: (-item["count"], item["priority"] != "High", item["text"]),
    )[:20]
    improvement_actions = [
        ActionInsightItem(
            category=item["category"],
            priority=item["priority"],
            text=item["text"],
            count=item["count"],
            sample_codes=item["codes"][:20],
        )
        for item in sorted_actions
    ]

    lang_list = ", ".join(item.language for item in language_distribution[:3]) or "Pending"
    what_summary = (
        f"{processed_count} of {total_interviews} exit interviews processed. Languages detected: {lang_list}."
        if total_interviews
        else "No matching exit interviews for the selected filters."
    )

    top_driver = resignation_drivers[0] if resignation_drivers else None
    if top_driver and top_driver.share_pct is not None:
        why_summary = f"Top reason for leaving is {top_driver.label} ({top_driver.share_pct}% across {top_driver.count} mentions)."
    elif top_driver:
        why_summary = f"Noted exit reason: {top_driver.label} (cohort percentages activate once multiple interviews complete)."
    else:
        why_summary = "Waiting for completed interview summaries to identify exit reasons."

    top_action = improvement_actions[0] if improvement_actions else None
    improve_summary = (
        f"Next focus area: {top_action.text}"
        if top_action
        else "Action items appear automatically once summaries finish."
    )

    recent_iv_rows = list(reversed(filtered))[:25]
    recent_interviews = []
    for iv in recent_iv_rows:
        emp = iv.employee
        job = job_by_iv.get(iv.id)
        rev = review_by_iv.get(iv.id)
        has_rep = iv.id in summary_by_iv
        app_stat = rev.approval_status if rev else ("Needs Review" if has_rep else None)
        recent_interviews.append(
            DashboardInterviewItem(
                id=iv.id,
                interview_code=iv.interview_code,
                employee_name=emp.full_name,
                employee_code=emp.employee_code,
                department_name=emp.department.name if emp.department else "General",
                business_unit=emp.business_unit,
                designation=emp.designation,
                reporting_manager=emp.reporting_manager,
                resignation_date=emp.resignation_date,
                last_working_day=emp.last_working_day,
                detected_language=job.detected_language if job else iv.preferred_language,
                has_audio=any(r.deleted_at is None for r in iv.recordings),
                has_report=has_rep,
                approval_status=app_stat,
                created_at=iv.created_at,
                status=iv.status,
            )
        )

    filtered_ids = {iv.id for iv in filtered}
    recent_reviews_rows = db.execute(
        select(HRReview, ExitInterview)
        .join(ExitInterview, HRReview.interview_id == ExitInterview.id)
        .options(joinedload(ExitInterview.employee).joinedload(Employee.department))
        .where(ExitInterview.deleted_at.is_(None))
        .order_by(HRReview.updated_at.desc())
        .limit(12)
    ).all()
    recent_reports = [
        RecentReportItem(
            interview_id=iv.id,
            interview_code=iv.interview_code,
            employee_name=iv.employee.full_name,
            department_name=iv.employee.department.name,
            approval_status=review.approval_status,
            updated_at=review.updated_at,
        )
        for review, iv in recent_reviews_rows
        if iv.id in filtered_ids
    ][:5]

    return DashboardAnalyticsResponse(
        kpis=AnalyticsKPIs(
            total_interviews=total_interviews,
            processed_interviews=processed_count,
            needs_review_count=needs_review_count,
            pending_ai_processing=pending_ai,
            failed_processing_jobs=failed_total,
            approved_reports=approved_reports,
            completion_rate_pct=completion_rate,
            overall_pulse_score=overall_pulse,
            top_driver_label=top_driver.label if top_driver else "No Data Yet",
            top_driver_pct=top_driver.share_pct if top_driver else None,
            action_items_total=sum(a.count for a in improvement_actions),
        ),
        executive_pillars=ExecutivePillars(
            what_summary=what_summary,
            why_summary=why_summary,
            improve_summary=improve_summary,
        ),
        has_cohort_proportions=has_cohort_proportions,
        has_sentiment_scores=has_sentiment_scores,
        filter_options=DashboardFilterOptions(
            business_units=bu_opts,
            departments=dept_opts,
            designations=desig_opts,
            managers=mgr_opts,
            reasons=sorted(reason_opts_set),
            statuses=status_opts,
        ),
        resignation_drivers=resignation_drivers,
        dimension_health=dimension_health,
        department_heatmap=department_heatmap,
        heatmap_reasons=top_reasons,
        department_themes=department_themes,
        language_distribution=language_distribution,
        submission_trend=submission_trend,
        improvement_actions=improvement_actions,
        positive_themes_count=positive_themes_count,
        negative_themes_count=negative_themes_count,
        recent_interviews=recent_interviews,
        recent_reports=recent_reports,
    )


@router.get("/analytics", response_model=DashboardAnalyticsResponse)
def get_dashboard_analytics(
    period_days: int | None = Query(default=None, ge=1, le=3650),
    granularity: str = Query(default="monthly", pattern=r"^(monthly|quarterly)$"),
    bu: str | None = Query(default=None, max_length=120),
    department: str | None = Query(default=None, max_length=120),
    designation: str | None = Query(default=None, max_length=120),
    manager: str | None = Query(default=None, max_length=150),
    reason: str | None = Query(default=None, max_length=120),
    status_filter: str | None = Query(default=None, alias="status", max_length=32),
    search: str | None = Query(default=None, max_length=120),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DashboardAnalyticsResponse:
    """Aggregate filtered HR analytics from completed exit summaries & status telemetry."""
    return compute_dashboard_analytics(
        db,
        period_days=period_days,
        granularity=granularity,
        bu=bu,
        department=department,
        designation=designation,
        manager=manager,
        reason=reason,
        status_filter=status_filter,
        search=search,
    )


_EVIDENCE_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "into", "more", "most",
    "about", "have", "been", "were", "what", "when", "where", "which", "your",
    "their", "employee", "employees", "staff", "company", "review", "provide",
    "implement", "improve", "address", "ensure", "consider", "better", "needs",
    "area", "action", "items", "attention", "feedback", "regarding", "around",
}

_EVIDENCE_SYNONYMS: list[tuple[tuple[str, ...], tuple[str, ...]]] = [
    (("salary", "compensation", "pay", "hike", "ctc", "package", "benefits", "wage", "underpaid"),
     ("salary", "compensation", "pay", "hike", "ctc", "package", "money", "appraisal", "increment", "underpaid")),
    (("work-life", "balance", "hours", "workload", "overtime", "shift", "weekend", "remote", "wfh", "flexibility", "days"),
     ("hours", "balance", "workload", "overtime", "shift", "week", "six days", "6 days", "weekend", "remote", "wfh", "leave", "timing", "long")),
    (("growth", "career", "promotion", "learning", "upskill", "advancement", "training", "role"),
     ("growth", "career", "promotion", "learn", "learning", "training", "skill", "role", "opportunity", "opportunities", "progress")),
    (("manager", "management", "leadership", "lead", "supervisor", "recognition", "support"),
     ("manager", "management", "lead", "team lead", "supervisor", "support", "feedback", "recognition", "micromanage")),
    (("culture", "environment", "policy", "policies", "office", "facility", "strict", "break"),
     ("culture", "environment", "policy", "office", "break", "rule", "strict", "atmosphere", "colleague")),
]


def _extract_evidence_terms(topic: str) -> list[str]:
    words = [w.lower() for w in re.findall(r"[A-Za-z0-9'-]{3,}", topic or "")]
    terms: list[str] = []
    for w in words:
        if w not in _EVIDENCE_STOPWORDS and w not in terms:
            terms.append(w)
    low_topic = (topic or "").lower()
    for triggers, synonyms in _EVIDENCE_SYNONYMS:
        if any(tr in low_topic for tr in triggers):
            for syn in synonyms:
                if syn not in terms:
                    terms.append(syn)
    return terms[:18]


@router.get("/action-evidence", response_model=ActionEvidenceResponse)
def get_action_evidence(
    topic: str = Query(..., min_length=2, max_length=500),
    codes: str | None = Query(default=None, max_length=1000),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ActionEvidenceResponse:
    """Return only interviews that raised an HR Attention point and highlight exact conversation turns."""
    code_list = [c.strip().upper() for c in (codes or "").split(",") if c.strip()]
    topic_norm = _clean_topic_label(topic).lower()

    stmt = (
        select(ExitInterview)
        .options(joinedload(ExitInterview.employee).joinedload(Employee.department))
        .where(ExitInterview.deleted_at.is_(None), ExitInterview.status == "Processed")
        .order_by(ExitInterview.created_at.desc(), ExitInterview.id.desc())
    )
    if code_list:
        stmt = stmt.where(func.upper(ExitInterview.interview_code).in_(code_list))

    candidates = db.scalars(stmt).unique().all()
    iv_ids = [iv.id for iv in candidates]
    if not iv_ids:
        return ActionEvidenceResponse(topic=topic, cases=[])

    summaries = {
        s.interview_id: s
        for s in db.scalars(select(AISummary).where(AISummary.interview_id.in_(iv_ids))).all()
    }
    reviews = {
        r.interview_id: r
        for r in db.scalars(select(HRReview).where(HRReview.interview_id.in_(iv_ids))).all()
    }
    segments_by_iv: dict[int, list[TranscriptSegment]] = defaultdict(list)
    for seg in db.scalars(
        select(TranscriptSegment)
        .where(TranscriptSegment.interview_id.in_(iv_ids))
        .order_by(TranscriptSegment.start_time_sec.asc(), TranscriptSegment.segment_index.asc())
    ).all():
        segments_by_iv[seg.interview_id].append(seg)

    trans_map = {
        t.segment_id: (t.edited_translated_text or t.translated_text)
        for t in db.scalars(select(Translation).where(Translation.interview_id.in_(iv_ids))).all()
    }

    base_terms = _extract_evidence_terms(topic)
    cases: list[EvidenceCaseItem] = []

    for iv in candidates:
        rev = reviews.get(iv.id)
        ai_sum = summaries.get(iv.id)
        payload = (
            (rev.edited_summary_json if rev and rev.edited_summary_json else None)
            or (ai_sum.structured_json if ai_sum else None)
            or {}
        )

        # If caller didn't pass explicit codes, match interviews whose summary includes this topic
        if not code_list and isinstance(payload, dict):
            all_action_texts = " ".join(
                str(x)
                for key in ("areas_requiring_hr_attention", "hr_action_items", "employee_suggestions")
                for x in (payload.get(key) or [])
            ).lower()
            if topic.lower() not in all_action_texts and topic_norm not in all_action_texts:
                continue

        quote_phrases: list[str] = []
        if isinstance(payload, dict):
            for q in payload.get("important_quotes") or []:
                qt = str(q.get("quote") or "").strip() if isinstance(q, dict) else ""
                if len(qt) >= 6:
                    quote_phrases.append(qt)

        iv_segs = segments_by_iv.get(iv.id, [])
        seg_items: list[EvidenceSegmentItem] = []
        any_match = False

        for seg in iv_segs:
            orig = seg.edited_text or seg.original_text
            trans = trans_map.get(seg.id)
            display_txt = trans if (trans and seg.original_language != "en") else orig
            low_txt = f"{display_txt} {orig}".lower()

            matched: list[str] = []
            for qp in quote_phrases:
                if qp.lower() in display_txt.lower() or qp.lower() in orig.lower():
                    matched.append(qp)
            for term in base_terms:
                if re.search(rf"(?<!\w){re.escape(term)}", low_txt) and term not in matched:
                    matched.append(term)

            is_hit = len(matched) > 0
            if is_hit:
                any_match = True

            seg_items.append(
                EvidenceSegmentItem(
                    speaker_label=seg.speaker_label,
                    start_time_sec=seg.start_time_sec,
                    end_time_sec=seg.end_time_sec,
                    timestamp=format_timestamp(seg.start_time_sec),
                    text=display_txt,
                    original_text=orig if display_txt != orig else None,
                    is_match=is_hit,
                    matched_terms=matched,
                )
            )

        # If paraphrase didn't hit literal keywords, still mark EMPLOYEE lines as primary source
        if not any_match:
            for item in seg_items:
                if item.speaker_label == "EMPLOYEE":
                    item.is_match = True

        cases.append(
            EvidenceCaseItem(
                interview_code=iv.interview_code,
                employee_code=iv.employee.employee_code,
                employee_name=iv.employee.full_name,
                department=iv.employee.department.name if iv.employee.department else "General",
                designation=iv.employee.designation,
                segments=seg_items,
            )
        )

    return ActionEvidenceResponse(topic=topic, cases=cases)
