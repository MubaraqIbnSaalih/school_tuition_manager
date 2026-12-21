from datetime import datetime
from decimal import Decimal, InvalidOperation
import json

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.gzip import gzip_page
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .academic_batch import AcademicBatch
from .academic_services import (
    _detect_class_stage,
    build_class_broadsheet,
    build_cumulative_track_guidance,
    build_ss1_stream_placement_sheet,
    build_student_cumulative_transcript,
    build_student_term_report,
    build_subject_broadsheet,
    build_weekly_attendance_register,
    can_edit_subject_scores,
    can_manage_attendance,
    can_override_academics,
    can_view_broadsheets_and_reports,
    can_view_student_report,
    get_student_term_class_level,
    can_view_subject_broadsheet,
    get_academic_role,
    get_assessment_scheme,
    get_user_academic_scope,
    grade_from_percentage,
    sync_compulsory_subjects_for_class,
)
from .excel_exports import build_ss1_placement_workbook
from .models import (
    AcademicIntervention,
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
    TermAttendanceSummary,
)
from .pdf_exports import build_ss1_placement_pdf
from .services import ZERO, get_ordered_terms, get_current_term
from .workspace_guards import require_academics_access

User = get_user_model()


def _get_school(request) -> School | None:
    profile = getattr(request.user, "staff_profile", None) or getattr(request.user, "staffprofile", None)
    if profile and profile.school:
        return profile.school
    if request.user.is_superuser:
        selected_id = getattr(request, "session", {}).get("active_school_id")
        return School.objects.filter(id=selected_id).first() if selected_id else None
    return None


def _get_selected_term(request, school: School | None) -> Term | None:
    ordered_terms = list(get_ordered_terms(school=school))
    term_id = request.GET.get("term") or request.POST.get("term_id")
    if term_id:
        match = next((t for t in ordered_terms if str(t.id) == str(term_id)), None)
        if match:
            return match
    return get_current_term(school=school, ordered=ordered_terms) if school else None


def _get_students_for_class_term(class_level: ClassLevel, term: Term) -> list[Student]:
    enrollments = list(
        TermEnrollment.objects.filter(
            term=term,
            class_level=class_level,
            status=Student.STATUS_ACTIVE,
        )
        .select_related("student__class_level")
        .order_by("student__first_name", "student__last_name")
    )
    if enrollments:
        return [e.student for e in enrollments]
    return list(
        Student.objects.filter(class_level=class_level, status=Student.STATUS_ACTIVE).select_related("class_level").order_by(
            "first_name", "last_name"
        )
    )


def _get_accessible_class_levels(user, school: School | None, term: Term | None):
    qs = ClassLevel.objects.filter(school=school) if school else ClassLevel.objects.all()
    if can_override_academics(user) or can_view_broadsheets_and_reports(user):
        return qs.order_by("name")

    ct_ids = set(
        ClassTeacherAssignment.objects.filter(teacher=user, is_active=True)
        .filter(Q(term=term) | Q(term__isnull=True))
        .values_list("class_level_id", flat=True)
    )
    st_ids = set(
        SubjectTeacherAssignment.objects.filter(teacher=user, is_active=True)
        .filter(Q(term=term) | Q(term__isnull=True))
        .values_list("class_level_id", flat=True)
    )
    allowed_ids = ct_ids | st_ids
    return qs.filter(id__in=allowed_ids).order_by("name")


def _get_class_relevant_subjects(
    students: list[Student],
    term: Term | None,
    school: School | None,
    class_level: ClassLevel | None = None,
) -> list[Subject]:
    all_subjects = (
        list(Subject.objects.filter(school=school, is_active=True).order_by("name"))
        if school
        else []
    )
    if not all_subjects:
        return []

    student_ids = [s.id for s in students]
    relevant_ids = set()

    class_ids = {s.class_level_id for s in students if s.class_level_id}
    if class_level:
        class_ids.add(class_level.id)

    if class_ids:
        comp_qs = ClassSubject.objects.filter(class_level_id__in=class_ids, is_compulsory=True)
        if term is not None:
            comp_qs = comp_qs.filter(Q(term=term) | Q(term__isnull=True))
        relevant_ids.update(comp_qs.values_list("subject_id", flat=True))

    if student_ids:
        reg_qs = StudentSubject.objects.filter(student_id__in=student_ids, is_active=True)
        if term is not None:
            reg_qs = reg_qs.filter(term__in=[term, None])
        relevant_ids.update(reg_qs.values_list("subject_id", flat=True))

        if term is not None:
            scored_ids = SubjectScore.objects.filter(
                student_id__in=student_ids, term=term
            ).values_list("subject_id", flat=True)
            relevant_ids.update(scored_ids)

    return [s for s in all_subjects if s.id in relevant_ids]


@login_required
@require_academics_access
def academics_home(request):
    school = _get_school(request)
    ordered_terms = list(get_ordered_terms(school=school))
    selected_term = _get_selected_term(request, school)
    role = get_academic_role(request.user)
    scope = get_user_academic_scope(request.user, school, term=selected_term)

    my_class_assignments = ClassTeacherAssignment.objects.filter(
        teacher=request.user, school=school, is_active=True
    ).filter(Q(term=selected_term) | Q(term__isnull=True)).select_related("class_level", "term")
    my_subject_assignments = SubjectTeacherAssignment.objects.filter(
        teacher=request.user, school=school, is_active=True
    ).filter(Q(term=selected_term) | Q(term__isnull=True)).select_related("subject", "class_level", "term")

    accessible_classes = _get_accessible_class_levels(request.user, school, selected_term)
    subject_count = Subject.objects.filter(school=school, is_active=True).count() if school else 0

    return render(
        request,
        "core/academics/academics_home.html",
        {
            "school": school,
            "ordered_terms": ordered_terms,
            "selected_term": selected_term,
            "role": role,
            "scope": scope,
            "can_override": can_override_academics(request.user),
            "can_reports": can_view_broadsheets_and_reports(request.user),
            "my_class_assignments": my_class_assignments,
            "my_subject_assignments": my_subject_assignments,
            "accessible_classes": accessible_classes,
            "subject_count": subject_count,
        },
    )


