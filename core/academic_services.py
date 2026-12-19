from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
import re

from django.db.models import Q
from django.utils import timezone

from .models import (
    AssessmentScheme,
    ClassLevel,
    ClassSubject,
    ClassTeacherAssignment,
    DailyAttendance,
    TermAttendanceSummary,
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
    "masked_weakness": "Uneven Subject Performance",
    "close_to_credit": "Close to Credit",
    "needs_extra_care": "Needs Extra Care",
}


def _q2(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _q1(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def _get_staff_profile(user):
    """Resolve a user's staff profile without relying on a reverse accessor name."""
    if not user or not getattr(user, "is_authenticated", False):
        return None
    return StaffProfile.objects.select_related("school").filter(user=user).first()


def get_academic_role(user) -> str:
    if not user or not getattr(user, "is_authenticated", False):
        return ""
    if user.is_superuser:
        return StaffProfile.ROLE_OWNER
    profile = _get_staff_profile(user)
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
    if not user or not getattr(user, "is_authenticated", False) or school is None:
        return {
            "role": None, "is_academic_admin": False, "is_school_viewer": False,
            "is_class_teacher": False, "is_subject_teacher": False,
            "managed_classes": [], "managed_class_ids": set(),
            "subject_assignments": [], "allowed_subject_pairs": set(),
            "all_classes": [], "all_subjects": [],
        }

    profile = _get_staff_profile(user)
    role = getattr(profile, "role", None)
    if not user.is_superuser and (profile is None or profile.school_id != school.id):
        return {
            "role": role, "is_academic_admin": False, "is_school_viewer": False,
            "is_class_teacher": False, "is_subject_teacher": False,
            "managed_classes": [], "managed_class_ids": set(),
            "subject_assignments": [], "allowed_subject_pairs": set(),
            "all_classes": [], "all_subjects": [],
        }

    is_school_viewer = bool(role == StaffProfile.ROLE_VIEWER and profile and profile.school_id == school.id)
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
            "is_school_viewer": is_school_viewer,
            "is_class_teacher": False,
            "is_subject_teacher": False,
            "managed_classes": all_classes,
            "managed_class_ids": {c.id for c in all_classes},
            "subject_assignments": [],
            "allowed_subject_pairs": None,
            "all_classes": all_classes,
            "all_subjects": all_subjects,
        }

    if is_school_viewer:
        all_classes = list(ClassLevel.objects.filter(school=school).order_by("name"))
        all_subjects = list(Subject.objects.filter(school=school, is_active=True).order_by("name"))
        return {
            "role": role,
            "is_academic_admin": False,
            "is_school_viewer": True,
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
    # Class-teacher assignment grants class-level responsibilities (attendance,
    # report cards and class broadsheets), not automatic authority to enter or
    # inspect every subject. Subject access comes only from explicit
    # SubjectTeacherAssignment records. A teacher holding both roles receives
    # the union of those two scopes without widening either one.
    accessible_class_ids = managed_class_ids | {a.class_level_id for a in subject_assignments}
    accessible_subject_ids = {a.subject_id for a in subject_assignments}

    return {
        "role": role,
        "is_academic_admin": False,
        "is_school_viewer": False,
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
    # Being a class teacher does not grant access to every subject's broadsheet.
    # Only explicit subject assignments (or academic-admin privileges) do.
    return (class_level.id, subject.id) in (scope["allowed_subject_pairs"] or set())


def can_view_student_report(user, school, student, term=None) -> bool:
    if not school or not student:
        return False
    class_level = get_student_term_class_level(student, term=term)
    # Enforce tenant ownership before considering any role, including superusers.
    student_school_ids = set()
    if student.class_level_id:
        student_school_ids.add(student.class_level.school_id)
    if student.guardian_id and student.guardian and student.guardian.school_id:
        student_school_ids.add(student.guardian.school_id)
    if term is not None:
        student_school_ids.update(
            TermEnrollment.objects.filter(student=student, term=term)
            .values_list("class_level__school_id", flat=True)
        )
    if school.id not in student_school_ids:
        return False

    scope = get_user_academic_scope(user, school, term=term)
    if scope["is_academic_admin"] or scope.get("is_school_viewer"):
        return True
    return bool(class_level and class_level.id in scope["managed_class_ids"])


def can_view_class_broadsheet(user, school, class_level, term=None) -> bool:
    scope = get_user_academic_scope(user, school, term=term)
    if scope["is_academic_admin"]:
        return True
    return class_level.id in scope["managed_class_ids"]


def get_student_term_class_level(student: Student, term: Term | None = None) -> ClassLevel | None:
    """Return the student's class for a term, falling back to the current class.

    TermEnrollment is the authoritative historical record. The fallback keeps
    older records working where term enrolment data was not yet maintained.
    """
    if term is not None:
        enrollment = (
            TermEnrollment.objects.filter(student=student, term=term)
            .select_related("class_level")
            .order_by("-id")
            .first()
        )
        if enrollment and enrollment.class_level_id:
            return enrollment.class_level
    return student.class_level


def get_student_registered_subjects(student: Student, term: Term | None = None):
    class_level = get_student_term_class_level(student, term=term)
    school = class_level.school if class_level else (student.guardian.school if student.guardian_id else None)
    base_qs = (
        Subject.objects.filter(school=school, is_active=True).order_by("name")
        if school else Subject.objects.none()
    )

    class_allowed_ids = None
    if class_level:
        cs_qs = ClassSubject.objects.filter(class_level=class_level, is_compulsory=True)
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


def get_term_attendance_summary(student: Student, term: Term, period: str = "terminal") -> dict:
    """Terminal attendance only. Skip all register lookups for mid-term."""
    if (period or "").lower() == "midterm":
        return {"source": "not_applicable", "period": "midterm", "records_count": 0,
                "times_school_opened": None, "times_present": None, "percentage": None,
                "units_obtainable": ZERO, "units_obtained": ZERO, "units_absent": ZERO,
                "days_present": None, "days_absent": None, "needs_cutoff": False}

    period = "terminal"
    period_code = TermAttendanceSummary.PERIOD_TERMINAL
    manual = TermAttendanceSummary.objects.filter(
        student=student,
        term=term,
        report_period=period_code,
    ).first()
    if manual:
        opened = int(manual.times_school_opened or 0)
        present = int(manual.times_present or 0)
        return {
            "records_count": opened,
            "times_school_opened": opened,
            "times_present": present,
            "units_obtainable": Decimal(opened),
            "units_obtained": Decimal(present),
            "units_absent": Decimal(max(0, opened - present)),
            "days_present": present // 2,
            "days_absent": max(0, opened - present) // 2,
            "percentage": (_q1((Decimal(present) / Decimal(opened)) * HUNDRED) if opened else Decimal("0.0")),
            "source": "manual",
            "period": period,
        }

    records_qs = DailyAttendance.objects.filter(student=student, term=term)
    records = list(records_qs.order_by("date"))
    times_opened = sum((Decimal(str(rec.max_daily_units or TWO)) for rec in records), ZERO)
    times_present = sum((Decimal(str(rec.units_present or ZERO)) for rec in records), ZERO)
    if not records:
        return {
            "records_count": 0,
            "times_school_opened": None,
            "times_present": None,
            "units_obtained": ZERO,
            "units_obtainable": ZERO,
            "units_absent": ZERO,
            "days_present": None,
            "days_absent": None,
            "percentage": None,
            "source": "unrecorded",
            "period": period,
            "needs_cutoff": False,
        }

    percentage = (_q1((times_present / times_opened) * HUNDRED) if times_opened > ZERO else Decimal("0.0"))
    return {
        "records_count": len(records),
        "times_school_opened": int(times_opened),
        "times_present": int(times_present),
        "units_obtained": _q1(times_present),
        "units_obtainable": _q1(times_opened),
        "units_absent": _q1(max(ZERO, times_opened - times_present)),
        "days_present": int(times_present // TWO),
        "days_absent": int(max(ZERO, times_opened - times_present) // TWO),
        "percentage": percentage,
        "source": "daily",
        "period": period,
        "needs_cutoff": False,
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


def _attendance_comments(first_name: str) -> tuple[str, ...]:
    # Also recognise automatic text saved by the previous report form.
    return (
        f"{first_name} maintains regular attendance; continued positive conduct and active participation are encouraged.",
        f"{first_name}'s attendance is fair; greater consistency and active participation are encouraged.",
        f"{first_name} should improve attendance and maintain consistent engagement with school activities.",
        "Continued positive conduct, regular attendance and active participation are encouraged.",
    )


def generate_automated_remarks(
    student: Student,
    overall_pct: Decimal,
    term_gpa: Decimal,
    attendance: dict,
    strengths: list[dict],
    weaknesses: list[dict],
    school: School | None = None,
) -> tuple[str, str]:
    """Generate concise affective/class and cognitive/principal comments.

    The class-teacher comment only uses attendance evidence available to TAMS;
    it does not invent conduct, punctuality, cooperation or participation records.
    The principal's comment is based on academic achievement and subject evidence.
    """
    if school is not None and getattr(school, "enable_auto_remarks", True) is False:
        return ("", "")

    first_name = (student.first_name or "The student").strip()
    top_names = [item["subject"].name for item in (strengths or [])[:1] if item.get("subject")]
    weak_names = [item["subject"].name for item in (weaknesses or [])[:1] if item.get("subject")]

    source = attendance.get("source")
    opened = attendance.get("times_school_opened")
    present = attendance.get("times_present")
    regular, fair, low, generic = _attendance_comments(first_name)
    if attendance.get("period") == "midterm":
        class_remark = f"{first_name} is encouraged to take part in class discussions and complete assignments on time."
    elif source in {"manual", "daily"} and opened and present is not None:
        attendance_ratio = Decimal(str(present)) / Decimal(str(opened)) if opened else ZERO
        if attendance_ratio >= Decimal("0.90"):
            class_remark = regular
        elif attendance_ratio >= Decimal("0.75"):
            class_remark = fair
        else:
            class_remark = low
    else:
        class_remark = generic

    if overall_pct >= Decimal("75.00"):
        principal_remark = (
            f"Excellent academic achievement{', particularly in ' + top_names[0] if top_names else ''}; sustain this standard."
        )
    elif overall_pct >= Decimal("60.00"):
        principal_remark = (
            f"Good academic progress; further development is encouraged"
            f"{', especially in ' + weak_names[0] if weak_names else ''}."
        )
    elif overall_pct >= Decimal("50.00"):
        principal_remark = (
            f"A satisfactory academic foundation has been demonstrated; focused improvement is needed"
            f"{', particularly in ' + weak_names[0] if weak_names else ''}."
        )
    else:
        principal_remark = (
            f"Academic performance requires significant improvement and targeted support"
            f"{', especially in ' + weak_names[0] if weak_names else ''}."
        )
    return class_remark, principal_remark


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
    c1_max = Decimal(str(getattr(scheme, "max_ca1", None) or ZERO))
    c2_max = Decimal(str(getattr(scheme, "max_ca2", None) or ZERO))
    exam_max = Decimal(str(getattr(scheme, "max_exam", None) or ZERO))
    c1 = Decimal(str(sc.ca1_score)) if sc.ca1_score is not None else ZERO
    c2 = Decimal(str(sc.ca2_score)) if sc.ca2_score is not None else ZERO
    ex = Decimal(str(sc.exam_score)) if sc.exam_score is not None else ZERO

    if is_midterm:
        required = [(sc.ca1_score, c1_max)]
        if not scheme.midterm_uses_ca1_only:
            required.append((sc.ca2_score, c2_max))
        required = [(value, maximum) for value, maximum in required if maximum > ZERO]
        if not required or any(value is None for value, _ in required):
            return False, ZERO, ZERO
        obtained = c1 if scheme.midterm_uses_ca1_only else c1 + c2
        maximum = sum((item[1] for item in required), ZERO)
        return True, obtained, maximum

    required = [
        (sc.ca1_score, c1_max),
        (sc.ca2_score, c2_max),
        (sc.exam_score, exam_max),
    ]
    required = [(value, maximum) for value, maximum in required if maximum > ZERO]
    if not required or any(value is None for value, _ in required):
        return False, ZERO, ZERO
    maximum = sum((item[1] for item in required), ZERO)
    return True, c1 + c2 + ex, maximum


def _build_placement_cohort_context(
    class_level: ClassLevel,
    term: Term,
    scheme: AssessmentScheme,
    is_midterm: bool = False,
) -> dict:
    """Build shared class statistics once for an SS1 placement page.

    The normal student report builder can still be used everywhere else. On a
    placement page, however, every student's report belongs to the same class
    cohort. Precomputing these shared values avoids rebuilding the entire class
    ranking and re-querying every classmate's scores once per student.
    """
    class_student_ids = list(
        TermEnrollment.objects.filter(term=term, class_level=class_level).values_list(
            "student_id", flat=True
        )
    )
    if not class_student_ids:
        class_student_ids = list(
            Student.objects.filter(class_level=class_level).values_list("id", flat=True)
        )

    cohort_students = list(Student.objects.filter(id__in=class_student_ids))
    all_class_scores = list(
        SubjectScore.objects.filter(
            student_id__in=class_student_ids,
            term=term,
        ).select_related("subject")
    )

    class_subj_pcts: dict[int, list[Decimal]] = {}
    scores_by_student: dict[int, list[SubjectScore]] = {}
    for score in all_class_scores:
        scores_by_student.setdefault(score.student_id, []).append(score)
        has_score, obtained, obtainable = _score_for_mode(
            score, scheme, is_midterm=is_midterm
        )
        if has_score and obtainable > ZERO:
            class_subj_pcts.setdefault(score.subject_id, []).append(_q2(obtained))

    class_subj_avg_map = {
        subject_id: _q2(sum(values, ZERO) / Decimal(len(values)))
        for subject_id, values in class_subj_pcts.items()
        if values
    }
    class_subj_high_map = {
        subject_id: max(values)
        for subject_id, values in class_subj_pcts.items()
        if values
    }
    class_subj_low_map = {
        subject_id: min(values)
        for subject_id, values in class_subj_pcts.items()
        if values
    }

    cohort_entries = []
    for cohort_student in cohort_students:
        registered_ids = list(
            get_student_registered_subjects(cohort_student, term=term).values_list(
                "id", flat=True
            )
        )
        if not registered_ids:
            continue

        registered_id_set = set(registered_ids)
        student_scores = [
            score
            for score in scores_by_student.get(cohort_student.id, [])
            if score.subject_id in registered_id_set
        ]
        if not student_scores:
            continue

        obtained_total = ZERO
        obtainable_total = ZERO
        complete_count = 0
        for score in student_scores:
            has_score, obtained, obtainable = _score_for_mode(
                score, scheme, is_midterm=is_midterm
            )
            if has_score:
                obtained_total += obtained
                obtainable_total += obtainable
                complete_count += 1

        if obtainable_total <= ZERO or complete_count < len(registered_ids):
            continue

        cohort_entries.append(
            {
                "student_id": cohort_student.id,
                "percentage": _q2((obtained_total / obtainable_total) * HUNDRED),
            }
        )

    cohort_entries.sort(key=lambda entry: entry["percentage"], reverse=True)
    assign_tie_aware_ranks(cohort_entries, score_key="percentage")
    rank_by_student_id = {
        entry["student_id"]: entry["position_label"] for entry in cohort_entries
    }

    return {
        "class_student_ids": class_student_ids,
        "class_subj_avg_map": class_subj_avg_map,
        "class_subj_high_map": class_subj_high_map,
        "class_subj_low_map": class_subj_low_map,
        "class_subj_values_map": class_subj_pcts,
        "rank_by_student_id": rank_by_student_id,
    }


def _format_subject_position(marks: list[Decimal], student_mark: Decimal) -> str:
    if not marks:
        return "—"
    rank = 1 + sum(1 for value in marks if value > student_mark)
    return f"{rank} ({len(marks)})"


def _concise_subject_remark(value: str, fallback: str) -> str:
    """Keep report-card subject remarks to one short sentence."""
    text = (value or fallback or "").strip()
    if not text:
        return ""
    match = re.search(r"[.!?](?:\s|$)", text)
    if match:
        text = text[:match.start() + 1]
    return text[:160].strip()


def build_student_term_report(
    student: Student,
    term: Term,
    mode: str = "terminal",
    placement_context: dict | None = None,
    include_track_guidance: bool = True,
) -> dict:
    class_level = get_student_term_class_level(student, term=term)
    school = class_level.school if class_level else (student.guardian.school if student.guardian_id else None)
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

    if placement_context is not None:
        class_student_ids = placement_context["class_student_ids"]
        class_subj_avg_map = placement_context["class_subj_avg_map"]
        class_subj_high_map = placement_context["class_subj_high_map"]
        class_subj_low_map = placement_context.get("class_subj_low_map", {})
        class_subj_values_map = placement_context.get("class_subj_values_map", {})
    else:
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
                class_subj_pcts.setdefault(csc.subject_id, []).append(_q2(c_obt))

        class_subj_avg_map = {
            sid: _q2(sum(vals, ZERO) / Decimal(len(vals)))
            for sid, vals in class_subj_pcts.items()
            if vals
        }
        class_subj_high_map = {
            sid: max(vals) for sid, vals in class_subj_pcts.items() if vals
        }
        class_subj_low_map = {
            sid: min(vals) for sid, vals in class_subj_pcts.items() if vals
        }
        class_subj_values_map = class_subj_pcts

    score_rows = []
    pending_subjects = []
    total_obtained = ZERO
    total_obtainable = ZERO
    weighted_gp_sum = ZERO
    weight_sum = ZERO

    for subj in offered_subjects:
        sc = scores_map.get(subj.id)
        has_s, obtained, obtainable = (
            _score_for_mode(sc, scheme, is_midterm=is_midterm)
            if sc else (False, ZERO, ZERO)
        )
        if not has_s:
            missing = []
            if not sc or (scheme.max_ca1 and sc.ca1_score is None):
                if scheme.max_ca1 and (not is_midterm or scheme.midterm_uses_ca1_only or not is_midterm):
                    missing.append("CA 1")
            if not is_midterm or not scheme.midterm_uses_ca1_only:
                if scheme.max_ca2 and (not sc or sc.ca2_score is None):
                    missing.append("CA 2")
            if not is_midterm and scheme.max_exam and (not sc or sc.exam_score is None):
                missing.append("Examination")
            pending_subjects.append({"subject": subj, "missing_components": missing})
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
                "class_average": class_subj_avg_map.get(subj.id),
                "class_highest": class_subj_high_map.get(subj.id),
                "class_lowest": class_subj_low_map.get(subj.id),
                "class_subject_count": len(class_subj_values_map.get(subj.id, [])),
                "subject_position": _format_subject_position(class_subj_values_map.get(subj.id, []), _q2(obtained)),
                "grade": letter,
                "grade_point": _q2(gp),
                "remark": auto_remark,
            }
        )

    results_complete = len(pending_subjects) == 0 and bool(offered_subjects)
    overall_pct = (
        _q2((total_obtained / total_obtainable) * HUNDRED)
        if results_complete and total_obtainable > ZERO else None
    )
    term_gpa = _q2(weighted_gp_sum / weight_sum) if results_complete and weight_sum > ZERO else None
    if results_complete and overall_pct is not None:
        overall_letter, _, overall_auto_remark = grade_from_percentage(overall_pct)
        standing_label, standing_tone = get_gpa_standing(term_gpa)
    else:
        overall_letter, overall_auto_remark = "—", "Awaiting completion of all required assessments."
        standing_label, standing_tone = "Pending", "secondary"

    ranked_subjects = sorted(score_rows, key=lambda r: r["percentage"], reverse=True)
    strengths = [r for r in ranked_subjects if r["percentage"] >= Decimal("75.00")][:3]
    if not strengths:
        strengths = [r for r in ranked_subjects if r["percentage"] >= Decimal("70.00")][:3]
    weaknesses = [r for r in reversed(ranked_subjects) if r["percentage"] < Decimal("50.00")][:3]

    if placement_context is not None:
        class_position_label = (
            placement_context["rank_by_student_id"].get(student.id, "Pending")
            if results_complete
            else "Pending"
        )
    else:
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
            complete_count = 0
            for sc in s_scores:
                has_s, item_obt, item_max = _score_for_mode(sc, scheme, is_midterm=is_midterm)
                if has_s:
                    s_obt += item_obt
                    s_max += item_max
                    complete_count += 1
            if s_max <= ZERO or complete_count < len(st_reg_ids):
                continue
            s_pct = _q2((s_obt / s_max) * HUNDRED)
            cohort_entries.append({"student_id": sid, "percentage": s_pct})

        cohort_entries.sort(key=lambda e: e["percentage"], reverse=True)
        assign_tie_aware_ranks(cohort_entries, score_key="percentage")
        my_rank_entry = next((e for e in cohort_entries if e["student_id"] == student.id), None)
        class_position_label = (
            my_rank_entry["position_label"] if (results_complete and my_rank_entry) else "Pending"
        )

    ordered_terms = list(get_ordered_terms(school=school))
    cgpa_gp_sum = ZERO
    cgpa_weight_sum = ZERO
    prev_term_gpa = None
    prev_term_pct = None

    target_idx = next(
        (i for i, t in enumerate(ordered_terms) if t.id == term.id), len(ordered_terms) - 1
    )
    for idx, t in enumerate(ordered_terms[: target_idx + 1]):
        t_class_level = get_student_term_class_level(student, term=t)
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
        t_school = t_class_level.school if t_class_level else school
        t_scheme = get_assessment_scheme(school=t_school, class_level=t_class_level, term=t)
        use_midterm_here = bool(is_midterm and t.id == term.id)
        t_gp_num = ZERO
        t_w_den = ZERO
        t_obt_sum = ZERO
        t_max_sum = ZERO
        t_complete = bool(t_reg_ids) and len(t_scores) >= len(t_reg_ids)
        for sc in t_scores:
            has_s, s_obt, s_max = _score_for_mode(sc, t_scheme, is_midterm=use_midterm_here)
            if not has_s or s_max <= ZERO:
                t_complete = False
                continue
            w = Decimal(str(sc.subject.credit_weight or ONE))
            if w <= ZERO:
                w = ONE
            pct_item = _q2((s_obt / s_max) * HUNDRED)
            _, gp_item, _ = grade_from_percentage(pct_item)
            t_gp_num += gp_item * w
            t_w_den += w
            t_obt_sum += s_obt
            t_max_sum += s_max

        if t_complete:
            cgpa_gp_sum += t_gp_num
            cgpa_weight_sum += t_w_den

        if idx == target_idx - 1 and t_complete and t_w_den > ZERO:
            prev_term_gpa = _q2(t_gp_num / t_w_den)
            prev_term_pct = _q2((t_obt_sum / t_max_sum) * HUNDRED) if t_max_sum > ZERO else None

    cgpa = _q2(cgpa_gp_sum / cgpa_weight_sum) if results_complete and cgpa_weight_sum > ZERO else None
    gpa_delta = _q2(term_gpa - prev_term_gpa) if term_gpa is not None and prev_term_gpa is not None else None
    pct_delta = _q2(overall_pct - prev_term_pct) if overall_pct is not None and prev_term_pct is not None else None

    attendance = get_term_attendance_summary(student, term, period=mode)
    remarks_obj = TermReportRemark.objects.filter(student=student, term=term).first()
    if results_complete:
        auto_ct_remark, auto_pr_remark = generate_automated_remarks(
            student=student,
            overall_pct=overall_pct,
            term_gpa=term_gpa,
            attendance=attendance,
            strengths=strengths,
            weaknesses=weaknesses,
            school=school,
        )
    else:
        auto_ct_remark = "Academic results are pending completion of all required assessments."
        auto_pr_remark = "Final academic comments will be available when all required assessment marks have been entered."
    saved_ct = (getattr(remarks_obj, "class_teacher_remark", "") or "").strip()
    if is_midterm and saved_ct in _attendance_comments((student.first_name or "The student").strip()):
        saved_ct = ""
    effective_ct_remark = saved_ct or auto_ct_remark
    effective_pr_remark = (
        remarks_obj.principal_remark
        if (remarks_obj and (remarks_obj.principal_remark or "").strip())
        else auto_pr_remark
    )

    next_term_begins = getattr(term, "next_term_begins", None) or getattr(
        school, "next_term_begins", None
    )
    result_insight = (
        build_result_insight(overall_pct, term_gpa, score_rows, school=school)
        if results_complete else {"verdict": "Results Pending", "tone": "secondary", "message": "Some assessment marks are still outstanding."}
    )
    track_guidance = (
        build_cumulative_track_guidance(student, term, school=school)
        if results_complete and include_track_guidance
        else {}
    )
    return {
        "student": student,
        "term": term,
        "mode": "midterm" if is_midterm else "terminal",
        "scheme": scheme,
        "offered_subject_ids": offered_subject_ids,
        "registered_subject_count": len(offered_subjects),
        "completed_subject_count": len(score_rows),
        "score_rows": score_rows,
        "total_obtained": _q2(total_obtained),
        "total_obtainable": _q2(total_obtainable),
        "overall_percentage": overall_pct,
        # The aggregate result is a percentage/GPA, not a subject-grade band.
        # Keep the overall grade field empty; individual subjects retain grades.
        "overall_grade": "",
        "overall_auto_remark": overall_auto_remark,
        "term_gpa": term_gpa,
        "cgpa": cgpa,
        "standing_label": standing_label,
        "standing_tone": standing_tone,
        "gpa_delta": gpa_delta,
        "pct_delta": pct_delta,
        "class_roll_count": len(class_student_ids),
        "class_position_label": class_position_label,
        "class_level": class_level,
        "results_complete": results_complete,
        "pending_subjects": pending_subjects,
        "pending_subject_count": len(pending_subjects),
        "complete_result_count": len(score_rows),
        "gpa_available": results_complete,
        "cgpa_available": results_complete and cgpa_weight_sum > ZERO,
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
    school = class_level.school if class_level else None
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
        completed_registered_ids = set()

        for subj in subjects:
            sc = score_lookup.get((st.id, subj.id))
            if subj.id not in reg_ids and not sc:
                ordered_cells.append(None)
                cells_by_id[subj.id] = None
                continue

            complete, obtained_value, obtainable_value = (
                _score_for_mode(sc, scheme, is_midterm=is_midterm)
                if sc else (False, ZERO, ZERO)
            )
            if not complete:
                cell_data = {"obtained": None, "not_scored": True, "pending": True}
                ordered_cells.append(cell_data)
                cells_by_id[subj.id] = cell_data
                continue

            has_any_score = True
            if subj.id in reg_ids:
                completed_registered_ids.add(subj.id)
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

        results_complete = bool(reg_ids) and completed_registered_ids.issuperset(reg_ids)
        overall_pct = (
            _q2((total_obt / total_max) * HUNDRED)
            if (results_complete and total_max > ZERO) else None
        )
        gpa = _q2(gp_weighted / weight_sum) if (results_complete and weight_sum > ZERO) else None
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
            t_class_level = get_student_term_class_level(st, term=t)
            t_school = t_class_level.school if t_class_level else school
            t_scheme = get_assessment_scheme(school=t_school, class_level=t_class_level, term=t)
            use_mid = bool(is_midterm and t.id == term.id)
            term_gp_sum = ZERO
            term_weight_sum = ZERO
            term_complete = bool(t_reg_ids) and len(t_scores) >= len(t_reg_ids)
            for tsc in t_scores:
                has_s, s_obt, s_max = _score_for_mode(tsc, t_scheme, is_midterm=use_mid)
                if not has_s or s_max <= ZERO:
                    term_complete = False
                    continue
                tw = Decimal(str(tsc.subject.credit_weight or ONE))
                if tw <= ZERO:
                    tw = ONE
                _, tgp, _ = grade_from_percentage(_q2((s_obt / s_max) * HUNDRED))
                term_gp_sum += tgp * tw
                term_weight_sum += tw
            if term_complete:
                cgpa_gp_sum += term_gp_sum
                cgpa_w_sum += term_weight_sum
        cgpa = _q2(cgpa_gp_sum / cgpa_w_sum) if (results_complete and cgpa_w_sum > ZERO) else None

        rows.append(
            {
                "student": st,
                "cells": ordered_cells,
                "cells_by_id": cells_by_id,
                "total_obtained": _q2(total_obt) if has_any_score else ZERO,
                "total_obtainable": _q2(total_max) if has_any_score else ZERO,
                "percentage": overall_pct if overall_pct is not None else ZERO,
                "overall_percentage": overall_pct,
                "overall_grade": "",
                "term_gpa": gpa if gpa is not None else "—",
                "gpa": gpa,
                "cgpa": cgpa if (results_complete and cgpa is not None) else "—",
                "results_complete": results_complete,
                "_sort_pct": overall_pct if overall_pct is not None else Decimal("-1.00"),
            }
        )

    rows.sort(key=lambda r: r["_sort_pct"], reverse=True)
    assign_tie_aware_ranks(rows, score_key="_sort_pct")
    for r in rows:
        if r["_sort_pct"] < ZERO:
            r["position_label"] = "Pending"
        r.pop("_sort_pct", None)

    return subjects, rows


def build_student_cumulative_transcript(student: Student) -> dict:
    first_enrollment = (
        TermEnrollment.objects.filter(student=student)
        .select_related("class_level__school")
        .order_by("term_id")
        .first()
    )
    historical_class = first_enrollment.class_level if first_enrollment else None
    school = (
        student.class_level.school if student.class_level_id
        else historical_class.school if historical_class
        else student.guardian.school if student.guardian_id
        else None
    )
    ordered_terms = list(get_ordered_terms(school=school)) if school else []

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
        if rep.get("results_complete") and rep["score_rows"]:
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
        "cgpa_available": cum_weight_sum > ZERO,
        "standing_label": standing_label,
        "standing_tone": standing_tone,
    }


def build_subject_broadsheet(
    subject: Subject,
    class_level: ClassLevel,
    term: Term,
    mode: str = "terminal",
) -> dict:
    school = class_level.school if class_level else None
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
        complete, _obtained, _obtainable = (
            _score_for_mode(sc, scheme, is_midterm=is_midterm)
            if sc else (False, ZERO, ZERO)
        )
        if not complete:
            missing = []
            if scheme.max_ca1 and (not sc or sc.ca1_score is None):
                missing.append("CA 1")
            if (not is_midterm or not scheme.midterm_uses_ca1_only) and scheme.max_ca2 and (not sc or sc.ca2_score is None):
                missing.append("CA 2")
            if not is_midterm and scheme.max_exam and (not sc or sc.exam_score is None):
                missing.append("Examination")
            rows.append(
                {
                    "student": st, "ca1": sc.ca1_score if sc else None,
                    "ca2": sc.ca2_score if sc else None, "exam": sc.exam_score if sc else None,
                    "total": None, "obtained": None, "obtainable": None,
                    "percentage": None, "grade": "—", "grade_point": None,
                    "remark": ("Pending: " + ", ".join(missing)) if missing else "Pending Assessment",
                    "results_complete": False, "_sort_pct": Decimal("-1.00"),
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
                "results_complete": True,
                "_sort_pct": pct,
            }
        )

    rows.sort(key=lambda r: r["_sort_pct"], reverse=True)
    assign_tie_aware_ranks(rows, score_key="_sort_pct")
    for r in rows:
        if r["_sort_pct"] < ZERO:
            r["position_label"] = "Pending"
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

    total_subjects = len(score_rows)
    failed_count = sum(1 for row in score_rows if row.get("grade") == "F9")
    percentages = [Decimal(str(row.get("percentage") or 0)) for row in score_rows]
    credit_count = sum(1 for value in percentages if value >= Decimal("50.00"))
    lowest, highest = min(percentages), max(percentages)
    spread = _q2(highest - lowest)

    weak_rows = sorted(
        (row for row in score_rows if Decimal(str(row.get("percentage") or 0)) < Decimal("50.00")),
        key=lambda row: Decimal(str(row.get("percentage") or 0)),
    )[:2]
    weak_subjects = []
    for row in weak_rows:
        subject = row.get("subject")
        name = getattr(subject, "name", None) if subject else (row.get("subject_name") or row.get("name"))
        if name:
            weak_subjects.append(str(name))

    evidence = f"{credit_count} of {total_subjects} completed subjects reached 50% or above."
    if overall_pct >= Decimal("65.00") and term_gpa >= Decimal("3.50") and failed_count == 0:
        verdict_key, tone = "strong_balanced", "success"
        message = f"A strong overall result: {overall_pct}% average and {term_gpa} GPA, with no failed subjects. {evidence}"
    elif overall_pct >= Decimal("50.00") and term_gpa < Decimal("2.50"):
        verdict_key, tone = "masked_weakness", "warning"
        message = f"The {overall_pct}% average is not fully reflected in the {term_gpa} GPA, indicating uneven grades. {evidence}"
    elif overall_pct < Decimal("50.00") and term_gpa >= Decimal("2.00") and failed_count == 0:
        verdict_key, tone = "close_to_credit", "info"
        message = f"The {overall_pct}% average is below the credit benchmark, but there are no F9 grades. {evidence}"
    elif overall_pct >= Decimal("50.00") and term_gpa >= Decimal("2.50"):
        verdict_key, tone = "steady_progress", "primary"
        message = f"A dependable result with {overall_pct}% average and {term_gpa} GPA. {evidence}"
    else:
        verdict_key, tone = "needs_extra_care", "danger"
        message = f"The {overall_pct}% average and {term_gpa} GPA indicate that targeted academic support is needed. {evidence}"

    if weak_subjects:
        message += f" Priority subjects for follow-up: {', '.join(weak_subjects)}."
    elif spread >= Decimal("35.00"):
        message += f" The {spread}-point gap between the highest and lowest subject scores suggests uneven performance."

    return {
        "verdict": _resolve_verdict_label(verdict_key, school),
        "tone": tone,
        "message": message,
        "credit_count": credit_count,
        "failed_count": failed_count,
        "subject_count": total_subjects,
        "highest_subject_percentage": highest,
        "lowest_subject_percentage": lowest,
        "subject_spread": spread,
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
        confidence = "High" if jss_terms_used >= 4 else ("Moderate" if jss_terms_used >= 2 else "Early indication")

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
            "confidence": confidence,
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
        "terms_count": 1,
        "confidence": "Single-term readiness check",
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
            item for item in ordered_terms
            if "3" in (item.name or "") or "third" in (item.name or "").lower()
        ]
        selected_term = (
            third_terms[-1] if third_terms else (ordered_terms[-1] if ordered_terms else None)
        )

    jss3_classes = (
        [
            item
            for item in ClassLevel.objects.filter(school=school).order_by("name")
            if _detect_class_stage(item) == "JSS"
            and ("3" in (item.name or "") or "THREE" in (item.name or "").upper())
        ]
        if school
        else []
    )
    target_classes = [class_level] if class_level else jss3_classes

    placement_rows = []
    track_counts: dict[str, int] = {}
    mismatch_count = 0

    for cls in target_classes:
        if not selected_term:
            continue

        enrollments = list(
            TermEnrollment.objects.filter(
                term=selected_term,
                class_level=cls,
                status=Student.STATUS_ACTIVE,
            )
            .select_related("student")
            .order_by("student__first_name", "student__last_name")
        )
        students = (
            [enrollment.student for enrollment in enrollments]
            if enrollments
            else list(
                Student.objects.filter(
                    class_level=cls, status=Student.STATUS_ACTIVE
                ).order_by("first_name", "last_name")
            )
        )
        if not students:
            continue

        # The expensive class-wide calculations are shared by every report
        # generated for this class on this page.
        scheme = get_assessment_scheme(school=school, class_level=cls, term=selected_term)
        cohort_context = _build_placement_cohort_context(
            class_level=cls,
            term=selected_term,
            scheme=scheme,
            is_midterm=False,
        )

        for student in students:
            report = build_student_term_report(
                student,
                selected_term,
                mode="terminal",
                placement_context=cohort_context,
                include_track_guidance=False,
            )
            guidance = build_cumulative_track_guidance(
                student, selected_term, school=school
            )
            percentage = report["overall_percentage"]
            term_gpa = report["term_gpa"]
            cgpa = report["cgpa"]
            comparison_gpa = (
                cgpa if getattr(school, "show_cgpa_on_reports", True) else term_gpa
            )

            # Keep incomplete reports out of the numeric comparison while
            # retaining the row as Pending data is not meaningful for placement.
            if percentage is None or comparison_gpa is None:
                continue

            is_mismatch = (
                percentage >= Decimal("50.00")
                and comparison_gpa < Decimal("2.50")
            )
            if is_mismatch:
                mismatch_count += 1

            if is_mismatch:
                statement = (
                    f"{percentage}% average with {comparison_gpa} GPA: strong marks in one subject are "
                    "masking lower grades in others."
                )
            elif percentage < Decimal("50.00") and comparison_gpa >= Decimal("2.00"):
                statement = (
                    f"{percentage}% average with {comparison_gpa} GPA: close to credit across subjects with "
                    "room to lift marks."
                )
            elif comparison_gpa >= Decimal("3.50"):
                statement = (
                    f"{percentage}% average with {comparison_gpa} GPA: consistent strong performance across subjects."
                )
            elif comparison_gpa >= Decimal("2.50"):
                statement = (
                    f"{percentage}% average with {comparison_gpa} GPA: steady credit standing across subjects."
                )
            else:
                statement = (
                    f"{percentage}% average with {comparison_gpa} GPA: needs foundational support across core subjects."
                )

            track_title = guidance["title"] if guidance else "General / Unclassified"
            track_detail = guidance["detail"] if guidance else ""
            track_counts[track_title] = track_counts.get(track_title, 0) + 1
            placement_rows.append(
                {
                    "student": student,
                    "class_level": cls,
                    "percentage": percentage,
                    "term_gpa": term_gpa,
                    "cgpa": cgpa,
                    "statement": statement,
                    "recommended_track": track_title,
                    "track_detail": track_detail,
                    "is_mismatch": is_mismatch,
                    "terms_count": guidance["terms_count"] if guidance else 0,
                    "confidence": guidance.get("confidence", "Limited evidence") if guidance else "Insufficient evidence",
                }
            )

    normalized_query = (search_query or "").strip().lower()
    filtered_rows = []
    for row in placement_rows:
        if track_filter and row["recommended_track"] != track_filter:
            continue
        if profile_filter == "mismatch" and not row["is_mismatch"]:
            continue
        if profile_filter == "credit_plus" and row["cgpa"] < Decimal("2.50"):
            continue
        if profile_filter == "support" and row["cgpa"] >= Decimal("2.50"):
            continue
        if normalized_query:
            haystack = (
                f"{row['student'].first_name} {row['student'].last_name} "
                f"{row['student'].admission_number}".lower()
            )
            if normalized_query not in haystack:
                continue
        filtered_rows.append(row)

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

