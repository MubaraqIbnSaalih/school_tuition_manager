from functools import wraps
from django.contrib import messages
from django.shortcuts import redirect
from .models import School, StaffProfile


def _set_workspace(request, workspace: str) -> None:
    session = getattr(request, "session", None)
    if session is not None and workspace in ("bursary", "registry", "academics"):
        session["active_workspace"] = workspace


def get_effective_role(user) -> str:
    if not user or not user.is_authenticated:
        return ""
    if user.is_superuser:
        return StaffProfile.ROLE_OWNER
    profile = getattr(user, "staff_profile", None) or getattr(user, "staffprofile", None)
    return (getattr(profile, "role", "") or "").strip()


def _redirect_to_user_home(request, role: str):
    if role == StaffProfile.ROLE_REGISTRAR:
        _set_workspace(request, "registry")
        return redirect("student_list")
    if role in (StaffProfile.ROLE_TEACHER, StaffProfile.ROLE_HEAD_TEACHER, StaffProfile.ROLE_VIEWER):
        _set_workspace(request, "academics")
        return redirect("academics_home")
    if role == StaffProfile.ROLE_BURSAR:
        _set_workspace(request, "bursary")
        return redirect("dashboard")
    return redirect("desk_home")


def require_bursary_access(view_func):
    """Exclusive to Bursar, Owner, and Superuser."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        profile = getattr(request.user, "staff_profile", None) or getattr(request.user, "staffprofile", None)
        school = getattr(profile, "school", None)
        if school is None and request.user.is_superuser:
            selected_id = request.session.get("active_school_id")
            school = School.objects.filter(id=selected_id).first() if selected_id else None
        role = get_effective_role(request.user)
        is_owner = bool(request.user.is_superuser or role == StaffProfile.ROLE_OWNER)

        if school and not school.enable_bursary_module:
            messages.warning(request, "BursarDesk (Fee & Ledger Module) is not enabled for this school.")
            if is_owner:
                return redirect("desk_home")
            return _redirect_to_user_home(request, role)

        if not (is_owner or role == StaffProfile.ROLE_BURSAR):
            messages.error(request, "Access denied: BursarDesk is restricted to Bursary staff and School Owners.")
            return _redirect_to_user_home(request, role)

        _set_workspace(request, "bursary")
        return view_func(request, *args, **kwargs)

    return _wrapped


def require_registry_access(view_func):
    """Exclusive to Registrar, Owner, and Superuser."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        role = get_effective_role(request.user)
        is_owner = bool(request.user.is_superuser or role == StaffProfile.ROLE_OWNER)

        if not (is_owner or role == StaffProfile.ROLE_REGISTRAR):
            messages.error(request, "Access denied: RegistryDesk is restricted to the Registrar and School Owners.")
            return _redirect_to_user_home(request, role)

        _set_workspace(request, "registry")
        return view_func(request, *args, **kwargs)

    return _wrapped


def require_academics_access(view_func):
    """Exclusive to Academic staff (Teachers, Head Teacher, Viewer), Owner, and Superuser."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        role = get_effective_role(request.user)
        profile = getattr(request.user, "staff_profile", None) or getattr(request.user, "staffprofile", None)
        school = getattr(profile, "school", None)
        if school is None and request.user.is_superuser:
            selected_id = request.session.get("active_school_id")
            school = School.objects.filter(id=selected_id).first() if selected_id else None
        is_owner = bool(request.user.is_superuser or role == StaffProfile.ROLE_OWNER)

        if school and not school.enable_academics_module:
            messages.warning(request, "Academic Desk is not enabled for this school.")
            if is_owner:
                return redirect("desk_home")
            return _redirect_to_user_home(request, role)

        allowed_academic_roles = {
            StaffProfile.ROLE_TEACHER,
            StaffProfile.ROLE_HEAD_TEACHER,
            StaffProfile.ROLE_VIEWER,
            StaffProfile.ROLE_REGISTRAR,
        }
        if not (is_owner or role in allowed_academic_roles):
            messages.error(request, "Access denied: Academic Desk is restricted to Academic staff and School Owners.")
            return _redirect_to_user_home(request, role)

        _set_workspace(request, "academics")
        return view_func(request, *args, **kwargs)

    return _wrapped