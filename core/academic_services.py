from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from django.db.models import Q
from django.utils import timezone

from .models import (
    AssessmentScheme,
    ClassLevel,
    ClassSubject,
    ClassTeacherAssignment,
    DailyAttendance,
    School,
    StaffProfile,
    Student,
    StudentSubject,
    Subject,
    SubjectScore,
    SubjectTeacherAssignment,
    Term,
    TermEnrollment,
    TermReportRemark,
)
from .services import ZERO, get_ordered_terms

HUNDRED = Decimal("100.00")
ONE = Decimal("1.0")
TWO = Decimal("2.0")


def _q2(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _q1(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def get_academic_role(user) -> str:
    if not user or not user.is_authenticated:
        return ""
    if user.is_superuser:
        return StaffProfile.ROLE_OWNER
    profile = getattr(user, "staff_profile", None)
    return profile.role if profile else StaffProfile.ROLE_TEACHER


def can_override_academics(user) -> bool:
    return get_academic_role(user) in (
        StaffProfile.ROLE_OWNER,
        StaffProfile.ROLE_HEAD_TEACHER,
        StaffProfile.ROLE_REGISTRAR,
    )


def can_view_broadsheets_and_reports(user) -> bool:
    return get_academic_role(user) in (
        StaffProfile.ROLE_OWNER,
        StaffProfile.ROLE_HEAD_TEACHER,
        StaffProfile.ROLE_REGISTRAR,
        StaffProfile.ROLE_VIEWER,
    )


def get_active_class_teacher_ids(class_level: ClassLevel, term: Term | None = None) -> set[int]:
    if not class_level:
        return set()
    qs = ClassTeacherAssignment.objects.filter(
        class_level=class_level,
        is_active=True,
    )
    if term is not None:
        qs = qs.filter(term__in=[term, None])
    return set(qs.values_list("teacher_id", flat=True))


def get_active_subject_teacher_ids(
    subject: Subject,
    class_level: ClassLevel,
    term: Term | None = None,
) -> set[int]:
    if not subject or not class_level:
        return set()
    qs = SubjectTeacherAssignment.objects.filter(
        subject=subject,
        class_level=class_level,
        is_active=True,
    )
    if term is not None:
        qs = qs.filter(term__in=[term, None])
    return set(qs.values_list("teacher_id", flat=True))


def can_manage_attendance(user, class_level: ClassLevel, term: Term | None = None) -> bool:
    if not user or not user.is_authenticated:
        return False
    if can_override_academics(user):
        return True
    return user.id in get_active_class_teacher_ids(class_level, term=term)


def can_edit_subject_scores(user, subject, class_level, term=None, school=None) -> bool:
    if school is None:
        school = getattr(class_level, "school", None) or getattr(subject, "school", None)
    scope = get_user_academic_scope(user, school, term=term)
    if scope["is_academic_admin"]:
        return True
    return (class_level.id, subject.id) in scope["allowed_subject_pairs"]


def can_view_subject_broadsheet(
    user,
    subject: Subject,
    class_level: ClassLevel,
    term: Term | None = None,
) -> bool:
    if not user or not user.is_authenticated:
        return False
    if can_view_broadsheets_and_reports(user) or can_override_academics(user):
        return True
    if user.id in get_active_subject_teacher_ids(subject, class_level, term=term):
        return True
    if user.id in get_active_class_teacher_ids(class_level, term=term):
        return True
    return False


def sync_compulsory_subjects_for_class(class_level: ClassLevel, term: Term | None = None, user=None) -> int:
    if not class_level:
        return 0

    qs = ClassSubject.objects.filter(class_level=class_level, is_compulsory=True)
    if term is not None:
        qs = qs.filter(Q(term=term) | Q(term__isnull=True))
    else:
        qs = qs.filter(term__isnull=True)

    compulsory_subject_ids = list(qs.values_list("subject_id", flat=True).distinct())
    if not compulsory_subject_ids:
        return 0

    student_ids = list(
        Student.objects.filter(class_level=class_level, status=Student.STATUS_ACTIVE).values_list("id", flat=True)
    )
    created_count = 0
    for sid in student_ids:
        for subj_id in compulsory_subject_ids:
            _, created = StudentSubject.objects.get_or_create(
                student_id=sid,
                subject_id=subj_id,
                term=term,
                defaults={"is_active": True, "assigned_by": user},
            )
            if created:
                created_count += 1
    return created_count


def get_student_registered_subjects(student: Student, term: Term | None = None):
    school = student.class_level.school if student.class_level else School.objects.first()
    base_qs = (
        Subject.objects.filter(school=school, is_active=True).order_by("name")
        if school
        else Subject.objects.filter(is_active=True).order_by("name")
    )

    class_allowed_ids = None
    if student.class_level:
        cs_qs = ClassSubject.objects.filter(class_level=student.class_level, is_compulsory=True)
        if term is not None:
            cs_qs = cs_qs.filter(Q(term=term) | Q(term__isnull=True))
        else:
            cs_qs = cs_qs.filter(term__isnull=True)
        cs_ids = list(cs_qs.values_list("subject_id", flat=True))
        if cs_ids:
            class_allowed_ids = set(cs_ids)

    st_qs = StudentSubject.objects.filter(student=student)
    if term is not None:
        st_scoped = st_qs.filter(term__in=[term, None])
    else:
        st_scoped = st_qs.filter(term__isnull=True)

    if st_scoped.exists():
        active_ids = set(st_scoped.filter(is_active=True).values_list("subject_id", flat=True))
        deactivated_ids = set(st_scoped.filter(is_active=False).values_list("subject_id", flat=True))
        if class_allowed_ids is not None:
            final_ids = (class_allowed_ids - deactivated_ids) | active_ids
        else:
            final_ids = active_ids
        return base_qs.filter(id__in=final_ids)

    if class_allowed_ids is not None:
        return base_qs.filter(id__in=class_allowed_ids)

    scored_ids = list(
        SubjectScore.objects.filter(student=student, term=term).values_list("subject_id", flat=True)
        if term is not None
        else SubjectScore.objects.filter(student=student).values_list("subject_id", flat=True)
    )
    return base_qs.filter(id__in=scored_ids)


def get_assessment_scheme(
    school: School | None = None,
    class_level: ClassLevel | None = None,
    term: Term | None = None,
):
    qs = AssessmentScheme.objects.all()
    if school is not None:
        qs = qs.filter(school=school)

    if class_level is not None and term is not None:
        match = qs.filter(class_level=class_level, term=term).first()
        if match:
            return match
    if class_level is not None:
        match = qs.filter(class_level=class_level, term__isnull=True).first()
        if match:
            return match
    if term is not None:
        match = qs.filter(class_level__isnull=True, term=term).first()
        if match:
            return match

    fallback = qs.filter(class_level__isnull=True, term__isnull=True).first() or qs.first()
    if fallback:
        return fallback

    return AssessmentScheme(
        school=school,
        max_ca1=Decimal("15.00"),
        max_ca2=Decimal("15.00"),
        max_exam=Decimal("70.00"),
        midterm_uses_ca1_only=True,
    )


def grade_from_percentage(pct: Decimal) -> tuple[str, Decimal, str]:
    if pct >= Decimal("75.00"):
        return ("A1", Decimal("5.00"), "Excellent")
    if pct >= Decimal("70.00"):
        return ("B2", Decimal("4.50"), "Very Good")
    if pct >= Decimal("65.00"):
        return ("B3", Decimal("4.00"), "Good")
    if pct >= Decimal("60.00"):
        return ("C4", Decimal("3.50"), "Upper Credit")
    if pct >= Decimal("55.00"):
        return ("C5", Decimal("3.00"), "Credit")
    if pct >= Decimal("50.00"):
        return ("C6", Decimal("2.50"), "Lower Credit")
    if pct >= Decimal("45.00"):
        return ("D7", Decimal("2.00"), "Pass")
    if pct >= Decimal("40.00"):
        return ("E8", Decimal("1.00"), "Weak Pass")
    return ("F9", Decimal("0.00"), "Fail / Needs Support")


def format_ordinal(rank: int | None, is_tie: bool = False) -> str:
    if not rank or rank <= 0:
        return "—"
    if 10 <= (rank % 100) <= 20:
        suffix = "TH"
    else:
        suffix = {1: "ST", 2: "ND", 3: "RD"}.get(rank % 10, "TH")
    label = f"{rank}{suffix}"
    return f"{label} (Joint)" if is_tie else label


def assign_tie_aware_ranks(entries: list[dict], score_key: str = "percentage"):
    prev_val = None
    prev_rank = 0
    for idx, item in enumerate(entries, start=1):
        val = item.get(score_key)
        if val is None:
            item["rank"] = None
            item["is_tied"] = False
            item["position_label"] = "—"
            continue
        if prev_val is not None and val == prev_val:
            rank = prev_rank
        else:
            rank = idx
            prev_rank = rank
            prev_val = val
        item["rank"] = rank

    rank_counts = {}
    for item in entries:
        if item["rank"] is not None:
            rank_counts[item["rank"]] = rank_counts.get(item["rank"], 0) + 1

    for item in entries:
        r = item["rank"]
        if r is not None:
            tied = rank_counts.get(r, 0) > 1
            item["is_tied"] = tied
            item["position_label"] = format_ordinal(r, is_tie=tied)


def _normalize_binary_units(rec: DailyAttendance | None) -> tuple[Decimal, Decimal, str]:
    max_u = Decimal(str(rec.max_daily_units)) if (rec and rec.max_daily_units) else TWO
    if max_u <= ZERO:
        max_u = TWO
    if not rec:
        return ZERO, max_u, ""
    if rec.status == DailyAttendance.STATUS_ABSENT or Decimal(str(rec.units_present or ZERO)) <= ZERO:
        return ZERO, max_u, DailyAttendance.STATUS_ABSENT
    return max_u, max_u, DailyAttendance.STATUS_PRESENT


def get_term_attendance_summary(student: Student, term: Term) -> dict:
    records = list(
        DailyAttendance.objects.filter(student=student, term=term).order_by("date")
    )
    units_obtained = ZERO
    units_obtainable = ZERO
    days_present = 0
    days_absent = 0

    for rec in records:
        pres_u, max_u, norm_status = _normalize_binary_units(rec)
        units_obtainable += max_u
        units_obtained += pres_u
        if norm_status == DailyAttendance.STATUS_PRESENT:
            days_present += 1
        elif norm_status == DailyAttendance.STATUS_ABSENT:
            days_absent += 1

    pct = (
        _q1((units_obtained / units_obtainable) * HUNDRED)
        if units_obtainable > ZERO
        else Decimal("0.0")
    )

    return {
        "records_count": len(records),
        "units_obtained": _q1(units_obtained),
        "units_obtainable": _q1(units_obtainable),
        "days_present": days_present,
        "days_absent": days_absent,
        "percentage": pct,
    }


def build_weekly_attendance_register(
    class_level: ClassLevel,
    term: Term,
    week_start_date=None,
) -> dict:
    base_date = week_start_date or timezone.localdate()
    monday = base_date - timedelta(days=base_date.weekday())
    week_days = [monday + timedelta(days=offset) for offset in range(5)]
    friday = week_days[-1]

    enrollments = list(
        TermEnrollment.objects.filter(
            term=term,
            class_level=class_level,
            status=Student.STATUS_ACTIVE,
        )
        .select_related("student")
        .order_by("student__first_name", "student__last_name")
    )
    if enrollments:
        students = [e.student for e in enrollments]
    else:
        students = list(
            Student.objects.filter(class_level=class_level, status=Student.STATUS_ACTIVE).order_by(
                "first_name", "last_name"
            )
        )

    student_ids = [s.id for s in students]
    week_records = DailyAttendance.objects.filter(
        student_id__in=student_ids,
        term=term,
        date__range=(monday, friday),
    )
    rec_map = {(r.student_id, r.date): r for r in week_records}

    rows = []
    class_week_units_obtained = ZERO
    class_week_units_obtainable = ZERO
    class_term_units_obtained = ZERO
    class_term_units_obtainable = ZERO

    for st in students:
        day_cells = []
        week_units = ZERO
        week_max_units = ZERO

        for d in week_days:
            rec = rec_map.get((st.id, d))
            if rec:
                val, max_u, norm_status = _normalize_binary_units(rec)
                week_units += val
                week_max_units += max_u
                cell_display = f"{_q1(val)}"
                cell_status = norm_status
            else:
                cell_display = "—"
                cell_status = ""
            day_cells.append(
                {
                    "date": d,
                    "display": cell_display,
                    "status": cell_status,
                }
            )

        term_summary = get_term_attendance_summary(st, term)
        class_week_units_obtained += week_units
        class_week_units_obtainable += week_max_units
        class_term_units_obtained += term_summary["units_obtained"]
        class_term_units_obtainable += term_summary["units_obtainable"]

        rows.append(
            {
                "student": st,
                "day_cells": day_cells,
                "week_units": _q1(week_units),
                "week_max_units": _q1(week_max_units),
                "term_units_obtained": term_summary["units_obtained"],
                "term_units_obtainable": term_summary["units_obtainable"],
                "term_days_present": term_summary["days_present"],
                "term_days_absent": term_summary["days_absent"],
                "term_percentage": term_summary["percentage"],
            }
        )

    class_week_pct = (
        _q1((class_week_units_obtained / class_week_units_obtainable) * HUNDRED)
        if class_week_units_obtainable > ZERO
        else Decimal("0.0")
    )
    class_term_pct = (
        _q1((class_term_units_obtained / class_term_units_obtainable) * HUNDRED)
        if class_term_units_obtainable > ZERO
        else Decimal("0.0")
    )

    return {
        "week_start": monday,
        "week_end": friday,
        "week_days": week_days,
        "rows": rows,
        "class_week_units_obtained": _q1(class_week_units_obtained),
        "class_week_units_obtainable": _q1(class_week_units_obtainable),
        "class_week_percentage": class_week_pct,
        "class_term_units_obtained": _q1(class_term_units_obtained),
        "class_term_units_obtainable": _q1(class_term_units_obtainable),
        "class_term_percentage": class_term_pct,
    }

def get_gpa_standing(gpa: Decimal) -> tuple[str, str]:
    if gpa >= Decimal("4.50"):
        return ("Distinction Standing", "success")
    if gpa >= Decimal("3.50"):
        return ("Upper Credit Standing", "primary")
    if gpa >= Decimal("2.50"):
        return ("Credit Standing — Picking Up", "info")
    if gpa >= Decimal("1.50"):
        return ("Academic Watch — Falling Behind", "warning")
    return ("Critical Support Needed", "danger")


def _score_for_mode(
    sc: SubjectScore,
    scheme: AssessmentScheme,
    is_midterm: bool,
) -> tuple[bool, Decimal, Decimal]:
    c1 = Decimal(str(sc.ca1_score)) if sc.ca1_score is not None else ZERO
    c2 = Decimal(str(sc.ca2_score)) if sc.ca2_score is not None else ZERO
    ex = Decimal(str(sc.exam_score)) if sc.exam_score is not None else ZERO

    if is_midterm:
        has_score = (
            (sc.ca1_score is not None)
            if scheme.midterm_uses_ca1_only
            else (sc.ca1_score is not None or sc.ca2_score is not None)
        )
        if not has_score:
            return False, ZERO, ZERO
        if scheme.midterm_uses_ca1_only:
            max_pts = Decimal(str(scheme.max_ca1 or Decimal("15.00")))
            return True, c1, max_pts
        max_pts = Decimal(str(scheme.max_ca1 or ZERO)) + Decimal(str(scheme.max_ca2 or ZERO))
        return True, c1 + c2, max_pts

    has_score = (
        sc.ca1_score is not None or sc.ca2_score is not None or sc.exam_score is not None
    )
    if not has_score:
        return False, ZERO, ZERO
    max_pts = Decimal(str(scheme.total_obtainable or HUNDRED))
    return True, c1 + c2 + ex, max_pts


def build_student_term_report(
    student: Student,
    term: Term,
    mode: str = "terminal",
) -> dict:
    school = student.class_level.school if student.class_level else School.objects.first()
    class_level = student.class_level
    scheme = get_assessment_scheme(school=school, class_level=class_level, term=term)
    is_midterm = (mode or "").lower() == "midterm"

    offered_subjects = list(get_student_registered_subjects(student, term=term))
    offered_subject_ids = {s.id for s in offered_subjects}

    scores_map = {
        sc.subject_id: sc
        for sc in SubjectScore.objects.filter(
            student=student, term=term, subject_id__in=offered_subject_ids
        ).select_related("subject")
    }

    class_student_ids = list(
        TermEnrollment.objects.filter(term=term, class_level=class_level)
        .values_list("student_id", flat=True)
    )
    if not class_student_ids and class_level:
        class_student_ids = list(
            Student.objects.filter(class_level=class_level).values_list("id", flat=True)
        )

    # Compute class average and highest percentage per subject for peer comparison chart
    class_subj_pcts: dict[int, list[Decimal]] = {}
    all_class_scores = SubjectScore.objects.filter(
        student_id__in=class_student_ids, term=term, subject_id__in=offered_subject_ids
    )
    for csc in all_class_scores:
        has_s, c_obt, c_max = _score_for_mode(csc, scheme, is_midterm=is_midterm)
        if has_s and c_max > ZERO:
            class_subj_pcts.setdefault(csc.subject_id, []).append(_q2((c_obt / c_max) * HUNDRED))

    class_subj_avg_map = {
        sid: _q2(sum(vals, ZERO) / Decimal(len(vals)))
        for sid, vals in class_subj_pcts.items()
        if vals
    }
    class_subj_high_map = {
        sid: max(vals)
        for sid, vals in class_subj_pcts.items()
        if vals
    }

    score_rows = []
    total_obtained = ZERO
    total_obtainable = ZERO
    weighted_gp_sum = ZERO
    weight_sum = ZERO

    for subj in offered_subjects:
        sc = scores_map.get(subj.id)
        if not sc:
            continue
        has_s, obtained, obtainable = _score_for_mode(sc, scheme, is_midterm=is_midterm)
        if not has_s:
            continue

        weight = Decimal(str(subj.credit_weight or ONE))
        if weight <= ZERO:
            weight = ONE

        pct = _q2((obtained / obtainable) * HUNDRED) if obtainable > ZERO else ZERO
        letter, gp, auto_remark = grade_from_percentage(pct)

        total_obtained += obtained
        total_obtainable += obtainable
        weighted_gp_sum += gp * weight
        weight_sum += weight

        score_rows.append(
            {
                "subject": subj,
                "ca1": sc.ca1_score,
                "ca2": sc.ca2_score,
                "exam": sc.exam_score,
                "obtained": _q2(obtained),
                "obtainable": _q2(obtainable),
                "percentage": pct,
                "class_average": class_subj_avg_map.get(subj.id, pct),
                "class_highest": class_subj_high_map.get(subj.id, pct),
                "grade": letter,
                "grade_point": _q2(gp),
                "remark": (sc.teacher_remark if sc.teacher_remark else auto_remark),
            }
        )

    overall_pct = (
        _q2((total_obtained / total_obtainable) * HUNDRED)
        if total_obtainable > ZERO
        else ZERO
    )
    term_gpa = _q2(weighted_gp_sum / weight_sum) if weight_sum > ZERO else ZERO
    overall_letter, _, overall_auto_remark = grade_from_percentage(overall_pct)
    standing_label, standing_tone = get_gpa_standing(term_gpa)

    ranked_subjects = sorted(score_rows, key=lambda r: r["percentage"], reverse=True)
    strengths = [r for r in ranked_subjects if r["percentage"] >= Decimal("75.00")][:3]
    if not strengths:
        strengths = [r for r in ranked_subjects if r["percentage"] >= Decimal("70.00")][:3]
    weaknesses = [r for r in reversed(ranked_subjects) if r["percentage"] < Decimal("50.00")][:3]

    cohort_students = {st.id: st for st in Student.objects.filter(id__in=class_student_ids)}
    cohort_entries = []
    for sid in class_student_ids:
        cohort_st = cohort_students.get(sid)
        if not cohort_st:
            continue
        st_reg_ids = list(
            get_student_registered_subjects(cohort_st, term=term).values_list("id", flat=True)
        )
        s_scores = list(
            SubjectScore.objects.filter(student_id=sid, term=term, subject_id__in=st_reg_ids)
        )
        if not s_scores:
            continue
        s_obt = ZERO
        s_max = ZERO
        for sc in s_scores:
            has_s, item_obt, item_max = _score_for_mode(sc, scheme, is_midterm=is_midterm)
            if has_s:
                s_obt += item_obt
                s_max += item_max
        if s_max <= ZERO:
            continue
        s_pct = _q2((s_obt / s_max) * HUNDRED)
        cohort_entries.append({"student_id": sid, "percentage": s_pct})

    cohort_entries.sort(key=lambda e: e["percentage"], reverse=True)
    assign_tie_aware_ranks(cohort_entries, score_key="percentage")
    my_rank_entry = next((e for e in cohort_entries if e["student_id"] == student.id), None)
    class_position_label = my_rank_entry["position_label"] if my_rank_entry else "—"

    ordered_terms = get_ordered_terms(school=school)
    cgpa_gp_sum = ZERO
    cgpa_weight_sum = ZERO
    prev_term_gpa = None
    prev_term_pct = None

    target_idx = next(
        (i for i, t in enumerate(ordered_terms) if t.id == term.id), len(ordered_terms) - 1
    )
    for idx, t in enumerate(ordered_terms[: target_idx + 1]):
        t_reg_ids = list(
            get_student_registered_subjects(student, term=t).values_list("id", flat=True)
        )
        t_scores = list(
            SubjectScore.objects.filter(student=student, term=t, subject_id__in=t_reg_ids)
            .select_related("subject")
        )
        if not t_scores:
            continue
        t_scheme = get_assessment_scheme(school=school, class_level=class_level, term=t)
        use_midterm_here = bool(is_midterm and t.id == term.id)
        t_gp_num = ZERO
        t_w_den = ZERO
        t_obt_sum = ZERO
        t_max_sum = ZERO
        for sc in t_scores:
            has_s, s_obt, s_max = _score_for_mode(sc, t_scheme, is_midterm=use_midterm_here)
            if not has_s or s_max <= ZERO:
                continue
            w = Decimal(str(sc.subject.credit_weight or ONE))
            if w <= ZERO:
                w = ONE
            pct_item = _q2((s_obt / s_max) * HUNDRED)
            _, gp_item, _ = grade_from_percentage(pct_item)
            t_gp_num += gp_item * w
            t_w_den += w
            cgpa_gp_sum += gp_item * w
            cgpa_weight_sum += w
            t_obt_sum += s_obt
            t_max_sum += s_max

        if idx == target_idx - 1 and t_w_den > ZERO:
            prev_term_gpa = _q2(t_gp_num / t_w_den)
            prev_term_pct = _q2((t_obt_sum / t_max_sum) * HUNDRED) if t_max_sum > ZERO else None

    cgpa = _q2(cgpa_gp_sum / cgpa_weight_sum) if cgpa_weight_sum > ZERO else term_gpa
    gpa_delta = _q2(term_gpa - prev_term_gpa) if prev_term_gpa is not None else None
    pct_delta = _q2(overall_pct - prev_term_pct) if prev_term_pct is not None else None

    attendance = get_term_attendance_summary(student, term)
    remarks_obj = TermReportRemark.objects.filter(student=student, term=term).first()
    next_term_begins = getattr(term, "next_term_begins", None) or getattr(school, "next_term_begins", None)

    return {
        "student": student,
        "term": term,
        "mode": "midterm" if is_midterm else "terminal",
        "scheme": scheme,
        "offered_subject_ids": offered_subject_ids,
        "score_rows": score_rows,
        "total_obtained": _q2(total_obtained),
        "total_obtainable": _q2(total_obtainable),
        "overall_percentage": overall_pct,
        "overall_grade": overall_letter,
        "overall_auto_remark": overall_auto_remark,
        "term_gpa": term_gpa,
        "cgpa": cgpa,
        "standing_label": standing_label,
        "standing_tone": standing_tone,
        "gpa_delta": gpa_delta,
        "pct_delta": pct_delta,
        "class_roll_count": len(class_student_ids),
        "class_position_label": class_position_label,
        "strengths": strengths,
        "weaknesses": weaknesses,
        "attendance": attendance,
        "remarks": remarks_obj,
        "next_term_begins": next_term_begins,
    }


def build_student_cumulative_transcript(student: Student) -> dict:
    school = student.class_level.school if student.class_level else School.objects.first()
    ordered_terms = get_ordered_terms(school=school)

    scored_term_ids = set(
        SubjectScore.objects.filter(student=student).values_list("term_id", flat=True)
    )
    enrolled_term_ids = set(
        TermEnrollment.objects.filter(student=student).values_list("term_id", flat=True)
    )
    relevant_term_ids = scored_term_ids | enrolled_term_ids

    term_blocks = []
    running_gp_sum = ZERO
    running_w_sum = ZERO

    for t in ordered_terms:
        if t.id not in relevant_term_ids:
            continue
        report = build_student_term_report(student, t, mode="terminal")
        for row in report["score_rows"]:
            w = Decimal(str(row["subject"].credit_weight or ONE))
            if w <= ZERO:
                w = ONE
            running_gp_sum += row["grade_point"] * w
            running_w_sum += w

        running_cgpa = _q2(running_gp_sum / running_w_sum) if running_w_sum > ZERO else ZERO
        enrollment = (
            TermEnrollment.objects.filter(student=student, term=t)
            .select_related("class_level")
            .first()
        )
        class_label = (
            enrollment.class_level.name
            if enrollment and enrollment.class_level
            else (student.class_level.name if student.class_level else "—")
        )

        term_blocks.append(
            {
                "term": t,
                "class_name": class_label,
                "score_rows": report["score_rows"],
                "total_obtained": report["total_obtained"],
                "total_obtainable": report["total_obtainable"],
                "overall_percentage": report["overall_percentage"],
                "term_gpa": report["term_gpa"],
                "cumulative_gpa_to_date": running_cgpa,
                "attendance": report["attendance"],
            }
        )

    final_cgpa = _q2(running_gp_sum / running_w_sum) if running_w_sum > ZERO else ZERO
    return {
        "student": student,
        "school": school,
        "term_blocks": term_blocks,
        "final_cgpa": final_cgpa,
    }


def build_subject_broadsheet(
    class_level: ClassLevel,
    subject: Subject,
    term: Term,
    mode: str = "terminal",
) -> dict:
    school = class_level.school or School.objects.first()
    scheme = get_assessment_scheme(school=school, class_level=class_level, term=term)
    is_midterm = (mode or "").lower() == "midterm"

    enrollments = list(
        TermEnrollment.objects.filter(
            term=term,
            class_level=class_level,
            status=Student.STATUS_ACTIVE,
        )
        .select_related("student")
        .order_by("student__first_name", "student__last_name")
    )
    if enrollments:
        students = [e.student for e in enrollments]
    else:
        students = list(
            Student.objects.filter(class_level=class_level, status=Student.STATUS_ACTIVE).order_by(
                "first_name", "last_name"
            )
        )

    scores_map = {
        sc.student_id: sc
        for sc in SubjectScore.objects.filter(
            student__in=students, subject=subject, term=term
        )
    }

    if is_midterm and scheme.midterm_uses_ca1_only:
        obtainable = Decimal(str(scheme.max_ca1 or Decimal("15.00")))
    elif is_midterm:
        obtainable = Decimal(str(scheme.max_ca1 or ZERO)) + Decimal(str(scheme.max_ca2 or ZERO))
    else:
        obtainable = Decimal(str(scheme.total_obtainable or HUNDRED))

    rows = []
    ranked_pool = []

    for st in students:
        takes_subject = get_student_registered_subjects(st, term=term).filter(id=subject.id).exists()
        sc = scores_map.get(st.id)

        if not takes_subject and not sc:
            rows.append(
                {
                    "student": st,
                    "not_offered": True,
                    "ca1": None,
                    "ca2": None,
                    "exam": None,
                    "total": None,
                    "percentage": None,
                    "grade": "—",
                    "grade_point": None,
                    "remark": "Not Offered",
                }
            )
            continue

        has_score = bool(
            sc and (sc.ca1_score is not None or sc.ca2_score is not None or sc.exam_score is not None)
        )
        if not has_score:
            rows.append(
                {
                    "student": st,
                    "not_offered": False,
                    "ca1": None,
                    "ca2": None,
                    "exam": None,
                    "total": None,
                    "percentage": None,
                    "grade": "—",
                    "grade_point": None,
                    "remark": "—",
                }
            )
            continue

        ca1 = Decimal(str(sc.ca1_score)) if sc.ca1_score is not None else ZERO
        ca2 = Decimal(str(sc.ca2_score)) if sc.ca2_score is not None else ZERO
        exam = Decimal(str(sc.exam_score)) if sc.exam_score is not None else ZERO

        if is_midterm and scheme.midterm_uses_ca1_only:
            total_val = ca1
        elif is_midterm:
            total_val = ca1 + ca2
        else:
            total_val = ca1 + ca2 + exam

        pct = _q2((total_val / obtainable) * HUNDRED) if obtainable > ZERO else ZERO
        letter, gp, auto_remark = grade_from_percentage(pct)

        entry = {
            "student": st,
            "not_offered": False,
            "ca1": sc.ca1_score,
            "ca2": sc.ca2_score,
            "exam": sc.exam_score,
            "total": _q2(total_val),
            "percentage": pct,
            "grade": letter,
            "grade_point": _q2(gp),
            "remark": sc.teacher_remark if sc.teacher_remark else auto_remark,
        }
        rows.append(entry)
        ranked_pool.append(entry)

    ranked_pool.sort(key=lambda e: e["percentage"], reverse=True)
    assign_tie_aware_ranks(ranked_pool, score_key="percentage")

    rank_by_student = {e["student"].id: e["position_label"] for e in ranked_pool}
    for r in rows:
        r["position_label"] = rank_by_student.get(r["student"].id, "—")

    avg_pct = (
        _q2(sum((e["percentage"] for e in ranked_pool), ZERO) / Decimal(len(ranked_pool)))
        if ranked_pool
        else ZERO
    )

    return {
        "class_level": class_level,
        "subject": subject,
        "term": term,
        "mode": "midterm" if is_midterm else "terminal",
        "scheme": scheme,
        "obtainable": _q2(obtainable),
        "rows": rows,
        "graded_count": len(ranked_pool),
        "class_average_pct": avg_pct,
    }

def get_user_academic_scope(user, school, term=None) -> dict:
    """
    Returns the exact classes and (class_id, subject_id) pairs a user can manage.
    """
    profile = getattr(user, "staff_profile", None) or getattr(user, "staffprofile", None)
    role = getattr(profile, "role", None)

    is_academic_admin = bool(
        user.is_superuser
        or role in {
            StaffProfile.ROLE_OWNER,
            StaffProfile.ROLE_HEAD_TEACHER,
            StaffProfile.ROLE_REGISTRAR,
        }
    )

    if is_academic_admin:
        all_classes = list(ClassLevel.objects.filter(school=school).order_by("name"))
        all_subjects = list(Subject.objects.filter(school=school, is_active=True).order_by("name"))
        return {
            "role": role or "SUPERUSER",
            "is_academic_admin": True,
            "is_class_teacher": False,
            "is_subject_teacher": False,
            "managed_classes": all_classes,
            "managed_class_ids": {c.id for c in all_classes},
            "subject_assignments": [],
            "allowed_subject_pairs": None,  # None = unrestricted
            "all_classes": all_classes,
            "all_subjects": all_subjects,
        }

    ct_qs = ClassTeacherAssignment.objects.filter(
        school=school, teacher=user, is_active=True
    ).select_related("class_level")
    if term:
        ct_qs = ct_qs.filter(Q(term=term) | Q(term__isnull=True))
    managed_classes = [a.class_level for a in ct_qs]
    managed_class_ids = {c.id for c in managed_classes}

    st_qs = SubjectTeacherAssignment.objects.filter(
        school=school, teacher=user, is_active=True
    ).select_related("class_level", "subject")
    if term:
        st_qs = st_qs.filter(Q(term=term) | Q(term__isnull=True))
    subject_assignments = list(st_qs)

    # Allowed (class_id, subject_id) pairs for score entry:
    # 1. Any subject in a class where user is Class Teacher
    # 2. Specific (class, subject) pairs where user is Subject Teacher
    allowed_pairs = {(a.class_level_id, a.subject_id) for a in subject_assignments}
    if managed_class_ids:
        all_subj_ids = list(
            Subject.objects.filter(school=school, is_active=True).values_list("id", flat=True)
        )
        for cid in managed_class_ids:
            for sid in all_subj_ids:
                allowed_pairs.add((cid, sid))

    accessible_class_ids = managed_class_ids | {a.class_level_id for a in subject_assignments}
    accessible_subject_ids = {a.subject_id for a in subject_assignments}
    if managed_class_ids:
        accessible_subject_ids.update(
            Subject.objects.filter(school=school, is_active=True).values_list("id", flat=True)
        )

    return {
        "role": role,
        "is_academic_admin": False,
        "is_class_teacher": bool(managed_classes),
        "is_subject_teacher": bool(subject_assignments),
        "managed_classes": managed_classes,
        "managed_class_ids": managed_class_ids,
        "subject_assignments": subject_assignments,
        "allowed_subject_pairs": allowed_pairs,
        "all_classes": list(ClassLevel.objects.filter(id__in=accessible_class_ids).order_by("name")),
        "all_subjects": list(Subject.objects.filter(id__in=accessible_subject_ids).order_by("name")),
    }

def can_view_subject_broadsheet(user, school, subject, class_level, term=None) -> bool:
    scope = get_user_academic_scope(user, school, term=term)
    if scope["is_academic_admin"]:
        return True
    if class_level.id in scope["managed_class_ids"]:
        return True
    return (class_level.id, subject.id) in scope["allowed_subject_pairs"]


def can_view_student_report(user, school, student, term=None) -> bool:
    scope = get_user_academic_scope(user, school, term=term)
    if scope["is_academic_admin"]:
        return True
    return bool(student.class_level_id and student.class_level_id in scope["managed_class_ids"])


def can_view_class_broadsheet(user, school, class_level, term=None) -> bool:
    scope = get_user_academic_scope(user, school, term=term)
    if scope["is_academic_admin"]:
        return True
    return class_level.id in scope["managed_class_ids"]

def build_class_broadsheet(
    class_level: ClassLevel,
    term: Term,
    mode: str = "terminal",
) -> tuple[list[Subject], list[dict]]:
    school = class_level.school if class_level else School.objects.first()
    scheme = get_assessment_scheme(school=school, class_level=class_level, term=term)
    is_midterm = (mode or "").lower() == "midterm"

    enrollments = list(
        TermEnrollment.objects.filter(
            term=term,
            class_level=class_level,
            status=Student.STATUS_ACTIVE,
        )
        .select_related("student")
        .order_by("student__first_name", "student__last_name")
    )
    students = (
        [e.student for e in enrollments]
        if enrollments
        else list(
            Student.objects.filter(class_level=class_level, status=Student.STATUS_ACTIVE).order_by(
                "first_name", "last_name"
            )
        )
    )

    all_subjects = (
        list(Subject.objects.filter(school=school, is_active=True).order_by("name"))
        if school
        else []
    )
    relevant_ids = set(
        ClassSubject.objects.filter(class_level=class_level)
        .filter(Q(term=term) | Q(term__isnull=True))
        .values_list("subject_id", flat=True)
    )
    student_ids = [s.id for s in students]
    if student_ids:
        relevant_ids.update(
            StudentSubject.objects.filter(student_id__in=student_ids, is_active=True)
            .filter(Q(term=term) | Q(term__isnull=True))
            .values_list("subject_id", flat=True)
        )
        relevant_ids.update(
            SubjectScore.objects.filter(student_id__in=student_ids, term=term)
            .values_list("subject_id", flat=True)
        )

    subjects = [s for s in all_subjects if s.id in relevant_ids]
    subject_ids = {s.id for s in subjects}

    scores_qs = SubjectScore.objects.filter(
        student_id__in=student_ids,
        term=term,
        subject_id__in=subject_ids,
    )
    score_lookup = {(sc.student_id, sc.subject_id): sc for sc in scores_qs}

    ordered_terms = get_ordered_terms(school=school)
    target_idx = next(
        (i for i, t in enumerate(ordered_terms) if t.id == term.id), len(ordered_terms) - 1
    )
    prior_terms = ordered_terms[: target_idx + 1]

    rows = []
    for st in students:
        reg_ids = set(
            get_student_registered_subjects(st, term=term).values_list("id", flat=True)
        )
        ordered_cells = []
        cells_by_id = {}
        total_obt = ZERO
        total_max = ZERO
        gp_weighted = ZERO
        weight_sum = ZERO
        has_any_score = False

        for subj in subjects:
            sc = score_lookup.get((st.id, subj.id))
            if subj.id not in reg_ids and not sc:
                ordered_cells.append(None)
                cells_by_id[subj.id] = None
                continue

            if not sc or (sc.ca1_score is None and sc.ca2_score is None and sc.exam_score is None):
                cell_data = {"obtained": None, "not_scored": True}
                ordered_cells.append(cell_data)
                cells_by_id[subj.id] = cell_data
                continue

            has_any_score = True
            c1 = Decimal(str(sc.ca1_score)) if sc.ca1_score is not None else ZERO
            c2 = Decimal(str(sc.ca2_score)) if sc.ca2_score is not None else ZERO
            ex = Decimal(str(sc.exam_score)) if sc.exam_score is not None else ZERO

            if is_midterm and scheme.midterm_uses_ca1_only:
                obt = c1
                mx = Decimal(str(scheme.max_ca1 or Decimal("15.00")))
            elif is_midterm:
                obt = c1 + c2
                mx = Decimal(str(scheme.max_ca1 or ZERO)) + Decimal(str(scheme.max_ca2 or ZERO))
            else:
                obt = c1 + c2 + ex
                mx = Decimal(str(scheme.total_obtainable or HUNDRED))

            pct = _q2((obt / mx) * HUNDRED) if mx > ZERO else ZERO
            letter, gp, _ = grade_from_percentage(pct)
            w = Decimal(str(subj.credit_weight or ONE))
            if w <= ZERO:
                w = ONE

            total_obt += obt
            total_max += mx
            gp_weighted += gp * w
            weight_sum += w

            cell_data = {
                "obtained": _q2(obt),
                "percentage": pct,
                "grade": letter,
                "gp": _q2(gp),
            }
            ordered_cells.append(cell_data)
            cells_by_id[subj.id] = cell_data

        overall_pct = _q2((total_obt / total_max) * HUNDRED) if (has_any_score and total_max > ZERO) else None
        gpa = _q2(gp_weighted / weight_sum) if (has_any_score and weight_sum > ZERO) else None
        overall_grade, _, _ = grade_from_percentage(overall_pct) if overall_pct is not None else ("—", ZERO, "")

        # Compute cumulative GPA up to selected term
        cgpa_gp_sum = ZERO
        cgpa_w_sum = ZERO
        for t in prior_terms:
            t_reg_ids = list(
                get_student_registered_subjects(st, term=t).values_list("id", flat=True)
            )
            t_scores = SubjectScore.objects.filter(
                student=st, term=t, subject_id__in=t_reg_ids
            ).select_related("subject")
            t_scheme = get_assessment_scheme(school=school, class_level=class_level, term=t)
            use_mid = bool(is_midterm and t.id == term.id)
            for tsc in t_scores:
                has_s, s_obt, s_max = _score_for_mode(tsc, t_scheme, is_midterm=use_mid)
                if not has_s or s_max <= ZERO:
                    continue
                tw = Decimal(str(tsc.subject.credit_weight or ONE))
                if tw <= ZERO:
                    tw = ONE
                _, tgp, _ = grade_from_percentage(_q2((s_obt / s_max) * HUNDRED))
                cgpa_gp_sum += tgp * tw
                cgpa_w_sum += tw
        cgpa = _q2(cgpa_gp_sum / cgpa_w_sum) if cgpa_w_sum > ZERO else gpa

        rows.append(
            {
                "student": st,
                "cells": ordered_cells,
                "cells_by_id": cells_by_id,
                "total_obtained": _q2(total_obt) if has_any_score else ZERO,
                "total_obtainable": _q2(total_max) if has_any_score else ZERO,
                "percentage": overall_pct if overall_pct is not None else ZERO,
                "overall_percentage": overall_pct,
                "overall_grade": overall_grade,
                "term_gpa": gpa if gpa is not None else "—",
                "gpa": gpa,
                "cgpa": cgpa if cgpa is not None else "—",
                "_sort_pct": overall_pct if overall_pct is not None else Decimal("-1.00"),
            }
        )

    rows.sort(key=lambda r: r["_sort_pct"], reverse=True)
    assign_tie_aware_ranks(rows, score_key="_sort_pct")
    for r in rows:
        if r["_sort_pct"] < ZERO:
            r["position_label"] = "—"
        r.pop("_sort_pct", None)

    return subjects, rows