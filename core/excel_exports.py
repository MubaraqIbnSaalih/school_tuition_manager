from io import BytesIO
from decimal import Decimal
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

ZERO = Decimal("0.00")

# Palette matching the MB / STM theme (Navy, Slate, Emerald, Amber, Soft Tint)
NAVY_FILL = PatternFill("solid", fgColor="0F172A")
SUBHEADER_FILL = PatternFill("solid", fgColor="1E3A8A")
SECTION_FILL = PatternFill("solid", fgColor="E2E8F0")
ZEBRA_FILL = PatternFill("solid", fgColor="F8FAFC")
TOTAL_FILL = PatternFill("solid", fgColor="ECFDF5")
DANGER_TOTAL_FILL = PatternFill("solid", fgColor="FEF2F2")
KPI_LABEL_FILL = PatternFill("solid", fgColor="F1F5F9")

WHITE_BOLD = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
TITLE_FONT = Font(name="Calibri", size=16, bold=True, color="FFFFFF")
SUBTITLE_FONT = Font(name="Calibri", size=10, italic=True, color="E2E8F0")
META_BOLD = Font(name="Calibri", size=10, bold=True, color="0F172A")
META_FONT = Font(name="Calibri", size=10, bold=False, color="334155")
SECTION_FONT = Font(name="Calibri", size=11, bold=True, color="0F172A")
EMPTY_NOTE_FONT = Font(name="Calibri", size=10, italic=True, color="64748B")
BODY_FONT = Font(name="Calibri", size=10, bold=False, color="0F172A")
BOLD_FONT = Font(name="Calibri", size=10, bold=True, color="0F172A")
SUCCESS_BOLD = Font(name="Calibri", size=10, bold=True, color="047857")
DANGER_BOLD = Font(name="Calibri", size=10, bold=True, color="B91C1C")
KPI_VALUE_FONT = Font(name="Calibri", size=12, bold=True, color="0F172A")

THIN_GRAY = Side(border_style="thin", color="CBD5E1")
MED_NAVY = Side(border_style="medium", color="0F172A")
DOUBLE_BOTTOM = Side(border_style="double", color="0F172A")

CELL_BORDER = Border(left=THIN_GRAY, right=THIN_GRAY, top=THIN_GRAY, bottom=THIN_GRAY)
TOTAL_BORDER = Border(top=THIN_GRAY, bottom=DOUBLE_BOTTOM, left=THIN_GRAY, right=THIN_GRAY)
HEADER_BORDER = Border(left=THIN_GRAY, right=THIN_GRAY, top=MED_NAVY, bottom=MED_NAVY)

NAIRA_FMT = "₦#,##0.00"
INT_FMT = "#,##0"


def _to_float(val):
    if val is None:
        return 0.0
    if isinstance(val, Decimal):
        return float(val)
    return float(val)