@login_required
@gzip_page
def academic_staff_hub(request):
    role = get_academic_role(request.user)
    if role not in (StaffProfile.ROLE_OWNER, StaffProfile.ROLE_REGISTRAR):
        messages.error(
            request,
            "Only Registrars or Proprietors/Owners can access Academic Setup.",
        )
        return redirect("academics_home")

    school = _get_school(request)
    ordered_terms = list(get_ordered_terms(school=school))
    selected_term = _get_selected_term(request, school)

    def _redirect_with_tab(tab_name: str, class_id=None):
        query_parts = [f"tab={tab_name}"]
        if selected_term:
            query_parts.append(f"term={selected_term.id}")
        if class_id:
            query_parts.append(f"class_id={class_id}")
        return redirect(f"{request.path}?{'&'.join(query_parts)}")

    if request.method == "POST":
        action = request.POST.get("action", "")

        if action == "set_staff_role":
            target_user_id = request.POST.get("target_user_id")
            new_role = request.POST.get("new_role")
            phone_number = (request.POST.get("phone_number") or "").strip()
            is_active_raw = request.POST.get("is_active")
            valid_roles = {choice[0] for choice in StaffProfile.ROLE_CHOICES}

            if new_role == StaffProfile.ROLE_OWNER and role != StaffProfile.ROLE_OWNER:
                messages.error(request, "Only a Proprietor / Owner can assign the Owner role.")
                return _redirect_with_tab("roles")

            target_user = User.objects.filter(id=target_user_id).first()
            if target_user and new_role in valid_roles and school:
                profile, _ = StaffProfile.objects.get_or_create(user=target_user)
                profile.school = school
                profile.role = new_role
                if "phone_number" in request.POST:
                    profile.phone_number = phone_number
                profile.save()

                if is_active_raw in ("0", "1"):
                    desired_active = is_active_raw == "1"
                    if not desired_active and target_user.id == request.user.id:
                        messages.warning(
                            request,
                            f"Updated {target_user.username}'s role, but you cannot deactivate your own active account.",
                        )
                        return _redirect_with_tab("roles")
                    if target_user.is_active != desired_active:
                        target_user.is_active = desired_active
                        target_user.save(update_fields=["is_active"])

                messages.success(
                    request,
                    f"Updated {target_user.username}'s profile ({profile.get_role_display()}).",
                )
            else:
                messages.error(request, "Could not update staff role.")
            return _redirect_with_tab("roles")

        elif action == "add_subject":
            name = (request.POST.get("name") or "").strip()
            code = (request.POST.get("code") or "").strip().upper()
            weight_raw = (request.POST.get("credit_weight") or "1.0").strip()
            try:
                weight = Decimal(weight_raw)
                if weight <= ZERO:
                    weight = Decimal("1.0")
            except InvalidOperation:
                weight = Decimal("1.0")

            if name and school:
                Subject.objects.update_or_create(
                    school=school,
                    name=name,
                    defaults={"code": code, "credit_weight": weight, "is_active": True},
                )
                messages.success(request, f"Subject '{name}' saved.")
            else:
                messages.error(request, "Subject name is required.")
            return _redirect_with_tab("subjects")

        elif action == "save_student_subjects":
            student_id = (request.POST.get("student_id") or "").strip()
            class_id = (request.POST.get("student_class_id") or "").strip()
            selected_subj_ids = {
                int(sid) for sid in request.POST.getlist("student_subject_ids") if sid.isdigit()
            }

            student_obj = (
                Student.objects.filter(id=int(student_id), class_level__school=school).first()
                if (student_id.isdigit() and school)
                else None
            )
            if not student_obj:
                messages.error(request, "Please select a valid student.")
                return _redirect_with_tab("subjects", class_id=class_id or None)

            with transaction.atomic():
                existing_qs = StudentSubject.objects.filter(
                    student=student_obj,
                    term=selected_term,
                )
                existing_by_subj = {ss.subject_id: ss for ss in existing_qs}

                for subj_id, ss_obj in existing_by_subj.items():
                    if subj_id not in selected_subj_ids:
                        ss_obj.delete()

                saved_count = 0
                for subj in Subject.objects.filter(id__in=selected_subj_ids, school=school):
                    if subj.id in existing_by_subj:
                        ss_obj = existing_by_subj[subj.id]
                        if not ss_obj.is_active:
                            ss_obj.is_active = True
                            ss_obj.assigned_by = request.user
                            ss_obj.save(update_fields=["is_active", "assigned_by"])
                    else:
                        StudentSubject.objects.create(
                            student=student_obj,
                            subject=subj,
                            term=selected_term,
                            is_active=True,
                            assigned_by=request.user,
                        )
                    saved_count += 1

            term_label = str(selected_term) if selected_term else "All Terms"
            messages.success(
                request,
                f"Updated {student_obj.first_name} {student_obj.last_name}'s subjects ({saved_count} active for {term_label}).",
            )
            query_parts = ["tab=subjects"]
            if selected_term:
                query_parts.append(f"term={selected_term.id}")
            if class_id:
                query_parts.append(f"class_id={class_id}")
            query_parts.append(f"student_id={student_obj.id}")
            return redirect(f"{request.path}?{'&'.join(query_parts)}")

        elif action == "save_class_curriculum":
            class_id = request.POST.get("class_level_id")
            term_scope = request.POST.get("term_scope", "all")
            target_term = selected_term if term_scope == "term_only" else None
            sync_students = request.POST.get("sync_students") == "1"

            selected_ids = {
                int(sid) for sid in request.POST.getlist("selected_subject_ids") if sid.isdigit()
            }
            compulsory_ids = {
                int(sid) for sid in request.POST.getlist("compulsory_subject_ids") if sid.isdigit()
            }

            class_obj = ClassLevel.objects.filter(id=class_id, school=school).first() if school else None
            if not class_obj:
                messages.error(request, "Please select a valid Class / Arm.")
                return _redirect_with_tab("subjects")

            with transaction.atomic():
                for key, val in request.POST.items():
                    if key.startswith("rename_subject_"):
                        sid_raw = key.replace("rename_subject_", "", 1)
                        new_name = (val or "").strip()
                        if sid_raw.isdigit() and new_name:
                            subj_obj = Subject.objects.filter(id=int(sid_raw), school=school).first()
                            if subj_obj and subj_obj.name != new_name:
                                subj_obj.name = new_name
                                subj_obj.save(update_fields=["name"])

                existing_qs = ClassSubject.objects.filter(
                    school=school, class_level=class_obj, term=target_term
                )
                existing_by_subj = {cs.subject_id: cs for cs in existing_qs}

                for subj_id, cs_obj in existing_by_subj.items():
                    if subj_id not in selected_ids:
                        cs_obj.delete()

                saved_count = 0
                for subj in Subject.objects.filter(id__in=selected_ids, school=school):
                    if not subj.is_active:
                        subj.is_active = True
                        subj.save(update_fields=["is_active"])
                    is_comp = subj.id in compulsory_ids
                    if subj.id in existing_by_subj:
                        cs_obj = existing_by_subj[subj.id]
                        if cs_obj.is_compulsory != is_comp:
                            cs_obj.is_compulsory = is_comp
                            cs_obj.save(update_fields=["is_compulsory"])
                    else:
                        ClassSubject.objects.create(
                            school=school,
                            class_level=class_obj,
                            subject=subj,
                            term=target_term,
                            is_compulsory=is_comp,
                        )
                    saved_count += 1

                synced_count = 0
                if sync_students:
                    synced_count = sync_compulsory_subjects_for_class(
                        class_obj, term=target_term, user=request.user
                    )

            scope_label = str(target_term) if target_term else "All Terms"
            msg = f"Saved {saved_count} subject(s) for {class_obj.name} ({scope_label})."
            if sync_students:
                msg += f" Synced {synced_count} compulsory registration(s) to existing students."
            messages.success(request, msg)
            return _redirect_with_tab("subjects", class_id=class_obj.id)

        elif action == "save_scheme":
            class_id = request.POST.get("scheme_class_id") or None
            ca1 = Decimal(request.POST.get("max_ca1") or "15")
            ca2 = Decimal(request.POST.get("max_ca2") or "15")
            exam = Decimal(request.POST.get("max_exam") or "70")
            mid_ca1_only = request.POST.get("midterm_uses_ca1_only") == "1"
            class_obj = (
                ClassLevel.objects.filter(id=class_id, school=school).first() if class_id else None
            )

            if school:
                AssessmentScheme.objects.update_or_create(
                    school=school,
                    class_level=class_obj,
                    term=selected_term,
                    defaults={
                        "max_ca1": ca1,
                        "max_ca2": ca2,
                        "max_exam": exam,
                        "midterm_uses_ca1_only": mid_ca1_only,
                    },
                )
                messages.success(request, "Assessment scheme updated.")
            return _redirect_with_tab("roles")

        elif action == "assign_class_teacher":
            teacher_id = request.POST.get("teacher_id")
            class_id = request.POST.get("class_level_id")
            note = (request.POST.get("handover_note") or "").strip()
            teacher = User.objects.filter(id=teacher_id).first()
            class_obj = ClassLevel.objects.filter(id=class_id, school=school).first()
            if teacher and class_obj and school:
                with transaction.atomic():
                    ClassTeacherAssignment.objects.filter(
                        school=school,
                        class_level=class_obj,
                        is_active=True,
                    ).filter(Q(term=selected_term) | Q(term__isnull=True)).update(
                        is_active=False,
                        end_date=timezone.localdate(),
                        handover_note=f"Reassigned to {teacher.get_full_name() or teacher.username}",
                    )
                    ClassTeacherAssignment.objects.create(
                        school=school,
                        class_level=class_obj,
                        term=selected_term,
                        teacher=teacher,
                        is_active=True,
                        start_date=timezone.localdate(),
                        handover_note=note,
                    )
                messages.success(
                    request,
                    f"{teacher.username} assigned as Class Teacher for {class_obj.name}.",
                )
            return _redirect_with_tab("teachers")

        elif action == "relieve_class_teacher":
            assign_id = request.POST.get("assignment_id")
            replacement_id = (request.POST.get("replacement_teacher_id") or "").strip()
            custom_note = (request.POST.get("handover_note") or "").strip()
            assignment = get_object_or_404(ClassTeacherAssignment, id=assign_id, school=school)
            replacement = (
                User.objects.filter(id=replacement_id).first()
                if replacement_id.isdigit()
                else None
            )

            with transaction.atomic():
                assignment.is_active = False
                assignment.end_date = timezone.localdate()
                if replacement:
                    rep_name = replacement.get_full_name() or replacement.username
                    prev_name = assignment.teacher.get_full_name() or assignment.teacher.username
                    assignment.handover_note = custom_note or f"Handed over mid-term to {rep_name}"
                    assignment.save()

                    ClassTeacherAssignment.objects.create(
                        school=school,
                        class_level=assignment.class_level,
                        term=selected_term or assignment.term,
                        teacher=replacement,
                        is_active=True,
                        start_date=timezone.localdate(),
                        handover_note=custom_note or f"Took over from {prev_name}",
                    )
                    messages.success(
                        request,
                        f"Handed over {assignment.class_level.name} from {assignment.teacher.username} to {replacement.username}.",
                    )
                else:
                    assignment.handover_note = custom_note or "Relieved from duty"
                    assignment.save()
                    messages.info(
                        request,
                        f"Relieved {assignment.teacher.username} from {assignment.class_level.name}.",
                    )
            return _redirect_with_tab("teachers")

        elif action == "assign_subject_teacher":
            teacher_id = request.POST.get("teacher_id")
            subject_id = request.POST.get("subject_id")
            class_ids = request.POST.getlist("class_level_ids")
            note = (request.POST.get("handover_note") or "").strip()
            teacher = User.objects.filter(id=teacher_id).first()
            subject = Subject.objects.filter(id=subject_id, school=school).first()
            if teacher and subject and class_ids and school:
                count = 0
                with transaction.atomic():
                    for cid in class_ids:
                        class_obj = ClassLevel.objects.filter(id=cid, school=school).first()
                        if class_obj:
                            # Ensure only one active subject teacher per (class_level, subject)
                            SubjectTeacherAssignment.objects.filter(
                                school=school,
                                subject=subject,
                                class_level=class_obj,
                                is_active=True,
                            ).filter(Q(term=selected_term) | Q(term__isnull=True)).update(
                                is_active=False,
                                end_date=timezone.localdate(),
                                handover_note=f"Reassigned to {teacher.get_full_name() or teacher.username}",
                            )
                            SubjectTeacherAssignment.objects.create(
                                school=school,
                                teacher=teacher,
                                subject=subject,
                                class_level=class_obj,
                                term=selected_term,
                                is_active=True,
                                start_date=timezone.localdate(),
                                handover_note=note,
                            )
                            count += 1
                messages.success(
                    request,
                    f"Assigned {teacher.username} to {subject.name} across {count} class arm(s).",
                )
            else:
                messages.error(request, "Select a teacher, a subject, and at least one class arm.")
            return _redirect_with_tab("teachers")

        elif action == "relieve_subject_teacher":
            assign_id = request.POST.get("assignment_id")
            replacement_id = (request.POST.get("replacement_teacher_id") or "").strip()
            custom_note = (request.POST.get("handover_note") or "").strip()
            assignment = get_object_or_404(SubjectTeacherAssignment, id=assign_id, school=school)
            replacement = (
                User.objects.filter(id=replacement_id).first()
                if replacement_id.isdigit()
                else None
            )

            with transaction.atomic():
                assignment.is_active = False
                assignment.end_date = timezone.localdate()
                if replacement:
                    rep_name = replacement.get_full_name() or replacement.username
                    prev_name = assignment.teacher.get_full_name() or assignment.teacher.username
                    assignment.handover_note = custom_note or f"Handed over mid-term to {rep_name}"
                    assignment.save()

                    SubjectTeacherAssignment.objects.create(
                        school=school,
                        teacher=replacement,
                        subject=assignment.subject,
                        class_level=assignment.class_level,
                        term=selected_term or assignment.term,
                        is_active=True,
                        start_date=timezone.localdate(),
                        handover_note=custom_note or f"Took over from {prev_name}",
                    )
                    messages.success(
                        request,
                        f"Handed over {assignment.subject.name} ({assignment.class_level.name}) to {replacement.username}.",
                    )
                else:
                    assignment.handover_note = custom_note or "Relieved from duty"
                    assignment.save()
                    messages.info(
                        request,
                        f"Relieved {assignment.teacher.username} from {assignment.subject.name} ({assignment.class_level.name}).",
                    )
            return _redirect_with_tab("teachers")

    all_school_staff = (
        StaffProfile.objects.filter(school=school)
        .select_related("user")
        .order_by("role", "user__username")
        if school
        else StaffProfile.objects.select_related("user").order_by("role", "user__username")
    )
    staff_users = (
        User.objects.filter(
            staff_profile__school=school,
            staff_profile__role__in=[
                StaffProfile.ROLE_OWNER,
                StaffProfile.ROLE_HEAD_TEACHER,
                StaffProfile.ROLE_TEACHER,
                StaffProfile.ROLE_REGISTRAR,
            ],
        )
        .select_related("staff_profile")
        .order_by("username")
        if school
        else User.objects.none()
    )

    subjects = (
        Subject.objects.filter(school=school).order_by("name") if school else Subject.objects.none()
    )
    class_levels = (
        ClassLevel.objects.filter(school=school).order_by("name")
        if school
        else ClassLevel.objects.none()
    )
    raw_class_id = (request.GET.get("class_id") or "").strip()
    selected_class_id = (
        int(raw_class_id)
        if raw_class_id.isdigit() and class_levels.filter(id=int(raw_class_id)).exists()
        else (class_levels.first().id if class_levels.exists() else None)
    )

    class_subjects = (
        ClassSubject.objects.filter(school=school)
        .select_related("class_level", "subject", "term__session")
        .order_by("class_level__name", "subject__name")
        if school
        else []
    )

    class_curriculum_map = {str(c.id): {"all": {}, "term_only": {}} for c in class_levels}
    for cs in class_subjects:
        bucket = "term_only" if cs.term_id else "all"
        c_key = str(cs.class_level_id)
        if c_key in class_curriculum_map:
            class_curriculum_map[c_key][bucket][str(cs.subject_id)] = {
                "is_compulsory": bool(cs.is_compulsory),
                "term_label": str(cs.term) if cs.term else "All Terms",
            }

    class_assignments = (
        ClassTeacherAssignment.objects.filter(
            Q(term=selected_term) | Q(term__isnull=True), school=school
        ).select_related(
            "class_level", "teacher", "term"
        )
        if school
        else ClassTeacherAssignment.objects.none()
    )
    subject_assignments = (
        SubjectTeacherAssignment.objects.filter(
            Q(term=selected_term) | Q(term__isnull=True), school=school
        ).select_related(
            "class_level", "subject", "teacher", "term"
        )
        if school
        else SubjectTeacherAssignment.objects.none()
    )
    current_scheme = get_assessment_scheme(school=school, term=selected_term)
    raw_student_id = (request.GET.get("student_id") or "").strip()
    selected_student_id = int(raw_student_id) if raw_student_id.isdigit() else None

    students_by_class = {str(c.id): [] for c in class_levels}
    enrolled_student_ids = set()

    if selected_term and school:
        enrollments = (
            TermEnrollment.objects.filter(
                term=selected_term,
                class_level__school=school,
                status=Student.STATUS_ACTIVE,
            )
            .select_related("student", "class_level")
            .order_by("student__first_name", "student__last_name")
        )
        for enr in enrollments:
            c_key = str(enr.class_level_id)
            if c_key in students_by_class:
                st = enr.student
                full_name = " ".join(p for p in [st.first_name, st.middle_name, st.last_name] if p)
                students_by_class[c_key].append(
                    {
                        "id": st.id,
                        "name": full_name,
                        "admission_number": st.admission_number,
                    }
                )
                enrolled_student_ids.add(st.id)

    if school:
        fallback_students = (
            Student.objects.filter(class_level__school=school, status=Student.STATUS_ACTIVE)
            .exclude(id__in=enrolled_student_ids)
            .order_by("first_name", "last_name")
        )
        for st in fallback_students:
            c_key = str(st.class_level_id)
            if c_key in students_by_class:
                full_name = " ".join(p for p in [st.first_name, st.middle_name, st.last_name] if p)
                students_by_class[c_key].append(
                    {
                        "id": st.id,
                        "name": full_name,
                        "admission_number": st.admission_number,
                    }
                )

    student_subjects_map = {}
    if school:
        ss_qs = StudentSubject.objects.filter(
            student__class_level__school=school,
            is_active=True,
        )
        if selected_term:
            ss_qs = ss_qs.filter(Q(term=selected_term) | Q(term__isnull=True))
        else:
            ss_qs = ss_qs.filter(term__isnull=True)

        for student_id, subject_id in ss_qs.values_list("student_id", "subject_id"):
            student_subjects_map.setdefault(str(student_id), []).append(subject_id)

    return render(
        request,
        "core/academics/academic_staff_hub.html",
        {
            "school": school,
            "ordered_terms": ordered_terms,
            "selected_term": selected_term,
            "selected_class_id": selected_class_id,
            "all_school_staff": all_school_staff,
            "role_choices": StaffProfile.ROLE_CHOICES,
            "staff_users": staff_users,
            "subjects": subjects,
            "class_levels": class_levels,
            "class_curriculum_json": json.dumps(class_curriculum_map),
            "class_assignments": class_assignments,
            "subject_assignments": subject_assignments,
            "current_scheme": current_scheme,
            "selected_student_id": selected_student_id,
            "students_by_class_json": json.dumps(students_by_class),
            "student_subjects_json": json.dumps(student_subjects_map),
        },
    )


