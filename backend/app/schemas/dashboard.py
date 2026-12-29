"""HR dashboard KPI and activity summary schemas."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class DashboardKPIs(BaseModel):
    total_resigned_employees: int
    total_interviews: int
    processed_interviews: int
    pending_ai_processing: int
    failed_processing_jobs: int


class DashboardInterviewItem(BaseModel):
    id: int
    interview_code: str
    employee_name: str
    employee_code: str
    department_name: str
    created_at: datetime
    status: str


class RecentReportItem(BaseModel):
    interview_id: int
    interview_code: str
    employee_name: str
    department_name: str
    approval_status: str
    updated_at: datetime


class StatusCount(BaseModel):
    status: str
    count: int


class DashboardActivityItem(BaseModel):
    id: int
    actor_email: str | None
    action: str
    resource_type: str
    resource_id: str | None
    created_at: datetime


class DashboardSummaryResponse(BaseModel):
    kpis: DashboardKPIs
    status_breakdown: list[StatusCount]
    recent_interviews: list[DashboardInterviewItem]
    recent_reports: list[RecentReportItem]
    recent_activity: list[DashboardActivityItem]


class ExecutivePillars(BaseModel):
    what_summary: str
    why_summary: str
    improve_summary: str


class AnalyticsTopicCount(BaseModel):
    label: str
    count: int
    share_pct: float
    sample_codes: list[str]


class DimensionHealthItem(BaseModel):
    dimension: str
    positive_count: int
    concern_count: int
    neutral_count: int
    not_discussed_count: int
    health_score: int


class LanguageCountItem(BaseModel):
    language: str
    count: int
    share_pct: float


class TrendPoint(BaseModel):
    period: str
    submitted: int
    processed: int


class ActionInsightItem(BaseModel):
    category: str
    text: str
    count: int
    sample_codes: list[str]


class AnalyticsKPIs(BaseModel):
    total_interviews: int
    processed_interviews: int
    pending_ai_processing: int
    failed_processing_jobs: int
    approved_reports: int
    completion_rate_pct: float
    overall_pulse_score: int
    top_driver_label: str
    top_driver_pct: float
    action_items_total: int


class DashboardAnalyticsResponse(BaseModel):
    kpis: AnalyticsKPIs
    executive_pillars: ExecutivePillars
    resignation_drivers: list[AnalyticsTopicCount]
    dimension_health: list[DimensionHealthItem]
    language_distribution: list[LanguageCountItem]
    submission_trend: list[TrendPoint]
    improvement_actions: list[ActionInsightItem]
    positive_themes_count: int
    negative_themes_count: int
    recent_interviews: list[DashboardInterviewItem]
    recent_reports: list[RecentReportItem]
