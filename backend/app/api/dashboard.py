"""HR Dashboard KPI and summary endpoints."""

from __future__ import annotations

from collections import defaultdict
import re

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import get_current_user
from app.database.session import get_db
from app.models.audit import AuditLog
from app.models.employee import Employee
from app.models.interview import ExitInterview
from app.models.nlp import AISummary, HRReview, TranscriptionJob
from app.models.user import User
from app.schemas.dashboard import (
    ActionInsightItem,
    AnalyticsKPIs,
    AnalyticsTopicCount,
    DashboardActivityItem,
    DashboardAnalyticsResponse,
    DashboardInterviewItem,
    DashboardKPIs,
    DashboardSummaryResponse,
    DimensionHealthItem,
    ExecutivePillars,
    LanguageCountItem,
    RecentReportItem,
    StatusCount,
    TrendPoint,
)

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


@router.get("/summary", response_model=DashboardSummaryResponse)
def get_dashboard_summary(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DashboardSummaryResponse:
    """Return HR dashboard KPIs, status distribution, recent audio uploads, and recent reports."""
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
    ("Compensation & Salary", ("salary", "compensation", "pay", "hike", "package", "bonus", "wages", "offer", "ctc", "lpa")),
    ("Career Growth & Promotion", ("growth", "career", "promotion", "advancement", "learning", "upskill", "role clarity", "opportunity")),
    ("Work-Life Balance & Hours", ("work-life", "work life", "balance", "hours", "six day", "6-day", "shift", "overtime", "burnout", "remote", "wfh")),
    ("Management & Leadership", ("manager", "management", "leadership", "lead", "supervisor", "micromanag", "recognition")),
    ("Work Environment & Policy", ("environment", "culture", "policy", "strict", "break", "commute", "office", "tooling", "facility")),
    ("Relocation & Personal", ("relocat", "family", "personal", "health", "higher studies", "city")),
]