@login_required
@require_academics_access
@gzip_page
def attendance_register(request):
    school = _get_school(request)
    ordered_terms = list(get_ordered_terms(school=school))
    selected_term = _get_selected_term(request, school)
    scope = get_user_academic_scope(request.user, school, term=selected_term)
    if not (scope["is_academic_admin"] or scope["is_class_teacher"]):
        messages.error(request, "Attendance is available only to assigned class teachers and academic administrators.")
        return redirect("academics_home")

    if scope["is_academic_admin"]:
        accessible_classes = (
            list(ClassLevel.objects.filter(school=school).order_by("name")) if school else []
        )
    else:
        accessible_classes = sorted(scope["managed_classes"], key=lambda c: c.name)

    class_id = request.GET.get("class_level") or request.POST.get("class_level_id")
    selected_class = (
        next((c for c in accessible_classes if str(c.id) == str(class_id)), None)
        or (accessible_classes[0] if accessible_classes else None)
    )
    # A stale mid-term form must never update or clear terminal figures.
    period_code = TermAttendanceSummary.PERIOD_TERMINAL
    if request.method == "POST" and request.POST.get("action") in {
        "save_manual_term_attendance", "clear_manual_term_attendance",
    } and (request.POST.get("attendance_period") or request.GET.get("attendance_period") or "terminal").lower() != "terminal":
        messages.error(request, "Attendance is now terminal only. Reload the register before saving.")
        return redirect(f"{request.path}?term={selected_term.id}&class_level={selected_class.id}" if selected_term and selected_class else request.path)

    date_str = request.GET.get("date") or request.POST.get("attendance_date")
    try:
        selected_date = (
            datetime.strptime(date_str, "%Y-%m-%d").date() if date_str else timezone.localdate()
        )
    except ValueError:
        selected_date = timezone.localdate()

    can_mark = bool(
        selected_class and can_manage_attendance(request.user, selected_class, term=selected_term)
    )

    if request.method == "POST" and selected_class and selected_term and request.POST.get("action") == "save_manual_term_attendance":
        if not can_mark:
            messages.error(request, "You do not have permission to edit term attendance for this class.")
            return redirect("attendance_register")
        students = _get_students_for_class_term(selected_class, selected_term)
        errors = []
        cleaned = []
        for st in students:
            raw_opened = (request.POST.get(f"opened_{st.id}") or "").strip()
            raw_present = (request.POST.get(f"present_{st.id}") or "").strip()
            if not raw_opened and not raw_present:
                continue
            try:
                opened = int(raw_opened)
                present = int(raw_present)
                if opened < 0 or present < 0 or present > opened or opened % 2:
                    raise ValueError
            except (TypeError, ValueError):
                errors.append(f"{st.first_name} {st.last_name}: enter whole numbers, an even Times School Opened value, and Times Present not exceeding school opened.")
                continue
            cleaned.append((st, opened, present))
        if errors:
            for error in errors[:5]:
                messages.error(request, error)
        else:
            with transaction.atomic():
                for st, opened, present in cleaned:
                    TermAttendanceSummary.objects.update_or_create(
                        student=st,
                        term=selected_term,
                        report_period=period_code,
                        defaults={
                            "class_level": selected_class,
                            "times_school_opened": opened,
                            "times_present": present,
                            "recorded_by": request.user,
                        },
                    )
            messages.success(request, f"Terminal attendance saved for {len(cleaned)} students in {selected_class.name}.")
            return redirect(f"{request.path}?term={selected_term.id}&class_level={selected_class.id}&attendance_mode=manual&attendance_period=terminal")

    if request.method == "POST" and selected_class and selected_term and request.POST.get("action") == "clear_manual_term_attendance":
        if not can_mark:
            messages.error(request, "You do not have permission to change term attendance source.")
        else:
            students = _get_students_for_class_term(selected_class, selected_term)
            deleted, _ = TermAttendanceSummary.objects.filter(
                student__in=students, term=selected_term, report_period=period_code
            ).delete()
            messages.success(request, f"Removed {deleted} terminal manual attendance records. Reports will use eligible daily registers where available.")
        return redirect(f"{request.path}?term={selected_term.id}&class_level={selected_class.id}&attendance_mode=manual&attendance_period=terminal")

    if request.method == "POST" and selected_class and selected_term and not request.POST.get("action"):
        if not can_mark:
            messages.error(request, "You do not have permission to mark attendance for this class.")
            return redirect("attendance_register")

        students = _get_students_for_class_term(selected_class, selected_term)
        with transaction.atomic():
            for st in students:
                raw_status = request.POST.get(f"status_{st.id}", DailyAttendance.STATUS_PRESENT)
                is_present = raw_status != DailyAttendance.STATUS_ABSENT
                status_val = (
                    DailyAttendance.STATUS_PRESENT if is_present else DailyAttendance.STATUS_ABSENT
                )
                units = Decimal("2.0") if is_present else Decimal("0.0")
                note_val = (request.POST.get(f"note_{st.id}") or "").strip()

                DailyAttendance.objects.update_or_create(
                    student=st,
                    term=selected_term,
                    date=selected_date,
                    defaults={
                        "class_level": selected_class,
                        "status": status_val,
                        "units_present": units,
                        "max_daily_units": Decimal("2.0"),
                        "note": note_val,
                        "recorded_by": request.user,
                    },
                )
        messages.success(
            request,
            f"Attendance saved for {selected_class.name} on {selected_date.strftime('%d %b %Y')} (Present = 2.0, Absent = 0.0).",
        )
        return redirect(
            f"{request.path}?term={selected_term.id}&class_level={selected_class.id}&date={selected_date.isoformat()}"
        )

    roster_rows = []
    weekly_register = None
    day_present_count = 0
    day_absent_count = 0
    day_attendance_pct = Decimal("0.0")

    if selected_class and selected_term:
        students = _get_students_for_class_term(selected_class, selected_term)
        existing_map = {
            r.student_id: r
            for r in DailyAttendance.objects.filter(
                student__in=students,
                term=selected_term,
                date=selected_date,
            ).select_related("recorded_by")
        }
        for st in students:
            rec = existing_map.get(st.id)
            is_abs = bool(
                rec
                and (
                    rec.status == DailyAttendance.STATUS_ABSENT
                    or Decimal(str(rec.units_present or ZERO)) <= ZERO
                )
            )
            status_val = DailyAttendance.STATUS_ABSENT if is_abs else DailyAttendance.STATUS_PRESENT
            units_val = Decimal("0.0") if is_abs else Decimal("2.0")

            if status_val == DailyAttendance.STATUS_PRESENT:
                day_present_count += 1
            else:
                day_absent_count += 1

            roster_rows.append(
                {
                    "student": st,
                    "status": status_val,
                    "units": units_val,
                    "note": rec.note if rec else "",
                    "recorded_by": rec.recorded_by.username if rec and rec.recorded_by else "",
                }
            )

        total_roster = len(roster_rows)
        if total_roster > 0:
            day_attendance_pct = (
                (Decimal(day_present_count) / Decimal(total_roster)) * Decimal("100.0")
            ).quantize(Decimal("0.1"))

        weekly_register = build_weekly_attendance_register(
            selected_class, selected_term, week_start_date=selected_date
        )

    manual_attendance_rows = []
    if selected_class and selected_term:
        manual_map = {item.student_id: item for item in TermAttendanceSummary.objects.filter(student__in=students, term=selected_term, report_period=period_code)}
        for st in students:
            item = manual_map.get(st.id)
            manual_attendance_rows.append({"student": st, "opened": item.times_school_opened if item else "", "present": item.times_present if item else "", "is_manual": bool(item)})

    return render(
        request,
        "core/academics/attendance_register.html",
        {
            "ordered_terms": ordered_terms,
            "selected_term": selected_term,
            "accessible_classes": accessible_classes,
            "selected_class": selected_class,
            "selected_date": selected_date,
            "can_mark": can_mark,
            "roster_rows": roster_rows,
            "day_present_count": day_present_count,
            "day_absent_count": day_absent_count,
            "day_attendance_pct": day_attendance_pct,
            "weekly_register": weekly_register,
            "manual_attendance_rows": manual_attendance_rows,
            "manual_attendance_mode": request.GET.get("attendance_mode") == "manual",
        },
    )


