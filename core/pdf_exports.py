from io import BytesIO
import os
from django.conf import settings
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Image as RLImage, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _get_logo_flowable(school, size: int = 46):
    logo_path = None
    if school and getattr(school, "logo", None):
        try:
            if school.logo.path and os.path.exists(school.logo.path):
                logo_path = school.logo.path
        except Exception:
            pass
    if not logo_path:
        for candidate in [
            os.path.join(settings.BASE_DIR, "static", "images", "mb_logo.png"),
            os.path.join(settings.BASE_DIR, "core", "static", "images", "mb_logo.png"),
            os.path.join(getattr(settings, "STATIC_ROOT", "") or "", "images", "mb_logo.png"),
        ]:
            if candidate and os.path.exists(candidate):
                logo_path = candidate
                break
    if logo_path:
        try:
            return RLImage(logo_path, width=size, height=size)
        except Exception:
            return ""
    return ""


def build_student_roster_pdf(school, students, roster_subtitle: str = "") -> bytes:
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=36,
        rightMargin=36,
        topMargin=36,
        bottomMargin=36,
    )
    styles = getSampleStyleSheet()
    elements = []

    school_name = school.name if school else "School"
    meta_text = (
        f"{roster_subtitle or 'All Classes'} &bull; "
        f"Total Students: {len(students)} &bull; "
        f"Generated: {timezone.localtime().strftime('%Y-%m-%d %H:%M')}"
    )

    logo_img = _get_logo_flowable(school, size=46)
    header_tbl = Table(
        [
            [
                logo_img,
                [
                    Paragraph(f"<b>{school_name} — Student Roster</b>", styles["Title"]),
                    Paragraph(meta_text, styles["Normal"]),
                ],
            ]
        ],
        colWidths=[56, 464],
    )
    header_tbl.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )
    elements.append(header_tbl)
    elements.append(Spacer(1, 14))

    table_data = [["S/N", "Admission Number", "Student Name"]]
    for idx, st in enumerate(students, start=1):
        full_name = " ".join(
            part for part in [st.first_name, st.middle_name, st.last_name] if part
        )
        table_data.append([str(idx), st.admission_number, full_name])

    tbl = Table(table_data, colWidths=[45, 145, 330], repeatRows=1)
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0F172A")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, 0), 10),
                ("FONTSIZE", (0, 1), (-1, -1), 10),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    elements.append(tbl)
    doc.build(elements)
    return buffer.getvalue()