def _apply_banner(ws, max_col: int, title: str, school_name: str, subtitle: str):
    end_col_letter = get_column_letter(max_col)

    ws.merge_cells(f"A1:{end_col_letter}1")
    ws["A1"] = f"{school_name.upper()} — {title.upper()}"
    ws["A1"].font = TITLE_FONT
    ws["A1"].fill = NAVY_FILL
    ws["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[1].height = 30

    ws.merge_cells(f"A2:{end_col_letter}2")
    generated_str = timezone.localtime(timezone.now()).strftime("%d %b %Y, %I:%M %p")
    ws["A2"] = f"{subtitle}   |   Generated: {generated_str}"
    ws["A2"].font = SUBTITLE_FONT
    ws["A2"].fill = SUBHEADER_FILL
    ws["A2"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[2].height = 20
    ws.row_dimensions[3].height = 8


def _add_kpi_strip(ws, kpis: list[tuple[str, object, str | None]]):
    """Add a clean 2-row summary strip (labels on row 4, values on row 5)."""
    label_row = 4
    val_row = 5
    ws.row_dimensions[label_row].height = 18
    ws.row_dimensions[val_row].height = 22

    for idx, (label, value, num_fmt) in enumerate(kpis, start=1):
        lbl_cell = ws.cell(row=label_row, column=idx, value=label.upper())
        lbl_cell.font = Font(name="Calibri", size=8, bold=True, color="475569")
        lbl_cell.fill = KPI_LABEL_FILL
        lbl_cell.alignment = Alignment(horizontal="center", vertical="center")
        lbl_cell.border = CELL_BORDER

        val_cell = ws.cell(row=val_row, column=idx)
        if num_fmt == NAIRA_FMT or num_fmt == INT_FMT:
            val_cell.value = _to_float(value)
        else:
            val_cell.value = value
        if num_fmt:
            val_cell.number_format = num_fmt
        val_cell.font = KPI_VALUE_FONT
        val_cell.alignment = Alignment(horizontal="center", vertical="center")
        val_cell.border = CELL_BORDER

    ws.row_dimensions[6].height = 10


def _finalize_sheet(ws, min_width: int = 13, max_width: int = 38):
    ws.views.sheetView[0].showGridLines = True
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    for col_idx in range(1, ws.max_column + 1):
        col_letter = get_column_letter(col_idx)
        longest = min_width
        for row_idx in range(4, ws.max_row + 1):
            cell = ws.cell(row=row_idx, column=col_idx)
            if cell.coordinate in ws.merged_cells:
                continue
            val = cell.value
            if val is None:
                continue
            text = str(val)
            if cell.number_format == NAIRA_FMT and isinstance(val, (int, float)):
                text = f"₦{_to_float(val):,.2f}"
            longest = max(longest, len(text) + 4)
        ws.column_dimensions[col_letter].width = min(max_width, longest)


def _workbook_to_bytes(wb: Workbook) -> bytes:
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def build_debtors_workbook(school, grouped_sections: list[dict], filters_summary: str) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Debtors List"

    school_name = school.name if school else "School Tuition Manager"
    total_debt = sum((sec["total_balance"] for sec in grouped_sections), ZERO)
    total_debtors = sum((len(sec["debtors"]) for sec in grouped_sections), 0)

    _apply_banner(
        ws,
        max_col=7,
        title="Debtors List",
        school_name=school_name,
        subtitle=f"Filters: {filters_summary}",
    )
    _add_kpi_strip(
        ws,
        [
            ("Total Debtors", total_debtors, INT_FMT),
            ("Total Outstanding", total_debt, NAIRA_FMT),
            ("Classes Included", len(grouped_sections), INT_FMT),
            ("Ordering", "Class & Alphabetical", None),
        ],
    )

    row_cursor = 7
    headers = [
        "Admission No.",
        "Student Name",
        "Guardian",
        "Phone Number",
        "Net Owed",
        "Total Paid",
        "Balance Due",
    ]

    for sec in grouped_sections:
        ws.merge_cells(start_row=row_cursor, start_column=1, end_row=row_cursor, end_column=7)
        sec_cell = ws.cell(row=row_cursor, column=1, value=sec["class_name"])
        sec_cell.font = SECTION_FONT
        sec_cell.fill = SECTION_FILL
        sec_cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        for c in range(1, 8):
            ws.cell(row=row_cursor, column=c).border = CELL_BORDER
        ws.row_dimensions[row_cursor].height = 22
        row_cursor += 1

        if not sec["debtors"]:
            ws.merge_cells(start_row=row_cursor, start_column=1, end_row=row_cursor, end_column=7)
            note_cell = ws.cell(
                row=row_cursor,
                column=1,
                value=f"No debtors in {sec['class_name']}.",
            )
            note_cell.font = EMPTY_NOTE_FONT
            note_cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
            for c in range(1, 8):
                ws.cell(row=row_cursor, column=c).border = CELL_BORDER
            ws.row_dimensions[row_cursor].height = 20
            row_cursor += 2
            continue

        ws.row_dimensions[row_cursor].height = 22
        for col_idx, h_text in enumerate(headers, start=1):
            h_cell = ws.cell(row=row_cursor, column=col_idx, value=h_text)
            h_cell.font = WHITE_BOLD
            h_cell.fill = SUBHEADER_FILL
            h_cell.border = HEADER_BORDER
            h_cell.alignment = Alignment(
                horizontal="right" if col_idx >= 5 else "left",
                vertical="center",
            )
        row_cursor += 1

        for idx, d in enumerate(sec["debtors"]):
            st = d["student"]
            fill = ZEBRA_FILL if idx % 2 == 1 else None
            ws.row_dimensions[row_cursor].height = 20

            values = [
                st.admission_number,
                f"{st.first_name} {st.last_name}",
                d["guardian_name"],
                d["guardian_phone"],
                _to_float(d["total_owed"]),
                _to_float(d["total_paid"]),
                _to_float(d["balance"]),
            ]
            for col_idx, val in enumerate(values, start=1):
                cell = ws.cell(row=row_cursor, column=col_idx, value=val)
                cell.border = CELL_BORDER
                if fill:
                    cell.fill = fill
                if col_idx == 2:
                    cell.font = BOLD_FONT
                    cell.alignment = Alignment(horizontal="left", vertical="center")
                elif col_idx in (5, 6, 7):
                    cell.number_format = NAIRA_FMT
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                    if col_idx == 6:
                        cell.font = SUCCESS_BOLD
                    elif col_idx == 7:
                        cell.font = DANGER_BOLD
                    else:
                        cell.font = BODY_FONT
                else:
                    cell.font = BODY_FONT
                    cell.alignment = Alignment(horizontal="left", vertical="center")
            row_cursor += 1

        # Class Subtotal Row
        ws.row_dimensions[row_cursor].height = 22
        sub_owed = sum((_to_float(d["total_owed"]) for d in sec["debtors"]), 0.0)
        sub_paid = sum((_to_float(d["total_paid"]) for d in sec["debtors"]), 0.0)
        sub_bal = _to_float(sec["total_balance"])

        ws.merge_cells(start_row=row_cursor, start_column=1, end_row=row_cursor, end_column=4)
        lbl = ws.cell(row=row_cursor, column=1, value=f"{sec['class_name']} Subtotal")
        lbl.font = BOLD_FONT
        lbl.alignment = Alignment(horizontal="right", vertical="center")

        for col_idx, amt, font_style in [
            (5, sub_owed, BOLD_FONT),
            (6, sub_paid, SUCCESS_BOLD),
            (7, sub_bal, DANGER_BOLD),
        ]:
            c = ws.cell(row=row_cursor, column=col_idx, value=amt)
            c.number_format = NAIRA_FMT
            c.font = font_style
            c.alignment = Alignment(horizontal="right", vertical="center")

        for c_i in range(1, 8):
            ws.cell(row=row_cursor, column=c_i).fill = DANGER_TOTAL_FILL
            ws.cell(row=row_cursor, column=c_i).border = CELL_BORDER

        row_cursor += 2

    # Grand Total Row
    ws.row_dimensions[row_cursor].height = 24
    ws.merge_cells(start_row=row_cursor, start_column=1, end_row=row_cursor, end_column=6)
    gt_lbl = ws.cell(row=row_cursor, column=1, value="GRAND TOTAL DEBTORS BALANCE")
    gt_lbl.font = BOLD_FONT
    gt_lbl.alignment = Alignment(horizontal="right", vertical="center")

    gt_val = ws.cell(row=row_cursor, column=7, value=_to_float(total_debt))
    gt_val.number_format = NAIRA_FMT
    gt_val.font = DANGER_BOLD
    gt_val.alignment = Alignment(horizontal="right", vertical="center")

    for c_i in range(1, 8):
        ws.cell(row=row_cursor, column=c_i).fill = DANGER_TOTAL_FILL
        ws.cell(row=row_cursor, column=c_i).border = TOTAL_BORDER

    _finalize_sheet(ws)
    return _workbook_to_bytes(wb)


def build_class_report_workbook(
    school,
    class_level,
    students: list,
    expected: Decimal,
    collected: Decimal,
    outstanding: Decimal,
    rate: float,
    filters_summary: str,
) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = class_level.name[:31]

    school_name = school.name if school else "School Tuition Manager"
    _apply_banner(
        ws,
        max_col=8,
        title=f"{class_level.name} Financial Report",
        school_name=school_name,
        subtitle=f"Filters: {filters_summary}",
    )
    _add_kpi_strip(
        ws,
        [
            ("Students Listed", len(students), INT_FMT),
            ("Net Expected", expected, NAIRA_FMT),
            ("Total Collected", collected, NAIRA_FMT),
            ("Total Outstanding", outstanding, NAIRA_FMT),
            ("Collection Rate", _to_float(rate) / 100.0, "0.0%"),
            ("Class", class_level.name, None),
            ("Currency", "NGN (₦)", None),
            ("Status", "Active Ledger", None),
        ],
    )

    headers = [
        "Admission No.",
        "Student Name",
        "Guardian",
        "Phone",
        "Net Owed",
        "Total Paid",
        "Balance",
        "Status",
    ]
    header_row = 7
    ws.row_dimensions[header_row].height = 23
    for col_idx, h_text in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=col_idx, value=h_text)
        cell.font = WHITE_BOLD
        cell.fill = SUBHEADER_FILL
        cell.border = HEADER_BORDER
        cell.alignment = Alignment(
            horizontal="right" if col_idx in (5, 6, 7) else ("center" if col_idx == 8 else "left"),
            vertical="center",
        )

    curr = header_row + 1
    for idx, st in enumerate(students):
        ws.row_dimensions[curr].height = 20
        fill = ZEBRA_FILL if idx % 2 == 1 else None
        guardian = getattr(st, "guardian", None)
        row_vals = [
            st.admission_number,
            f"{st.first_name} {st.last_name}",
            guardian.name if guardian else "—",
            guardian.phone_number if guardian and guardian.phone_number else "—",
            _to_float(getattr(st, "total_owed", ZERO)),
            _to_float(getattr(st, "total_paid", ZERO)),
            _to_float(getattr(st, "balance", ZERO)),
            getattr(st, "status", "—"),
        ]
        for col_idx, val in enumerate(row_vals, start=1):
            c = ws.cell(row=curr, column=col_idx, value=val)
            c.border = CELL_BORDER
            if fill:
                c.fill = fill
            if col_idx in (5, 6, 7):
                c.number_format = NAIRA_FMT
                c.alignment = Alignment(horizontal="right", vertical="center")
                c.font = (
                    SUCCESS_BOLD if col_idx == 6 else (DANGER_BOLD if col_idx == 7 else BODY_FONT)
                )
            elif col_idx == 8:
                c.alignment = Alignment(horizontal="center", vertical="center")
                c.font = BOLD_FONT
            else:
                c.alignment = Alignment(horizontal="left", vertical="center")
                c.font = BOLD_FONT if col_idx == 2 else BODY_FONT
        curr += 1

    ws.row_dimensions[curr].height = 24
    ws.merge_cells(start_row=curr, start_column=1, end_row=curr, end_column=4)
    tot_lbl = ws.cell(row=curr, column=1, value=f"{class_level.name} TOTALS")
    tot_lbl.font = BOLD_FONT
    tot_lbl.alignment = Alignment(horizontal="right", vertical="center")

    for col_idx, amt, fnt in [
        (5, _to_float(expected), BOLD_FONT),
        (6, _to_float(collected), SUCCESS_BOLD),
        (7, _to_float(outstanding), DANGER_BOLD),
    ]:
        c = ws.cell(row=curr, column=col_idx, value=amt)
        c.number_format = NAIRA_FMT
        c.font = fnt
        c.alignment = Alignment(horizontal="right", vertical="center")

    ws.cell(row=curr, column=8, value=f"{_to_float(rate):.1f}%").alignment = Alignment(
        horizontal="center", vertical="center"
    )
    ws.cell(row=curr, column=8).font = BOLD_FONT

    for c_i in range(1, 9):
        ws.cell(row=curr, column=c_i).fill = TOTAL_FILL
        ws.cell(row=curr, column=c_i).border = TOTAL_BORDER

    _finalize_sheet(ws)
    return _workbook_to_bytes(wb)


def build_payments_workbook(school, payment_rows: list[dict], filters_summary: str) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Payment Audit Log"

    school_name = school.name if school else "School Tuition Manager"
    active_total = sum(
        (_to_float(r["payment"].amount) for r in payment_rows if r["payment"].status == "ACTIVE"),
        0.0,
    )

    _apply_banner(
        ws,
        max_col=10,
        title="Payment Audit Log",
        school_name=school_name,
        subtitle=f"Filters: {filters_summary}",
    )
    _add_kpi_strip(
        ws,
        [
            ("Records Shown", len(payment_rows), INT_FMT),
            ("Active Collections", active_total, NAIRA_FMT),
            ("Currency", "NGN (₦)", None),
            ("Audit Trail", "Included", None),
        ],
    )

    headers = [
        "Reference",
        "Date & Time",
        "Guardian / Payer",
        "Students",
        "Method",
        "Bank Account",
        "Status",
        "Amount",
        "Allocated",
        "Recorded By",
    ]
    header_row = 7
    ws.row_dimensions[header_row].height = 23
    for col_idx, h_text in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=col_idx, value=h_text)
        cell.font = WHITE_BOLD
        cell.fill = SUBHEADER_FILL
        cell.border = HEADER_BORDER
        cell.alignment = Alignment(
            horizontal="right" if col_idx in (8, 9) else ("center" if col_idx == 7 else "left"),
            vertical="center",
        )

    curr = header_row + 1
    for idx, item in enumerate(payment_rows):
        p = item["payment"]
        ws.row_dimensions[curr].height = 20
        fill = ZEBRA_FILL if idx % 2 == 1 else None
        payer = p.payer_name or (p.guardian.name if p.guardian else "—")
        dt_str = timezone.localtime(p.payment_datetime).strftime("%Y-%m-%d %H:%M")

        vals = [
            p.reference_number,
            dt_str,
            payer,
            item.get("students_str", "—"),
            p.get_payment_method_display(),
            str(p.bank_account) if p.bank_account else "—",
            p.status,
            _to_float(p.amount),
            _to_float(item.get("allocated", ZERO)),
            p.recorded_by.username if p.recorded_by else "System",
        ]
        for col_idx, val in enumerate(vals, start=1):
            c = ws.cell(row=curr, column=col_idx, value=val)
            c.border = CELL_BORDER
            if fill:
                c.fill = fill
            if col_idx in (8, 9):
                c.number_format = NAIRA_FMT
                c.alignment = Alignment(horizontal="right", vertical="center")
                c.font = SUCCESS_BOLD if col_idx == 9 else BOLD_FONT
            elif col_idx == 7:
                c.alignment = Alignment(horizontal="center", vertical="center")
                c.font = DANGER_BOLD if val == "VOID" else SUCCESS_BOLD
            else:
                c.alignment = Alignment(horizontal="left", vertical="center")
                c.font = BOLD_FONT if col_idx == 1 else BODY_FONT
        curr += 1

    ws.row_dimensions[curr].height = 24
    ws.merge_cells(start_row=curr, start_column=1, end_row=curr, end_column=7)
    lbl = ws.cell(row=curr, column=1, value="TOTAL ACTIVE PAYMENTS")
    lbl.font = BOLD_FONT
    lbl.alignment = Alignment(horizontal="right", vertical="center")

    tot_c = ws.cell(row=curr, column=8, value=active_total)
    tot_c.number_format = NAIRA_FMT
    tot_c.font = SUCCESS_BOLD
    tot_c.alignment = Alignment(horizontal="right", vertical="center")

    for c_i in range(1, 11):
        ws.cell(row=curr, column=c_i).fill = TOTAL_FILL
        ws.cell(row=curr, column=c_i).border = TOTAL_BORDER

    _finalize_sheet(ws)
    return _workbook_to_bytes(wb)