@login_required
@require_academics_access
@gzip_page
def score_entry(request):
    school = _get_school(request)
    ordered_terms = list(get_ordered_terms(school=school))
    selected_term = _get_selected_term(request, school)
    scope = get_user_academic_scope(request.user, school, term=selected_term)

    if scope["is_academic_admin"]:
        accessible_classes = (
            list(ClassLevel.objects.filter(school=school).order_by("name")) if school else []
        )
        all_active_subjects = (
            list(Subject.objects.filter(school=school, is_active=True).order_by("name"))
            if school
            else []
        )
        allowed_pairs = None
    else:
        allowed_pairs = scope["allowed_subject_pairs"] or set()
        allowed_class_ids = {cid for cid, _ in allowed_pairs}
        allowed_subject_ids = {sid for _, sid in allowed_pairs}
        accessible_classes = list(
            ClassLevel.objects.filter(id__in=allowed_class_ids).order_by("name")
        )
        all_active_subjects = list(
            Subject.objects.filter(id__in=allowed_subject_ids, is_active=True).order_by("name")
        )

    class_id = request.GET.get("class_level") or request.POST.get("class_level_id")
    selected_class = (
        next((c for c in accessible_classes if str(c.id) == str(class_id)), None)
        or (accessible_classes[0] if accessible_classes else None)
    )

    if scope["is_academic_admin"]:
        all_subjects = all_active_subjects
    elif selected_class:
        class_allowed_sids = {sid for cid, sid in allowed_pairs if cid == selected_class.id}
        all_subjects = [s for s in all_active_subjects if s.id in class_allowed_sids]
    else:
        all_subjects = all_active_subjects

    subject_id = request.GET.get("subject") or request.POST.get("subject_id")
    selected_subject = (
        next((s for s in all_subjects if str(s.id) == str(subject_id)), None)
        or (all_subjects[0] if all_subjects else None)
    )

    scheme = get_assessment_scheme(school=school, class_level=selected_class, term=selected_term)
    can_edit = bool(
        selected_class
        and selected_subject
        and can_edit_subject_scores(
            request.user, selected_subject, selected_class, term=selected_term, school=school
        )
    )

    def _parse_score(raw: str, max_allowed: Decimal):
        val_str = (raw or "").strip()
        if val_str == "":
            return None
        val = Decimal(val_str).quantize(Decimal("0.01"))
        if val < ZERO:
            return ZERO
        if max_allowed is not None and val > max_allowed:
            return Decimal(str(max_allowed)).quantize(Decimal("0.01"))
        return val

    def _eligible_students_for_subject(
        class_obj: ClassLevel, subj_obj: Subject, term_obj: Term
    ) -> list[Student]:
        class_students = _get_students_for_class_term(class_obj, term_obj)
        batch = AcademicBatch(school, class_students, term_obj, current_only=True)
        return [st for st in class_students if subj_obj.pk in batch.registered(st, term_obj)]

    if request.method == "POST":
        if not (selected_class and selected_subject and selected_term):
            messages.error(request, "Please select a valid term, class arm, and subject.")
            return redirect("score_entry")

        if not can_edit:
            messages.error(request, "You are not assigned to edit scores for this subject and class.")
            return redirect(
                f"{request.path}?term={selected_term.id}&class_level={selected_class.id}&subject={selected_subject.id}"
            )

        students = _eligible_students_for_subject(selected_class, selected_subject, selected_term)
        with transaction.atomic():
            for st in students:
                try:
                    ca1 = _parse_score(request.POST.get(f"ca1_{st.id}", ""), scheme.max_ca1)
                    ca2 = _parse_score(request.POST.get(f"ca2_{st.id}", ""), scheme.max_ca2)
                    exam = _parse_score(request.POST.get(f"exam_{st.id}", ""), scheme.max_exam)
                except InvalidOperation:
                    continue

                remark = (request.POST.get(f"remark_{st.id}") or "").strip()
                existing = SubjectScore.objects.filter(
                    student=st,
                    subject=selected_subject,
                    term=selected_term,
                ).first()

                if not existing and ca1 is None and ca2 is None and exam is None and not remark:
                    continue

                score_obj, _ = SubjectScore.objects.get_or_create(
                    student=st,
                    subject=selected_subject,
                    term=selected_term,
                    defaults={"entered_by": request.user},
                )

                if ca1 is not None:
                    score_obj.ca1_score = ca1
                elif not existing:
                    score_obj.ca1_score = None

                if ca2 is not None:
                    score_obj.ca2_score = ca2
                elif not existing:
                    score_obj.ca2_score = None

                if exam is not None:
                    score_obj.exam_score = exam
                elif not existing:
                    score_obj.exam_score = None

                if remark:
                    score_obj.teacher_remark = remark
                if not score_obj.entered_by:
                    score_obj.entered_by = request.user
                score_obj.updated_by = request.user
                score_obj.save()

        messages.success(
            request,
            f"Scores saved for {selected_subject.name} — {selected_class.name} ({selected_term.name}).",
        )
        return redirect(
            f"{request.path}?term={selected_term.id}&class_level={selected_class.id}&subject={selected_subject.id}"
        )

    score_rows = []
    if selected_class and selected_subject and selected_term:
        students = _eligible_students_for_subject(selected_class, selected_subject, selected_term)
        existing_scores = {
            sc.student_id: sc
            for sc in SubjectScore.objects.filter(
                student__in=students,
                subject=selected_subject,
                term=selected_term,
            ).select_related("updated_by")
        }
        total_max = scheme.total_obtainable or Decimal("100.00")
        for st in students:
            sc = existing_scores.get(st.id)
            has_any = bool(
                sc
                and (
                    sc.ca1_score is not None
                    or sc.ca2_score is not None
                    or sc.exam_score is not None
                )
            )
            tot = (
                (sc.ca1_score or ZERO) + (sc.ca2_score or ZERO) + (sc.exam_score or ZERO)
                if has_any
                else ZERO
            )
            pct = (
                ((tot / total_max) * Decimal("100.00")).quantize(Decimal("0.01"))
                if (has_any and total_max > ZERO)
                else ZERO
            )
            grade, gp, auto_rem = grade_from_percentage(pct) if has_any else ("—", ZERO, "")
            score_rows.append(
                {
                    "student": st,
                    "ca1": sc.ca1_score if sc and sc.ca1_score is not None else "",
                    "ca2": sc.ca2_score if sc and sc.ca2_score is not None else "",
                    "exam": sc.exam_score if sc and sc.exam_score is not None else "",
                    "total": tot if has_any else None,
                    "grade": grade,
                    "gp": gp if has_any else None,
                    "remark": sc.teacher_remark if sc else "",
                    "auto_remark": auto_rem,
                    "updated_by": sc.updated_by.username if sc and sc.updated_by else "",
                }
            )

    return render(
        request,
        "core/academics/score_entry.html",
        {
            "ordered_terms": ordered_terms,
            "selected_term": selected_term,
            "accessible_classes": accessible_classes,
            "selected_class": selected_class,
            "all_subjects": all_subjects,
            "selected_subject": selected_subject,
            "scheme": scheme,
            "can_edit": can_edit,
            "score_rows": score_rows,
            "scope": scope,
        },
    )


