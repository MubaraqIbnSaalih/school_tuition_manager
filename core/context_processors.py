from .academic_services import (
    can_override_academics,
    can_view_broadsheets_and_reports,
    get_academic_role,
    get_user_academic_scope,
)
from .models import School, StaffProfile
from .services import (
    get_current_term,
    get_ordered_terms,
    get_user_role,
    user_can_manage_finance,
    user_can_manage_student_status,
)

VALID_WORKSPACES = ("registry", "bursary", "academics")


def _default_role_workspace(role: str) -> str:
    if role == StaffProfile.ROLE_BURSAR:
        return "bursary"
    if role == StaffProfile.ROLE_REGISTRAR:
        return "registry"
    if role in (
        StaffProfile.ROLE_TEACHER,
        StaffProfile.ROLE_HEAD_TEACHER,
        StaffProfile.ROLE_VIEWER,
    ):
        return "academics"
    return "bursary"


def _resolve_active_workspace(path: str) -> str:
    p = (path or "").lower()

    if p.startswith("/academics/staff-hub"):
        return "registry"
    if p.startswith("/academics"):
        return "academics"

    registry_prefixes = (
        "/registry",
        "/registration",
        "/admissions",
        "/sessions",
        "/terms",
        "/teachers",
    )
    if any(p.startswith(prefix) for prefix in registry_prefixes):
        return "registry"

    bursar_prefixes = (
        "/bursary",
        "/bursar",
        "/finance",
        "/payments",
        "/payment",
        "/record-payment",
        "/debtors",
        "/reports",
        "/fees",
        "/fee",
        "/student-fees",
        "/inventory",
        "/invoices",
        "/paystack",
        "/parent",
        "/portal",
        "/settings",
    )
    if any(p.startswith(prefix) for prefix in bursar_prefixes):
        return "bursary"

    # Shared routes such as /classes/<id>/ or /students/<id>/ return "" so the
    # active desk in session is preserved instead of being overwritten.
    return ""


def _school_branding_context(school: School | None) -> dict:
    primary = (getattr(school, "primary_color", "") or "#1F5E34").strip()
    secondary = (getattr(school, "secondary_color", "") or "#E06016").strip()
    is_mb_demo = bool(school and "matrix bolt" in (school.name or "").lower())
    crest_url = school.crest_url if school else ""
    return {
        "active_school": school,
        "ws_school": school,
        "school_primary_color": primary,
        "school_secondary_color": secondary,
        "school_crest_url": crest_url,
        "ws_is_matrix_bolt": is_mb_demo,
    }


def workspace_context(request):
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        public_school = School.objects.first()
        return _school_branding_context(public_school)

    profile = getattr(user, "staff_profile", None) or getattr(user, "staffprofile", None)
    school = profile.school if (profile and profile.school) else None
    if user.is_superuser and not school:
        selected_id = getattr(request, "session", {}).get("active_school_id")
        school = School.objects.filter(id=selected_id).first() if selected_id else None
    academic_role = get_academic_role(user)
    effective_role = (
        StaffProfile.ROLE_OWNER
        if user.is_superuser
        else ((getattr(profile, "role", "") or "").strip())
    )

    ordered_terms = get_ordered_terms(school=school)
    current_term = get_current_term(school=school, ordered=ordered_terms)

    bursary_enabled = bool(getattr(school, "enable_bursary_module", True)) if school else True
    academics_enabled = bool(getattr(school, "enable_academics_module", True)) if school else True

    is_owner = bool(user.is_superuser or effective_role == StaffProfile.ROLE_OWNER)

    can_bursary = bursary_enabled and (
        is_owner or effective_role == StaffProfile.ROLE_BURSAR
    )
    can_registry = (
        is_owner or effective_role == StaffProfile.ROLE_REGISTRAR
    )
    can_academics = academics_enabled and (
        is_owner
        or effective_role
        in (
            StaffProfile.ROLE_HEAD_TEACHER,
            StaffProfile.ROLE_TEACHER,
            StaffProfile.ROLE_VIEWER,
            StaffProfile.ROLE_REGISTRAR,
        )
    )

    allowed_workspaces = []
    if can_registry:
        allowed_workspaces.append("registry")
    if can_bursary:
        allowed_workspaces.append("bursary")
    if can_academics:
        allowed_workspaces.append("academics")

    session = getattr(request, "session", None)
    desk_param = (request.GET.get("desk") or "").strip().lower()
    path_ws = _resolve_active_workspace(getattr(request, "path", ""))

    if desk_param in allowed_workspaces:
        active_workspace = desk_param
    elif path_ws in allowed_workspaces:
        active_workspace = path_ws
    else:
        session_ws = session.get("active_workspace") if session is not None else None
        if session_ws in allowed_workspaces:
            active_workspace = session_ws
        else:
            active_workspace = _default_role_workspace(effective_role)

    if allowed_workspaces and active_workspace not in allowed_workspaces:
        active_workspace = allowed_workspaces[0]

    if session is not None and active_workspace in VALID_WORKSPACES:
        if session.get("active_workspace") != active_workspace:
            session["active_workspace"] = active_workspace

    can_switch_workspace = is_owner

    scope_term = next(
        (t for t in ordered_terms if str(t.id) == str(request.GET.get("term"))),
        current_term,
    )
    academic_scope = get_user_academic_scope(user, school, term=scope_term) if can_academics else {}

    context = {
        "ws_is_academic_admin": academic_scope.get("is_academic_admin", False),
        "ws_is_class_teacher": academic_scope.get("is_class_teacher", False),
        "ws_is_subject_teacher": academic_scope.get("is_subject_teacher", False),
        "ws_is_school_viewer": academic_scope.get("is_school_viewer", False),
        "ws_role": effective_role,
        "ws_academic_role": academic_role,
        "ws_active_desk": active_workspace,
        "ws_can_bursary": can_bursary,
        "ws_can_registry": can_registry,
        "ws_can_academics": can_academics,
        "ws_can_manage_finance": can_bursary and user_can_manage_finance(user),
        "ws_can_manage_registration": can_registry and user_can_manage_student_status(user),
        "ws_can_override_academics": can_override_academics(user),
        "ws_can_view_reports": can_view_broadsheets_and_reports(user),
        "ws_ordered_terms": ordered_terms,
        "ws_current_term": current_term,
        "staff_role": effective_role,
        "allowed_workspaces": allowed_workspaces,
        "active_workspace": active_workspace,
        "can_switch_workspace": can_switch_workspace,
    }
    context.update(_school_branding_context(school))
    return context