"""HR Analytics AI Assistant API backed by Groq dual-key/dual-model fallback."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.api.dashboard import compute_dashboard_analytics
from app.api.deps import get_client_ip, get_current_user, write_audit_log
from app.database.session import get_db
from app.models.employee import Employee
from app.models.interview import ExitInterview
from app.models.nlp import AISummary, HRReview
from app.models.user import User
from app.services.assistant.groq_assistant import (
    AssistantUnavailableError,
    GroqAssistantService,
)

router = APIRouter(prefix="/assistant", tags=["HR Assistant"])


def get_groq_assistant() -> GroqAssistantService:
    """Dependency returning GroqAssistantService (overridable in tests)."""
    return GroqAssistantService()


class AssistantMessage(BaseModel):
    role: str = Field(pattern=r"^(user|assistant)$")
    content: str = Field(min_length=1, max_length=3000)


class AssistantFilters(BaseModel):
    period_days: int | None = None
    bu: str | None = None
    department: str | None = None
    designation: str | None = None
    manager: str | None = None
    reason: str | None = None
    status: str | None = None


class AssistantChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    history: list[AssistantMessage] = Field(default_factory=list, max_length=12)
    filters: AssistantFilters = Field(default_factory=AssistantFilters)


class AssistantChatResponse(BaseModel):
    reply: str
    suggested_prompts: list[str] = Field(default_factory=list)


@router.post("/chat", response_model=AssistantChatResponse)
def chat_with_hr_assistant(
    payload: AssistantChatRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    assistant: GroqAssistantService = Depends(get_groq_assistant),
) -> AssistantChatResponse:
    """Answer HR & leadership questions using live filtered exit-interview KPIs and insights."""
    f = payload.filters
    analytics = compute_dashboard_analytics(
        db,
        period_days=f.period_days,
        bu=f.bu,
        department=f.department,
        designation=f.designation,
        manager=f.manager,
        reason=f.reason,
        status_filter=f.status,
    )

    recent_cases = []
    summaries = (
        db.scalars(
            select(AISummary)
            .join(ExitInterview, AISummary.interview_id == ExitInterview.id)
            .where(ExitInterview.deleted_at.is_(None), AISummary.status == "Completed")
            .order_by(AISummary.generated_at.desc())
            .limit(8)
        )
        .all()
    )
    iv_map = {
        iv.id: iv
        for iv in db.scalars(
            select(ExitInterview)
            .options(joinedload(ExitInterview.employee).joinedload(Employee.department))
            .where(ExitInterview.deleted_at.is_(None))
        )
        .unique()
        .all()
    }
    rev_map = {r.interview_id: r for r in db.scalars(select(HRReview)).all()}
    for s in summaries:
        iv = iv_map.get(s.interview_id)
        if not iv:
            continue
        rev = rev_map.get(iv.id)
        eff = (rev.edited_summary_json if rev and rev.edited_summary_json else s.structured_json) or {}
        recent_cases.append(
            {
                "interview_code": iv.interview_code,
                "department": iv.employee.department.name if iv.employee.department else "General",
                "designation": iv.employee.designation,
                "executive_summary": eff.get("executive_summary"),
                "resignation_reasons": eff.get("resignation_reasons"),
                "hr_action_items": eff.get("hr_action_items"),
            }
        )

    context_snapshot = {
        "kpis": analytics.kpis.model_dump(),
        "has_cohort_proportions": analytics.has_cohort_proportions,
        "resignation_drivers": [d.model_dump() for d in analytics.resignation_drivers],
        "department_heatmap": [row.model_dump() for row in analytics.department_heatmap],
        "improvement_actions": [a.model_dump() for a in analytics.improvement_actions[:10]],
        "recent_case_summaries": recent_cases,
    }

    system_prompt = (
        "You are ExitPulse HR Copilot, a concise, helpful executive HR analytics assistant. "
        "Answer questions strictly from the provided Exit Interview data JSON. "
        "Use clear, simple English with bullet points and exact numbers only when present in the data. "
        "Never invent percentages, sentiment scores, or employee details not shown in the data. "
        "Never mention internal model names, API keys, servers, or technical pipeline details.\n\n"
        f"LIVE DATA CONTEXT:\n{json.dumps(context_snapshot, default=str)}"
    )

    messages = [{"role": "system", "content": system_prompt}]
    for h in payload.history[-8:]:
        messages.append({"role": h.role, "content": h.content})
    messages.append({"role": "user", "content": payload.message.strip()})

    try:
        reply = assistant.chat(messages=messages)
    except AssistantUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

    write_audit_log(
        db,
        action="assistant.chat",
        resource_type="analytics",
        resource_id="dashboard",
        actor=current_user,
        details={"fallback_used": reply.slot_used == 2},
        ip_address=get_client_ip(request),
    )
    db.commit()

    return AssistantChatResponse(
        reply=reply.content,
        suggested_prompts=[
            "What are the top reasons employees leave?",
            "Which department needs urgent HR attention?",
            "Summarize recommended actions for HR",
        ],
    )