@login_required
@require_academics_access
def academic_preview(request):
    school = _get_school(request)
    ordered_terms = list(get_ordered_terms(school=school))
    selected_term = _get_selected_term(request, school)
    scope = get_user_academic_scope(request.user, school, term=selected_term)
    if not (scope["is_academic_admin"] or scope["is_class_teacher"]):
        messages.error(request, "The weekly register is available to class teachers and academic administrators.")
        return redirect("academics_home")
    accessible_classes = (
        list(ClassLevel.objects.filter(school=school).order_by("name"))
        if scope["is_academic_admin"]
        else sorted(scope["managed_classes"], key=lambda c: c.name)
    )

    class_id = request.GET.get("class_level")
    selected_class = (
        next((c for c in accessible_classes if str(c.id) == str(class_id)), None)
        or (accessible_classes[0] if accessible_classes else None)
    )

    week_str = request.GET.get("week_date")
    try:
        week_date = (
            datetime.strptime(week_str, "%Y-%m-%d").date() if week_str else timezone.localdate()
        )
    except ValueError:
        week_date = timezone.localdate()

    weekly_register = None
    subject_summary_rows = []

    if selected_class and selected_term:
        weekly_register = build_weekly_attendance_register(
            selected_class, selected_term, week_start_date=week_date
        )
        students = _get_students_for_class_term(selected_class, selected_term)
        class_subjects = _get_class_relevant_subjects(
            students, selected_term, school, class_level=selected_class
        )
        batch = AcademicBatch(school, students, selected_term, current_only=True)
        registrations = {st.pk: batch.registered(st, selected_term) for st in students}
        for subj in class_subjects:
            eligible_students = [sid for sid, subjects in registrations.items() if subj.pk in subjects]
            scores = [sid for sid in eligible_students
                      if subj.pk in batch.marks.get((sid, selected_term.pk), {})]
            subject_summary_rows.append(
                {
                    "subject": subj,
                    "graded_count": len(scores),
                    "total_students": len(eligible_students),
                }
            )

    return render(
        request,
        "core/academics/academic_preview.html",
        {
            "ordered_terms": ordered_terms,
            "selected_term": selected_term,
            "accessible_classes": accessible_classes,
            "selected_class": selected_class,
            "week_date": week_date,
            "weekly_register": weekly_register,
            "subject_summary_rows": subject_summary_rows,
        },
    )


@login_required
@require_academics_access
@gzip_page
def broadsheet_view(request):
    school = _get_school(request)
    ordered_terms = list(get_ordered_terms(school=school))
    selected_term = _get_selected_term(request, school)
    scope = get_user_academic_scope(request.user, school, term=selected_term)

    if not (scope["is_academic_admin"] or scope["is_class_teacher"]):
        messages.error(
            request,
            "Full class broadsheets are restricted to class teachers, the head teacher, and school leadership.",
        )
        return redirect("subject_broadsheet_view")

    class_levels = (
        (list(ClassLevel.objects.filter(school=school).order_by("name")) if school else [])
        if scope["is_academic_admin"] or scope.get("role") == StaffProfile.ROLE_VIEWER
        else sorted(scope["managed_classes"], key=lambda c: c.name)
    )

    class_id = request.GET.get("class_level")
    selected_class = (
        next((c for c in class_levels if str(c.id) == str(class_id)), None)
        or (class_levels[0] if class_levels else None)
    )

    mode = "midterm" if request.GET.get("mode") == "midterm" else "terminal"

    broadsheet_rows = []
    subjects = []
    if selected_class and selected_term:
        subjects, broadsheet_rows = build_class_broadsheet(
            selected_class, selected_term, mode=mode
        )

    return render(
        request,
        "core/academics/broadsheet.html",
        {
            "school": school,
            "ordered_terms": ordered_terms,
            "selected_term": selected_term,
            "class_levels": class_levels,
            "selected_class": selected_class,
            "mode": mode,
            "subjects": subjects,
            "broadsheet_rows": broadsheet_rows,
            "scope": scope,
        },
    )


