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
    return profile.role if profile else StaffProfile.ROLE_BURSAR


def require_bursary_access(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        school = School.objects.first()
        role = get_effective_role(request.user)

        if school and not school.enable_bursary_module:
            messages.warning(request, "BursarDesk (Fee & Ledger Module) is not enabled for this school.")
            if school.enable_academics_module and request.user.is_authenticated:
                _set_workspace(request, "academics")
                return redirect("academics_home")
            if role == StaffProfile.ROLE_REGISTRAR:
                _set_workspace(request, "registry")
            return redirect("desk_home")

        if role in (StaffProfile.ROLE_TEACHER, StaffProfile.ROLE_HEAD_TEACHER):
            _set_workspace(request, "academics")
            messages.info(request, "Your role uses ResultDesk (Academic & Reporting Module).")
            return redirect("academics_home")

        if role == StaffProfile.ROLE_REGISTRAR:
            _set_workspace(request, "registry")
            messages.info(request, "Your role uses RegistryDesk.")
            return redirect("desk_home")

        _set_workspace(request, "bursary")
        return view_func(request, *args, **kwargs)

    return _wrapped


def require_registry_access(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        role = get_effective_role(request.user)
        if role in (StaffProfile.ROLE_TEACHER, StaffProfile.ROLE_BURSAR):
            if role == StaffProfile.ROLE_BURSAR:
                _set_workspace(request, "bursary")
            elif role == StaffProfile.ROLE_TEACHER:
                _set_workspace(request, "academics")
            messages.info(request, "You do not have access to RegistryDesk settings.")
            return redirect("desk_home")

        _set_workspace(request, "registry")
        return view_func(request, *args, **kwargs)

    return _wrapped


def require_academics_access(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        school = School.objects.first()
        role = get_effective_role(request.user)

        if school and not school.enable_academics_module:
            messages.warning(request, "ResultDesk (Academic & Reporting Module) is not enabled for this school.")
            if role == StaffProfile.ROLE_BURSAR:
                _set_workspace(request, "bursary")
            elif role == StaffProfile.ROLE_REGISTRAR:
                _set_workspace(request, "registry")
            return redirect("desk_home")

        if role == StaffProfile.ROLE_BURSAR:
            _set_workspace(request, "bursary")
            messages.info(request, "Your role uses BursarDesk (Fee & Ledger Module).")
            return redirect("dashboard")

        if role == StaffProfile.ROLE_REGISTRAR:
            _set_workspace(request, "registry")
            messages.info(request, "Your role uses RegistryDesk.")
            return redirect("desk_home")

        _set_workspace(request, "academics")
        return view_func(request, *args, **kwargs)

    return _wrapped