def _safe_sheet_title(base_name: str, used_titles: set) -> str:
    invalid_chars = set('[]:*?/\\')
    cleaned = "".join(ch for ch in (base_name or "Class") if ch not in invalid_chars).strip()
    if not cleaned:
        cleaned = "Class"
    candidate = cleaned[:31]
    counter = 2
    while candidate.lower() in used_titles:
        suffix = f" ({counter})"
        candidate = f"{cleaned[: 31 - len(suffix)]}{suffix}"
        counter += 1
    used_titles.add(candidate.lower())
    return candidate


def _style_data_table(ws, start_row: int, headers: list, rows: list, currency_cols: set = None):
    currency_cols = currency_cols or set()
    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, size=10)
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    rollover_fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    thin_side = Side(border_style="thin", color="CBD5E1")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    for col_idx, h_text in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=col_idx, value=h_text)
        cell.fill = header_fill
        cell.font = header_font
        cell.border = cell_border
        cell.alignment = Alignment(
            horizontal="right" if col_idx in currency_cols else "left",
            vertical="center",
            wrap_text=True,
        )
    ws.row_dimensions[start_row].height = 24

    for offset, r_data in enumerate(rows):
        row_num = start_row + 1 + offset
        is_rollover_row = bool(r_data.get("_has_rollover"))
        row_fill = rollover_fill if is_rollover_row else (zebra_fill if offset % 2 == 1 else None)

        values = r_data["values"]
        for col_idx, val in enumerate(values, start=1):
            cell = ws.cell(row=row_num, column=col_idx, value=val)
            cell.border = cell_border
            cell.font = Font(
                size=10,
                bold=(col_idx in currency_cols and col_idx == len(values)),
                color="92400E" if (is_rollover_row and col_idx == len(values)) else "0F172A",
            )
            if row_fill:
                cell.fill = row_fill
            if col_idx in currency_cols and isinstance(val, (int, float, Decimal)):
                cell.number_format = "#,##0.00"
                cell.alignment = Alignment(horizontal="right", vertical="center", wrap_text=True)
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        ws.row_dimensions[row_num].height = 22

    return start_row + 1 + len(rows)