@login_required
@require_academics_access
def subject_broadsheet_view(request):
    school = _get_school(request)
    ordered_terms = list(get_ordered_terms(school=school))
    selected_term = _get_selected_term(request, school)
    scope = get_user_academic_scope(request.user, school, term=selected_term)

    if scope["is_academic_admin"]:
        all_classes = list(ClassLevel.objects.filter(school=school).order_by("name")) if school else []
        subject_pool = list(Subject.objects.filter(school=school, is_active=True).order_by("name")) if school else []
        allowed_pairs = None
    else:
        # This page is specifically for subject teachers. A class-teacher
        # assignment alone must never expose every subject in that class.
        allowed_pairs = scope.get("allowed_subject_pairs") or set()
        class_ids = {class_id for class_id, _ in allowed_pairs}
        subject_ids = {subject_id for _, subject_id in allowed_pairs}
        all_classes = list(ClassLevel.objects.filter(id__in=class_ids, school=school).order_by("name"))
        subject_pool = list(Subject.objects.filter(id__in=subject_ids, school=school, is_active=True).order_by("name"))

    if not all_classes or not subject_pool:
        messages.info(request, "No subject-broadsheet assignments are available for your account in this term.")
        return redirect("academics_home")

    class_id = request.GET.get("class_level")
    selected_class = next((c for c in all_classes if str(c.id) == str(class_id)), None)
    if selected_class is None:
        selected_class = all_classes[0]

    if allowed_pairs is None:
        all_subjects = subject_pool
    else:
        allowed_subject_ids = {sid for cid, sid in allowed_pairs if cid == selected_class.id}
        all_subjects = [subject for subject in subject_pool if subject.id in allowed_subject_ids]

    subject_id = request.GET.get("subject")
    selected_subject = next((s for s in all_subjects if str(s.id) == str(subject_id)), None)
    if selected_subject is None and all_subjects:
        selected_subject = all_subjects[0]

    mode = "midterm" if request.GET.get("mode") == "midterm" else "terminal"
    broadsheet = (
        build_subject_broadsheet(selected_subject, selected_class, selected_term, mode=mode)
        if (selected_class and selected_subject and selected_term)
        else None
    )
    subject_teacher = broadsheet.get("subject_teacher") if broadsheet else None

    return render(
        request,
        "core/academics/subject_broadsheet.html",
        {
            "school": school,
            "ordered_terms": ordered_terms,
            "selected_term": selected_term,
            "all_classes": all_classes,
            "all_subjects": all_subjects,
            "selected_class": selected_class,
            "selected_subject": selected_subject,
            "subject_teacher": subject_teacher,
            "mode": mode,
            "broadsheet": broadsheet,
            "scheme": broadsheet.get("scheme") if broadsheet else None,
            "scope": scope,
        },
    )


@login_required
@require_academics_access
def school_document_settings(request):
    """Configure the principal signature and official school stamp used on reports."""
    school = _get_school(request)
    if not school:
        messages.error(request, "No school is assigned to this account.")
        return redirect("academics_home")
    scope = get_user_academic_scope(request.user, school)
    if not scope.get("is_academic_admin"):
        messages.error(request, "Only school administrators can manage official report branding.")
        return redirect("academics_home")

    if request.method == "POST":
        action = request.POST.get("action", "save")
        if action == "remove_signature":
            if school.principal_signature:
                school.principal_signature.delete(save=False)
                school.save(update_fields=["principal_signature"])
            messages.success(request, "Principal signature removed.")
        elif action == "remove_stamp":
            if school.official_stamp:
                school.official_stamp.delete(save=False)
                school.save(update_fields=["official_stamp"])
            messages.success(request, "Official school stamp removed.")
        else:
            changed = []
            signature = request.FILES.get("principal_signature")
            stamp = request.FILES.get("official_stamp")
            if signature:
                school.principal_signature = signature
                changed.append("principal_signature")
            if stamp:
                school.official_stamp = stamp
                changed.append("official_stamp")
            if changed:
                school.save(update_fields=changed)
                messages.success(request, "Official report-card branding saved.")
            else:
                messages.info(request, "Choose a signature or stamp image to upload.")
        return redirect("school_document_settings")

    return render(request, "core/academics/school_document_settings.html", {"school": school})


@login_required
@require_academics_access
def report_card_lookup(request):
    school = _get_school(request)
    ordered_terms = list(get_ordered_terms(school=school))
    selected_term = _get_selected_term(request, school)
    scope = get_user_academic_scope(request.user, school, term=selected_term)
    if not (scope["is_academic_admin"] or scope["is_class_teacher"] or scope.get("role") == StaffProfile.ROLE_VIEWER):
        messages.error(request, "You do not have permission to view report cards.")
        return redirect("academics_home")
    class_levels = (
        (list(ClassLevel.objects.filter(school=school).order_by("name")) if school else [])
        if (scope["is_academic_admin"] or scope.get("is_school_viewer"))
        else sorted(scope["managed_classes"], key=lambda c: c.name)
    )

    class_id = request.GET.get("class_level")
    selected_class = (
        next((c for c in class_levels if str(c.id) == str(class_id)), None)
        or (class_levels[0] if class_levels else None)
    )
    students = (
        _get_students_for_class_term(selected_class, selected_term)
        if (selected_class and selected_term)
        else []
    )

    return render(
        request,
        "core/academics/report_card_lookup.html",
        {
            "ordered_terms": ordered_terms,
            "selected_term": selected_term,
            "class_levels": class_levels,
            "selected_class": selected_class,
            "students": students,
        },
    )


@login_required
@require_academics_access
@never_cache
def student_report_card(request, student_id):
    school = _get_school(request)
    if not school:
        messages.error(request, "No school is assigned to this account.")
        return redirect("academics_home")

    student = get_object_or_404(
        Student.objects.filter(
            Q(class_level__school=school)
            | Q(guardian__school=school)
            | Q(enrollments__class_level__school=school)
        ).distinct(),
        id=student_id,
    )
    ordered_terms = list(get_ordered_terms(school=school))
    selected_term = _get_selected_term(request, school)
    scope = get_user_academic_scope(request.user, school, term=selected_term)
    if not (scope["is_academic_admin"] or scope["is_class_teacher"] or scope.get("role") == StaffProfile.ROLE_VIEWER):
        messages.error(request, "You do not have permission to view report cards.")
        return redirect("academics_home")
    mode = "midterm" if request.GET.get("mode") == "midterm" else "terminal"

    if selected_term and not can_view_student_report(request.user, school, student, selected_term):
        messages.error(request, "You do not have permission to view this student's report for the selected term.")
        return redirect("report_card_lookup")

    if request.method == "POST" and selected_term:
        scope = get_user_academic_scope(request.user, school, term=selected_term)
        if scope.get("role") == StaffProfile.ROLE_VIEWER:
            messages.error(request, "View-only accounts cannot edit report remarks.")
            return redirect(f"{request.path}?term={selected_term.id}&mode={mode}")
        if not can_view_student_report(request.user, school, student, selected_term):
            messages.error(request, "You do not have permission to edit this student's report.")
            return redirect("report_card_lookup")

        ct_remark = (request.POST.get("class_teacher_remark") or "").strip()
        pr_remark = (request.POST.get("principal_remark") or "").strip()
        next_term_raw = (request.POST.get("next_term_begins") or "").strip()

        # Automatic text belongs to this report mode, while custom remarks
        # are shared for the term. Never store the generated text as an override.
        if ct_remark == request.POST.get("auto_class_teacher_remark"):
            ct_remark = ""
        if pr_remark == request.POST.get("auto_principal_remark"):
            pr_remark = ""

        remark_obj, _ = TermReportRemark.objects.update_or_create(
            student=student,
            term=selected_term,
            defaults={
                "class_teacher_remark": ct_remark,
                "principal_remark": pr_remark,
                "updated_by": request.user,
            },
        )

        parsed_date = None
        if next_term_raw:
            try:
                parsed_date = datetime.strptime(next_term_raw, "%Y-%m-%d").date()
            except ValueError:
                parsed_date = None

        if hasattr(selected_term, "next_term_begins"):
            selected_term.next_term_begins = parsed_date or next_term_raw or None
            selected_term.save(update_fields=["next_term_begins"])
        elif school and hasattr(school, "next_term_begins"):
            school.next_term_begins = parsed_date or next_term_raw or None
            school.save(update_fields=["next_term_begins"])
        elif hasattr(remark_obj, "next_term_begins"):
            remark_obj.next_term_begins = parsed_date or next_term_raw or None
            remark_obj.save(update_fields=["next_term_begins"])
        else:
            request.session[f"next_term_begins_{selected_term.id}"] = next_term_raw

        messages.success(request, "Report card remarks and next-term resumption date saved.")
        return redirect(f"{request.path}?term={selected_term.id}&mode={mode}")

    report = build_student_term_report(student, selected_term, mode=mode, include_track_guidance=False) if selected_term else None
    if report and selected_term and not report.get("next_term_begins"):
        report["next_term_begins"] = request.session.get(f"next_term_begins_{selected_term.id}", "")

    report_class_level = (
        get_student_term_class_level(student, term=selected_term) if selected_term else student.class_level
    )
    return render(
        request,
        "core/academics/student_report_card.html",
        {
            "school": school,
            "student": student,
            "report_class_level": report_class_level,
            "ordered_terms": ordered_terms,
            "selected_term": selected_term,
            "mode": mode,
            "report": report,
            "can_manage_documents": bool(scope.get("is_academic_admin")),
        },
    )


