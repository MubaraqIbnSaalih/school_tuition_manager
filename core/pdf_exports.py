from io import BytesIO
import os

from django.conf import settings
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import (
    Image as RLImage,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

DEFAULT_PRIMARY_HEX = "#1F5E34"
DEFAULT_SECONDARY_HEX = "#E06016"
SLATE_DARK_HEX = "#0F172A"
MUTED_SLATE_HEX = "#64748B"
BORDER_GRAY_HEX = "#CBD5E1"
ZEBRA_BG_HEX = "#F8FAFC"
SUBTITLE_TEXT_HEX = "#F1F5F9"

FOOTER_TEXT = (
    "TAMS — Tuition &amp; Academic Management for Schools "
    "&bull; Created by Matrix Bolt Technologies"
)


def _clean_hex(raw: str | None, fallback: str) -> str:
    val = (raw or "").strip()
    if not val:
        return fallback
    if not val.startswith("#"):
        val = f"#{val}"
    hex_part = val[1:]
    if len(hex_part) == 3 and all(c in "0123456789abcdefABCDEF" for c in hex_part):
        return "#" + "".join(ch * 2 for ch in hex_part).upper()
    if len(hex_part) == 6 and all(c in "0123456789abcdefABCDEF" for c in hex_part):
        return val.upper()
    return fallback


def _school_palette(school) -> tuple[colors.Color, colors.Color]:
    primary = colors.HexColor(_clean_hex(getattr(school, "primary_color", None), DEFAULT_PRIMARY_HEX))
    secondary = colors.HexColor(
        _clean_hex(getattr(school, "secondary_color", None), DEFAULT_SECONDARY_HEX)
    )
    return primary, secondary


def _find_static_image(filename: str) -> str | None:
    search_roots = [
        os.path.join(settings.BASE_DIR, "static", "images", filename),
        os.path.join(settings.BASE_DIR, "core", "static", "images", filename),
    ]
    static_root = getattr(settings, "STATIC_ROOT", None)
    if static_root:
        search_roots.append(os.path.join(static_root, "images", filename))

    for path in search_roots:
        if path and os.path.exists(path):
            return path
    return None


def _resolve_logo_path(school) -> str | None:
    logo_field = getattr(school, "logo", None) if school else None
    if logo_field:
        try:
            logo_path = logo_field.path
            if logo_path and os.path.exists(logo_path):
                return logo_path
        except Exception:
            pass

    school_name = (getattr(school, "name", "") or "").lower()
    if "matrix bolt" in school_name:
        crest = _find_static_image("matrix_bolt_college_crest.png")
        if crest:
            return crest

    return _find_static_image("tams_logo.png")


def _get_logo_flowable(school, size: int = 44):
    logo_path = _resolve_logo_path(school)
    if not logo_path:
        return ""
    try:
        return RLImage(logo_path, width=size, height=size, kind="proportional")
    except Exception:
        return ""


def _draw_watermark(canvas_obj, doc, watermark_text: str | None, watermark_color: colors.Color | None = None):
    if not watermark_text:
        return
    canvas_obj.saveState()
    width, height = doc.pagesize
    canvas_obj.setFont("Helvetica-Bold", 54)
    canvas_obj.setFillColor(watermark_color or colors.HexColor(SLATE_DARK_HEX))
    try:
        canvas_obj.setFillAlpha(0.13)
    except Exception:
        pass
    canvas_obj.translate(width / 2.0, height / 2.0)
    canvas_obj.rotate(32)
    canvas_obj.drawCentredString(0, 0, watermark_text.upper())
    canvas_obj.restoreState()


def _build_document(
    buffer: BytesIO,
    pagesize,
    margins: tuple[int, int, int, int] = (32, 32, 32, 32),
    watermark_text: str | None = None,
    watermark_color: colors.Color | None = None,
) -> SimpleDocTemplate:
    left, right, top, bottom = margins
    doc = SimpleDocTemplate(
        buffer,
        pagesize=pagesize,
        leftMargin=left,
        rightMargin=right,
        topMargin=top,
        bottomMargin=bottom,
    )
    doc._tams_watermark_text = watermark_text
    doc._tams_watermark_color = watermark_color
    return doc


def _build_banner(school, title_text: str, meta_text: str, total_width: float) -> Table:
    styles = getSampleStyleSheet()
    primary_color, _ = _school_palette(school)

    school_name = (getattr(school, "name", "") or "").strip() or "TAMS School"
    motto = (getattr(school, "motto", "") or "").strip()
    address = (getattr(school, "address", "") or "").strip()

    title_style = ParagraphStyle(
        "TamsBannerTitle",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=13,
        leading=16,
        textColor=colors.white,
        spaceAfter=2,
    )
    meta_style = ParagraphStyle(
        "TamsBannerMeta",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8.5,
        leading=11.5,
        textColor=colors.HexColor(SUBTITLE_TEXT_HEX),
    )

    school_heading = school_name if not motto else f"{school_name} — <i>{motto}</i>"
    right_col = [
        Paragraph(f"<b>{school_heading}</b>", title_style),
        Paragraph(f"<b>{title_text}</b> &bull; {meta_text}", meta_style),
    ]
    if address:
        right_col.append(Paragraph(address, meta_style))

    logo_flowable = _get_logo_flowable(school, size=44)
    logo_col_width = 56
    banner = Table(
        [[logo_flowable, right_col]],
        colWidths=[logo_col_width, max(120, total_width - logo_col_width)],
    )
    banner.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), primary_color),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    return banner


