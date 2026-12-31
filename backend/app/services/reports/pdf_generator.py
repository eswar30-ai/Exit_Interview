"""Corporate PDF exit interview report generator using ReportLab."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.graphics.shapes import Circle, Drawing, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.core.config import get_settings
from app.database.base import to_app_timezone, utcnow
from app.schemas.report import FullInterviewReportResponse

NAVY = colors.HexColor("#0F172A")
SLATE = colors.HexColor("#475569")
BLUE = colors.HexColor("#2563EB")
BORDER = colors.HexColor("#CBD5E1")
LIGHT_BG = colors.HexColor("#F8FAFC")


def _safe(value: object) -> str:
    if value is None:
        return "—"
    return escape(str(value))


_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_LEADING_BULLET_RE = re.compile(r"^(?:[-•]+|\*(?!\*))\s*")


def _rich(value: object) -> str:
    """Escape XML entities and convert **bold** Markdown into ReportLab <b> tags."""
    if value is None:
        return "—"
    return _BOLD_RE.sub(r"<b>\1</b>", escape(str(value)))


def _company_logo_drawing(company_name: str) -> Drawing:
    """Create a crisp vector corporate emblem for the PDF header."""
    drawing = Drawing(36, 36)
    drawing.add(Rect(0, 0, 36, 36, rx=7, ry=7, fillColor=NAVY, strokeColor=NAVY))
    drawing.add(Circle(12, 18, 2.5, fillColor=BLUE, strokeColor=BLUE))
    drawing.add(Circle(18, 18, 2.5, fillColor=colors.white, strokeColor=colors.white))
    drawing.add(Circle(24, 18, 2.5, fillColor=colors.white, strokeColor=colors.white))
    initials = "".join(w[0].upper() for w in company_name.split()[:2]) or "HR"
    drawing.add(String(18, 5, initials, fontName="Helvetica-Bold", fontSize=6, fillColor=colors.HexColor("#93C5FD"), textAnchor="middle"))
    return drawing


def generate_exit_interview_pdf(
    report: FullInterviewReportResponse,
    *,
    company_name: str = "Enterprise HR",
    output_path: Path | None = None,
) -> bytes:
    """Render a professional corporate Exit Interview PDF report and optionally save to disk."""
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=f"Exit Interview Report - {report.interview.interview_code}",
        author=company_name,
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "CorpTitle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=16,
        textColor=NAVY,
        spaceAfter=2,
    )
    subtitle_style = ParagraphStyle(
        "CorpSubtitle",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        textColor=SLATE,
    )
    section_style = ParagraphStyle(
        "SectionHeader",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=11,
        textColor=NAVY,
        spaceBefore=10,
        spaceAfter=5,
    )
    body_style = ParagraphStyle(
        "CorpBody",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9.5,
        leading=13.5,
        textColor=NAVY,
    )
    muted_style = ParagraphStyle(
        "CorpMuted",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8.5,
        leading=12,
        textColor=SLATE,
    )

    story: list = []

    tz_name = get_settings().APP_TIMEZONE
    local_now = to_app_timezone(utcnow(), tz_name)
    tz_abbr = local_now.tzname() or tz_name
    generated_at = local_now.strftime(f"%Y-%m-%d %H:%M {tz_abbr}")
    header_table = Table(
        [
            [
                _company_logo_drawing(company_name),
                [
                    Paragraph(f"{_safe(company_name)} — Exit Interview Report", title_style),
                    Paragraph(
                        f"Meeting ID: {_safe(report.interview.interview_code)} · Confidential HR Document · Generated: {generated_at}",
                        subtitle_style,
                    ),
                ],
            ]
        ],
        colWidths=[15 * mm, 159 * mm],
    )
    header_table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LINEBELOW", (0, 0), (-1, 0), 1, BLUE),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 8),
            ]
        )
    )
    story.extend([header_table, Spacer(1, 10)])

    # Employee & Interview Metadata Grid
    emp = report.employee
    iv = report.interview
    def _fmt_local(dt: datetime | None) -> str:
        if dt is None:
            return "Pending"
        loc = to_app_timezone(dt, tz_name)
        return loc.strftime(f"%Y-%m-%d %H:%M {loc.tzname() or tz_abbr}")

    meta_rows = [
        ["Employee ID", _safe(emp.employee_code), "Interview Code", _safe(iv.interview_code)],
        ["Employee Name", _safe(emp.full_name), "Assigned HR", _safe(iv.reviewer_owner)],
        ["Business Unit (BU)", _safe(emp.business_unit), "CTC", _safe(emp.ctc)],
        ["Department", _safe(emp.department), "Submitted At", _fmt_local(iv.submitted_at)],
        ["Designation", _safe(emp.designation), "Processed At", _fmt_local(iv.processed_at)],
        ["Reporting Manager", _safe(emp.reporting_manager), "Language", _safe(iv.detected_language or iv.preferred_language or "Auto")],
        ["Date of Joining", _safe(emp.date_of_joining), "Resignation Date", _safe(emp.resignation_date)],
        ["Last Working Day", _safe(emp.last_working_day), "Approval Status", _safe(report.approval_status)],
    ]
    meta_table = Table(meta_rows, colWidths=[33 * mm, 54 * mm, 33 * mm, 54 * mm])
    meta_table.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                ("TEXTCOLOR", (0, 0), (0, -1), SLATE),
                ("TEXTCOLOR", (2, 0), (2, -1), SLATE),
                ("BACKGROUND", (0, 0), (0, -1), LIGHT_BG),
                ("BACKGROUND", (2, 0), (2, -1), LIGHT_BG),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.extend([meta_table, Spacer(1, 10)])

    summary = report.effective_summary or report.ai_summary

    def add_bullets(heading: str, items: list[str]) -> None:
        story.append(Paragraph(_safe(heading), section_style))
        if not items:
            story.append(Paragraph("Not Discussed", muted_style))
            return
        for item in items:
            clean = _LEADING_BULLET_RE.sub("", str(item or "").strip()).strip()
            if clean:
                story.append(Paragraph(f"&bull; {_rich(clean)}", body_style))

    if summary is None:
        story.append(Paragraph("AI Summary", section_style))
        story.append(Paragraph("AI summary has not been generated for this interview yet.", muted_style))
    else:
        story.append(Paragraph("1. Executive Summary", section_style))
        exec_box = Table([[Paragraph(_rich(summary.executive_summary), body_style)]], colWidths=[174 * mm])
        exec_box.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BG),
                    ("BOX", (0, 0), (-1, -1), 0.75, BORDER),
                    ("TOPPADDING", (0, 0), (-1, -1), 8),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                    ("LEFTPADDING", (0, 0), (-1, -1), 10),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ]
            )
        )
        story.append(exec_box)

        add_bullets("2. Primary Reasons for Resignation", summary.resignation_reasons)

        story.append(Paragraph("3. Detailed Feedback Assessment", section_style))
        feedback_rows = [
            ["Compensation & Salary", Paragraph(_rich(summary.salary_feedback), body_style)],
            ["Career Growth", Paragraph(_rich(summary.career_growth_feedback), body_style)],
            ["Work Environment", Paragraph(_rich(summary.work_environment), body_style)],
            ["Management Feedback", Paragraph(_rich(summary.management_feedback), body_style)],
            ["Team & Colleagues", Paragraph(_rich(summary.team_feedback), body_style)],
            ["Workload & Work-Life Balance", Paragraph(_rich(summary.work_life_balance), body_style)],
            ["Training & Development", Paragraph(_rich(summary.training_development_feedback), body_style)],
        ]
        fb_table = Table(feedback_rows, colWidths=[52 * mm, 122 * mm])
        fb_table.setStyle(
            TableStyle(
                [
                    ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (0, -1), 8.5),
                    ("TEXTCOLOR", (0, 0), (0, -1), SLATE),
                    ("BACKGROUND", (0, 0), (0, -1), LIGHT_BG),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ("LEFTPADDING", (0, 0), (-1, -1), 7),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                ]
            )
        )
        story.append(fb_table)

        add_bullets("4. Employee Suggestions", summary.employee_suggestions)
        add_bullets("5. Positive Feedback", summary.positive_feedback)
        add_bullets("6. Negative Feedback", summary.negative_feedback)
        add_bullets("7. Key Discussion Points", summary.key_discussion_points)
        add_bullets("8. Areas Requiring HR Attention", summary.areas_requiring_hr_attention)
        add_bullets("9. Actionable HR Recommendations", summary.hr_action_items)

        story.append(Paragraph("10. Important Employee Quotes", section_style))
        if summary.important_quotes:
            for q in summary.important_quotes:
                story.append(
                    Paragraph(
                        f"[{_safe(q.timestamp)}] <b>{_safe(q.speaker)}:</b> &ldquo;{_safe(q.quote)}&rdquo;",
                        body_style,
                    )
                )
        else:
            story.append(Paragraph("No direct quotes recorded.", muted_style))

        if summary.conflicting_or_unclear_statements:
            add_bullets("11. Conflicting or Unclear Statements", summary.conflicting_or_unclear_statements)
        if summary.not_discussed:
            add_bullets("12. Topics Not Discussed", summary.not_discussed)

    # HR Observations & Approval Block
    story.append(Paragraph("HR Observations &amp; Corrections", section_style))
    obs_text = report.hr_observations or "None recorded."
    corr_text = report.hr_corrections or "None recorded."
    story.append(Paragraph(f"<b>HR Observations:</b> {_safe(obs_text)}", body_style))
    story.append(Paragraph(f"<b>HR Corrections:</b> {_safe(corr_text)}", body_style))

    story.append(Spacer(1, 8))
    approval_rows = [
        [
            "Approval Status",
            _safe(report.approval_status),
            "Reviewed By",
            _safe(report.reviewer_name),
        ],
        [
            "Approved At",
            _safe(report.approved_at.strftime("%Y-%m-%d %H:%M UTC")) if report.approved_at else "Pending",
            "Report Date",
            generated_at,
        ],
    ]
    app_table = Table(approval_rows, colWidths=[33 * mm, 54 * mm, 33 * mm, 54 * mm])
    app_table.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                ("TEXTCOLOR", (0, 0), (0, -1), SLATE),
                ("TEXTCOLOR", (2, 0), (2, -1), SLATE),
                ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BG),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(app_table)

    doc.build(story)
    pdf_bytes = buf.getvalue()
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(pdf_bytes)
    return pdf_bytes
