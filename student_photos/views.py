from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from core.models import ClassLevel, Student, StaffProfile
from core.views import _get_request_school
from core.workspace_guards import get_effective_role, require_registry_access
from .images import portrait_bytes
from .models import PhotoPolicy, Portrait


def page(level, student=None):
    query = {"class": level.pk}
    if student:
        query["student"] = student.pk
    return reverse("student_photography") + "?" + urlencode(query)


def identifier(raw):
    if not raw or not raw.isascii() or not raw.isdecimal() or len(raw) > 18:
        raise Http404
    return int(raw)


def roster(level):
    return Student.objects.filter(class_level=level, status=Student.STATUS_ACTIVE).select_related(
        "class_level"
    ).order_by("first_name", "last_name", "admission_number")


def following(rows, pk):
    index = next((i for i, s in enumerate(rows) if s.pk == pk), -1)
    return next((s for s in rows[index + 1:] + rows[:max(index, 0)] if not s.done), None)


@never_cache
@login_required
@require_registry_access
@require_http_methods(["GET", "POST"])
def photography(request):
    school = _get_request_school(request)
    if not school:
        raise PermissionDenied
    owner = get_effective_role(request.user) == StaffProfile.ROLE_OWNER
    post = request.method == "POST"
    data = request.POST if post else request.GET
    if post and data.get("action") in ("enable", "disable"):
        if not owner:
            raise PermissionDenied
        enabled = data["action"] == "enable"
        PhotoPolicy.objects.update_or_create(school=school, defaults={"enabled": enabled})
        messages.success(request, "Photography enabled." if enabled else "Photography disabled. Stored photos are hidden.")
        return redirect("student_photography")

    enabled = PhotoPolicy.objects.filter(school=school, enabled=True).exists()
    context = {"school": school, "owner": owner, "enabled": enabled}
    template = "student_photos/desk.html"
    if not enabled:
        if post:
            raise PermissionDenied
        return render(request, template, context)
    levels = ClassLevel.objects.filter(school=school)
    level = None
    if "class" in data or post:
        level = get_object_or_404(levels, pk=identifier(data.get("class")))
    if post:
        action = data.get("action")
        if action not in ("save", "remove"):
            raise Http404
        pk = identifier(data.get("student"))
        try:
            jpeg = portrait_bytes(request.FILES.get("photo")) if action == "save" else None
        except ValidationError as e:
            messages.error(request, e.messages[0])
            return redirect(page(level, get_object_or_404(roster(level), pk=pk)))
        with transaction.atomic():
            if not PhotoPolicy.objects.select_for_update().filter(school=school, enabled=True).exists():
                raise PermissionDenied
            student = get_object_or_404(roster(level).select_for_update(), pk=pk)
            old = Portrait.objects.defer("jpeg").filter(student=student).first()
            if old and old.school_id != school.pk:
                raise PermissionDenied
            version = old.updated_at.isoformat() if old else ""
            if data.get("version") != version:
                messages.error(request, "The photo changed while this page was open. Review the current photo first.")
                return redirect(page(level, student))
            if action == "remove":
                if old:
                    old.delete()
                messages.success(request, "Photograph removed.")
                return redirect(page(level, student))
            Portrait.objects.update_or_create(student=student, defaults={
                "school": school, "updated_by": request.user, "jpeg": jpeg,
            })
        messages.success(request, f"Photo saved for {student.first_name} {student.last_name}.")
        rows = list(roster(level))
        done = set(Portrait.objects.filter(school=school, student__class_level=level).values_list("student_id", flat=True))
        for s in rows:
            s.done = s.pk in done
        return redirect(page(level, following(rows, pk)))

    active = Q(students__status=Student.STATUS_ACTIVE)
    groups = list(levels.annotate(
        size=Count("students", filter=active),
        count_done=Count("students", filter=active & Q(students__portrait__school=school))
    ).order_by("name"))
    for item in groups:
        item.left = item.size - item.count_done
    total = sum(item.size for item in groups)
    done = sum(item.count_done for item in groups)
    context.update(groups=groups, total=total, done=done, left=total-done)
    if level:
        rows = list(roster(level))
        versions = dict(Portrait.objects.filter(school=school, student__class_level=level).values_list("student_id", "updated_at"))
        for s in rows:
            s.done = s.pk in versions
        if data.get("student"):
            pk = identifier(data["student"])
            current = next((s for s in rows if s.pk == pk), None)
            if not current:
                raise Http404
        else:
            current = next((s for s in rows if not s.done), None)
        count = sum(s.done for s in rows)
        context.update(level=level, rows=rows, current=current, captured=count, remaining=len(rows)-count)
        if current:
            context["skip"] = following(rows, current.pk)
            context["version"] = versions[current.pk].isoformat() if current.done else ""
    return render(request, template, context)