def _build_footer(styles) -> Paragraph:
    footer_style = ParagraphStyle(
        "TamsFooter",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=7.5,
        textColor=colors.HexColor(MUTED_SLATE_HEX),
        alignment=2,
    )
    return Paragraph(FOOTER_TEXT, footer_style)


def _standard_table_style(
    header_bg: colors.Color,
    font_size: float = 9.0,
    cell_pad_v: int = 6,
    cell_pad_h: int = 7,
    extra_commands: list | None = None,
) -> TableStyle:
    commands = [
        ("BACKGROUND", (0, 0), (-1, 0), header_bg),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, 0), font_size),
        ("FONTSIZE", (0, 1), (-1, -1), font_size),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor(ZEBRA_BG_HEX)]),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor(BORDER_GRAY_HEX)),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), cell_pad_v),
        ("BOTTOMPADDING", (0, 0), (-1, -1), cell_pad_v),
        ("LEFTPADDING", (0, 0), (-1, -1), cell_pad_h),
        ("RIGHTPADDING", (0, 0), (-1, -1), cell_pad_h),
    ]
    if extra_commands:
        commands.extend(extra_commands)
    return TableStyle(commands)


def _format_student_name(student) -> str:
    return " ".join(
        part
        for part in [
            getattr(student, "first_name", ""),
            getattr(student, "middle_name", ""),
            getattr(student, "last_name", ""),
        ]
        if part
    ).strip()


def _now_formatted() -> str:
    return timezone.localtime(timezone.now()).strftime("%Y-%m-%d %H:%M")


def build_student_roster_pdf(
    school,
    students,
    roster_subtitle: str = "",
    watermark_text: str | None = None,
) -> bytes:
    buffer = BytesIO()
    pagesize = A4
    margins = (36, 36, 36, 36)
    usable_width = pagesize[0] - margins[0] - margins[1]
    primary_color, _ = _school_palette(school)
    effective_wm = watermark_text if watermark_text is not None else getattr(school, "name", None)

    doc = _build_document(
        buffer,
        pagesize=pagesize,
        margins=margins,
        watermark_text=effective_wm,
        watermark_color=primary_color,
    )
    styles = getSampleStyleSheet()

    meta_text = (
        f"{roster_subtitle or 'All Classes'} &bull; "
        f"Total Students: {len(students)} &bull; "
        f"Generated: {_now_formatted()}"
    )

    elements = [
        _build_banner(school, "Student Roster", meta_text, total_width=usable_width),
        Spacer(1, 14),
    ]

    table_data = [["S/N", "Admission Number", "Student Name"]]
    for idx, student in enumerate(students, start=1):
        table_data.append([
            str(idx),
            getattr(student, "admission_number", "") or "—",
            _format_student_name(student) or "—",
        ])

    tbl = Table(table_data, colWidths=[45, 145, usable_width - 190], repeatRows=1)
    tbl.setStyle(
        _standard_table_style(
            header_bg=primary_color,
            font_size=10.0,
            cell_pad_v=6,
            cell_pad_h=8,
            extra_commands=[("ALIGN", (0, 0), (0, -1), "CENTER")],
        )
    )

    elements.append(tbl)
    elements.append(Spacer(1, 10))
    elements.append(_build_footer(styles))

    doc.build(
        elements,
        onFirstPage=lambda c, d: _draw_watermark(c, d, d._tams_watermark_text, d._tams_watermark_color),
        onLaterPages=lambda c, d: _draw_watermark(c, d, d._tams_watermark_text, d._tams_watermark_color),
    )
    return buffer.getvalue()


