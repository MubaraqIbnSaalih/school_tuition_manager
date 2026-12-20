from base64 import b64encode

from django import template
from django.utils.html import format_html

from core.academic_services import can_view_student_report, can_view_broadsheets_and_reports
from core.models import StaffProfile
from core.views import _get_request_school
from core.workspace_guards import get_effective_role
from student_photos.models import Portrait, PhotoPolicy

register = template.Library()


@register.simple_tag(takes_context=True)
def tams_portrait(context, student, purpose, term=None):
    request = context.get("request")
    if not request or not request.user.is_authenticated or not student or not student.class_level_id:
        return ""
    school = _get_request_school(request)
    if not school or student.class_level.school_id != school.pk:
        return ""
    role = get_effective_role(request.user)
    if purpose in ("registry", "profile"):
        if role not in (StaffProfile.ROLE_OWNER, StaffProfile.ROLE_REGISTRAR):
            return ""
    elif purpose == "report":
        if not school.enable_academics_module or not term or term.session.school_id != school.pk:
            return ""
        if not can_view_student_report(request.user, school, student, term):
            return ""
    elif purpose == "transcript":
        if not school.enable_academics_module or not can_view_broadsheets_and_reports(request.user):
            return ""
    else:
        return ""
    photo = Portrait.objects.filter(student=student, school=school, school__photopolicy__enabled=True).values_list("jpeg", flat=True).first()
    if not photo:
        return ""
    # Inline only in the authorised response. No public media path or bearer link.
    width = {"registry": 150, "profile": 78, "report": 54, "transcript": 60}[purpose]
    return format_html('<img src="data:image/jpeg;base64,{}" class="tams-id-photo" alt="Student portrait" width="{}" height="{}" style="border:1px solid #cbd5e1;border-radius:5px;object-fit:cover;flex:none">', b64encode(photo).decode("ascii"), width, width * 4 // 3)
