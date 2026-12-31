"""HR dashboard KPI, filtered analytics, heatmap, and activity summary schemas."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field

from app.database.base import UTCDatetime


class DashboardKPIs(BaseModel):
    total_resigned_employees: int
    total_interviews: int
    processed_interviews: int
    needs_review_count: int = 0
    pending_ai_processing: int
    failed_processing_jobs: int


class DashboardInterviewItem(BaseModel):
    id: int
    interview_code: str
    employee_name: str
    employee_code: str
    department_name: str
    business_unit: str | None = None
    designation: str = ""
    reporting_manager: str | None = None
    resignation_date: date | None = None
    last_working_day: date | None = None
    detected_language: str | None = None
    has_audio: bool = False
    has_report: bool = False
    approval_status: str | None = None
    created_at: UTCDatetime
    status: str


class RecentReportItem(BaseModel):
    interview_id: int
    interview_code: str
    employee_name: str
    department_name: str
    approval_status: str
    updated_at: UTCDatetime


class StatusCount(BaseModel):
    status: str
    count: int


class DashboardActivityItem(BaseModel):
    id: int
    actor_email: str | None
    action: str
    resource_type: str
    resource_id: str | None
    created_at: UTCDatetime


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
    share_pct: float | None = None
    sample_codes: list[str]


class DimensionHealthItem(BaseModel):
    dimension: str
    positive_count: int
    concern_count: int
    neutral_count: int
    not_discussed_count: int
    health_score: int | None = None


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
    priority: str = "Standard"
    text: str
    count: int
    sample_codes: list[str]


class HeatmapCell(BaseModel):
    reason: str
    count: int
    intensity: str  # "None" | "Low" | "Medium" | "High"


class DepartmentHeatmapRow(BaseModel):
    department: str
    cells: list[HeatmapCell]


class StackedThemeItem(BaseModel):
    theme: str
    count: int


class DepartmentThemeBar(BaseModel):
    department: str
    total: int
    themes: list[StackedThemeItem]


class DashboardFilterOptions(BaseModel):
    business_units: list[str] = Field(default_factory=list)
    departments: list[str] = Field(default_factory=list)
    designations: list[str] = Field(default_factory=list)
    managers: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    statuses: list[str] = Field(default_factory=list)


class AnalyticsKPIs(BaseModel):
    total_interviews: int
    processed_interviews: int
    needs_review_count: int = 0
    pending_ai_processing: int
    failed_processing_jobs: int
    approved_reports: int
    completion_rate_pct: float | None = None
    overall_pulse_score: int | None = None
    top_driver_label: str
    top_driver_pct: float | None = None
    action_items_total: int


class DashboardAnalyticsResponse(BaseModel):
    kpis: AnalyticsKPIs
    executive_pillars: ExecutivePillars
    has_cohort_proportions: bool = False
    has_sentiment_scores: bool = False
    filter_options: DashboardFilterOptions = Field(default_factory=DashboardFilterOptions)
    resignation_drivers: list[AnalyticsTopicCount]
    dimension_health: list[DimensionHealthItem]
    department_heatmap: list[DepartmentHeatmapRow] = Field(default_factory=list)
    heatmap_reasons: list[str] = Field(default_factory=list)
    department_themes: list[DepartmentThemeBar] = Field(default_factory=list)
    language_distribution: list[LanguageCountItem]
    submission_trend: list[TrendPoint]
    improvement_actions: list[ActionInsightItem]
    positive_themes_count: int
    negative_themes_count: int
    recent_interviews: list[DashboardInterviewItem]
    recent_reports: list[RecentReportItem]


class EvidenceSegmentItem(BaseModel):
    speaker_label: str
    start_time_sec: float
    end_time_sec: float
    timestamp: str
    text: str
    original_text: str | None = None
    is_match: bool = False
    matched_terms: list[str] = Field(default_factory=list)


class EvidenceCaseItem(BaseModel):
    interview_code: str
    employee_code: str
    employee_name: str
    department: str
    designation: str
    segments: list[EvidenceSegmentItem]


class ActionEvidenceResponse(BaseModel):
    topic: str
    cases: list[EvidenceCaseItem]