def build_ss1_placement_pdf(
    school,
    placement_data: dict,
    filters_summary: str = "",
    watermark_text: str | None = None,
) -> bytes:
    buffer = BytesIO()
    pagesize = landscape(A4)
    margins = (28, 28, 28, 28)
    usable_width = pagesize[0] - margins[0] - margins[1]
    primary_color, _ = _school_palette(school)
    effective_wm = watermark_text if watermark_text is not None else getattr(school, "name", None)

    doc = _build_document(
        buffer,
        pagesize=pagesize,
        margins=margins,
        watermark_text=effective_wm,
        watermark_color=primary_color,
    )
    styles = getSampleStyleSheet()
    body_style = ParagraphStyle(
        "TamsPlacementBody",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8.5,
        leading=11,
        textColor=colors.HexColor(SLATE_DARK_HEX),
    )

    term_obj = placement_data.get("term")
    term_label = str(term_obj) if term_obj else "JSS 3 Third Term"
    show_cgpa = getattr(school, "show_cgpa_on_reports", True) if school else True

    meta_text = (
        f"Term: {term_label} &bull; "
        f"Filters: {filters_summary or 'All JSS 3 Students'} &bull; "
        f"Listed: {placement_data.get('filtered_count', 0)} &bull; "
        f"Generated: {_now_formatted()}"
    )

    elements = [
        _build_banner(
            school,
            "SS 1 Stream Placement Advisory",
            meta_text,
            total_width=usable_width,
        ),
        Spacer(1, 12),
    ]

    gpa_header = "GPA / CGPA" if show_cgpa else "Term GPA"
    table_data = [
        [
            "S/N",
            "Adm. No.",
            "Student Name",
            "Class",
            "Avg (%)",
            gpa_header,
            "CGPA vs. Percentage Summary",
            "Recommended SS 1 Track",
        ]
    ]

    for idx, row in enumerate(placement_data.get("rows", []), start=1):
        student = row.get("student")
        class_obj = row.get("class_level")
        full_name = _format_student_name(student) or "—"
        gpa_value = (
            f"{row.get('term_gpa', '—')} / {row.get('cgpa', '—')}"
            if show_cgpa
            else f"{row.get('term_gpa', '—')}"
        )

        table_data.append(
            [
                str(idx),
                getattr(student, "admission_number", "") or "—",
                Paragraph(f"<b>{full_name}</b>", body_style),
                getattr(class_obj, "name", None) or "—",
                f"{row.get('percentage', '—')}%",
                gpa_value,
                Paragraph(str(row.get("statement", "—")), body_style),
                Paragraph(f"<b>{row.get('recommended_track', '—')}</b>", body_style),
            ]
        )

    fixed_widths = [28, 72, 130, 56, 48, 62, 240]
    track_width = max(110, usable_width - sum(fixed_widths))
    tbl = Table(
        table_data,
        colWidths=[*fixed_widths, track_width],
        repeatRows=1,
    )
    tbl.setStyle(
        _standard_table_style(
            header_bg=primary_color,
            font_size=8.5,
            cell_pad_v=5,
            cell_pad_h=5,
            extra_commands=[
                ("ALIGN", (0, 0), (0, -1), "CENTER"),
                ("ALIGN", (4, 0), (5, -1), "CENTER"),
            ],
        )
    )

    elements.append(tbl)
    elements.append(Spacer(1, 10))
    elements.append(_build_footer(styles))

    doc.build(
        elements,
        onFirstPage=lambda c, d: _draw_watermark(c, d, d._tams_watermark_text, d._tams_watermark_color),
        onLaterPages=lambda c, d: _draw_watermark(c, d, d._tams_watermark_text, d._tams_watermark_color),
    )
    return buffer.getvalue()