@login_required
@require_academics_access
def transcript_lookup(request):
    if not can_view_broadsheets_and_reports(request.user):
        messages.error(request, "You do not have permission to view transcripts.")
        return redirect("academics_home")

    school = _get_school(request)
    query = (request.GET.get("q") or "").strip()
    students = (
        Student.objects.filter(Q(class_level__school=school) | Q(guardian__school=school)).distinct()
        if school else Student.objects.none()
    )
    if query:
        students = students.filter(
            Q(first_name__icontains=query)
            | Q(last_name__icontains=query)
            | Q(admission_number__icontains=query)
        )
    students = students.select_related("class_level").order_by("first_name", "last_name")[:60]

    return render(
        request,
        "core/academics/transcript_lookup.html",
        {
            "school": school,
            "query": query,
            "students": students,
        },
    )


@login_required
@require_academics_access
@never_cache
def student_transcript(request, student_id):
    if not can_view_broadsheets_and_reports(request.user):
        messages.error(request, "You do not have permission to view transcripts.")
        return redirect("academics_home")

    school = _get_school(request)
    if not school:
        messages.error(request, "No school is assigned to this account.")
        return redirect("academics_home")

    student = get_object_or_404(
        Student.objects.filter(
            Q(class_level__school=school)
            | Q(guardian__school=school)
            | Q(enrollments__class_level__school=school)
        ).distinct(),
        id=student_id,
    )
    transcript = build_student_cumulative_transcript(student, for_display=True)

    return render(
        request,
        "core/academics/student_transcript.html",
        {
            "school": school,
            "student": student,
            "transcript": transcript,
        },
    )


@login_required
@require_academics_access
@gzip_page
def academic_intelligence(request):
    school = _get_school(request)
    term = _get_selected_term(request, school)
    scope = get_user_academic_scope(request.user, school, term=term)
    if not (scope["is_academic_admin"] or scope["is_class_teacher"] or scope["is_subject_teacher"]):
        messages.error(request, "Academic Intelligence is available to assigned teachers and academic administrators.")
        return redirect("academics_home")

    pairs = scope.get("allowed_subject_pairs") or set()
    if scope["is_academic_admin"]:
        classes = list(ClassLevel.objects.filter(school=school).order_by("name"))
        subject_pool = list(Subject.objects.filter(school=school, is_active=True).order_by("name"))
    else:
        class_ids = scope["managed_class_ids"] | {cid for cid, _ in pairs}
        classes = list(ClassLevel.objects.filter(school=school, id__in=class_ids).order_by("name"))
        subject_pool = list(Subject.objects.filter(school=school, id__in={sid for _, sid in pairs}, is_active=True).order_by("name"))

    class_id = request.GET.get("class_level") or request.POST.get("class_level_id")
    is_school_wide_view = bool(scope["is_academic_admin"] and class_id == "all")
    selected_class = None if is_school_wide_view else (
        next((c for c in classes if str(c.id) == str(class_id)), None) or (classes[0] if classes else None)
    )
    subjects = subject_pool if scope["is_academic_admin"] else [s for s in subject_pool if selected_class and (selected_class.id, s.id) in pairs]
    if is_school_wide_view and school:
        students = list(Student.objects.filter(
            Q(class_level__school=school) | Q(guardian__school=school), status=Student.STATUS_ACTIVE
        ).select_related("class_level").distinct().order_by("class_level__name", "first_name", "last_name"))
    else:
        students = _get_students_for_class_term(selected_class, term) if selected_class and term else []
    if scope["is_academic_admin"]:
        responsible_staff = User.objects.filter(staff_profile__school=school, is_active=True)
    else:
        staff_ids = set()
        if selected_class and selected_class.id in scope["managed_class_ids"]:
            staff_ids.update(ClassTeacherAssignment.objects.filter(
                school=school, class_level=selected_class, is_active=True
            ).filter(Q(term=term) | Q(term__isnull=True)).values_list("teacher_id", flat=True))
        if selected_class:
            assigned_subject_ids = {sid for cid, sid in pairs if cid == selected_class.id}
            staff_ids.update(SubjectTeacherAssignment.objects.filter(
                school=school, class_level=selected_class, subject_id__in=assigned_subject_ids, is_active=True
            ).filter(Q(term=term) | Q(term__isnull=True)).values_list("teacher_id", flat=True))
        responsible_staff = User.objects.filter(id__in=staff_ids, is_active=True)

    visible_interventions = AcademicIntervention.objects.filter(school=school, term=term) if school and term else AcademicIntervention.objects.none()
    if not scope["is_academic_admin"]:
        access_q = Q(pk__in=[])
        if selected_class and selected_class.id in scope["managed_class_ids"]:
            access_q |= Q(student__in=students)
        for cid, sid in pairs:
            if selected_class and cid == selected_class.id:
                access_q |= Q(student__in=students, subject_id=sid)
        visible_interventions = visible_interventions.filter(access_q)

    if request.method == "POST" and selected_class and term:
        if request.POST.get("action") == "update_intervention":
            intervention_id = request.POST.get("intervention_id", "")
            intervention = visible_interventions.filter(
                id=intervention_id, student__in=students
            ).first() if intervention_id.isdigit() else None
            if intervention:
                status = request.POST.get("status", intervention.status)
                if status in dict(AcademicIntervention.STATUS_CHOICES):
                    intervention.status = status
                intervention.outcome = (request.POST.get("outcome") or "").strip()
                intervention.save(update_fields=["status", "outcome", "updated_at"])
                messages.success(request, "Intervention follow-up updated.")
            else:
                messages.error(request, "That intervention is outside your assigned scope.")
            return redirect(f"{request.path}?term={term.id}&class_level={selected_class.id}")

        student = next((st for st in students if str(st.id) == request.POST.get("student_id")), None)
        subject = next((sub for sub in subjects if str(sub.id) == request.POST.get("subject_id")), None)
        class_scope = scope["is_academic_admin"] or selected_class.id in scope["managed_class_ids"]
        subject_scope = scope["is_academic_admin"] or bool(subject and (selected_class.id, subject.id) in pairs)
        concern = (request.POST.get("concern") or "").strip()
        action_plan = (request.POST.get("action_plan") or "").strip()
        if not student or not concern or not action_plan:
            messages.error(request, "Choose a student and complete both the concern and action plan.")
        elif request.POST.get("subject_id") and not subject_scope:
            messages.error(request, "You are not assigned to that subject in this class.")
        elif not request.POST.get("subject_id") and not class_scope:
            messages.error(request, "Subject teachers must link an intervention to an assigned subject.")
        else:
            review_raw = (request.POST.get("review_date") or "").strip()
            try:
                review_date = datetime.strptime(review_raw, "%Y-%m-%d").date() if review_raw else None
            except ValueError:
                review_date = None
            assigned_id = request.POST.get("assigned_to")
            assigned_to = responsible_staff.filter(
                id=assigned_id
            ).first() if assigned_id and assigned_id.isdigit() else None
            intervention = AcademicIntervention(
                school=school, student=student, term=term, subject=subject,
                concern=concern, action_plan=action_plan, review_date=review_date,
                assigned_to=assigned_to, created_by=request.user,
            )
            try:
                intervention.full_clean()
                intervention.save()
                messages.success(request, "Academic intervention recorded.")
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
        return redirect(f"{request.path}?term={term.id}&class_level={selected_class.id}")

    # Calculate only from completed assessment components; blanks are never treated as zero.
    # A class teacher can also teach a subject in a different class.
    class_level_view = scope["is_academic_admin"] or bool(
        selected_class and selected_class.pk in scope["managed_class_ids"]
    )
    allowed_subject_ids = {sid for cid, sid in pairs if selected_class and cid == selected_class.id}
    complete_count = incomplete_count = support_count = 0
    average_values = []
    subject_stats = {}
    student_analytics = []
    class_stats = {}
    def reports_for_scope():
        # Bound memory for a whole school. No pupil or term data survives this request.
        if term is None:
            return
        ordered = get_ordered_terms(school=school)
        for start in range(0, len(students), 200):
            group = students[start:start+200]
            needs_history = class_level_view and any(
                _detect_class_stage(st.class_level) == "JSS" for st in group
            )
            batch = AcademicBatch(school, group, term, terms=ordered, current_only=not needs_history)
            for student in group:
                yield student, build_student_term_report(
                    student, term, batch=batch, purpose="intelligence",
                    include_track_guidance=class_level_view,
                )

    for student, report in reports_for_scope():
        if not report:
            continue
        if class_level_view:
            if report.get("results_complete"):
                complete_count += 1
                if report.get("overall_percentage") is not None:
                    average_values.append(report["overall_percentage"])
                    below_support = int(report["overall_percentage"] < Decimal("50.00"))
                    support_count += below_support
                    student_analytics.append({
                        "student": student, "percentage": report["overall_percentage"],
                        "gpa": report.get("term_gpa"),
                        "insight": report.get("result_insight", {}).get("verdict", ""),
                        "pathway": report.get("track_guidance") or {},
                    })
                    class_level = report.get("class_level")
                    if class_level:
                        stat = class_stats.setdefault(class_level.id, {
                            "class_level": class_level, "total": Decimal("0"), "count": 0, "support_count": 0,
                        })
                        stat["total"] += report["overall_percentage"]
                        stat["count"] += 1
                        stat["support_count"] += below_support
            else:
                incomplete_count += 1
        rows = report.get("score_rows", [])
        pending = report.get("pending_subjects", [])
        if not class_level_view:
            rows = [row for row in rows if row.get("subject") and row["subject"].id in allowed_subject_ids]
            pending = [item for item in pending if item.get("subject") and item["subject"].id in allowed_subject_ids]
            complete_count += len(rows)
            incomplete_count += len(pending)
        for row in rows:
            subject = row.get("subject")
            if not subject:
                continue
            stat = subject_stats.setdefault(subject.id, {"subject": subject, "total": Decimal("0"), "count": 0, "below_credit": 0})
            pct = Decimal(str(row.get("percentage") or 0))
            stat["total"] += pct
            stat["count"] += 1
            stat["below_credit"] += int(pct < Decimal("50.00"))
            if not class_level_view:
                average_values.append(pct)
                support_count += int(pct < Decimal("50.00"))
        if not class_level_view:
            visible_pcts = [Decimal(str(row.get("percentage") or 0)) for row in rows]
            if visible_pcts:
                student_analytics.append({
                    "student": student,
                    "percentage": (sum(visible_pcts, Decimal("0")) / len(visible_pcts)).quantize(Decimal("0.01")),
                    "subject_count": len(visible_pcts),
                })

    pathway_analytics = [
        {"student": item["student"], "guidance": item.get("pathway")}
        for item in student_analytics if item.get("pathway")
    ]
    subject_analytics = list(subject_stats.values())
    for stat in subject_analytics:
        stat["average"] = (stat["total"] / stat["count"]).quantize(Decimal("0.01"))
    subject_analytics.sort(key=lambda item: item["average"])
    average = (sum(average_values, Decimal("0")) / len(average_values)).quantize(Decimal("0.01")) if average_values else None
    class_analytics = list(class_stats.values()) if is_school_wide_view else []
    for stat in class_analytics:
        stat["average"] = (stat["total"] / stat["count"]).quantize(Decimal("0.01")) if stat["count"] else None
    class_analytics.sort(key=lambda item: item["average"] or Decimal("0"))

    interventions = visible_interventions.filter(student__in=students).select_related("student", "subject", "assigned_to", "created_by").order_by("status", "review_date", "-updated_at")

    # Student Performance Overview filters narrow the displayed rows without changing class/school totals.
    indicator_options = sorted({item.get("insight", "") for item in student_analytics if item.get("insight")})
    student_query = (request.GET.get("student_q") or "").strip().lower()
    indicator_filter = (request.GET.get("indicator") or "").strip()
    min_percentage_raw = (request.GET.get("min_percentage") or "").strip()
    max_percentage_raw = (request.GET.get("max_percentage") or "").strip()
    try:
        min_percentage = Decimal(min_percentage_raw) if min_percentage_raw else None
    except Exception:
        min_percentage = None
    try:
        max_percentage = Decimal(max_percentage_raw) if max_percentage_raw else None
    except Exception:
        max_percentage = None
    if student_query:
        student_analytics = [item for item in student_analytics if student_query in (
            f"{item['student'].first_name} {item['student'].middle_name or ''} {item['student'].last_name} {item['student'].admission_number}"
        ).lower()]
    if indicator_filter:
        student_analytics = [item for item in student_analytics if item.get("insight", "") == indicator_filter]
    if min_percentage is not None:
        student_analytics = [item for item in student_analytics if item.get("percentage") is not None and item["percentage"] >= min_percentage]
    if max_percentage is not None:
        student_analytics = [item for item in student_analytics if item.get("percentage") is not None and item["percentage"] <= max_percentage]

    return render(request, "core/academics/academic_intelligence.html", {
        "ordered_terms": get_ordered_terms(school=school), "selected_term": term,
        "class_options": classes, "selected_class": selected_class, "subjects": subjects,
        "is_school_wide_view": is_school_wide_view,
        "students": students, "complete_count": complete_count,
        "incomplete_count": incomplete_count, "support_count": support_count,
        "average_percentage": average, "subject_analytics": subject_analytics,
        "student_analytics": student_analytics, "class_analytics": class_analytics,
        "pathway_analytics": pathway_analytics,
        "interventions": interventions,
        "staff_members": responsible_staff.order_by("first_name", "username"),
        "intervention_statuses": AcademicIntervention.STATUS_CHOICES,
        "can_record_class_intervention": bool(selected_class and (scope["is_academic_admin"] or selected_class.id in scope["managed_class_ids"])),
        "can_record_intervention": bool(selected_class and (scope["is_academic_admin"] or scope["is_class_teacher"] or subjects)),
        "class_level_view": class_level_view,
        "student_q": student_query, "indicator_filter": indicator_filter,
        "indicator_options": indicator_options,
        "min_percentage": min_percentage_raw, "max_percentage": max_percentage_raw,
    })


