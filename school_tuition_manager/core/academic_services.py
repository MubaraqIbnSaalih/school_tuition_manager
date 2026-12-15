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

DEFAULT_INSIGHT_VERDICTS = {
    "strong_balanced": "Strong & Balanced",
    "steady_progress": "Steady Progress",
    "masked_weakness": "Masked Weakness",
    "close_to_credit": "Close to Credit",
    "needs_extra_care": "Needs Extra Care",
}


def _q2(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _q1(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def get_academic_role(user) -> str:
    if not user or not user.is_authenticated:
        return ""
    if user.is_superuser:
        return StaffProfile.ROLE_OWNER
    profile = getattr(user, "staff_profile", None) or getattr(user, "staffprofile", None)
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
    qs = ClassTeacherAssignment.objects.filter(class_level=class_level, is_active=True)
    if term is not None:
        qs = qs.filter(Q(term=term) | Q(term__isnull=True))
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
        qs = qs.filter(Q(term=term) | Q(term__isnull=True))
    return set(qs.values_list("teacher_id", flat=True))


def get_active_subject_teacher_assignment(
    subject: Subject,
    class_level: ClassLevel,
    term: Term | None = None,
) -> SubjectTeacherAssignment | None:
    if not subject or not class_level:
        return None
    qs = SubjectTeacherAssignment.objects.filter(
        subject=subject,
        class_level=class_level,
        is_active=True,
    ).select_related("teacher")
    if term is not None:
        qs = qs.filter(Q(term=term) | Q(term__isnull=True))
    return qs.order_by("-term_id", "-id").first()


def can_manage_attendance(user, class_level: ClassLevel, term: Term | None = None) -> bool:
    if not user or not user.is_authenticated:
        return False
    if can_override_academics(user):
        return True
    return user.id in get_active_class_teacher_ids(class_level, term=term)


def get_user_academic_scope(user, school, term=None) -> dict:
    profile = getattr(user, "staff_profile", None) or getattr(user, "staffprofile", None)
    role = getattr(profile, "role", None)

    is_academic_admin = bool(
        user.is_superuser
        or role
        in {
            StaffProfile.ROLE_OWNER,
            StaffProfile.ROLE_HEAD_TEACHER,
            StaffProfile.ROLE_REGISTRAR,
        }
    )

    if is_academic_admin:
        all_classes = list(ClassLevel.objects.filter(school=school).order_by("name")) if school else []
        all_subjects = (
            list(Subject.objects.filter(school=school, is_active=True).order_by("name"))
            if school
            else []
        )
        return {
            "role": role or "SUPERUSER",
            "is_academic_admin": True,
            "is_class_teacher": False,
            "is_subject_teacher": False,
            "managed_classes": all_classes,
            "managed_class_ids": {c.id for c in all_classes},
            "subject_assignments": [],
            "allowed_subject_pairs": None,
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

    allowed_pairs = {(a.class_level_id, a.subject_id) for a in subject_assignments}
    if managed_class_ids and school:
        all_subj_ids = list(
            Subject.objects.filter(school=school, is_active=True).values_list("id", flat=True)
        )
        for cid in managed_class_ids:
            for sid in all_subj_ids:
                allowed_pairs.add((cid, sid))

    accessible_class_ids = managed_class_ids | {a.class_level_id for a in subject_assignments}
    accessible_subject_ids = {a.subject_id for a in subject_assignments}
    if managed_class_ids and school:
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


def can_edit_subject_scores(user, subject, class_level, term=None, school=None) -> bool:
    if school is None:
        school = getattr(class_level, "school", None) or getattr(subject, "school", None)
    scope = get_user_academic_scope(user, school, term=term)
    if scope["is_academic_admin"]:
        return True
    return (class_level.id, subject.id) in (scope["allowed_subject_pairs"] or set())


def can_view_subject_broadsheet(user, school, subject, class_level, term=None) -> bool:
    scope = get_user_academic_scope(user, school, term=term)
    if scope["is_academic_admin"]:
        return True
    if class_level.id in scope["managed_class_ids"]:
        return True
    return (class_level.id, subject.id) in (scope["allowed_subject_pairs"] or set())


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
        st_scoped = st_qs.filter(Q(term=term) | Q(term__isnull=True))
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
    return ("F9", Decimal("0.00"), "Fail")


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
    records = list(DailyAttendance.objects.filter(student=student, term=term).order_by("date"))
    units_obtained = ZERO
    units_obtainable = ZERO
    days_present = 0
    days_absent = 0

    for rec in records:
        max_u = rec.max_daily_units or Decimal("2.0")
        got_u = rec.units_present or ZERO
        units_obtainable += max_u
        units_obtained += got_u
        if got_u > ZERO:
            days_present += 1
        else:
            days_absent += 1

    units_absent = max(ZERO, units_obtainable - units_obtained)
    percentage = (
        _q1((units_obtained / units_obtainable) * HUNDRED)
        if units_obtainable > ZERO
        else Decimal("0.0")
    )

    return {
        "records_count": len(records),
        "units_obtained": _q1(units_obtained),
        "units_obtainable": _q1(units_obtainable),
        "units_absent": _q1(units_absent),
        "days_present": days_present,
        "days_absent": days_absent,
        "percentage": percentage,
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
    students = (
        [e.student for e in enrollments]
        if enrollments
        else list(
            Student.objects.filter(class_level=class_level, status=Student.STATUS_ACTIVE).order_by(
                "first_name", "last_name"
            )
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
            day_cells.append({"date": d, "display": cell_display, "status": cell_status})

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


def generate_automated_remarks(
    student: Student,
    overall_pct: Decimal,
    term_gpa: Decimal,
    attendance: dict,
    strengths: list[dict],
    weaknesses: list[dict],
    school: School | None = None,
) -> tuple[str, str]:
    if school is not None and getattr(school, "enable_auto_remarks", True) is False:
        return ("", "")

    first_name = (student.first_name or "Student").strip()
    att_pct = Decimal(str(attendance.get("percentage") or Decimal("100.0")))
    top_names = [s["subject"].name for s in (strengths or [])[:2] if s.get("subject")]
    weak_names = [w["subject"].name for w in (weaknesses or [])[:2] if w.get("subject")]

    if overall_pct >= Decimal("75.00") or term_gpa >= Decimal("4.50"):
        ct_base = (
            f"{first_name} delivered an outstanding performance this term with strong mastery across subjects"
            + (f", particularly in {' and '.join(top_names)}." if top_names else ".")
        )
        pr_base = (
            f"Commendable academic excellence by {first_name}. Keep up this high standard and aim even higher next term."
        )
    elif overall_pct >= Decimal("60.00") or term_gpa >= Decimal("3.50"):
        ct_base = (
            f"{first_name} made solid progress this term"
            + (f", showing strength in {' and '.join(top_names)}" if top_names else "")
            + (f" while needing extra practice in {' and '.join(weak_names)}" if weak_names else "")
            + "."
        )
        pr_base = (
            f"Good result overall. With consistent revision and focus on weaker areas, {first_name} can reach distinction level."
        )
    elif overall_pct >= Decimal("50.00") or term_gpa >= Decimal("2.50"):
        ct_base = (
            f"{first_name} achieved a fair result this term"
            + (f", with encouraging marks in {' and '.join(top_names)}" if top_names else "")
            + (f", though {' and '.join(weak_names)} requires closer attention" if weak_names else "")
            + "."
        )
        pr_base = (
            f"Fair performance. {first_name} is encouraged to stay focused, complete assignments promptly, and seek timely help where needed."
        )
    else:
        ct_base = (
            f"{first_name} had a challenging term and needs structured support"
            + (f", especially in {' and '.join(weak_names)}" if weak_names else "")
            + "."
        )
        pr_base = (
            f"Academic support is advised for {first_name} next term. Closer home-school follow-up and steady study habits are recommended."
        )

    if attendance.get("records_count", 0) > 0 and att_pct < Decimal("75.0"):
        ct_base += f" Punctuality and class attendance ({att_pct}%) should also improve next term."
        pr_base += f" Note that attendance stood at {att_pct}%; regular school attendance is essential."

    return (ct_base.strip(), pr_base.strip())


def _scheme_max_total(scheme: AssessmentScheme) -> Decimal:
    raw_tot = getattr(scheme, "total_obtainable", None)
    if raw_tot is not None and Decimal(str(raw_tot)) > ZERO:
        return Decimal(str(raw_tot))
    c1 = Decimal(str(getattr(scheme, "max_ca1", None) or Decimal("15.00")))
    c2 = Decimal(str(getattr(scheme, "max_ca2", None) or Decimal("15.00")))
    ex = Decimal(str(getattr(scheme, "max_exam", None) or Decimal("70.00")))
    calc = c1 + c2 + ex
    return calc if calc > ZERO else HUNDRED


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

    has_score = sc.ca1_score is not None or sc.ca2_score is not None or sc.exam_score is not None
    if not has_score:
        return False, ZERO, ZERO
    max_pts = _scheme_max_total(scheme)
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

    class_student_ids = (
        list(
            TermEnrollment.objects.filter(term=term, class_level=class_level).values_list(
                "student_id", flat=True
            )
        )
        if class_level
        else []
    )
    if not class_student_ids and class_level:
        class_student_ids = list(
            Student.objects.filter(class_level=class_level).values_list("id", flat=True)
        )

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
    class_subj_high_map = {sid: max(vals) for sid, vals in class_subj_pcts.items() if vals}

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
        _q2((total_obtained / total_obtainable) * HUNDRED) if total_obtainable > ZERO else ZERO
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

    ordered_terms = list(get_ordered_terms(school=school))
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
            SubjectScore.objects.filter(
                student=student, term=t, subject_id__in=t_reg_ids
            ).select_related("subject")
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
    auto_ct_remark, auto_pr_remark = generate_automated_remarks(
        student=student,
        overall_pct=overall_pct,
        term_gpa=term_gpa,
        attendance=attendance,
        strengths=strengths,
        weaknesses=weaknesses,
        school=school,
    )
    effective_ct_remark = (
        remarks_obj.class_teacher_remark
        if (remarks_obj and (remarks_obj.class_teacher_remark or "").strip())
        else auto_ct_remark
    )
    effective_pr_remark = (
        remarks_obj.principal_remark
        if (remarks_obj and (remarks_obj.principal_remark or "").strip())
        else auto_pr_remark
    )

    next_term_begins = getattr(term, "next_term_begins", None) or getattr(
        school, "next_term_begins", None
    )
    result_insight = build_result_insight(overall_pct, term_gpa, score_rows, school=school)
    track_guidance = build_cumulative_track_guidance(student, term, school=school)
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
        "auto_class_teacher_remark": auto_ct_remark,
        "auto_principal_remark": auto_pr_remark,
        "effective_class_teacher_remark": effective_ct_remark,
        "effective_principal_remark": effective_pr_remark,
        "next_term_begins": next_term_begins,
        "result_insight": result_insight,
        "track_guidance": track_guidance,
    }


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
            SubjectScore.objects.filter(student_id__in=student_ids, term=term).values_list(
                "subject_id", flat=True
            )
        )

    subjects = [s for s in all_subjects if s.id in relevant_ids]
    subject_ids = {s.id for s in subjects}

    scores_qs = SubjectScore.objects.filter(
        student_id__in=student_ids,
        term=term,
        subject_id__in=subject_ids,
    )
    score_lookup = {(sc.student_id, sc.subject_id): sc for sc in scores_qs}

    ordered_terms = list(get_ordered_terms(school=school))
    target_idx = next(
        (i for i, t in enumerate(ordered_terms) if t.id == term.id), len(ordered_terms) - 1
    )
    prior_terms = ordered_terms[: target_idx + 1]

    rows = []
    for st in students:
        reg_ids = set(get_student_registered_subjects(st, term=term).values_list("id", flat=True))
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
                mx = _scheme_max_total(scheme)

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

        overall_pct = (
            _q2((total_obt / total_max) * HUNDRED) if (has_any_score and total_max > ZERO) else None
        )
        gpa = _q2(gp_weighted / weight_sum) if (has_any_score and weight_sum > ZERO) else None
        overall_grade, _, _ = (
            grade_from_percentage(overall_pct) if overall_pct is not None else ("—", ZERO, "")
        )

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


def build_student_cumulative_transcript(student: Student) -> dict:
    school = student.class_level.school if student.class_level else School.objects.first()
    ordered_terms = list(get_ordered_terms(school=school))

    term_reports = []
    cum_gp_sum = ZERO
    cum_weight_sum = ZERO

    for term in ordered_terms:
        has_any_data = (
            SubjectScore.objects.filter(student=student, term=term).exists()
            or DailyAttendance.objects.filter(student=student, term=term).exists()
            or TermEnrollment.objects.filter(student=student, term=term).exists()
        )
        if not has_any_data:
            continue

        rep = build_student_term_report(student, term, mode="terminal")
        if not rep["score_rows"] and rep["attendance"]["records_count"] == 0:
            continue

        term_reports.append(rep)
        if rep["score_rows"]:
            for row in rep["score_rows"]:
                w = Decimal(str(row["subject"].credit_weight or ONE))
                if w <= ZERO:
                    w = ONE
                cum_gp_sum += Decimal(str(row["grade_point"])) * w
                cum_weight_sum += w

    overall_cgpa = _q2(cum_gp_sum / cum_weight_sum) if cum_weight_sum > ZERO else ZERO
    standing_label, standing_tone = get_gpa_standing(overall_cgpa)

    return {
        "student": student,
        "school": school,
        "term_reports": term_reports,
        "cgpa": overall_cgpa,
        "standing_label": standing_label,
        "standing_tone": standing_tone,
    }


def build_subject_broadsheet(
    subject: Subject,
    class_level: ClassLevel,
    term: Term,
    mode: str = "terminal",
) -> dict:
    school = class_level.school if class_level else School.objects.first()
    scheme = get_assessment_scheme(school=school, class_level=class_level, term=term)
    is_midterm = (mode or "").lower() == "midterm"

    # Resolve active subject teacher (matching term or standing all-term assignment)
    teacher_assignment = get_active_subject_teacher_assignment(subject, class_level, term=term)
    subject_teacher = teacher_assignment.teacher if teacher_assignment else None
    teacher_name = (
        (subject_teacher.get_full_name().strip() or subject_teacher.username)
        if subject_teacher
        else "Not Assigned"
    )

    if is_midterm and scheme.midterm_uses_ca1_only:
        max_total = Decimal(str(scheme.max_ca1 or Decimal("15.00")))
    elif is_midterm:
        max_total = Decimal(str(scheme.max_ca1 or ZERO)) + Decimal(str(scheme.max_ca2 or ZERO))
    else:
        max_total = _scheme_max_total(scheme)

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

    scores_map = {
        sc.student_id: sc
        for sc in SubjectScore.objects.filter(
            student_id__in=[s.id for s in students],
            term=term,
            subject=subject,
        )
    }

    rows = []
    scored_pcts = []
    for st in students:
        sc = scores_map.get(st.id)
        if not sc or (sc.ca1_score is None and sc.ca2_score is None and sc.exam_score is None):
            rows.append(
                {
                    "student": st,
                    "ca1": None,
                    "ca2": None,
                    "exam": None,
                    "total": None,
                    "obtained": None,
                    "obtainable": None,
                    "percentage": None,
                    "grade": "—",
                    "grade_point": None,
                    "remark": "Not Scored",
                    "_sort_pct": Decimal("-1.00"),
                }
            )
            continue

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
            mx = _scheme_max_total(scheme)

        pct = _q2((obt / mx) * HUNDRED) if mx > ZERO else ZERO
        letter, gp, auto_remark = grade_from_percentage(pct)
        scored_pcts.append(pct)

        rows.append(
            {
                "student": st,
                "ca1": sc.ca1_score,
                "ca2": sc.ca2_score,
                "exam": sc.exam_score,
                "total": _q2(obt),
                "obtained": _q2(obt),
                "obtainable": _q2(mx),
                "percentage": pct,
                "grade": letter,
                "grade_point": _q2(gp),
                "remark": sc.teacher_remark if sc.teacher_remark else auto_remark,
                "_sort_pct": pct,
            }
        )

    rows.sort(key=lambda r: r["_sort_pct"], reverse=True)
    assign_tie_aware_ranks(rows, score_key="_sort_pct")
    for r in rows:
        if r["_sort_pct"] < ZERO:
            r["position_label"] = "—"
        r.pop("_sort_pct", None)

    class_avg = _q2(sum(scored_pcts, ZERO) / Decimal(len(scored_pcts))) if scored_pcts else ZERO
    highest_pct = max(scored_pcts) if scored_pcts else ZERO
    lowest_pct = min(scored_pcts) if scored_pcts else ZERO

    return {
        "subject": subject,
        "class_level": class_level,
        "term": term,
        "mode": "midterm" if is_midterm else "terminal",
        "scheme": scheme,
        "max_total": int(max_total) if max_total == int(max_total) else max_total,
        "teacher": subject_teacher,
        "subject_teacher": subject_teacher,
        "teacher_name": teacher_name,
        "rows": rows,
        "class_average": class_avg,
        "highest_percentage": highest_pct,
        "lowest_percentage": lowest_pct,
    }


def sync_compulsory_subjects_for_class(
    class_level: ClassLevel,
    term: Term | None = None,
    user=None,
) -> int:
    if not class_level:
        return 0

    cs_qs = ClassSubject.objects.filter(class_level=class_level, is_compulsory=True)
    if term is not None:
        scoped_ids = list(cs_qs.filter(term=term).values_list("subject_id", flat=True))
        compulsory_ids = scoped_ids or list(
            cs_qs.filter(term__isnull=True).values_list("subject_id", flat=True)
        )
    else:
        compulsory_ids = list(cs_qs.filter(term__isnull=True).values_list("subject_id", flat=True))

    if not compulsory_ids:
        return 0

    if term is not None:
        student_ids = list(
            TermEnrollment.objects.filter(
                term=term,
                class_level=class_level,
                status=Student.STATUS_ACTIVE,
            ).values_list("student_id", flat=True)
        )
    else:
        student_ids = []

    if not student_ids:
        student_ids = list(
            Student.objects.filter(
                class_level=class_level,
                status=Student.STATUS_ACTIVE,
            ).values_list("id", flat=True)
        )

    if not student_ids:
        return 0

    existing_pairs = set(
        StudentSubject.objects.filter(
            student_id__in=student_ids,
            subject_id__in=compulsory_ids,
            term=term,
        ).values_list("student_id", "subject_id")
    )

    to_create = [
        StudentSubject(
            student_id=sid,
            subject_id=sub_id,
            term=term,
            is_active=True,
            assigned_by=user,
        )
        for sid in student_ids
        for sub_id in compulsory_ids
        if (sid, sub_id) not in existing_pairs
    ]

    if to_create:
        StudentSubject.objects.bulk_create(to_create, ignore_conflicts=True)

    return len(to_create)


def _classify_subject_bucket(subject: Subject) -> str:
    explicit = (getattr(subject, "stream_tag", "") or "").strip().upper()
    if explicit in {"QUANT", "SCIENCE", "COMMERCIAL", "ARTS_SOCIAL"}:
        return explicit

    text = f"{subject.name or ''} {subject.code or ''}".lower()

    if any(
        k in text
        for k in (
            "further math",
            "general math",
            "math",
            "mth",
            "computer",
            "ict",
            "information tech",
            "digital tech",
            "data processing",
            "statistics",
        )
    ):
        return "QUANT"

    if any(
        k in text
        for k in (
            "physics",
            "chemistry",
            "biology",
            "basic science",
            "intermediate science",
            "basic tech",
            "agric",
            "animal husbandry",
            "fishery",
            "health",
            "phe",
            "physical & health",
            "physical and health",
            "technical drawing",
            "auto mech",
            "electrical",
            "electronics",
            "building construction",
            "woodwork",
            "metalwork",
            "food and nutrition",
            "foods and nutrition",
            "science",
        )
    ):
        return "SCIENCE"

    if any(
        k in text
        for k in (
            "business",
            "account",
            "commerce",
            "econom",
            "book keeping",
            "bookkeeping",
            "marketing",
            "office practice",
            "store management",
            "insurance",
            "entrepreneur",
            "home econom",
        )
    ):
        return "COMMERCIAL"

    return "ARTS_SOCIAL"


def _detect_class_stage(class_level: ClassLevel | None) -> str:
    if not class_level or not class_level.name:
        return "OTHER"
    name = class_level.name.upper().strip()
    if "JSS" in name or "JUNIOR" in name or name.startswith("JS"):
        return "JSS"
    if "SSS" in name or "SENIOR" in name or name.startswith("SS"):
        return "SSS"
    return "OTHER"


def _resolve_verdict_label(key: str, school: School | None = None) -> str:
    fallback = DEFAULT_INSIGHT_VERDICTS.get(key, "Result Summary")
    if not school:
        return fallback
    overrides = getattr(school, "custom_insight_verdicts", None) or {}
    if isinstance(overrides, dict):
        custom_val = (overrides.get(key) or "").strip()
        if custom_val:
            return custom_val
    return fallback


def build_result_insight(
    overall_pct: Decimal,
    term_gpa: Decimal,
    score_rows: list[dict],
    school: School | None = None,
) -> dict:
    if not score_rows:
        return {"verdict": "", "tone": "secondary", "message": ""}

    f9_count = sum(1 for r in score_rows if r.get("grade") == "F9")
    credit_count = sum(
        1 for r in score_rows if Decimal(str(r.get("percentage") or 0)) >= Decimal("50.00")
    )
    total_subjects = len(score_rows)

    if overall_pct >= Decimal("50.00") and term_gpa < Decimal("2.50"):
        return {
            "verdict": _resolve_verdict_label("masked_weakness", school),
            "tone": "warning",
            "message": (
                f"Your {overall_pct}% average may hide differences in performance between subjects. "
                f"Your {term_gpa} GPA suggests that some lower-scoring subjects may be pulling down "
                f"your overall standing. Review the individual subject results and prioritise support "
                f"where it is most needed."
            ),
        }
    if overall_pct < Decimal("50.00") and term_gpa >= Decimal("2.00") and f9_count == 0:
        return {
            "verdict": _resolve_verdict_label("close_to_credit", school),
            "tone": "info",
            "message": (
                f"Your {overall_pct}% average is below 50%, but none of the recorded subjects is currently "
                f"graded F9. Focus on the subjects with the lowest marks and work towards raising them "
                f"into the credit range."
            ),
        }
    if overall_pct >= Decimal("65.00") and term_gpa >= Decimal("3.50"):
        return {
            "verdict": _resolve_verdict_label("strong_balanced", school),
            "tone": "success",
            "message": (
                f"Your {overall_pct}% average and {term_gpa} GPA show strong, steady work across "
                f"{credit_count} of {total_subjects} subjects. Keep up this habit and build on your top areas."
            ),
        }
    if overall_pct >= Decimal("50.00") and term_gpa >= Decimal("2.50"):
        return {
            "verdict": _resolve_verdict_label("steady_progress", school),
            "tone": "primary",
            "message": (
                f"Your {overall_pct}% average and {term_gpa} GPA match well, showing dependable credit passes "
                f"in {credit_count} of {total_subjects} subjects. Lifting a few C grades into B grades will move you higher."
            ),
        }
    return {
        "verdict": _resolve_verdict_label("needs_extra_care", school),
        "tone": "danger",
        "message": (
            f"Both your {overall_pct}% average and {term_gpa} GPA show foundational gaps across several subjects. "
            f"Regular practice, extra support at school and home, and closer attention to basics next term will help."
        ),
    }


def build_cumulative_track_guidance(
    student: Student,
    term: Term,
    school: School | None = None,
) -> dict | None:
    class_level = student.class_level
    stage = _detect_class_stage(class_level)
    if stage not in ("JSS", "SSS"):
        return None

    ordered_terms = list(get_ordered_terms(school=school))
    target_idx = next(
        (i for i, t in enumerate(ordered_terms) if t.id == term.id), len(ordered_terms) - 1
    )
    prior_terms = ordered_terms[: target_idx + 1]

    if stage == "JSS":
        bucket_gp = {"QUANT": ZERO, "SCIENCE": ZERO, "COMMERCIAL": ZERO, "ARTS_SOCIAL": ZERO}
        bucket_w = {"QUANT": ZERO, "SCIENCE": ZERO, "COMMERCIAL": ZERO, "ARTS_SOCIAL": ZERO}
        jss_terms_used = 0

        for t in prior_terms:
            enr = (
                TermEnrollment.objects.filter(student=student, term=t)
                .select_related("class_level")
                .first()
            )
            t_class = enr.class_level if (enr and enr.class_level) else class_level
            if _detect_class_stage(t_class) != "JSS":
                continue

            t_reg_ids = list(
                get_student_registered_subjects(student, term=t).values_list("id", flat=True)
            )
            t_scores = list(
                SubjectScore.objects.filter(
                    student=student, term=t, subject_id__in=t_reg_ids
                ).select_related("subject")
            )
            if not t_scores:
                continue

            t_scheme = get_assessment_scheme(school=school, class_level=t_class, term=t)
            term_had_score = False
            for sc in t_scores:
                has_s, s_obt, s_max = _score_for_mode(sc, t_scheme, is_midterm=False)
                if not has_s or s_max <= ZERO:
                    continue
                term_had_score = True
                w = Decimal(str(sc.subject.credit_weight or ONE))
                if w <= ZERO:
                    w = ONE
                _, gp_item, _ = grade_from_percentage(_q2((s_obt / s_max) * HUNDRED))
                b = _classify_subject_bucket(sc.subject)
                bucket_gp[b] += gp_item * w
                bucket_w[b] += w

            if term_had_score:
                jss_terms_used += 1

        if jss_terms_used == 0:
            return None

        avgs = {
            b: (_q2(bucket_gp[b] / bucket_w[b]) if bucket_w[b] > ZERO else ZERO)
            for b in ("QUANT", "SCIENCE", "COMMERCIAL", "ARTS_SOCIAL")
        }
        q_gpa, s_gpa, c_gpa, a_gpa = (
            avgs["QUANT"],
            avgs["SCIENCE"],
            avgs["COMMERCIAL"],
            avgs["ARTS_SOCIAL"],
        )
        active_vals = [v for b, v in avgs.items() if bucket_w[b] > ZERO]
        if not active_vals:
            return None

        sci_blend = (
            _q2((q_gpa + s_gpa) / TWO)
            if (bucket_w["QUANT"] > ZERO and bucket_w["SCIENCE"] > ZERO)
            else max(q_gpa, s_gpa)
        )
        comm_blend = (
            _q2((q_gpa + c_gpa) / TWO)
            if (bucket_w["QUANT"] > ZERO and bucket_w["COMMERCIAL"] > ZERO)
            else max(q_gpa, c_gpa)
        )
        soc_blend = (
            _q2((a_gpa + c_gpa) / TWO)
            if (bucket_w["ARTS_SOCIAL"] > ZERO and bucket_w["COMMERCIAL"] > ZERO)
            else a_gpa
        )

        term_note = f"across {jss_terms_used} JSS term{'s' if jss_terms_used > 1 else ''}"

        if min(active_vals) >= Decimal("3.75"):
            best_bucket = max(avgs, key=lambda k: avgs[k])
            edge_map = {
                "SCIENCE": ("All-Round Scholar (Science & Analytical Edge)", "Science or Technical"),
                "QUANT": (
                    "All-Round Scholar (Quantitative & Computing Edge)",
                    "Science, Engineering, or Quantitative Commercial",
                ),
                "COMMERCIAL": (
                    "All-Round Scholar (Commercial & Financial Edge)",
                    "Commercial or Financial",
                ),
                "ARTS_SOCIAL": (
                    "All-Round Scholar (Arts & Social Science Edge)",
                    "Arts, Law, or Social Sciences",
                ),
            }
            title, stream_text = edge_map[best_bucket]
            detail = (
                f"Sustained strength in all subject groups {term_note}, with peak aptitude in "
                f"{best_bucket.replace('_', ' ').title()}, pointing toward {stream_text} tracks."
            )
        elif max(active_vals) < Decimal("2.50"):
            title = "Foundation Building Needed"
            detail = (
                f"Cumulative JSS record ({term_note}) shows core gaps across clusters; "
                f"strengthening English and Mathematics first is advised before specialization."
            )
        else:
            candidates = [
                (
                    sci_blend,
                    "Science & Analytical Oriented",
                    "strong scientific inquiry and quantitative reasoning (Science Track)",
                ),
                (
                    q_gpa,
                    "Analytical & Computing Oriented",
                    "strong numerical and logical problem solving (Computing, Technical, or Science)",
                ),
                (
                    comm_blend,
                    "Commercial & Financial Oriented",
                    "strong numerical and business concepts (Commercial Track)",
                ),
                (
                    soc_blend,
                    "Social Science Oriented",
                    "strong civic, economic, and analytical communication skills (Social Sciences)",
                ),
                (
                    a_gpa,
                    "Arts & Humanities Oriented",
                    "strong verbal, literary, and cultural expression (Arts & Humanities Track)",
                ),
            ]
            candidates.sort(key=lambda x: x[0], reverse=True)
            _, title, phrase = candidates[0]
            detail = f"Cumulative performance {term_note} indicates {phrase}."

        return {
            "stage": "JSS",
            "title": title,
            "detail": detail,
            "terms_count": jss_terms_used,
            "cluster_gpas": avgs,
        }

    t_reg_ids = list(
        get_student_registered_subjects(student, term=term).values_list("id", flat=True)
    )
    t_scores = list(
        SubjectScore.objects.filter(
            student=student, term=term, subject_id__in=t_reg_ids
        ).select_related("subject")
    )
    if not t_scores:
        return None

    scheme = get_assessment_scheme(school=school, class_level=class_level, term=term)
    eng_credit = False
    mth_credit = False
    total_credits = 0
    scored_count = 0
    bucket_counts = {"SCIENCE": 0, "COMMERCIAL": 0, "ARTS_SOCIAL": 0}
    bucket_gp_sum = {"SCIENCE": ZERO, "COMMERCIAL": ZERO, "ARTS_SOCIAL": ZERO}
    bucket_w_sum = {"SCIENCE": ZERO, "COMMERCIAL": ZERO, "ARTS_SOCIAL": ZERO}

    for sc in t_scores:
        has_s, s_obt, s_max = _score_for_mode(sc, scheme, is_midterm=False)
        if not has_s or s_max <= ZERO:
            continue
        scored_count += 1
        pct = _q2((s_obt / s_max) * HUNDRED)
        _, gp_item, _ = grade_from_percentage(pct)
        sname = (sc.subject.name or "").lower()
        is_credit = pct >= Decimal("50.00")
        if is_credit:
            total_credits += 1
        if "english" in sname and is_credit:
            eng_credit = True
        if "math" in sname and "further" not in sname and is_credit:
            mth_credit = True

        b = _classify_subject_bucket(sc.subject)
        if b in bucket_counts and "english" not in sname and "civic" not in sname:
            w = Decimal(str(sc.subject.credit_weight or ONE)) or ONE
            bucket_counts[b] += 1
            bucket_gp_sum[b] += gp_item * w
            bucket_w_sum[b] += w

    dept = max(bucket_counts, key=lambda k: bucket_counts[k])
    dept_label = {
        "SCIENCE": "Science",
        "COMMERCIAL": "Commercial",
        "ARTS_SOCIAL": "Arts & Social Sciences",
    }[dept]
    dept_gpa = _q2(bucket_gp_sum[dept] / bucket_w_sum[dept]) if bucket_w_sum[dept] > ZERO else ZERO

    if eng_credit and mth_credit and total_credits >= 5 and dept_gpa >= Decimal("2.50"):
        title = f"{dept_label} Track — On Pace for WAEC/NECO"
        detail = (
            f"Holds {total_credits} credits including English and Mathematics, "
            f"with a {dept_gpa} GPA in core {dept_label} subjects."
        )
    else:
        missing = []
        if not eng_credit:
            missing.append("English Language")
        if not mth_credit:
            missing.append("Mathematics")
        gap_note = f"Needs credit pass in {' and '.join(missing)}. " if missing else ""
        title = f"{dept_label} Track — Readiness Watch"
        detail = (
            f"{gap_note}Currently holds {total_credits} credit(s) of {scored_count} subjects "
            f"with {dept_gpa} GPA in core {dept_label} subjects."
        )

    return {
        "stage": "SSS",
        "title": title,
        "detail": detail,
        "dept_gpa": dept_gpa,
        "total_credits": total_credits,
    }


def build_ss1_stream_placement_sheet(
    school: School,
    term: Term | None = None,
    class_level: ClassLevel | None = None,
    track_filter: str = "",
    profile_filter: str = "",
    search_query: str = "",
) -> dict:
    ordered_terms = list(get_ordered_terms(school=school))
    selected_term = term
    if selected_term is None:
        third_terms = [
            t for t in ordered_terms if "3" in (t.name or "") or "third" in (t.name or "").lower()
        ]
        selected_term = (
            third_terms[-1] if third_terms else (ordered_terms[-1] if ordered_terms else None)
        )

    jss3_classes = (
        [
            c
            for c in ClassLevel.objects.filter(school=school).order_by("name")
            if _detect_class_stage(c) == "JSS"
            and ("3" in (c.name or "") or "THREE" in (c.name or "").upper())
        ]
        if school
        else []
    )
    target_classes = [class_level] if class_level else jss3_classes

    placement_rows = []
    track_counts: dict[str, int] = {}
    mismatch_count = 0

    for cls in target_classes:
        enrollments = (
            list(
                TermEnrollment.objects.filter(
                    term=selected_term,
                    class_level=cls,
                    status=Student.STATUS_ACTIVE,
                )
                .select_related("student")
                .order_by("student__first_name", "student__last_name")
            )
            if selected_term
            else []
        )
        students = (
            [e.student for e in enrollments]
            if enrollments
            else list(
                Student.objects.filter(class_level=cls, status=Student.STATUS_ACTIVE).order_by(
                    "first_name", "last_name"
                )
            )
        )

        for st in students:
            if not selected_term:
                continue
            rep = build_student_term_report(st, selected_term, mode="terminal")
            guidance = build_cumulative_track_guidance(st, selected_term, school=school)
            pct = rep["overall_percentage"]
            gpa = rep["term_gpa"]
            cgpa = rep["cgpa"]
            comp_gpa = cgpa if getattr(school, "show_cgpa_on_reports", True) else gpa

            is_mismatch = pct >= Decimal("50.00") and comp_gpa < Decimal("2.50")
            if is_mismatch:
                mismatch_count += 1

            if is_mismatch:
                statement = (
                    f"{pct}% average with {comp_gpa} GPA: strong marks in one subject are "
                    f"masking lower grades in others."
                )
            elif pct < Decimal("50.00") and comp_gpa >= Decimal("2.00"):
                statement = (
                    f"{pct}% average with {comp_gpa} GPA: close to credit across subjects with "
                    f"room to lift marks."
                )
            elif comp_gpa >= Decimal("3.50"):
                statement = (
                    f"{pct}% average with {comp_gpa} GPA: consistent strong performance across subjects."
                )
            elif comp_gpa >= Decimal("2.50"):
                statement = (
                    f"{pct}% average with {comp_gpa} GPA: steady credit standing across subjects."
                )
            else:
                statement = (
                    f"{pct}% average with {comp_gpa} GPA: needs foundational support across core subjects."
                )

            track_title = guidance["title"] if guidance else "General / Unclassified"
            track_detail = guidance["detail"] if guidance else ""
            track_counts[track_title] = track_counts.get(track_title, 0) + 1

            placement_rows.append(
                {
                    "student": st,
                    "class_level": cls,
                    "percentage": pct,
                    "term_gpa": gpa,
                    "cgpa": cgpa,
                    "statement": statement,
                    "recommended_track": track_title,
                    "track_detail": track_detail,
                    "is_mismatch": is_mismatch,
                    "terms_count": guidance["terms_count"] if guidance else 0,
                }
            )

    q_norm = (search_query or "").strip().lower()
    filtered_rows = []
    for r in placement_rows:
        if track_filter and r["recommended_track"] != track_filter:
            continue
        if profile_filter == "mismatch" and not r["is_mismatch"]:
            continue
        if profile_filter == "credit_plus" and r["cgpa"] < Decimal("2.50"):
            continue
        if profile_filter == "support" and r["cgpa"] >= Decimal("2.50"):
            continue
        if q_norm:
            hay = (
                f"{r['student'].first_name} {r['student'].last_name} "
                f"{r['student'].admission_number}".lower()
            )
            if q_norm not in hay:
                continue
        filtered_rows.append(r)

    return {
        "term": selected_term,
        "terms": ordered_terms,
        "jss3_classes": jss3_classes,
        "selected_class": class_level,
        "rows": filtered_rows,
        "total_count": len(placement_rows),
        "filtered_count": len(filtered_rows),
        "mismatch_count": mismatch_count,
        "track_counts": track_counts,
    }