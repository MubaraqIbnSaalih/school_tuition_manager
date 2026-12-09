from .academic_services import (
    can_override_academics,
    can_view_broadsheets_and_reports,
    get_academic_role,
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


def _resolve_active_workspace(path: str, role: str) -> str:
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
    )
    if any(p.startswith(prefix) for prefix in registry_prefixes):
        return "registry"

    bursar_prefixes = (
        "/bursary",
        "/bursar",
        "/finance",
        "/payments",
        "/payment",
        "/debtors",
        "/reports",
        "/fees",
        "/fee",
        "/inventory",
        "/invoices",
        "/paystack",
        "/parent",
        "/portal",
        "/settings",
    )
    if any(p.startswith(prefix) for prefix in bursar_prefixes):
        return "bursary"

    if role == StaffProfile.ROLE_BURSAR:
        return "bursary"
    if role == StaffProfile.ROLE_REGISTRAR:
        return "registry"
    if role in (StaffProfile.ROLE_TEACHER, StaffProfile.ROLE_HEAD_TEACHER, StaffProfile.ROLE_VIEWER):
        return "academics"
    return "bursary"


def workspace_context(request):
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {}

    profile = getattr(user, "staff_profile", None)
    school = profile.school if (profile and profile.school) else School.objects.first()
    finance_role = get_user_role(user)
    academic_role = get_academic_role(user)
    effective_role = (
        StaffProfile.ROLE_OWNER
        if user.is_superuser
        else (profile.role if profile else finance_role)
    )

    ordered_terms = get_ordered_terms(school=school)
    current_term = get_current_term(school=school)

    bursary_enabled = bool(getattr(school, "enable_bursary_module", True)) if school else True
    academics_enabled = bool(getattr(school, "enable_academics_module", True)) if school else True

    is_owner = bool(user.is_superuser or effective_role == StaffProfile.ROLE_OWNER)

    can_bursary = bursary_enabled and (
        is_owner or effective_role == StaffProfile.ROLE_BURSAR or user_can_manage_finance(user)
    )
    can_registry = (
        is_owner or effective_role == StaffProfile.ROLE_REGISTRAR or user_can_manage_student_status(user)
    )
    can_academics = academics_enabled and (
        is_owner
        or effective_role
        in (
            StaffProfile.ROLE_HEAD_TEACHER,
            StaffProfile.ROLE_TEACHER,
            StaffProfile.ROLE_VIEWER,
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
    if desk_param in VALID_WORKSPACES and session is not None:
        session["active_workspace"] = desk_param

    session_ws = session.get("active_workspace") if session is not None else None
    if session_ws in VALID_WORKSPACES:
        active_workspace = session_ws
    else:
        active_workspace = _resolve_active_workspace(getattr(request, "path", ""), effective_role)

    if allowed_workspaces and active_workspace not in allowed_workspaces:
        active_workspace = allowed_workspaces[0]

    # Strictly ONLY Owner or Superuser can see the workspace switcher
    can_switch_workspace = is_owner

    return {
        "ws_school": school,
        "ws_role": effective_role,
        "ws_academic_role": academic_role,
        "ws_active_desk": active_workspace,
        "ws_can_bursary": can_bursary,
        "ws_can_registry": can_registry,
        "ws_can_academics": can_academics,
        "ws_can_manage_finance": user_can_manage_finance(user),
        "ws_can_manage_registration": user_can_manage_student_status(user),
        "ws_can_override_academics": can_override_academics(user),
        "ws_can_view_reports": can_view_broadsheets_and_reports(user),
        "ws_ordered_terms": ordered_terms,
        "ws_current_term": current_term,
        "staff_role": effective_role,
        "allowed_workspaces": allowed_workspaces,
        "active_workspace": active_workspace,
        "can_switch_workspace": can_switch_workspace,
    }