@login_required
def role_homepage_view(request):
    school = _get_school(request)
    ordered_terms = list(get_ordered_terms(school=school))
    selected_term = _get_selected_term(request, school)
    scope = get_user_academic_scope(request.user, school, term=selected_term)

    profile = getattr(request.user, "staff_profile", None) or getattr(request.user, "staffprofile", None)
    role = getattr(profile, "role", None)

    return render(
        request,
        "core/role_homepage.html",
        {
            "school": school,
            "ordered_terms": ordered_terms,
            "selected_term": selected_term,
            "role": role,
            "scope": scope,
        },
    )


def _resolve_ss1_placement_context(request):
    school = _get_school(request)
    term_id = request.GET.get("term")
    class_id = request.GET.get("class_id")
    track_filter = (request.GET.get("track") or "").strip()
    profile_filter = (request.GET.get("profile") or "").strip()
    search_query = (request.GET.get("q") or "").strip()

    term_obj = Term.objects.filter(id=term_id).first() if term_id else None
    class_obj = (
        ClassLevel.objects.filter(id=class_id, school=school).first()
        if (class_id and school)
        else None
    )

    placement_data = build_ss1_stream_placement_sheet(
        school=school,
        term=term_obj,
        class_level=class_obj,
        track_filter=track_filter,
        profile_filter=profile_filter,
        search_query=search_query,
    )

    filter_parts = []
    if class_obj:
        filter_parts.append(f"Class: {class_obj.name}")
    if track_filter:
        filter_parts.append(f"Track: {track_filter}")
    if profile_filter:
        filter_parts.append(f"Profile: {profile_filter}")
    if search_query:
        filter_parts.append(f"Search: {search_query}")

    return (
        school,
        placement_data,
        {
            "track_filter": track_filter,
            "profile_filter": profile_filter,
            "search_query": search_query,
            "filters_summary": " | ".join(filter_parts) if filter_parts else "All JSS 3 Students",
        },
    )


@login_required
@gzip_page
def ss1_stream_placement(request):
    if not can_view_broadsheets_and_reports(request.user):
        messages.error(request, "You do not have permission to view SS 1 stream placement.")
        return redirect("academics_home")

    school, placement_data, extra = _resolve_ss1_placement_context(request)
    context = {
        "school": school,
        "placement": placement_data,
        "track_options": sorted(placement_data["track_counts"].keys()),
        **extra,
    }
    return render(request, "core/academics/ss1_stream_placement.html", context)


@login_required
def ss1_stream_placement_export_excel(request):
    if not can_view_broadsheets_and_reports(request.user):
        return redirect("academics_home")

    school, placement_data, extra = _resolve_ss1_placement_context(request)
    xlsx_bytes = build_ss1_placement_workbook(
        school=school,
        placement_data=placement_data,
        filters_summary=extra["filters_summary"],
    )
    response = HttpResponse(
        xlsx_bytes,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = 'attachment; filename="TAMS_SS1_Stream_Placement.xlsx"'
    return response


@login_required
def ss1_stream_placement_export_pdf(request):
    if not can_view_broadsheets_and_reports(request.user):
        return redirect("academics_home")

    school, placement_data, extra = _resolve_ss1_placement_context(request)
    pdf_bytes = build_ss1_placement_pdf(
        school=school,
        placement_data=placement_data,
        filters_summary=extra["filters_summary"],
    )
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = 'attachment; filename="TAMS_SS1_Stream_Placement.pdf"'
    return response