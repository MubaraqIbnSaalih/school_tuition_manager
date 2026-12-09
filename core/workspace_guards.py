from functools import wraps
from django.contrib import messages
from django.shortcuts import redirect
from .models import School, StaffProfile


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
        if school and not school.enable_bursary_module:
            messages.warning(request, "BursarDesk (Fee & Ledger Module) is not enabled for this school.")
            if school.enable_academics_module and request.user.is_authenticated:
                return redirect("academics_home")
            return redirect("desk_home")

        role = get_effective_role(request.user)
        if role in (StaffProfile.ROLE_TEACHER, StaffProfile.ROLE_HEAD_TEACHER):
            messages.info(request, "Your role uses ResultDesk (Academic & Reporting Module).")
            return redirect("academics_home")

        request.session["active_workspace"] = "bursary"
        return view_func(request, *args, **kwargs)

    return _wrapped


def require_registry_access(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        role = get_effective_role(request.user)
        if role in (StaffProfile.ROLE_TEACHER, StaffProfile.ROLE_BURSAR):
            messages.info(request, "You do not have access to RegistryDesk settings.")
            return redirect("desk_home")

        request.session["active_workspace"] = "registry"
        return view_func(request, *args, **kwargs)

    return _wrapped


def require_academics_access(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        school = School.objects.first()
        if school and not school.enable_academics_module:
            messages.warning(request, "ResultDesk (Academic & Reporting Module) is not enabled for this school.")
            return redirect("desk_home")

        role = get_effective_role(request.user)
        if role == StaffProfile.ROLE_BURSAR:
            messages.info(request, "Your role uses BursarDesk (Fee & Ledger Module).")
            return redirect("dashboard")

        request.session["active_workspace"] = "academics"
        return view_func(request, *args, **kwargs)

    return _wrapped