_POSITIVE_CUES = (
    "satisfied", "good", "supportive", "positive", "happy", "helpful", "enjoyed",
    "collaborative", "strong", "balanced", "transparent", "appreciate", "friendly",
    "great", "growth", "fair", "encouraging", "smooth",
)
_CONCERN_CUES = (
    "dissatisfied", "unsatisfied", "not satisfied", "less", "low", "below", "lag",
    "strict", "concern", "lack", "limited", "issue", "problem", "slow", "insufficient",
    "unfair", "overwork", "burnout", "frustrat", "rigid", "unclear", "gap", "no clarity",
    "comparing", "six days", "6 days",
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
    return _clean_topic_label(raw) or "Other Reason"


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


@router.get("/analytics", response_model=DashboardAnalyticsResponse)
def get_dashboard_analytics(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DashboardAnalyticsResponse:
    """Aggregate ML insights (What, Why, What to Improve) from AI summaries & pipeline telemetry."""
    interviews = (
        db.scalars(
            select(ExitInterview)
            .options(joinedload(ExitInterview.employee).joinedload(Employee.department))
            .where(ExitInterview.deleted_at.is_(None))
            .order_by(ExitInterview.created_at.asc(), ExitInterview.id.asc())
        )
        .all()
    )
    total_interviews = len(interviews)
    processed_count = sum(1 for iv in interviews if iv.status == "Processed")
    pending_ai = sum(1 for iv in interviews if iv.status in {"Pending", "Queued", "Processing"})

    failed_jobs = (
        db.scalar(select(func.count(TranscriptionJob.id)).where(TranscriptionJob.status == "Failed"))
        or 0
    )
    failed_interviews = sum(1 for iv in interviews if iv.status == "Failed")
    failed_total = max(failed_jobs, failed_interviews)

    approved_reports = (
        db.scalar(
            select(func.count(HRReview.id))
            .join(ExitInterview, HRReview.interview_id == ExitInterview.id)
            .where(ExitInterview.deleted_at.is_(None), HRReview.approval_status == "Approved")
        )
        or 0
    )

    completion_rate = round((processed_count / total_interviews) * 100.0, 1) if total_interviews else 0.0

    # Pull completed AI summaries + effective HR edits
    iv_by_id = {iv.id: iv for iv in interviews}
    summaries = db.scalars(
        select(AISummary)
        .join(ExitInterview, AISummary.interview_id == ExitInterview.id)
        .where(ExitInterview.deleted_at.is_(None), AISummary.status == "Completed")
    ).all()
    reviews = db.scalars(
        select(HRReview)
        .join(ExitInterview, HRReview.interview_id == ExitInterview.id)
        .where(ExitInterview.deleted_at.is_(None))
    ).all()
    review_by_iv = {r.interview_id: r for r in reviews}

    driver_counts: dict[str, int] = defaultdict(int)
    driver_codes: dict[str, list[str]] = defaultdict(list)

    dim_fields: list[tuple[str, str]] = [
        ("Compensation & Salary", "salary_feedback"),
        ("Career Growth", "career_growth_feedback"),
        ("Work Environment", "work_environment"),
        ("Management Support", "management_feedback"),
        ("Team Collaboration", "team_feedback"),
        ("Work-Life Balance", "work_life_balance"),
        ("Training & Development", "training_development_feedback"),
    ]
    dim_stats: dict[str, dict[str, int]] = {
        label: {"positive": 0, "concern": 0, "neutral": 0, "not_discussed": 0}
        for label, _ in dim_fields
    }

    action_groups: dict[tuple[str, str], dict] = {}
    positive_themes_count = 0
    negative_themes_count = 0

    for s in summaries:
        iv = iv_by_id.get(s.interview_id)
        code = iv.interview_code if iv else f"IV-{s.interview_id}"
        rev = review_by_iv.get(s.interview_id)
        payload = (rev.edited_summary_json if rev and rev.edited_summary_json else s.structured_json) or {}
        if not isinstance(payload, dict):
            continue

        seen_drivers_for_iv: set[str] = set()
        for reason in payload.get("resignation_reasons") or []:
            if _is_placeholder_text(str(reason)):
                continue
            bucket = _bucket_driver_label(str(reason))
            if _is_placeholder_text(bucket):
                continue
            if bucket not in seen_drivers_for_iv:
                seen_drivers_for_iv.add(bucket)
                driver_counts[bucket] += 1
                if code not in driver_codes[bucket]:
                    driver_codes[bucket].append(code)

        for label, field_key in dim_fields:
            sentiment = _classify_dimension_sentiment(str(payload.get(field_key) or ""))
            dim_stats[label][sentiment] += 1

        positive_themes_count += sum(1 for item in (payload.get("positive_feedback") or []) if not _is_placeholder_text(str(item)))
        negative_themes_count += sum(1 for item in (payload.get("negative_feedback") or []) if not _is_placeholder_text(str(item)))

        for category, json_key in (
            ("HR Action", "hr_action_items"),
            ("Attention Area", "areas_requiring_hr_attention"),
            ("Suggestion", "employee_suggestions"),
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
                        "text": cleaned,
                        "count": 1,
                        "codes": [code],
                    }
                else:
                    entry["count"] += 1
                    if code not in entry["codes"]:
                        entry["codes"].append(code)

    total_driver_mentions = max(1, sum(driver_counts.values()))
    resignation_drivers = [
        AnalyticsTopicCount(
            label=label,
            count=cnt,
            share_pct=round((cnt / total_driver_mentions) * 100.0, 1),
            sample_codes=driver_codes[label][:4],
        )
        for label, cnt in sorted(driver_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:7]
    ]

    dimension_health: list[DimensionHealthItem] = []
    scored_dims: list[int] = []
    for label, _ in dim_fields:
        st = dim_stats[label]
        discussed = st["positive"] + st["concern"] + st["neutral"]
        if discussed > 0:
            score = round(((st["positive"] * 100 + st["neutral"] * 55 + st["concern"] * 15) / discussed))
            scored_dims.append(score)
        else:
            score = 0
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
    overall_pulse = round(sum(scored_dims) / len(scored_dims)) if scored_dims else 0

    # Language mix from latest completed job per interview
    latest_jobs = db.scalars(
        select(TranscriptionJob)
        .where(TranscriptionJob.status == "Completed")
        .order_by(TranscriptionJob.id.desc())
    ).all()
    seen_iv_job: set[int] = set()
    lang_counts: dict[str, int] = defaultdict(int)
    for job in latest_jobs:
        if job.interview_id in seen_iv_job or job.interview_id not in iv_by_id:
            continue
        seen_iv_job.add(job.interview_id)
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

    # Daily / Monthly submission trend
    span_days = 0
    if len(interviews) >= 2:
        span_days = (interviews[-1].created_at.date() - interviews[0].created_at.date()).days
    fmt = "%Y-%m" if span_days > 45 else "%b %d"
    trend_buckets: dict[str, dict[str, int]] = {}
    for iv in interviews:
        period = iv.created_at.strftime(fmt)
        if period not in trend_buckets:
            trend_buckets[period] = {"submitted": 0, "processed": 0}
        trend_buckets[period]["submitted"] += 1
        if iv.status == "Processed":
            trend_buckets[period]["processed"] += 1
    submission_trend = [
        TrendPoint(period=p, submitted=v["submitted"], processed=v["processed"])
        for p, v in list(trend_buckets.items())[-10:]
    ]

    sorted_actions = sorted(
        action_groups.values(),
        key=lambda item: (-item["count"], item["category"] != "HR Action", item["text"]),
    )[:20]
    improvement_actions = [
        ActionInsightItem(
            category=item["category"],
            text=item["text"],
            count=item["count"],
            sample_codes=item["codes"][:3],
        )
        for item in sorted_actions
    ]

    # Executive Pillars: What / Why / What to Improve (clear, simple English)
    lang_list = ", ".join(item.language for item in language_distribution[:3]) or "Pending"
    what_summary = (
        f"{processed_count} of {total_interviews} exit interviews are complete ({completion_rate}%). Main languages: {lang_list}."
        if total_interviews
        else "No exit interviews yet. Results will show here automatically."
    )

    top_driver = resignation_drivers[0] if resignation_drivers else None
    weakest_dims = sorted([d for d in dimension_health if (d.positive_count + d.concern_count + d.neutral_count) > 0], key=lambda d: d.health_score)
    weakest_text = f" Lowest score is {weakest_dims[0].dimension} ({weakest_dims[0].health_score}/100)." if weakest_dims else ""
    why_summary = (
        f"Most people leave for {top_driver.label} ({top_driver.share_pct}%).{weakest_text}"
        if top_driver
        else "Waiting for finished interviews to show why people leave."
    )

    top_action = improvement_actions[0] if improvement_actions else None
    improve_summary = (
        f"First step to take: {top_action.text}"
        if top_action
        else "Ideas to improve will show here once interviews finish."
    )

    recent_iv_rows = list(reversed(interviews))[:25]
    recent_interviews = [
        DashboardInterviewItem(
            id=iv.id,
            interview_code=iv.interview_code,
            employee_name=iv.employee.full_name,
            employee_code=iv.employee.employee_code,
            department_name=iv.employee.department.name,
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
        .limit(5)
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

    return DashboardAnalyticsResponse(
        kpis=AnalyticsKPIs(
            total_interviews=total_interviews,
            processed_interviews=processed_count,
            pending_ai_processing=pending_ai,
            failed_processing_jobs=failed_total,
            approved_reports=approved_reports,
            completion_rate_pct=completion_rate,
            overall_pulse_score=overall_pulse,
            top_driver_label=top_driver.label if top_driver else "No Data Yet",
            top_driver_pct=top_driver.share_pct if top_driver else 0.0,
            action_items_total=sum(a.count for a in improvement_actions),
        ),
        executive_pillars=ExecutivePillars(
            what_summary=what_summary,
            why_summary=why_summary,
            improve_summary=improve_summary,
        ),
        resignation_drivers=resignation_drivers,
        dimension_health=dimension_health,
        language_distribution=language_distribution,
        submission_trend=submission_trend,
        improvement_actions=improvement_actions,
        positive_themes_count=positive_themes_count,
        negative_themes_count=negative_themes_count,
        recent_interviews=recent_interviews,
        recent_reports=recent_reports,
    )