def _auto_fit_columns(ws, min_width: int = 12, max_width: int = 44):
    for col in ws.columns:
        col_letter = get_column_letter(col[0].column)
        longest = 0
        for cell in col:
            if cell.row <= 4:
                continue
            text = "" if cell.value is None else str(cell.value)
            for line in text.splitlines():
                if len(line) > longest:
                    longest = len(line)
        ws.column_dimensions[col_letter].width = max(min_width, min(max_width, longest + 4))


def build_debtors_workbook(school, grouped_sections: list, filters_summary: str = "") -> bytes:
    wb = Workbook()
    used_titles = set()

    # --- Sheet 1: Cumulative ---
    ws_cum = wb.active
    ws_cum.title = _safe_sheet_title("Cumulative", used_titles)

    school_name = school.name if school else "School Financial Report"
    ws_cum["A1"] = f"{school_name} — Debtors Report (Cumulative)"
    ws_cum["A1"].font = Font(bold=True, size=14, color="0F172A")
    ws_cum["A2"] = f"Filters: {filters_summary or 'All'} | Generated: {timezone.localtime().strftime('%Y-%m-%d %H:%M')}"
    ws_cum["A2"].font = Font(size=9, italic=True, color="475569")

    total_debt = sum((sec.get("total_balance", Decimal("0.00")) for sec in grouped_sections), Decimal("0.00"))
    total_rolled = sum((sec.get("rolled_over_total", Decimal("0.00")) for sec in grouped_sections), Decimal("0.00"))
    all_debtors = [d for sec in grouped_sections for d in sec.get("debtors", [])]
    rolled_students_cnt = sum((1 for d in all_debtors if d.get("has_rolled_over_debt")), 0)

    ws_cum["A4"] = "Total Owing Students"
    ws_cum["B4"] = len(all_debtors)
    ws_cum["C4"] = "Students With Rolled-Over Debt"
    ws_cum["D4"] = rolled_students_cnt
    ws_cum["E4"] = "Total Rolled-Over Debt (₦)"
    ws_cum["F4"] = float(total_rolled)
    ws_cum["G4"] = "Total Outstanding Debt (₦)"
    ws_cum["H4"] = float(total_debt)

    for col_idx in range(1, 9):
        lbl_cell = ws_cum.cell(row=4, column=col_idx)
        val_cell = ws_cum.cell(row=5, column=col_idx)
        if col_idx % 2 == 1:
            lbl_cell.font = Font(bold=True, size=9, color="334155")
            val_cell.font = Font(bold=True, size=11, color="0F172A")
            if col_idx in (5, 7):
                val_cell.number_format = "#,##0.00"
                val_cell.alignment = Alignment(horizontal="right")

    # Class Summary block on Cumulative sheet
    ws_cum["A7"] = "Summary by Class"
    ws_cum["A7"].font = Font(bold=True, size=11, color="0F172A")

    summary_headers = [
        "Class",
        "Owing Students",
        "Students w/ Rollover",
        "Rolled-Over Debt (₦)",
        "Class Total Debt (₦)",
    ]
    summary_rows = []
    for sec in grouped_sections:
        cls_obj = sec.get("class_level")
        cls_name = cls_obj.name if cls_obj else "Unassigned"
        sec_debtors = sec.get("debtors", [])
        sec_rolled_cnt = sum((1 for d in sec_debtors if d.get("has_rolled_over_debt")), 0)
        sec_rolled_amt = sec.get("rolled_over_total", Decimal("0.00"))
        sec_total = sec.get("total_balance", Decimal("0.00"))
        summary_rows.append(
            {
                "_has_rollover": sec_rolled_amt > 0,
                "values": [
                    cls_name,
                    len(sec_debtors),
                    sec_rolled_cnt,
                    float(sec_rolled_amt),
                    float(sec_total),
                ],
            }
        )

    next_row = _style_data_table(
        ws_cum,
        start_row=8,
        headers=summary_headers,
        rows=summary_rows,
        currency_cols={4, 5},
    )

    # All Debtors Master List on Cumulative sheet
    master_title_row = next_row + 2
    ws_cum.cell(row=master_title_row, column=1, value="All Owing Students (Cumulative)").font = Font(
        bold=True, size=11, color="0F172A"
    )

    master_headers = [
        "Class",
        "Adm. No.",
        "Student Name",
        "Guardian",
        "Phone",
        "Rollover Status",
        "Unpaid Items",
        "Balance Due (₦)",
    ]
    master_rows = []
    for sec in grouped_sections:
        cls_obj = sec.get("class_level")
        cls_name = cls_obj.name if cls_obj else "Unassigned"
        for item in sec.get("debtors", []):
            st = item["student"]
            full_name = " ".join(part for part in [st.first_name, st.middle_name, st.last_name] if part)
            guardian = getattr(st, "guardian", None)
            has_roll = bool(item.get("has_rolled_over_debt"))
            roll_amt = item.get("rolled_over_amount", Decimal("0.00"))
            roll_note = f"Yes (₦{roll_amt:,.2f} rolled over)" if has_roll else "No"
            items_text = "; ".join(
                f"{u['fee'].category.name} ({u['fee'].term.name}): ₦{u['balance']:,.2f}"
                + (" [Rolled Over]" if u.get("is_rollover") else "")
                for u in item.get("unpaid_items", [])
            )
            master_rows.append(
                {
                    "_has_rollover": has_roll,
                    "values": [
                        cls_name,
                        st.admission_number,
                        full_name,
                        guardian.name if guardian else "—",
                        guardian.phone_number if (guardian and guardian.phone_number) else "—",
                        roll_note,
                        items_text,
                        float(item["balance"]),
                    ],
                }
            )

    _style_data_table(
        ws_cum,
        start_row=master_title_row + 1,
        headers=master_headers,
        rows=master_rows,
        currency_cols={8},
    )
    _auto_fit_columns(ws_cum)

    # --- Sheets 2..N: One Sheet Per Class ---
    class_headers = [
        "Adm. No.",
        "Student Name",
        "Guardian",
        "Phone",
        "Rollover Status",
        "Unpaid Items",
        "Balance Due (₦)",
    ]
    for sec in grouped_sections:
        cls_obj = sec.get("class_level")
        cls_name = cls_obj.name if cls_obj else "Unassigned"
        ws_cls = wb.create_sheet(title=_safe_sheet_title(cls_name, used_titles))

        ws_cls["A1"] = f"{school_name} — {cls_name} Debtors"
        ws_cls["A1"].font = Font(bold=True, size=13, color="0F172A")
        ws_cls["A2"] = (
            f"Filters: {filters_summary or 'All'} | "
            f"Class Total Debt: ₦{sec.get('total_balance', Decimal('0.00')):,.2f}"
        )
        ws_cls["A2"].font = Font(size=9, italic=True, color="475569")

        cls_rows = []
        for item in sec.get("debtors", []):
            st = item["student"]
            full_name = " ".join(part for part in [st.first_name, st.middle_name, st.last_name] if part)
            guardian = getattr(st, "guardian", None)
            has_roll = bool(item.get("has_rolled_over_debt"))
            roll_amt = item.get("rolled_over_amount", Decimal("0.00"))
            roll_note = f"Yes (₦{roll_amt:,.2f} rolled over)" if has_roll else "No"
            items_text = "; ".join(
                f"{u['fee'].category.name} ({u['fee'].term.name}): ₦{u['balance']:,.2f}"
                + (" [Rolled Over]" if u.get("is_rollover") else "")
                for u in item.get("unpaid_items", [])
            )
            cls_rows.append(
                {
                    "_has_rollover": has_roll,
                    "values": [
                        st.admission_number,
                        full_name,
                        guardian.name if guardian else "—",
                        guardian.phone_number if (guardian and guardian.phone_number) else "—",
                        roll_note,
                        items_text,
                        float(item["balance"]),
                    ],
                }
            )

        _style_data_table(
            ws_cls,
            start_row=4,
            headers=class_headers,
            rows=cls_rows,
            currency_cols={7},
        )
        _auto_fit_columns(ws_cls)

    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()