import hashlib
import hmac
import secrets
import json
import re
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q, Prefetch, Sum
from django.core.paginator import Paginator
from django.http import HttpResponse, HttpResponseBadRequest, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.cache import never_cache
from django.views.decorators.gzip import gzip_page
from django.views.decorators.http import require_GET, require_POST

from .excel_exports import (
    build_class_report_workbook,
    build_debtors_workbook,
    build_payments_workbook,
)
from .forms import (
    AcademicSessionForm,
    AssignFeeForm,
    BankAccountForm,
    ClassLevelForm,
    FeeCategoryForm,
    FeeStructureForm,
    InventoryItemForm,
    SchoolForm,
    StudentForm,
    TermForm,
)
from .models import (
    AcademicSession,
    BankAccount,
    ClassLevel,
    ClassSubject,
    ClassTeacherAssignment,
    FeeCategory,
    FeeStructure,
    Guardian,
    InventoryIssue,
    InventoryItem,
    Payment,
    PaymentAllocation,
    PaymentAccessPIN,
    PaymentAccessPINLog,
    School,
    StaffProfile,
    Student,
    StudentFee,
    StudentSubject,
    Subject,
    SubjectTeacherAssignment,
    Term,
    TermEnrollment,
)
from .services import (
    ZERO,
    PaystackServiceError,
    auto_rollover_for_new_term,
    banks_with_inflows,
    get_category_breakdown,
    with_active_payments,
    report_fees,
    get_current_term,
    get_debtors_grouped_by_class,
    get_ordered_terms,
    get_payment_allocated_total,
    get_payment_unallocated_amount,
    get_paystack_inflows,
    get_previous_term,
    get_scoped_class_student_details,
    get_student_fee_balance,
    get_student_fee_paid_total,
    get_student_portal_fee_items,
    get_term_session_breakdown,
    initialize_paystack_transaction,
    issue_inventory_to_student,
    kobo_to_naira,
    preview_new_term_registration,
    process_paystack_charge_success,
    resolve_scope_terms,
    rollover_term_balances,
    sync_student_latest_snapshot,
    user_can_manage_finance,
    user_can_manage_student_status,
    user_can_void_payments,
    verify_paystack_transaction,
    void_payment,
)
from .workspace_guards import require_registry_access, require_bursary_access


def _get_request_school(request):
    profile = getattr(request.user, "staff_profile", None) or getattr(request.user, "staffprofile", None)
    school = getattr(profile, "school", None)
    if school:
        return school
    # Only platform superusers may explicitly switch schools. Ordinary staff
    # must always remain bound to the school assigned to their profile.
    if getattr(request.user, "is_superuser", False):
        selected_id = getattr(request, "session", {}).get("active_school_id") if hasattr(request, "session") else None
        if selected_id:
            return School.objects.filter(id=selected_id).first()
    return None


def _payment_pin_cipher():
    """Fernet key derived from Django SECRET_KEY; no extra secret stored in source."""
    from cryptography.fernet import Fernet
    import base64
    configured_key = getattr(settings, "PAYMENT_PIN_ENCRYPTION_KEY", "") or __import__("os").environ.get("PAYMENT_PIN_ENCRYPTION_KEY", "")
    key = configured_key.encode("ascii") if configured_key else base64.urlsafe_b64encode(hashlib.sha256(settings.SECRET_KEY.encode("utf-8")).digest())
    return Fernet(key)


def _new_payment_pin():
    return f"{secrets.randbelow(100_000_000):08d}"


@login_required
@never_cache
@require_registry_access
@require_POST
def payment_access_pin_action(request):
    action = request.POST.get("action")
    school = getattr(getattr(request.user, "staff_profile", None), "school", None)
    if school is None and request.user.is_superuser:
        school = _get_request_school(request)
    if not school:
        return HttpResponseForbidden("No school is assigned to this account.")
    if action not in {"generate", "reset", "reveal"}:
        return HttpResponseBadRequest("Unsupported Payment Access PIN action.")
    student_id = request.POST.get("student_id", "")
    student = get_object_or_404(
        Student.objects.select_related("class_level__school", "guardian__school"),
        Q(class_level__school=school) | Q(guardian__school=school), id=student_id,
    )
    if action == "reveal":
        credential = get_object_or_404(PaymentAccessPIN, student=student)
        if not credential.encrypted_pin:
            messages.error(request, "No Payment Access PIN exists for this student yet.")
        else:
            try:
                pin = _payment_pin_cipher().decrypt(credential.encrypted_pin.encode()).decode()
            except Exception:
                messages.error(request, "This PIN cannot be decrypted. Reset it to issue a replacement.")
            else:
                credential.last_revealed_at = timezone.now()
                credential.save(update_fields=["last_revealed_at", "updated_at"])
                PaymentAccessPINLog.objects.create(student=student, action=PaymentAccessPINLog.ACTION_REVEALED, performed_by=request.user)
                request.session[f"revealed_payment_pin_{student.id}"] = pin
    else:
        with transaction.atomic():
            credential, _ = PaymentAccessPIN.objects.select_for_update().get_or_create(
                student=student,
                defaults={"encrypted_pin": "", "generated_by": request.user},
            )
            if action == "generate" and credential.encrypted_pin:
                messages.info(request, "This student already has a Payment Access PIN. View or reset it instead.")
                return redirect("payment_access_pins")
            pin = _new_payment_pin()
            credential.encrypted_pin = _payment_pin_cipher().encrypt(pin.encode()).decode()
            credential.generated_by = request.user
            credential.save(update_fields=["encrypted_pin", "generated_by", "updated_at"])
            PaymentAccessPINLog.objects.create(
                student=student,
                action=PaymentAccessPINLog.ACTION_RESET if action == "reset" else PaymentAccessPINLog.ACTION_GENERATED,
                performed_by=request.user,
            )
        request.session[f"revealed_payment_pin_{student.id}"] = pin
        messages.success(request, f"Payment Access PIN {'generated' if action == 'generate' else 'reset'} for {student}.")
    return redirect("payment_access_pins")


@login_required
@never_cache
@require_registry_access
def payment_access_pins(request):
    school = getattr(getattr(request.user, "staff_profile", None), "school", None)
    if school is None and request.user.is_superuser:
        school = _get_request_school(request)
    if not school:
        messages.error(request, "No school is assigned to this account.")
        return redirect("desk_home")
    students = Student.objects.filter(Q(class_level__school=school) | Q(guardian__school=school)).select_related("class_level__school", "guardian", "payment_access_pin").distinct().order_by("class_level__name", "first_name", "last_name")
    class_id = request.GET.get("class", "")
    query = (request.GET.get("q") or "").strip()
    if class_id.isdigit():
        students = students.filter(class_level_id=int(class_id))
    if query:
        students = students.filter(Q(first_name__icontains=query) | Q(middle_name__icontains=query) | Q(last_name__icontains=query) | Q(admission_number__icontains=query))
    rows = []
    for student in students:
        credential = getattr(student, "payment_access_pin", None)
        rows.append({"student": student, "credential": credential, "revealed_pin": request.session.pop(f"revealed_payment_pin_{student.id}", None)})
    if request.method == "POST" and request.POST.get("action") == "bulk_generate":
        with transaction.atomic():
            for row in rows:
                if not row["credential"] or not row["credential"].encrypted_pin:
                    pin = _new_payment_pin()
                    credential, _ = PaymentAccessPIN.objects.update_or_create(student=row["student"], defaults={"encrypted_pin": _payment_pin_cipher().encrypt(pin.encode()).decode(), "generated_by": request.user})
                    PaymentAccessPINLog.objects.create(student=row["student"], action=PaymentAccessPINLog.ACTION_GENERATED, performed_by=request.user)
        messages.success(request, "Missing Payment Access PINs have been generated. Use Print Access Slips to prepare the selected class or student slips for distribution.")
        return redirect(request.get_full_path())
    response = render(request, "payment_access_pins.html", {"rows": rows, "classes": ClassLevel.objects.filter(school=school), "selected_class": class_id, "query": query, "school": school})
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
@never_cache
@require_registry_access
def payment_access_slips(request):
    school = getattr(getattr(request.user, "staff_profile", None), "school", None)
    if school is None and request.user.is_superuser:
        school = _get_request_school(request)
    if not school:
        return HttpResponseForbidden("No school is assigned to this account.")
    qs = Student.objects.filter(Q(class_level__school=school) | Q(guardian__school=school)).select_related("class_level__school", "guardian", "payment_access_pin").distinct()
    class_id = request.GET.get("class", "")
    if class_id.isdigit():
        qs = qs.filter(class_level_id=int(class_id))
    query = (request.GET.get("q") or "").strip()
    if query:
        qs = qs.filter(Q(first_name__icontains=query) | Q(middle_name__icontains=query) | Q(last_name__icontains=query) | Q(admission_number__icontains=query))
    ids = [int(value) for value in request.GET.getlist("student") if value.isdigit()]
    if ids:
        qs = qs.filter(id__in=ids)
    rows = []
    cipher = _payment_pin_cipher()
    for student in qs.order_by("class_level__name", "last_name", "first_name"):
        credential = getattr(student, "payment_access_pin", None)
        if credential and credential.encrypted_pin:
            rows.append({"student": student, "pin": cipher.decrypt(credential.encrypted_pin.encode()).decode()})
            PaymentAccessPINLog.objects.create(student=student, action=PaymentAccessPINLog.ACTION_PRINTED, performed_by=request.user)
    response = render(request, "payment_access_slips.html", {"rows": rows, "school": school})
    response["Cache-Control"] = "private, no-store"
    return response


def _xlsx_response(content: bytes, filename: str) -> HttpResponse:
    response = HttpResponse(
        content,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def _parse_decimal_input(raw_value):
    if not raw_value:
        return None
    cleaned = re.sub(r"[^\d.]", "", str(raw_value))
    if not cleaned:
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _get_filtered_payments(request):
    query = (request.GET.get("q") or "").strip()
    method_filter = (request.GET.get("method") or "").strip()
    status_filter = (request.GET.get("status") or "").strip()
    bank_filter = (request.GET.get("bank") or "").strip()

    school = _get_request_school(request)
    qs = Payment.objects.none()
    if school:
        qs = (
            Payment.objects.filter(Q(student__class_level__school=school) | Q(guardian__school=school) | Q(allocations__student_fee__student__class_level__school=school))
            .select_related("student", "guardian", "bank_account", "recorded_by", "voided_by")
            .distinct().order_by("-payment_datetime", "-pk")
        )

    if query:
        qs = qs.filter(
            Q(reference_number__icontains=query)
            | Q(payer_name__icontains=query)
            | Q(guardian__name__icontains=query)
            | Q(guardian__phone_number__icontains=query)
            | Q(bank_account__bank_name__icontains=query)
            | Q(bank_account__account_number__icontains=query)
            | Q(recorded_by__username__icontains=query)
            | Q(allocations__student_fee__invoice_number__icontains=query)
            | Q(allocations__student_fee__student__first_name__icontains=query)
            | Q(allocations__student_fee__student__last_name__icontains=query)
            | Q(allocations__student_fee__student__admission_number__icontains=query)
        ).distinct()

    if method_filter:
        qs = qs.filter(payment_method=method_filter)

    if status_filter in (Payment.STATUS_ACTIVE, Payment.STATUS_VOID):
        qs = qs.filter(status=status_filter)

    if bank_filter:
        try:
            qs = qs.filter(bank_account_id=int(bank_filter))
        except ValueError:
            pass

    return qs, query, method_filter, status_filter, bank_filter


# --- Dashboard & School ---
@login_required
@require_bursary_access
@gzip_page
def dashboard(request):
    school = _get_request_school(request)
    if not school:
        return redirect("add_school")

    ordered_terms = get_ordered_terms(school=school)
    requested_term_id = (request.GET.get("term") or "").strip()

    selected_term = None
    if requested_term_id.isdigit():
        selected_term = next((t for t in ordered_terms if t.id == int(requested_term_id)), None)
    if not selected_term:
        selected_term = get_current_term(school=school, ordered=ordered_terms)

    from django.db.models import Count, Sum, F
    # One fee query and one enrolment query, irrespective of school size.
    # Use the selected term's class for historical collections.
    total_expected = total_collected = ZERO
    by_class = {}
    enrolment = {}
    counts = {}
    if selected_term:
        for student_id, class_id, status in TermEnrollment.objects.filter(
                term=selected_term, class_level__school=school
        ).order_by().values_list("student_id", "class_level_id", "status"):
            enrolment[student_id] = class_id
            if status == Student.STATUS_ACTIVE:
                counts[class_id] = counts.get(class_id, 0) + 1
        term_fees = StudentFee.objects.filter(
            term=selected_term, student__class_level__school=school,
        ).annotate(
            paid_total=Sum("allocations__amount_allocated", filter=Q(allocations__payment__status=Payment.STATUS_ACTIVE)),
            snapshot_class_id=F("student__class_level_id"),
        )
        for fee in term_fees:
            expected = fee.net_amount
            paid = fee.paid_total or ZERO
            total_expected += expected
            total_collected += paid
            key = enrolment.get(fee.student_id, fee.snapshot_class_id)
            amounts = by_class.setdefault(key, [ZERO, ZERO])
            amounts[0] += expected
            amounts[1] += paid

    total_outstanding = total_expected - total_collected
    collection_percentage = float(total_collected / total_expected * 100) if total_expected else 0.0
    classes = ClassLevel.objects.filter(school=school).annotate(
        current_count=Count("students", filter=Q(students__status=Student.STATUS_ACTIVE))
    )
    class_data = []
    for cls in classes:
        student_count = counts.get(cls.pk, 0) if enrolment else cls.current_count
        cls_expected, cls_collected = by_class.get(cls.pk, (ZERO, ZERO))
        cls_outstanding = cls_expected - cls_collected
        cls_rate = float(cls_collected / cls_expected * 100) if cls_expected > ZERO else 0.0

        class_data.append(
            {
                "class_obj": cls,
                "student_count": student_count,
                "expected": cls_expected,
                "collected": cls_collected,
                "outstanding": cls_outstanding,
                "rate": round(cls_rate, 1),
            }
        )

    context = {
        "school": school,
        "terms": ordered_terms,
        "selected_term": selected_term,
        "total_expected": total_expected,
        "total_collected": total_collected,
        "total_outstanding": total_outstanding,
        "collection_percentage": round(collection_percentage, 1),
        "class_data": class_data,
    }
    return render(request, "dashboard.html", context)


@login_required
@require_bursary_access
def add_school(request):
    if request.method == "POST":
        form = SchoolForm(request.POST, request.FILES)
        if form.is_valid():
            form.save()
            return redirect("dashboard")
    else:
        form = SchoolForm()
    return render(request, "add_school.html", {"form": form})


@login_required
@require_bursary_access
def school_list(request):
    schools = School.objects.all()
    return render(request, "school_list.html", {"schools": schools})


@login_required
@require_bursary_access
def school_detail(request, school_id):
    allowed_school = _get_request_school(request)
    school = get_object_or_404(School, id=school_id) if request.user.is_superuser else get_object_or_404(School, id=school_id, pk=getattr(allowed_school, "pk", None))
    classes = ClassLevel.objects.filter(school=school)
    return render(request, "school_detail.html", {"school": school, "classes": classes})


# --- Classes & Students ---
@login_required
@require_bursary_access
@gzip_page
def class_detail(request, class_id):
    school = _get_request_school(request)
    class_level = get_object_or_404(ClassLevel, id=class_id, school=school)
    all_classes = (
        ClassLevel.objects.filter(school=school).order_by("name")
        if school
        else ClassLevel.objects.order_by("name")
    )
    terms = get_ordered_terms(school=school)
    current_term = get_current_term(school=school)

    term_param = (request.GET.get("term_id") or request.POST.get("term_id") or "").strip()
    active_term = (
        next((t for t in terms if t.id == int(term_param)), None)
        if term_param.isdigit()
        else current_term
    ) or current_term

    if request.method == "POST":
        action = (request.POST.get("class_batch_action") or "").strip()
        selected_ids = request.POST.getlist("student_ids")

        if not selected_ids:
            messages.warning(request, "Please check at least one student in this class first.")
            return redirect("class_detail", class_id=class_level.id)

        selected_students = list(
            Student.objects.filter(id__in=selected_ids, class_level=class_level)
        )
        if not selected_students:
            messages.error(request, "No valid students selected from this class.")
            return redirect("class_detail", class_id=class_level.id)

        # 1. Confirm / Update Enrollment Status for Term (Active / Withdrawn / Graduated)
        if action == "set_status":
            if not user_can_manage_student_status(request.user):
                messages.error(request, "You do not have permission to change student enrollment status.")
                return redirect("class_detail", class_id=class_level.id)

            new_status = (request.POST.get("new_status") or "").strip()
            valid_statuses = {choice[0] for choice in Student.STATUS_CHOICES}
            if new_status not in valid_statuses:
                messages.error(request, "Invalid enrollment status selected.")
                return redirect("class_detail", class_id=class_level.id)

            bill_term_id = (request.POST.get("bill_term_id") or "").strip()
            bill_term = get_object_or_404(Term, id=int(bill_term_id), session__school=school) if bill_term_id.isdigit() else None
            target_enr_term = bill_term or active_term or current_term

            with transaction.atomic():
                invoices_created = 0
                for st in selected_students:
                    if target_enr_term:
                        TermEnrollment.objects.update_or_create(
                            student=st,
                            term=target_enr_term,
                            defaults={"class_level": class_level, "status": new_status},
                        )
                        sync_student_latest_snapshot(st)
                    else:
                        st.status = new_status
                        st.save(update_fields=["status"])

                    if new_status == Student.STATUS_ACTIVE and bill_term:
                        structures = FeeStructure.objects.filter(class_level=class_level, term=bill_term)
                        for structure in structures:
                            _, created = StudentFee.objects.get_or_create(
                                student=st,
                                term=bill_term,
                                category=structure.category,
                                defaults={"amount": structure.amount},
                            )
                            if created:
                                invoices_created += 1

            msg = f"Updated {len(selected_students)} student(s) in {class_level.name} to {new_status}."
            if invoices_created > 0:
                msg += f" Generated {invoices_created} new invoice(s) for {bill_term}."
            messages.success(request, msg)
            return redirect("class_detail", class_id=class_level.id)

        # 2. Promote / Move Checked Students to Next Class (Unchecked Repeaters Stay in Current Class)
        elif action == "promote_class":
            if not user_can_manage_student_status(request.user):
                messages.error(request, "You do not have permission to promote or move students between classes.")
                return redirect("class_detail", class_id=class_level.id)

            target_class_id = (request.POST.get("target_class_id") or "").strip()
            if not target_class_id.isdigit():
                messages.error(request, "Please select a destination class for promotion.")
                return redirect("class_detail", class_id=class_level.id)

            target_class = get_object_or_404(ClassLevel, id=int(target_class_id), school=school)
            if target_class.id == class_level.id:
                messages.warning(request, f"Selected students are already in {class_level.name}.")
                return redirect("class_detail", class_id=class_level.id)

            target_enr_term = active_term or current_term
            with transaction.atomic():
                for st in selected_students:
                    if target_enr_term:
                        TermEnrollment.objects.update_or_create(
                            student=st,
                            term=target_enr_term,
                            defaults={"class_level": target_class, "status": Student.STATUS_ACTIVE},
                        )
                        sync_student_latest_snapshot(st)
                    else:
                        st.class_level = target_class
                        st.status = Student.STATUS_ACTIVE
                        st.save(update_fields=["class_level", "status"])

            messages.success(
                request,
                f"Promoted {len(selected_students)} student(s) from {class_level.name} to {target_class.name} (set to Active). "
                f"Unchecked students remain in {class_level.name}.",
            )
            return redirect("class_detail", class_id=class_level.id)

    class_fees = StudentFee.objects.select_related("category")
    if active_term:
        class_fees = class_fees.filter(term=active_term)
    students = (
        Student.objects.filter(class_level=class_level)
        .prefetch_related(Prefetch("fees", queryset=with_active_payments(class_fees), to_attr="display_fees"))
        .order_by("first_name", "last_name")
    )

    filter_category = request.GET.get("filter_category")
    filter_status = request.GET.get("filter_status")
    filter_enrollment = request.GET.get("filter_enrollment")
    student_data = []

    class_expected = ZERO
    class_collected = ZERO

    for student in students:
        if filter_enrollment in {choice[0] for choice in Student.STATUS_CHOICES}:
            if student.status != filter_enrollment:
                continue

        scoped_fees = student.display_fees
        total_owed = sum((fee.net_amount for fee in scoped_fees), ZERO)
        total_paid = sum((fee.active_paid or ZERO for fee in scoped_fees), ZERO)
        balance = total_owed - total_paid

        if total_owed == ZERO:
            pay_status, status_color = "No Fees", "secondary"
        elif balance <= ZERO:
            pay_status, status_color = "Cleared", "success"
        elif total_paid > ZERO:
            pay_status, status_color = "Partial", "warning"
        else:
            pay_status, status_color = "Owing", "danger"

        student.total_owed = total_owed
        student.total_paid = total_paid
        student.balance = balance
        student.pay_status = pay_status
        student.status_color = status_color

        if filter_status == "owing" and balance <= ZERO:
            continue
        if filter_status == "cleared" and (balance > ZERO or total_owed == ZERO):
            continue
        if filter_category and not any(fee.category.name == filter_category for fee in scoped_fees):
            continue

        student_data.append(student)
        class_expected += total_owed
        class_collected += total_paid

    class_outstanding = class_expected - class_collected
    class_rate = float(class_collected / class_expected * 100) if class_expected > ZERO else 0.0

    categories = (
        FeeCategory.objects.filter(school=school).order_by("name")
        if school
        else FeeCategory.objects.order_by("name")
    )
    context = {
        "class_level": class_level,
        "all_classes": all_classes,
        "students": student_data,
        "categories": categories,
        "terms": terms,
        "current_term": current_term,
        "active_term": active_term,
        "status_choices": Student.STATUS_CHOICES,
        "filter_category": filter_category,
        "filter_status": filter_status,
        "filter_enrollment": filter_enrollment,
        "class_expected": class_expected,
        "class_collected": class_collected,
        "class_outstanding": class_outstanding,
        "class_rate": round(class_rate, 1),
        "can_manage_finance": user_can_manage_finance(request.user),
        "can_manage_student_status": user_can_manage_student_status(request.user),
    }
    return render(request, "class_detail.html", context)


@login_required
@require_bursary_access
def export_class_students(request, class_id):
    school = _get_request_school(request)
    class_level = get_object_or_404(ClassLevel, id=class_id, school=school)
    students = Student.objects.filter(class_level=class_level).prefetch_related(
        Prefetch("fees", queryset=with_active_payments(StudentFee.objects.select_related("category")))
    )

    filter_category = request.GET.get("filter_category")
    filter_status = request.GET.get("filter_status")

    filtered_students = []
    total_expected = ZERO
    total_collected = ZERO

    for student in students:
        fees = list(student.fees.all())
        total_owed = sum((fee.net_amount for fee in fees), ZERO)
        total_paid = sum((fee.active_paid or ZERO for fee in fees), ZERO)
        balance = total_owed - total_paid

        if total_owed == ZERO:
            status, status_color = "No Fees", "secondary"
        elif balance <= ZERO:
            status, status_color = "Cleared", "success"
        elif total_paid > ZERO:
            status, status_color = "Partial", "warning"
        else:
            status, status_color = "Owing", "danger"

        student.total_owed = total_owed
        student.total_paid = total_paid
        student.balance = balance
        student.status = status
        student.status_color = status_color

        if filter_status == "owing" and balance <= ZERO:
            continue
        if filter_status == "cleared" and (balance > ZERO or total_owed == ZERO):
            continue
        if filter_category and not any(fee.category.name == filter_category for fee in fees):
            continue

        filtered_students.append(student)
        total_expected += total_owed
        total_collected += total_paid

    collection_rate = (
        float(total_collected / total_expected * 100) if total_expected > ZERO else 0.0
    )
    filters_desc = (
        f"Category: {filter_category or 'All'} | Status: {filter_status.title() if filter_status else 'All'}"
    )

    try:
        xlsx_bytes = build_class_report_workbook(
            school=school,
            class_level=class_level,
            students=filtered_students,
            expected=total_expected,
            collected=total_collected,
            outstanding=total_expected - total_collected,
            rate=collection_rate,
            filters_summary=filters_desc,
        )
        return _xlsx_response(xlsx_bytes, f"{class_level.name}_financial_report.xlsx")
    except ImportError:
        messages.error(request, "Install 'openpyxl' to export formatted Excel (.xlsx) files.")
        return redirect("class_detail", class_id=class_level.id)


@login_required
@require_registry_access
def register_student_start(request):
    school = _get_request_school(request)
    classes = ClassLevel.objects.filter(school=school) if school else ClassLevel.objects.none()
    return render(request, "register_student_start.html", {"classes": classes})


def _build_registration_curriculum_map(school: School | None) -> dict:
    class_qs = ClassLevel.objects.filter(school=school) if school else ClassLevel.objects.all()
    cs_qs = ClassSubject.objects.select_related("subject", "term").order_by("subject__name")
    if school:
        cs_qs = cs_qs.filter(school=school)

    curriculum_map = {str(c.id): {"all": [], "by_term": {}} for c in class_qs}
    for cs in cs_qs:
        c_key = str(cs.class_level_id)
        if c_key not in curriculum_map:
            continue
        item = {
            "id": cs.subject_id,
            "name": cs.subject.name,
            "code": cs.subject.code or "",
            "is_compulsory": bool(cs.is_compulsory),
        }
        if cs.term_id is None:
            curriculum_map[c_key]["all"].append(item)
        else:
            t_key = str(cs.term_id)
            curriculum_map[c_key]["by_term"].setdefault(t_key, []).append(item)
    return curriculum_map


@login_required
@require_registry_access
def register_student(request, class_id=None):
    preset_class = None
    if class_id:
        preset_class = get_object_or_404(ClassLevel, id=class_id, school=_get_request_school(request))

    school = getattr(preset_class, "school", None) or _get_request_school(request)
    curriculum_map = _build_registration_curriculum_map(school)
    all_school_subjects = (
        Subject.objects.filter(school=school, is_active=True).order_by("name")
        if school
        else Subject.objects.filter(is_active=True).order_by("name")
    )

    if request.method == "POST":
        form = StudentForm(request.POST, preset_class=preset_class, school=school)
        selected_subject_ids = {
            int(sid) for sid in request.POST.getlist("selected_subject_ids") if sid.isdigit()
        }
        if form.is_valid():
            with transaction.atomic():
                student = form.save(commit=False)
                effective_school = (
                    student.class_level.school
                    if student.class_level
                    else school
                )
                guardian_name = (form.cleaned_data.get("guardian_name") or "").strip()
                guardian_phone = (form.cleaned_data.get("guardian_phone") or "").strip()
                guardian_email = (form.cleaned_data.get("guardian_email") or "").strip()
                # Parent/guardian contact details are optional information attached
                # to this student; they are not a separate registration requirement.
                if guardian_name or guardian_phone or guardian_email:
                    student.guardian = Guardian.objects.create(
                        name=guardian_name or "Parent/Guardian",
                        phone_number=guardian_phone,
                        email=guardian_email or None,
                        school=effective_school,
                    )

                gender_val = (request.POST.get("gender") or "").strip()
                if gender_val in ("M", "F"):
                    student.gender = gender_val

                student.save()

                term = form.cleaned_data.get("term")
                enrollment_term = term or get_current_term(school=effective_school)
                if enrollment_term and student.class_level:
                    TermEnrollment.objects.update_or_create(
                        student=student,
                        term=enrollment_term,
                        defaults={
                            "class_level": student.class_level,
                            "status": student.status,
                        },
                    )
                    sync_student_latest_snapshot(student)

                if selected_subject_ids:
                    valid_subjects = Subject.objects.filter(id__in=selected_subject_ids)
                    if effective_school:
                        valid_subjects = valid_subjects.filter(school=effective_school)
                    for subj in valid_subjects:
                        StudentSubject.objects.update_or_create(
                            student=student,
                            subject=subj,
                            term=enrollment_term,
                            defaults={
                                "is_active": True,
                                "assigned_by": request.user,
                            },
                        )

                selected_fees = form.cleaned_data.get("selected_fees")
                if term and selected_fees:
                    for category in selected_fees:
                        structure = FeeStructure.objects.filter(
                            class_level=student.class_level, term=term, category=category
                        ).first()
                        fee_amount = structure.amount if structure else ZERO
                        StudentFee.objects.get_or_create(
                            student=student,
                            term=term,
                            category=category,
                            defaults={"amount": fee_amount},
                        )

            subj_msg = (
                f" with {len(selected_subject_ids)} subject(s)"
                if selected_subject_ids
                else ""
            )
            messages.success(request, f"Student registered successfully{subj_msg}!")
            return redirect("student_detail", student_id=student.id)
    else:
        initial_data = {}
        current_term = get_current_term(school=school)
        if current_term:
            initial_data["term"] = current_term
        form = StudentForm(preset_class=preset_class, school=school, initial=initial_data)
        selected_subject_ids = set()

    return render(
        request,
        "add_student.html",
        {
            "form": form,
            "curriculum_json": json.dumps(curriculum_map),
            "all_school_subjects": all_school_subjects,
            "posted_subject_ids_json": json.dumps(sorted(selected_subject_ids)),
        },
    )


@login_required
@require_registry_access
@gzip_page
def student_list(request):
    school = _get_request_school(request)
    terms = get_ordered_terms(school=school)
    classes = (
        ClassLevel.objects.filter(school=school).order_by("name")
        if school
        else ClassLevel.objects.order_by("name")
    )
    current_term = get_current_term(school=school)
    can_manage_status = user_can_manage_student_status(request.user)

    term_param = (request.GET.get("term_id") or request.POST.get("term_id") or "").strip()
    selected_term = None
    if term_param.isdigit():
        selected_term = next((t for t in terms if t.id == int(term_param)), None)
    if not selected_term:
        selected_term = current_term

    if selected_term and selected_term == current_term and not TermEnrollment.objects.filter(term__session__school=school).exists():
        existing_students = Student.objects.filter(class_level__school=school).select_related("class_level")
        for st in existing_students:
            if st.class_level:
                TermEnrollment.objects.get_or_create(
                    student=st,
                    term=selected_term,
                    defaults={"class_level": st.class_level, "status": st.status},
                )

    prev_term = get_previous_term(selected_term, school=school) if selected_term else None
    is_term_registration_done = (
        TermEnrollment.objects.filter(term=selected_term).exists()
        if selected_term
        else False
    )
    has_previous_roster_to_import = bool(
        prev_term and TermEnrollment.objects.filter(term=prev_term, status=Student.STATUS_ACTIVE).exists()
    )

    if request.method == "POST":
        action = (request.POST.get("roster_action") or "").strip()

        if action == "single_status":
            if not can_manage_status:
                messages.error(request, "You do not have permission to change student enrollment status.")
                return redirect(request.get_full_path())

            enr_id = (request.POST.get("enrollment_id") or "").strip()
            new_status = (request.POST.get("new_status") or "").strip()
            valid_statuses = {Student.STATUS_ACTIVE, Student.STATUS_WITHDRAWN}

            if enr_id.isdigit() and new_status in valid_statuses:
                enr = get_object_or_404(TermEnrollment, id=int(enr_id), term=selected_term)
                enr.status = new_status
                enr.save(update_fields=["status"])
                sync_student_latest_snapshot(enr.student)
                messages.success(
                    request,
                    f"Updated {enr.student.first_name} {enr.student.last_name} "
                    f"({enr.student.admission_number}) in {selected_term} to {enr.get_status_display()}.",
                )
            else:
                messages.error(request, "Invalid student or status selected.")
            return redirect(request.get_full_path())

        selected_enr_ids = request.POST.getlist("enrollment_ids")
        if not selected_enr_ids:
            messages.warning(request, "Please check at least one student first.")
            return redirect(request.get_full_path())

        selected_enrollments = list(
            TermEnrollment.objects.filter(id__in=selected_enr_ids, term=selected_term).select_related(
                "student", "class_level"
            )
        )
        if not selected_enrollments:
            messages.error(request, "No valid students selected for this term.")
            return redirect(request.get_full_path())

        if action == "set_status":
            if not can_manage_status:
                messages.error(request, "You do not have permission to change student enrollment status.")
                return redirect(request.get_full_path())

            new_status = (request.POST.get("new_status") or "").strip()
            valid_statuses = {Student.STATUS_ACTIVE, Student.STATUS_WITHDRAWN}
            if new_status not in valid_statuses:
                messages.error(request, "Invalid enrollment status selected.")
                return redirect(request.get_full_path())

            bill_now = request.POST.get("bill_selected_term") == "1"

            with transaction.atomic():
                invoices_created = 0
                for enr in selected_enrollments:
                    enr.status = new_status
                    enr.save(update_fields=["status"])
                    sync_student_latest_snapshot(enr.student)

                    if new_status == Student.STATUS_ACTIVE and bill_now and selected_term:
                        structures = FeeStructure.objects.filter(
                            class_level=enr.class_level,
                            term=selected_term,
                        )
                        for structure in structures:
                            _, created = StudentFee.objects.get_or_create(
                                student=enr.student,
                                term=selected_term,
                                category=structure.category,
                                defaults={"amount": structure.amount},
                            )
                            if created:
                                invoices_created += 1

            msg = f"Updated {len(selected_enrollments)} student(s) in {selected_term} to {new_status}."
            if invoices_created > 0:
                msg += f" Generated {invoices_created} new invoice(s) for {selected_term}."
            messages.success(request, msg)
            return redirect(request.get_full_path())

        elif action == "promote_class":
            if not can_manage_status:
                messages.error(request, "You do not have permission to promote or move students between classes.")
                return redirect(request.get_full_path())

            target_class_id = (request.POST.get("target_class_id") or "").strip()
            if not target_class_id.isdigit():
                messages.error(request, "Please select a destination class.")
                return redirect(request.get_full_path())

            target_class = get_object_or_404(ClassLevel, id=int(target_class_id), school=school)
            with transaction.atomic():
                for enr in selected_enrollments:
                    enr.class_level = target_class
                    enr.status = Student.STATUS_ACTIVE
                    enr.save(update_fields=["class_level", "status"])
                    sync_student_latest_snapshot(enr.student)

            messages.success(
                request,
                f"Moved {len(selected_enrollments)} student(s) to {target_class.name} for {selected_term}.",
            )
            return redirect(request.get_full_path())

    class_filter = (request.GET.get("class_id") or "").strip()
    status_filter = (request.GET.get("status") or "").strip()
    query = (request.GET.get("q") or "").strip()

    enrollments_qs = (
        TermEnrollment.objects.filter(term=selected_term)
        .select_related("student__guardian", "class_level", "carried_from_term__session")
        .order_by("class_level__name", "student__first_name", "student__last_name")
        if selected_term
        else TermEnrollment.objects.none()
    )

    selected_class_obj = None
    if class_filter.isdigit():
        selected_class_obj = ClassLevel.objects.filter(id=int(class_filter), school=school).first()
        if selected_class_obj:
            enrollments_qs = enrollments_qs.filter(class_level=selected_class_obj)

    in_term_status_choices = [
        (Student.STATUS_ACTIVE, "Active"),
        (Student.STATUS_WITHDRAWN, "Withdrawn"),
    ]

    if status_filter in {Student.STATUS_ACTIVE, Student.STATUS_WITHDRAWN}:
        enrollments_qs = enrollments_qs.filter(status=status_filter)

    if query:
        enrollments_qs = enrollments_qs.filter(
            Q(student__admission_number__icontains=query)
            | Q(student__first_name__icontains=query)
            | Q(student__middle_name__icontains=query)
            | Q(student__last_name__icontains=query)
            | Q(student__guardian__name__icontains=query)
        )

    enrollments_list = list(enrollments_qs)

    by_class = {}
    for enr in enrollments_list:
        cls = enr.class_level
        sec = by_class.setdefault(
            cls.id if cls else 0,
            {
                "class_level": cls,
                "enrollments": [],
                "active_count": 0,
                "withdrawn_count": 0,
            },
        )
        sec["enrollments"].append(enr)
        if enr.status == Student.STATUS_ACTIVE:
            sec["active_count"] += 1
        elif enr.status == Student.STATUS_WITHDRAWN:
            sec["withdrawn_count"] += 1

    grouped_sections = sorted(
        by_class.values(),
        key=lambda s: s["class_level"].name if s["class_level"] else "",
    )

    context = {
        "enrollments": enrollments_list,
        "grouped_sections": grouped_sections,
        "classes": classes,
        "selected_class_obj": selected_class_obj,
        "terms": terms,
        "selected_term": selected_term,
        "current_term": current_term,
        "prev_term": prev_term,
        "is_term_registration_done": is_term_registration_done,
        "has_previous_roster_to_import": has_previous_roster_to_import,
        "in_term_status_choices": in_term_status_choices,
        "class_filter": class_filter,
        "status_filter": status_filter,
        "query": query,
        "can_manage_student_status": can_manage_status,
    }
    return render(request, "student_list.html", context)


@login_required
@require_registry_access
@gzip_page
def new_term_registration(request):
    school = _get_request_school(request)
    if not user_can_manage_student_status(request.user):
        messages.error(request, "You do not have permission to run New Term Registration.")
        return redirect("student_list")

    terms = get_ordered_terms(school=school)
    current_term = get_current_term(school=school)

    term_param = (request.GET.get("term_id") or request.POST.get("term_id") or "").strip()
    target_term = (
        next((t for t in terms if t.id == int(term_param)), None)
        if term_param.isdigit()
        else current_term
    ) or current_term

    if not target_term:
        messages.error(request, "Please create an Academic Session and Term in School Settings first.")
        return redirect("school_settings")

    preview = preview_new_term_registration(target_term, school=school)
    prev_term = preview["prev_term"]
    is_new_session = preview["is_new_session"]
    candidates = preview["candidates"]
    excluded_ss3_count = preview["excluded_ss3_count"]
    all_classes = preview["all_classes"]

    if request.method == "POST":
        if not prev_term:
            messages.error(request, "No previous term exists to carry forward from.")
            return redirect("student_list")

        returning_ids = {
            int(sid) for sid in request.POST.getlist("returning_student_ids") if sid.isdigit()
        }
        generate_bills = request.POST.get("generate_bills") == "1"

        allowed = {c.id: c for c in all_classes}
        choices = {}
        for item in candidates:
            sid = item["student"].pk
            if sid not in returning_ids:
                continue
            raw = request.POST.get(f"target_class_{sid}")
            choice = (item["suggested_class"] if raw is None else
                      allowed.get(int(raw)) if raw.isdecimal() and len(raw) <= 18 else None)
            if choice is None or choice.pk not in allowed:
                messages.error(request, "Choose a destination class for every returning student before syncing.")
                return redirect(f"{request.path}?term_id={target_term.pk}")
            choices[sid] = choice

        created_count = 0
        updated_count = 0
        invoices_created = 0

        with transaction.atomic():
            for item in candidates:
                st = item["student"]
                if st.id in returning_ids:
                    dest_class = choices[st.id]

                    _, created = TermEnrollment.objects.update_or_create(
                        student=st,
                        term=target_term,
                        defaults={
                            "class_level": dest_class,
                            "status": Student.STATUS_ACTIVE,
                            "carried_from_term": prev_term,
                        },
                    )
                    if created:
                        created_count += 1
                    else:
                        updated_count += 1

                    sync_student_latest_snapshot(st)

                    if generate_bills:
                        structures = FeeStructure.objects.filter(
                            class_level=dest_class,
                            term=target_term,
                        )
                        for structure in structures:
                            _, fee_created = StudentFee.objects.get_or_create(
                                student=st,
                                term=target_term,
                                category=structure.category,
                                defaults={"amount": structure.amount},
                            )
                            if fee_created:
                                invoices_created += 1
                else:
                    TermEnrollment.objects.filter(
                        student=st,
                        term=target_term,
                        carried_from_term=prev_term,
                    ).delete()
                    sync_student_latest_snapshot(st)

        msg = (
            f"New Term Registration completed for {target_term}: "
            f"{created_count + updated_count} returning student(s) synced"
        )
        if is_new_session and excluded_ss3_count > 0:
            msg += f" ({excluded_ss3_count} completed SS 3 student(s) excluded)"
        if invoices_created > 0:
            msg += f"; generated {invoices_created} term invoice(s)"
        msg += ". You can now add new students for this term."
        messages.success(request, msg)
        return redirect(f"/students/?term_id={target_term.id}")

    grouped_candidates = {}
    for item in candidates:
        pcls = item["prev_class"]
        grp = grouped_candidates.setdefault(
            pcls.id if pcls else 0,
            {
                "prev_class": pcls,
                "items": [],
            },
        )
        grp["items"].append(item)

    candidate_sections = sorted(
        grouped_candidates.values(),
        key=lambda g: g["prev_class"].name if g["prev_class"] else "",
    )

    context = {
        "target_term": target_term,
        "current_term": current_term,
        "prev_term": prev_term,
        "is_new_session": is_new_session,
        "candidates": candidates,
        "candidate_sections": candidate_sections,
        "excluded_ss3_count": excluded_ss3_count,
        "all_classes": all_classes,
    }
    return render(request, "new_term_registration.html", context)


@login_required
@require_registry_access
def export_student_roster_pdf(request):
    school = _get_request_school(request)
    terms = get_ordered_terms(school=school)
    current_term = get_current_term(school=school)

    term_param = (request.GET.get("term_id") or "").strip()
    selected_term = (
        next((t for t in terms if t.id == int(term_param)), None)
        if term_param.isdigit()
        else current_term
    ) or current_term

    class_filter = (request.GET.get("class_id") or "").strip()
    status_filter = (request.GET.get("status") or "").strip()
    query = (request.GET.get("q") or "").strip()

    qs = TermEnrollment.objects.filter(term=selected_term).select_related("student", "class_level")
    subtitle_parts = [f"Term: {selected_term}"] if selected_term else []

    if class_filter.isdigit():
        cls_obj = ClassLevel.objects.filter(id=int(class_filter), school=school).first()
        if cls_obj:
            qs = qs.filter(class_level=cls_obj)
            subtitle_parts.append(f"Class: {cls_obj.name}")
    else:
        subtitle_parts.append("Class: All Classes")

    if status_filter in {choice[0] for choice in Student.STATUS_CHOICES}:
        qs = qs.filter(status=status_filter)
        subtitle_parts.append(f"Status: {status_filter.title()}")

    if query:
        qs = qs.filter(
            Q(student__admission_number__icontains=query)
            | Q(student__first_name__icontains=query)
            | Q(student__middle_name__icontains=query)
            | Q(student__last_name__icontains=query)
        )
        subtitle_parts.append(f"Search: '{query}'")

    students = [
        enr.student
        for enr in qs.order_by("class_level__name", "student__first_name", "student__last_name")
    ]

    try:
        from .pdf_exports import build_student_roster_pdf

        pdf_bytes = build_student_roster_pdf(
            school=school,
            students=students,
            roster_subtitle=" | ".join(subtitle_parts),
        )
    except ImportError:
        messages.error(request, "Install 'reportlab' (pip install reportlab) to download PDF rosters.")
        return redirect("student_list")

    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = 'attachment; filename="student_roster.pdf"'
    return response


@login_required
@never_cache
def student_detail(request, student_id):
    from django.db.models import Sum
    from .workspace_guards import get_effective_role

    school = _get_request_school(request)
    role = get_effective_role(request.user)
    finance = bool(school and school.enable_bursary_module and user_can_manage_finance(request.user))
    if not school or (not finance and role not in (StaffProfile.ROLE_OWNER, StaffProfile.ROLE_REGISTRAR)):
        return HttpResponseForbidden("Student profiles are restricted to registry and bursary staff.")
    student = get_object_or_404(Student, id=student_id, class_level__school=school)
    fees = list(student.fees.select_related("term", "category").annotate(
        active_paid=Sum("allocations__amount_allocated", filter=Q(allocations__payment__status=Payment.STATUS_ACTIVE))
    )) if finance else []
    total_owed = ZERO
    total_paid = ZERO

    for fee in fees:
        fee.paid = fee.active_paid or ZERO
        fee.balance = fee.net_amount - fee.paid
        total_owed += fee.net_amount
        total_paid += fee.paid

    bank_accounts = BankAccount.objects.filter(is_active=True, school=_get_request_school(request))
    can_finance = finance
    default_desk = "bursary" if can_finance else "registry"
    desk = (request.GET.get("desk") or default_desk).strip().lower()
    active_workspace = "bursary" if (desk == "bursary" and can_finance) else "registry"

    context = {
        "student": student,
        "fees": fees,
        "total_owed": total_owed,
        "total_paid": total_paid,
        "outstanding_balance": total_owed - total_paid,
        "bank_accounts": bank_accounts,
        "can_manage_finance": can_finance,
        "can_manage_student_status": user_can_manage_student_status(request.user),
        "status_choices": Student.STATUS_CHOICES,
        "active_workspace": active_workspace,
    }
    return render(request, "student_detail.html", context)


@login_required
@require_registry_access
@require_POST
def update_student_guardian(request, student_id):
    student = get_object_or_404(Student.objects.select_related("guardian", "class_level__school"), id=student_id, class_level__school=_get_request_school(request))
    guardian_name = (request.POST.get("guardian_name") or "").strip()
    guardian_phone = (request.POST.get("guardian_phone") or "").strip()
    guardian_email = (request.POST.get("guardian_email") or "").strip()
    if student.guardian_id:
        guardian = student.guardian
        guardian.name = guardian_name or ("Parent/Guardian" if guardian_phone or guardian_email else "")
        guardian.phone_number = guardian_phone
        guardian.email = guardian_email or None
        guardian.full_clean()
        guardian.save(update_fields=["name", "phone_number", "email"])
    elif guardian_name or guardian_phone or guardian_email:
        guardian = Guardian.objects.create(
            school=student.class_level.school,
            name=guardian_name or "Parent/Guardian",
            phone_number=guardian_phone,
            email=guardian_email or None,
        )
        student.guardian = guardian
        student.save(update_fields=["guardian"])
    messages.success(request, "Parent / Guardian contact information updated for this student.")
    return redirect("student_detail", student_id=student.id)


@login_required
@require_POST
def update_student_status(request, student_id):
    if not user_can_manage_student_status(request.user):
        messages.error(request, "You do not have permission to change student enrollment status.")
        return redirect("student_detail", student_id=student_id)

    student = get_object_or_404(Student, id=student_id, class_level__school=_get_request_school(request))
    new_status = (request.POST.get("status") or "").strip()
    valid_statuses = {choice[0] for choice in Student.STATUS_CHOICES}

    if new_status not in valid_statuses:
        messages.error(request, "Invalid enrollment status selected.")
        return redirect("student_detail", student_id=student.id)

    if student.status != new_status:
        cur_term = get_current_term(school=student.class_level.school if student.class_level else None)
        if cur_term and student.class_level:
            TermEnrollment.objects.update_or_create(
                student=student,
                term=cur_term,
                defaults={"class_level": student.class_level, "status": new_status},
            )
            sync_student_latest_snapshot(student)
        else:
            student.status = new_status
            student.save(update_fields=["status"])
        messages.success(
            request,
            f"Updated {student.first_name} {student.last_name}'s status to {student.get_status_display()}.",
        )
    else:
        messages.info(request, f"Student is already marked as {student.get_status_display()}.")

    return redirect("student_detail", student_id=student.id)


@login_required
@require_bursary_access
def record_student_payment(request, student_id):
    if not user_can_manage_finance(request.user):
        messages.error(request, "Your role does not have permission to record payments.")
        return redirect("student_detail", student_id=student_id)

    if request.method == "POST":
        staff_profile = getattr(request.user, "staff_profile", None) or getattr(request.user, "staffprofile", None)
        school = getattr(staff_profile, "school", None)
        if school is None and request.user.is_superuser:
            school = _get_request_school(request)
        student = get_object_or_404(Student, id=student_id, class_level__school=school)
        total_amount = _parse_decimal_input(request.POST.get("total_amount"))

        if total_amount is None or total_amount <= ZERO:
            messages.error(request, "Please enter a valid Total Amount Received greater than zero.")
            return redirect("student_detail", student_id=student.id)

        payment_method = request.POST.get("payment_method") or Payment.METHOD_CASH
        payer_name = request.POST.get("payer_name", "").strip()
        notes = request.POST.get("notes", "").strip()
        bank_account_id = request.POST.get("bank_account")

        selected_bank = None
        if bank_account_id:
            selected_bank = get_object_or_404(BankAccount, id=bank_account_id, school=school)

        parsed_allocations = []
        total_allocated = ZERO

        for key, value in request.POST.items():
            if key.startswith("fee_") and value:
                amount_to_allocate = _parse_decimal_input(value)
                if amount_to_allocate is not None and amount_to_allocate > ZERO:
                    try:
                        fee_id = int(key.split("_", 1)[1])
                    except (IndexError, ValueError):
                        continue
                    student_fee = get_object_or_404(StudentFee, id=fee_id, student=student)
                    fee_remaining = get_student_fee_balance(student_fee)
                    if amount_to_allocate > fee_remaining:
                        messages.error(
                            request,
                            f"Cannot allocate ₦{amount_to_allocate:,.2f} to {student_fee.category.name}; "
                            f"remaining balance is ₦{fee_remaining:,.2f}.",
                        )
                        return redirect("student_detail", student_id=student.id)

                    parsed_allocations.append((student_fee, amount_to_allocate))
                    total_allocated += amount_to_allocate

        if total_allocated != total_amount:
            messages.error(
                request,
                f"Allocation mismatch: Total Received is ₦{total_amount:,.2f}, "
                f"but you allocated ₦{total_allocated:,.2f}. Allocations must equal the amount received.",
            )
            return redirect("student_detail", student_id=student.id)

        with transaction.atomic():
            locked_allocations = []
            for student_fee, amount_to_allocate in parsed_allocations:
                locked_fee = StudentFee.objects.select_for_update().get(pk=student_fee.pk, student=student)
                if amount_to_allocate > get_student_fee_balance(locked_fee):
                    messages.error(request, f"The balance for {locked_fee.category.name} changed while recording this payment. Refresh and try again.")
                    return redirect("student_detail", student_id=student.id)
                locked_allocations.append((locked_fee, amount_to_allocate))

            payment = Payment.objects.create(
                student=student,
                guardian=student.guardian,
                payer_name=payer_name or None,
                amount=total_amount,
                payment_method=payment_method,
                bank_account=selected_bank,
                recorded_by=request.user,
                notes=notes or None,
            )

            for student_fee, amount_to_allocate in locked_allocations:
                alloc = PaymentAllocation(payment=payment, student_fee=student_fee, amount_allocated=amount_to_allocate)
                alloc.full_clean()
                alloc.save()

        messages.success(
            request,
            f"Payment recorded ({payment.reference_number}) and allocated in full (₦{total_amount:,.2f}).",
        )
        return redirect("student_detail", student_id=student.id)

    return redirect("student_detail", student_id=student_id)


@login_required
@require_bursary_access
def assign_fee(request, student_id):
    student = get_object_or_404(Student, id=student_id, class_level__school=_get_request_school(request))
    if request.method == "POST":
        form = AssignFeeForm(request.POST)
        if form.is_valid():
            student_fee = form.save(commit=False)
            student_fee.student = student
            student_fee.amount = form.cleaned_data.get("amount")
            student_fee.discount_amount = form.cleaned_data.get("discount_amount") or ZERO
            student_fee.discount_reason = (form.cleaned_data.get("discount_reason") or "").strip()
            try:
                student_fee.full_clean()
                student_fee.save()
                messages.success(
                    request,
                    f"Added {student_fee.category.name} invoice ({student_fee.invoice_number}) successfully.",
                )
                return redirect("student_detail", student_id=student.id)
            except IntegrityError:
                messages.error(request, "This student already has this fee for the selected term.")
        else:
            error_list = [
                f"{field.capitalize()}: {error}"
                for field, errors in form.errors.items()
                for error in errors
            ]
            messages.error(request, f"Failed to add fee. {', '.join(error_list)}")
    else:
        form = AssignFeeForm()

    return render(request, "assign_fee.html", {"form": form, "student": student})


# --- Payments & Allocations ---
@login_required
@require_bursary_access
@gzip_page
def payment_list(request):
    qs, query, method_filter, status_filter, bank_filter = _get_filtered_payments(request)
    # Page before fetching allocations. A search can match several invoices
    # on one payment, so use a separate sum over exactly the visible receipts.
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    payments = list(page.object_list)
    totals = dict(PaymentAllocation.objects.filter(payment_id__in=[p.pk for p in payments])
                  .order_by().values_list("payment_id").annotate(total=Sum("amount_allocated")))
    for payment in payments:
        payment.allocated_total = totals.get(payment.pk, ZERO)
        payment.unallocated = (ZERO if payment.status == Payment.STATUS_VOID
                               else payment.amount - payment.allocated_total)

    bank_accounts = BankAccount.objects.filter(school=_get_request_school(request))

    return render(
        request,
        "payment_list.html",
        {
            "payments": payments,
            "page_obj": page,
            "query": query,
            "method_filter": method_filter,
            "status_filter": status_filter,
            "bank_filter": bank_filter,
            "bank_accounts": bank_accounts,
            "method_choices": Payment.METHOD_CHOICES,
        },
    )


@login_required
@require_bursary_access
def export_payments_csv(request):
    qs, query, method_filter, status_filter, bank_filter = _get_filtered_payments(request)
    rows = []
    resolved_school = None
    for p in qs.prefetch_related("allocations__student_fee__student").iterator(chunk_size=300):
        if not resolved_school and p.guardian and p.guardian.school:
            resolved_school = p.guardian.school
        students = sorted(
            {
                f"{a.student_fee.student.first_name} {a.student_fee.student.last_name}"
                for a in p.allocations.all()
            }
        )
        if not students and p.student_id:
            students = [f"{p.student.first_name} {p.student.last_name}"]
        rows.append(
            {
                "payment": p,
                "students_str": ", ".join(students) if students else "—",
                "allocated": sum((a.amount_allocated for a in p.allocations.all()), ZERO),
            }
        )

    filters_desc = (
        f"Search: {query or 'None'} | Method: {method_filter or 'All'} | "
        f"Status: {status_filter or 'All'}"
    )
    try:
        xlsx_bytes = build_payments_workbook(
            school=resolved_school or _get_request_school(request),
            payment_rows=rows,
            filters_summary=filters_desc,
        )
        return _xlsx_response(xlsx_bytes, "payment_audit_log.xlsx")
    except ImportError:
        messages.error(request, "Install 'openpyxl' to export formatted Excel (.xlsx) files.")
        return redirect("payment_list")


@login_required
@require_bursary_access
def allocate_payment(request, payment_id):
    payment = get_object_or_404(
        Payment.objects.filter(Q(student__class_level__school=_get_request_school(request)) | Q(guardian__school=_get_request_school(request)) | Q(allocations__student_fee__student__class_level__school=_get_request_school(request))).select_related("student", "guardian", "bank_account").prefetch_related(
            "allocations__student_fee__student__class_level",
            "guardian__students__class_level",
        ).distinct(),
        id=payment_id,
    )

    if not user_can_manage_finance(request.user):
        messages.error(request, "Your role does not have permission to allocate payments.")
        return redirect("payment_detail", payment_id=payment.id)

    if payment.status == Payment.STATUS_VOID:
        messages.error(request, "Cannot allocate funds from a voided payment.")
        return redirect("payment_detail", payment_id=payment.id)

    associated_students = [payment.student] if payment.student_id else list(
        {alloc.student_fee.student for alloc in payment.allocations.all()}
    )
    if not associated_students and payment.guardian:
        # Legacy payments only: retain their existing student association for migration compatibility.
        associated_students = list(payment.guardian.students.all())

    staff_profile = getattr(request.user, "staff_profile", None) or getattr(request.user, "staffprofile", None)
    school = getattr(staff_profile, "school", None)
    if school is None and request.user.is_superuser:
        school = _get_request_school(request)
    if not school:
        return HttpResponseForbidden("No school is assigned to this account.")
    if payment.guardian_id and payment.guardian.school_id != school.id:
        return HttpResponseForbidden("This payment does not belong to your school.")
    if not payment.guardian_id and any(st.class_level_id and st.class_level.school_id != school.id for st in associated_students):
        return HttpResponseForbidden("This payment does not belong to your school.")
    allowed_student_ids = [st.id for st in associated_students]
    if not allowed_student_ids:
        return HttpResponseForbidden("This payment must be associated with a student before it can be allocated.")
    student_fees = list(with_active_payments(StudentFee.objects.filter(student_id__in=allowed_student_ids, student__class_level__school=school).select_related("student", "term__session", "category")))
    for fee in student_fees:
        fee.paid_so_far = fee.active_paid or ZERO
        fee.remaining_balance = fee.net_amount - fee.paid_so_far

    allocated_total = get_payment_allocated_total(payment)
    unallocated_balance = get_payment_unallocated_amount(payment)

    if request.method == "POST":
        total_allocating_now = ZERO
        allocations_to_create = []

        for key, value in request.POST.items():
            if key.startswith("fee_") and value:
                amount_to_allocate = _parse_decimal_input(value)
                if amount_to_allocate is not None and amount_to_allocate > ZERO:
                    try:
                        fee_id = int(key.split("_", 1)[1])
                    except (IndexError, ValueError):
                        continue
                    student_fee = get_object_or_404(StudentFee, id=fee_id, student_id__in=allowed_student_ids, student__class_level__school=school)
                    fee_remaining = get_student_fee_balance(student_fee)
                    if amount_to_allocate > fee_remaining:
                        messages.error(
                            request,
                            f"Cannot allocate ₦{amount_to_allocate:,.2f} to {student_fee.student.first_name}'s "
                            f"{student_fee.category.name} fee; remaining balance is ₦{fee_remaining:,.2f}.",
                        )
                        return render(
                            request,
                            "allocate_payment.html",
                            {
                                "payment": payment,
                                "associated_students": associated_students,
                                "student_fees": student_fees,
                                "allocated_total": allocated_total,
                                "unallocated_balance": unallocated_balance,
                            },
                        )

                    total_allocating_now += amount_to_allocate
                    allocations_to_create.append(
                        PaymentAllocation(
                            payment=payment,
                            student_fee=student_fee,
                            amount_allocated=amount_to_allocate,
                        )
                    )

        if total_allocating_now > unallocated_balance:
            messages.error(
                request,
                f"Trying to allocate ₦{total_allocating_now:,.2f}, but only ₦{unallocated_balance:,.2f} is unallocated.",
            )
        elif not allocations_to_create:
            messages.warning(request, "No allocation amounts entered.")
        else:
            allocation_error = None
            with transaction.atomic():
                locked_payment = Payment.objects.select_for_update().get(pk=payment.pk)
                locked_unallocated = get_payment_unallocated_amount(locked_payment)
                if total_allocating_now > locked_unallocated:
                    allocation_error = "The available unallocated balance changed. Refresh and try again."
                else:
                    locked_fees = {}
                    for allocation in allocations_to_create:
                        fee = locked_fees.get(allocation.student_fee_id)
                        if fee is None:
                            fee = StudentFee.objects.select_for_update().get(
                                pk=allocation.student_fee_id,
                                student_id__in=allowed_student_ids,
                                student__class_level__school=school,
                            )
                            locked_fees[fee.id] = fee
                        if allocation.amount_allocated > get_student_fee_balance(fee):
                            allocation_error = f"The balance for {fee.student} — {fee.category} changed. Refresh and try again."
                            break
                    if not allocation_error:
                        for allocation in allocations_to_create:
                            allocation.payment = locked_payment
                            allocation.student_fee = locked_fees[allocation.student_fee_id]
                            allocation.full_clean()
                            allocation.save()
            if allocation_error:
                messages.error(request, allocation_error)
                return redirect("allocate_payment", payment_id=payment.id)
            messages.success(request, "Allocations saved successfully!")
            return redirect("payment_list")

    return render(
        request,
        "allocate_payment.html",
        {
            "payment": payment,
            "associated_students": associated_students,
            "student_fees": student_fees,
            "allocated_total": allocated_total,
            "unallocated_balance": unallocated_balance,
        },
    )


@login_required
@require_bursary_access
def payment_detail(request, payment_id):
    school = _get_request_school(request)
    if not school or not school.enable_bursary_module:
        return HttpResponseForbidden("Select a school with Bursary enabled.")
    payment = get_object_or_404(
        Payment.objects.filter(Q(student__class_level__school=_get_request_school(request)) | Q(guardian__school=_get_request_school(request)) | Q(allocations__student_fee__student__class_level__school=_get_request_school(request))).select_related("student", "guardian", "bank_account", "recorded_by", "voided_by").distinct(),
        id=payment_id,
    )
    allocations = payment.allocations.select_related("student_fee__student", "student_fee__category").all()
    context = {
        "payment": payment,
        "allocations": allocations,
        "allocated_total": get_payment_allocated_total(payment),
        "unallocated_amount": get_payment_unallocated_amount(payment),
        "can_void": user_can_void_payments(request.user),
    }
    return render(request, "payment_detail.html", context)


@login_required
@require_bursary_access
def void_payment_view(request, payment_id):
    """Void a payment with a reason instead of permanently deleting ledger history."""
    if not user_can_void_payments(request.user):
        messages.error(request, "A bursar or proprietor account with school access is required to void payments.")
        return redirect("payment_detail", payment_id=payment_id)

    if request.method == "POST":
        school = _get_request_school(request)
        if not school or not school.enable_bursary_module:
            return HttpResponseForbidden("Select a school with Bursary enabled.")
        payment = get_object_or_404(
            Payment.objects.filter(
                Q(student__class_level__school=school) | Q(guardian__school=school)
                | Q(allocations__student_fee__student__class_level__school=school)
            ).distinct(), id=payment_id,
        )
        reason = request.POST.get("void_reason", "")
        try:
            void_payment(payment, reason, voided_by=request.user, school=school)
            messages.success(
                request,
                f"Payment {payment.reference_number} (₦{payment.amount:,.2f}) has been voided. Balances restored.",
            )
        except ValueError as exc:
            messages.error(request, str(exc))
        return redirect("payment_detail", payment_id=payment.id)
    return redirect("payment_detail", payment_id=payment_id)


@login_required
@require_bursary_access
def delete_payment(request, payment_id):
    return void_payment_view(request, payment_id)


# --- Fees Setup ---
@login_required
@require_bursary_access
def fee_category_list(request):
    categories = FeeCategory.objects.filter(Q(school=_get_request_school(request)) | Q(school__isnull=True))
    return render(request, "fee_category_list.html", {"categories": categories})


@login_required
@require_bursary_access
def add_fee_category(request):
    if request.method == "POST":
        form = FeeCategoryForm(request.POST)
        if form.is_valid():
            category = form.save(commit=False)
            category.school = _get_request_school(request)
            category.save()
            messages.success(request, "Fee Category added.")
            return redirect("fee_category_list")
    else:
        form = FeeCategoryForm()
    return render(request, "add_fee_category.html", {"form": form})


@login_required
@require_bursary_access
def edit_fee_category(request, category_id):
    category = get_object_or_404(FeeCategory, id=category_id, school=_get_request_school(request))
    if request.method == "POST":
        form = FeeCategoryForm(request.POST, instance=category)
        if form.is_valid():
            form.save()
            messages.success(request, "Category updated.")
            return redirect("fee_category_list")
    else:
        form = FeeCategoryForm(instance=category)
    return render(request, "edit_fee_category.html", {"form": form, "category": category})


# --- School Settings ---
@login_required
@require_bursary_access
@gzip_page
def school_settings(request):
    school = _get_request_school(request)

    if request.method == "POST":
        if "add_fee_structure" in request.POST:
            fee_form = FeeStructureForm(request.POST)
            if fee_form.is_valid():
                fee_form.save()
                messages.success(request, "Class Fee Structure added.")
                return redirect("school_settings")

        elif "add_bank_account" in request.POST:
            bank_form = BankAccountForm(request.POST)
            if bank_form.is_valid():
                bank = bank_form.save(commit=False)
                bank.school = school
                try:
                    bank.save()
                    messages.success(request, "Bank Account added.")
                except IntegrityError:
                    messages.error(request, "That bank account already exists for this school.")
                return redirect("school_settings")
    else:
        session_form = AcademicSessionForm()
        term_form = TermForm()
        class_form = ClassLevelForm()
        fee_form = FeeStructureForm()
        bank_form = BankAccountForm(initial={"is_active": True})

    sessions = AcademicSession.objects.filter(school=school)
    terms = Term.objects.filter(session__school=school).select_related("session")
    classes = ClassLevel.objects.filter(school=school)
    fee_structures = FeeStructure.objects.filter(class_level__school=school).select_related(
        "class_level__school", "term__session", "category"
    )
    bank_accounts = banks_with_inflows(school)

    context = {
        "session_form": session_form,
        "term_form": term_form,
        "class_form": class_form,
        "fee_form": fee_form,
        "bank_form": bank_form,
        "fee_structures": fee_structures,
        "bank_accounts": bank_accounts,
        "sessions": sessions,
        "terms": terms,
        "classes": classes,
    }
    return render(request, "school_settings.html", context)


# --- Uniform & Supply Inventory ---
@login_required
@require_bursary_access
def inventory_list(request):
    school = _get_request_school(request)

    if request.method == "POST":
        if not user_can_manage_finance(request.user):
            messages.error(request, "Your role does not have permission to modify inventory.")
            return redirect("inventory_list")

        if "add_item" in request.POST:
            item_form = InventoryItemForm(request.POST)
            if item_form.is_valid():
                item = item_form.save(commit=False)
                item.school = school
                item.save()
                messages.success(request, f"Added '{item.name}' to inventory.")
                return redirect("inventory_list")
        elif "restock_item" in request.POST:
            item = get_object_or_404(InventoryItem, id=request.POST.get("item_id"), school=school)
            try:
                qty = int(request.POST.get("add_qty") or 0)
            except ValueError:
                qty = 0
            if qty > 0:
                item.stock_quantity += qty
                item.save(update_fields=["stock_quantity"])
                messages.success(request, f"Restocked {item.name} (+{qty}).")
            else:
                messages.error(request, "Enter a positive restock quantity.")
            return redirect("inventory_list")
        elif "issue_item" in request.POST:
            item = get_object_or_404(InventoryItem, id=request.POST.get("item_id"), school=school)
            student = get_object_or_404(Student, id=request.POST.get("student_id"), class_level__school=school)
            term_id = request.POST.get("term_id")
            term = get_object_or_404(Term, id=term_id, session__school=school) if term_id else None
            bill_student = request.POST.get("bill_student") == "on"
            try:
                qty = int(request.POST.get("quantity") or 1)
            except ValueError:
                qty = 0
            try:
                issue_inventory_to_student(
                    item=item,
                    student=student,
                    quantity=qty,
                    term=term,
                    issued_by=request.user,
                    bill_student=bill_student,
                )
                messages.success(
                    request,
                    f"Issued {qty}x {item.name} to {student.first_name} {student.last_name}.",
                )
            except ValueError as exc:
                messages.error(request, str(exc))
            return redirect("inventory_list")

    item_form = InventoryItemForm()
    items = InventoryItem.objects.filter(school=school).select_related("category")
    recent_issues = InventoryIssue.objects.filter(item__school=school).select_related("item", "student", "term", "issued_by")[:25]
    students = Student.objects.filter(class_level__school=school).select_related("class_level").order_by("first_name", "last_name")
    terms = Term.objects.filter(session__school=school).select_related("session")

    context = {
        "item_form": item_form,
        "items": items,
        "recent_issues": recent_issues,
        "students": students,
        "terms": terms,
        "can_manage_finance": user_can_manage_finance(request.user),
    }
    return render(request, "inventory.html", context)


# --- Paystack Webhook Sync ---
@csrf_exempt
@require_POST
def paystack_webhook(request):
    secret = getattr(settings, "PAYSTACK_SECRET_KEY", "")
    signature = request.headers.get("X-Paystack-Signature", "")
    if not secret:
        return HttpResponseForbidden("Paystack webhook verification is not configured.")
    if secret:
        expected_sig = hmac.new(
            secret.encode("utf-8"),
            request.body,
            hashlib.sha512,
        ).hexdigest()
        if not hmac.compare_digest(expected_sig, signature):
            return HttpResponseForbidden("Invalid signature")

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return HttpResponseBadRequest("Invalid JSON payload")

    if payload.get("event") == "charge.success":
        data = payload.get("data") or {}
        try:
            payment = process_paystack_charge_success(data)
            return JsonResponse({"status": "processed", "reference": payment.reference_number})
        except ValueError as exc:
            return HttpResponseBadRequest(str(exc))

    return JsonResponse({"status": "ignored"})


# --- Reports, Debtors & Term Rollovers ---
@login_required
@require_bursary_access
@gzip_page
def financial_reports(request):
    school = _get_request_school(request)
    terms = get_ordered_terms(school=school)
    sessions = list(AcademicSession.objects.filter(school=school).order_by("name"))
    current_term = get_current_term(school=school)

    if request.method == "POST" and "rollover_balances" in request.POST:
        if not user_can_manage_finance(request.user):
            messages.error(request, "Your role does not have permission to roll over balances.")
            return redirect("financial_reports")

        source_id = request.POST.get("source_term")
        target_id = request.POST.get("target_term")
        source_term = get_object_or_404(Term, id=source_id, session__school=school)
        target_term = get_object_or_404(Term, id=target_id, session__school=school)
        try:
            linked = rollover_term_balances(source_term, target_term, school=school)
            messages.success(request, "Earlier invoices linked." if linked else "These terms are already linked.")
        except ValueError as exc:
            messages.error(request, str(exc))
        return redirect("financial_reports")

    scope_mode = (request.GET.get("scope") or "term").strip().lower()
    selected_term_id = (request.GET.get("term") or (str(current_term.id) if current_term else "")).strip()
    selected_session_id = (
        request.GET.get("session")
        or (str(current_term.session_id) if current_term else "")
    ).strip()
    start_term_id = (
        request.GET.get("start_term")
        or (str(terms[0].id) if terms else "")
    ).strip()
    end_term_id = (
        request.GET.get("end_term")
        or (str(current_term.id) if current_term else "")
    ).strip()

    scoped_terms, scope_label, normalized_scope = resolve_scope_terms(
        scope_mode=scope_mode,
        term_id=selected_term_id,
        session_id=selected_session_id,
        start_term_id=start_term_id,
        end_term_id=end_term_id,
        school=school,
    )
    scoped_term_ids = [t.id for t in scoped_terms]

    fees = list(report_fees(scoped_term_ids))
    category_rows = get_category_breakdown(scoped_term_ids, fees=fees, school=school)
    term_rows = get_term_session_breakdown(scoped_term_ids, fees=fees)
    scoped_class_details = get_scoped_class_student_details(scoped_term_ids, fees=fees, school=school)

    scope_expected = sum((r["expected"] for r in category_rows), ZERO)
    scope_collected = sum((r["collected"] for r in category_rows), ZERO)
    scope_outstanding = scope_expected - scope_collected
    scope_rate = round(
        float(scope_collected / scope_expected * 100) if scope_expected > ZERO else 0.0,
        1,
    )

    bank_inflows = [
        {"bank": bank, "inflow": bank.total_inflow} for bank in banks_with_inflows(school)
    ]
    paystack_total = get_paystack_inflows()

    context = {
        "terms": terms,
        "sessions": sessions,
        "scope_mode": normalized_scope,
        "scope_label": scope_label,
        "selected_term_id": selected_term_id,
        "selected_session_id": selected_session_id,
        "start_term_id": start_term_id,
        "end_term_id": end_term_id,
        "scope_expected": scope_expected,
        "scope_collected": scope_collected,
        "scope_outstanding": scope_outstanding,
        "scope_rate": scope_rate,
        "category_rows": category_rows,
        "term_rows": term_rows,
        "term_class_details": scoped_class_details,
        "bank_inflows": bank_inflows,
        "paystack_total": paystack_total,
    }
    return render(request, "reports.html", context)


@login_required
@require_bursary_access
@gzip_page
def debtors_list(request):
    school = _get_request_school(request)
    ordered_terms = get_ordered_terms(school=school)
    current_term = get_current_term(school=school)

    class_filter = (request.GET.get("class_id") or "").strip()
    raw_term_filter = request.GET.get("term_id")
    if raw_term_filter is None:
        term_filter = str(current_term.id) if current_term else ""
    else:
        term_filter = raw_term_filter.strip()

    category_filter = (request.GET.get("category_id") or "").strip()
    exclude_rollover = request.GET.get("exclude_rollover") in ("1", "true", "on")

    grouped_sections, flat_debtors = get_debtors_grouped_by_class(
        class_id=class_filter or None,
        term_id=term_filter or None,
        category_id=category_filter or None,
        exclude_rollover=exclude_rollover,
        school=school,
    )

    selected_term_obj = (
        next((t for t in ordered_terms if str(t.id) == term_filter), None)
        if term_filter.isdigit()
        else None
    )

    export_type = (request.GET.get("export") or "").strip().lower()
    if export_type in ("excel", "xlsx", "csv"):
        cls_label = "All Classes"
        if class_filter.isdigit():
            cls_label = (
                ClassLevel.objects.filter(id=int(class_filter))
                .values_list("name", flat=True)
                .first()
                or "All Classes"
            )

        cat_label = "All Categories"
        if category_filter.isdigit():
            cat_label = (
                FeeCategory.objects.filter(id=int(category_filter))
                .values_list("name", flat=True)
                .first()
                or "All Categories"
            )

        term_label = str(selected_term_obj) if selected_term_obj else "All Terms"
        rollover_label = "Excluding Rollover" if exclude_rollover else "Including Rollover"
        filters_desc = f"Term: {term_label} | Class: {cls_label} | Category: {cat_label} | {rollover_label}"

        try:
            xlsx_bytes = build_debtors_workbook(
                school=school,
                grouped_sections=grouped_sections,
                filters_summary=filters_desc,
            )
            return _xlsx_response(xlsx_bytes, "debtors_list.xlsx")
        except ImportError:
            messages.error(request, "Install 'openpyxl' to export formatted Excel (.xlsx) files.")
            return redirect("debtors_list")

    total_debt = sum((d["balance"] for d in flat_debtors), ZERO)
    rolled_debtor_count = sum((1 for d in flat_debtors if d["has_rolled_over_debt"]), 0)

    context = {
        "grouped_sections": grouped_sections,
        "debtors": flat_debtors,
        "total_debt": total_debt,
        "rolled_debtor_count": rolled_debtor_count,
        "classes": ClassLevel.objects.order_by("name"),
        "terms": ordered_terms,
        "current_term": current_term,
        "selected_term_obj": selected_term_obj,
        "categories": FeeCategory.objects.order_by("name"),
        "class_filter": class_filter,
        "term_filter": term_filter,
        "category_filter": category_filter,
        "exclude_rollover": exclude_rollover,
    }
    return render(request, "debtors.html", context)


@login_required
@require_bursary_access
def record_payment_start(request):
    classes = ClassLevel.objects.all()
    return render(request, "record_payment_start.html", {"classes": classes})


@login_required
@require_bursary_access
def edit_student_fee(request, fee_id):
    fee = get_object_or_404(StudentFee, id=fee_id, student__class_level__school=_get_request_school(request))
    if request.method == "POST":
        amount = _parse_decimal_input(request.POST.get("amount"))
        discount_raw = request.POST.get("discount_amount")
        discount = _parse_decimal_input(discount_raw) if (discount_raw or "").strip() else ZERO
        discount_reason = (request.POST.get("discount_reason") or "").strip()

        if amount is None or amount < ZERO:
            messages.error(request, "Please enter a valid non-negative billed amount.")
        elif discount is None or discount < ZERO or discount > amount:
            messages.error(request, "Discount must be between ₦0 and the billed amount.")
        else:
            fee.amount = amount
            fee.discount_amount = discount
            fee.discount_reason = discount_reason
            fee.full_clean()
            fee.save()
            messages.success(request, "Fee and discount updated.")
        return redirect("student_detail", student_id=fee.student.id)

    return render(request, "edit_student_fee.html", {"fee": fee})


@login_required
@require_bursary_access
def print_receipt(request, payment_id):
    payment = get_object_or_404(
        Payment.objects.filter(Q(student__class_level__school=_get_request_school(request)) | Q(guardian__school=_get_request_school(request)) | Q(allocations__student_fee__student__class_level__school=_get_request_school(request))).select_related("student", "guardian", "bank_account").distinct(), id=payment_id
    )
    allocations = payment.allocations.select_related("student_fee__student", "student_fee__category").all()
    school = _get_request_school(request)

    context = {
        "payment": payment,
        "allocations": allocations,
        "school": school,
    }
    return render(request, "receipt.html", context)


@login_required
@require_bursary_access
def generate_invoices(request, class_id):
    school = _get_request_school(request)
    class_level = get_object_or_404(ClassLevel, id=class_id, school=school)

    if request.method == "POST":
        term_id = request.POST.get("term")
        if not term_id:
            messages.error(request, "Please select a term.")
            return redirect("class_detail", class_id=class_level.id)

        term = get_object_or_404(Term, id=term_id, session__school=school)
        structures = FeeStructure.objects.filter(class_level=class_level, term=term)

        if not structures.exists():
            messages.error(
                request,
                f"Failed: No Fee Structure found for {class_level.name} in {term.name}. Please go to Settings -> Class Fees and add them first.",
            )
            return redirect("class_detail", class_id=class_level.id)

        if TermEnrollment.objects.filter(term=term).exists():
            students = Student.objects.filter(
                enrollments__term=term, enrollments__class_level=class_level,
                enrollments__status=Student.STATUS_ACTIVE,
            )
        else:
            students = Student.objects.filter(class_level=class_level, status=Student.STATUS_ACTIVE)
        if not students.exists():
            messages.warning(request, f"There are no active students registered in {class_level.name}.")
            return redirect("class_detail", class_id=class_level.id)

        count_created = 0
        count_skipped = 0

        with transaction.atomic():
            for student in students:
                for structure in structures:
                    _, created = StudentFee.objects.get_or_create(
                        student=student,
                        term=term,
                        category=structure.category,
                        defaults={"amount": structure.amount},
                    )
                    if created:
                        count_created += 1
                    else:
                        count_skipped += 1

        messages.success(
            request,
            f"Success: Generated {count_created} new invoices for active students. (Skipped {count_skipped} that already existed).",
        )
        bills = reverse("print_class_bills", args=[class_level.pk])
        return redirect(f"{bills}?term={term.pk}")

    return redirect("class_detail", class_id=class_level.id)


@login_required
@require_bursary_access
def print_class_bills(request, class_id):
    school = _get_request_school(request)
    class_level = get_object_or_404(ClassLevel, id=class_id, school=school)
    term_id = request.GET.get("term")
    students = Student.objects.filter(class_level=class_level)
    fees = StudentFee.objects.select_related("category", "term__session")
    if term_id:
        term = get_object_or_404(Term, pk=term_id, session__school=school)
        fees = fees.filter(term=term)
        if TermEnrollment.objects.filter(term=term).exists():
            students = Student.objects.filter(
                enrollments__term=term, enrollments__class_level=class_level,
                enrollments__status=Student.STATUS_ACTIVE,
            )
        else:
            students = students.filter(status=Student.STATUS_ACTIVE)
    students = students.select_related("guardian").prefetch_related(Prefetch("fees", queryset=fees))

    context = {
        "class_level": class_level,
        "students": students,
        "school": school,
    }
    return render(request, "print_class_bills.html", context)


# --- Paystack Checkout Initialization & Callback Verification ---
def _default_payer_email(student: Student, submitted_email: str = "") -> str:
    if (submitted_email or "").strip():
        return submitted_email.strip()
    if student.guardian and (student.guardian.email or "").strip():
        return student.guardian.email.strip()
    return ""


@login_required
@require_bursary_access
@require_POST
def paystack_initialize(request, student_id):
    if not user_can_manage_finance(request.user):
        messages.error(request, "Your role does not have permission to initiate online payments.")
        return redirect("student_detail", student_id=student_id)

    student = get_object_or_404(Student.objects.select_related("guardian", "class_level__school"), id=student_id, class_level__school=_get_request_school(request))
    amount = _parse_decimal_input(request.POST.get("amount"))
    if amount is None or amount <= ZERO:
        messages.error(request, "Please enter a valid Paystack payment amount greater than zero.")
        return redirect("student_detail", student_id=student.id)

    student_fee_id = (request.POST.get("student_fee_id") or "").strip()
    selected_fee = None
    if student_fee_id.isdigit():
        selected_fee = get_object_or_404(StudentFee, id=int(student_fee_id), student=student)
        fee_bal = get_student_fee_balance(selected_fee)
        if amount > fee_bal:
            messages.error(
                request,
                f"Amount (₦{amount:,.2f}) exceeds remaining balance on {selected_fee.invoice_number} (₦{fee_bal:,.2f}).",
            )
            return redirect("student_detail", student_id=student.id)

    payer_email = _default_payer_email(student, request.POST.get("email", ""))
    if not payer_email:
        messages.error(request, "Enter a payer or guardian email address so Paystack can send the receipt.")
        return redirect("student_detail", student_id=student.id)

    payer_name = (request.POST.get("payer_name") or "").strip()
    callback_url = request.build_absolute_uri(reverse("paystack_verify_callback"))

    try:
        tx_data = initialize_paystack_transaction(
            student=student,
            amount_naira=amount,
            callback_url=callback_url,
            email=payer_email,
            payer_name=payer_name,
            student_fee=selected_fee,
        )
    except (ValidationError, PaystackServiceError) as exc:
        messages.error(request, f"Could not initialize Paystack checkout: {exc}")
        return redirect("student_detail", student_id=student.id)

    auth_url = tx_data.get("authorization_url")
    if not auth_url:
        messages.error(request, "Paystack did not return an authorization URL.")
        return redirect("student_detail", student_id=student.id)

    request.session["pending_paystack_ref"] = tx_data.get("reference")
    request.session["pending_paystack_student_id"] = student.id
    return redirect(auth_url)


@require_GET
def paystack_verify_callback(request):
    reference = (
        request.GET.get("reference")
        or request.GET.get("trxref")
        or request.session.pop("pending_paystack_ref", "")
        or ""
    ).strip()
    fallback_student_id = request.session.pop("pending_paystack_student_id", None)

    if not reference:
        messages.warning(request, "No Paystack transaction reference was returned.")
        if fallback_student_id:
            return redirect("student_detail", student_id=fallback_student_id)
        return redirect("parent_payment_portal")

    try:
        tx_data = verify_paystack_transaction(reference)
    except (ValidationError, PaystackServiceError) as exc:
        messages.error(request, f"Paystack verification failed: {exc}")
        if fallback_student_id:
            return redirect("student_detail", student_id=fallback_student_id)
        return redirect("parent_payment_portal")

    status = (tx_data.get("status") or "").lower()
    metadata = tx_data.get("metadata") or {}
    student_id = metadata.get("student_id") or fallback_student_id
    is_staff_finance = request.user.is_authenticated and user_can_manage_finance(request.user)

    if status == "success":
        try:
            payment = process_paystack_charge_success(tx_data)
        except ValueError as exc:
            messages.error(request, f"Payment verified on Paystack, but ledger recording failed: {exc}")
            if is_staff_finance and student_id:
                return redirect("student_detail", student_id=student_id)
            return redirect("parent_payment_portal")

        request.session.pop("pending_paystack_ref", None)
        paid_naira = kobo_to_naira(tx_data.get("amount"))
        messages.success(
            request,
            f"Paystack payment of ₦{paid_naira:,.2f} verified and recorded ({payment.reference_number}).",
        )
        if is_staff_finance:
            return redirect("payment_detail", payment_id=payment.id)
        return redirect("parent_payment_portal")

    messages.warning(
        request,
        f"Paystack transaction {reference} ended with status '{status or 'unknown'}' "
        f"({tx_data.get('gateway_response') or 'not completed'}).",
    )
    if is_staff_finance and student_id:
        return redirect("student_detail", student_id=student_id)
    return redirect("parent_payment_portal")


def _lookup_student_for_parent(admission_number: str, pin: str):
    adm = (admission_number or "").strip()
    pin = (pin or "").strip()
    if not adm or not (len(pin) == 8 and pin.isdigit()):
        return None
    student = Student.objects.filter(admission_number__iexact=adm).select_related("class_level__school", "guardian").first()
    if not student:
        return None
    try:
        credential = student.payment_access_pin
        if not credential.encrypted_pin:
            return None
        if _payment_pin_cipher().decrypt(credential.encrypted_pin.encode()).decode() == pin:
            return student
    except Exception:
        return None
    return None


@never_cache
def parent_payment_portal(request):
    school = _get_request_school(request)
    active_term = get_current_term(school=school)
    admission_number = (request.POST.get("admission_number") or "").strip()
    pin_value = (request.POST.get("payment_access_pin") or "").strip()
    student = None
    portal_data = None
    has_term_invoices = False

    if request.method == "POST" and request.POST.get("action") == "logout":
        request.session.pop("parent_portal_student_id", None)
        messages.success(request, "You have left the payment portal.")
        return redirect("parent_payment_portal")

    if request.method == "POST" and request.POST.get("action") == "lookup":
        client_ip = request.META.get("REMOTE_ADDR", "unknown")
        attempt_key = "parent_pin_attempts_" + hashlib.sha256(f"{client_ip}:{admission_number.lower()}".encode()).hexdigest()
        attempts = cache.get(attempt_key, 0)
        if attempts >= 8:
            student = None
            messages.error(request, "Too many attempts. Please wait 15 minutes before trying again.")
        else:
            student = _lookup_student_for_parent(admission_number, pin_value)
            if not student:
                cache.set(attempt_key, attempts + 1, 15 * 60)
                messages.error(request, "The admission number or Payment Access PIN is incorrect.")
                request.session.pop("parent_portal_student_id", None)
            else:
                cache.delete(attempt_key)
        if student:
            request.session["parent_portal_student_id"] = student.id
            request.session.set_expiry(20 * 60)
    else:
        student_id = request.session.get("parent_portal_student_id")
        if student_id:
            student = Student.objects.filter(id=student_id).select_related("class_level__school", "guardian").first()
            if not student:
                request.session.pop("parent_portal_student_id", None)

    if student:
        school = student.class_level.school if student.class_level_id else (student.guardian.school if student.guardian_id else school)
        active_term = get_current_term(school=school)
        admission_number = student.admission_number
        portal_data = get_student_portal_fee_items(student, term=active_term)
        term_fees_qs = StudentFee.objects.filter(student=student)
        if active_term:
            term_fees_qs = term_fees_qs.filter(term=active_term)
        has_term_invoices = term_fees_qs.exists()

    payment_history = []
    if student:
        payment_history = list(Payment.objects.filter(
            Q(student=student) | Q(student__isnull=True, allocations__student_fee__student=student),
        ).distinct().order_by("-payment_datetime")[:30])

    base_context = {
        "school": school, "active_term": active_term,
        "admission_number": admission_number, "student": student,
        "portal_data": portal_data, "has_term_invoices": has_term_invoices,
        "payment_history": payment_history,
    }

    if request.method == "POST" and request.POST.get("action") == "checkout":
        if not student or not portal_data or request.session.get("parent_portal_student_id") != student.id:
            messages.error(request, "Please enter the student's admission number and Payment Access PIN first.")
            return redirect("parent_payment_portal")

        selected_fee_ids = [
            int(fid) for fid in request.POST.getlist("selected_fee_ids") if fid.isdigit()
        ]
        added_optional_fees = []
        added_optional_total = ZERO

        for item in portal_data["available_optional"]:
            cat = item["category"]
            if request.POST.get(f"add_opt_{cat.id}") == "on":
                raw_opt_amt = request.POST.get(f"opt_amount_{cat.id}") or str(item["suggested_amount"])
                opt_amt = _parse_decimal_input(raw_opt_amt)
                if opt_amt is None or opt_amt <= ZERO:
                    messages.error(
                        request,
                        f"Please enter a valid amount greater than ₦0 for optional fee '{cat.name}'.",
                    )
                    return render(request, "parent_pay.html", base_context)
                added_optional_fees.append(
                    {
                        "category_id": cat.id,
                        "term_id": active_term.id if active_term else None,
                        "amount": str(opt_amt),
                    }
                )
                added_optional_total += opt_amt

        selected_existing_total = ZERO
        selected_compulsory_total = ZERO
        for row in portal_data["existing_items"]:
            if row["fee"].id in selected_fee_ids:
                selected_existing_total += row["balance"]
                if not row["is_optional"]:
                    selected_compulsory_total += row["balance"]

        allowed_ids = {row["fee"].pk for row in portal_data["existing_items"]}
        if not set(selected_fee_ids).issubset(allowed_ids):
            messages.error(request, "The list of payable fees has changed. Review the updated balance.")
            return redirect("parent_payment_portal")
        max_payable_now = selected_existing_total + added_optional_total
        if max_payable_now <= ZERO:
            messages.error(request, "Select at least one fee item or optional fee to pay.")
            return render(request, "parent_pay.html", base_context)

        amount = _parse_decimal_input(request.POST.get("amount"))
        if amount is None or amount <= ZERO:
            messages.error(request, "Please enter a valid payment amount.")
            return render(request, "parent_pay.html", base_context)

        if amount > max_payable_now:
            messages.error(
                request,
                f"Amount (₦{amount:,.2f}) exceeds total selected fees (₦{max_payable_now:,.2f}).",
            )
            return render(request, "parent_pay.html", base_context)

        comp_base = selected_compulsory_total if selected_compulsory_total > ZERO else max_payable_now
        min_allowed = min(
            (comp_base * Decimal("0.50")).quantize(Decimal("0.01")),
            max_payable_now,
        )
        if amount < min_allowed:
            messages.error(
                request,
                f"Minimum deposit required is ₦{min_allowed:,.2f} (50% of compulsory/selected fees).",
            )
            return render(request, "parent_pay.html", base_context)

        payer_email = _default_payer_email(student, request.POST.get("email", ""))
        if not payer_email:
            messages.error(request, "Please enter an email address for your Paystack receipt.")
            return render(request, "parent_pay.html", base_context)

        payer_name = (
            (request.POST.get("payer_name") or "").strip()
            or (student.guardian.name if student.guardian else "")
        )
        callback_url = request.build_absolute_uri(reverse("paystack_verify_callback"))

        try:
            tx_data = initialize_paystack_transaction(
                student=student,
                amount_naira=amount,
                callback_url=callback_url,
                email=payer_email,
                payer_name=payer_name,
                selected_fee_ids=selected_fee_ids,
                added_optional_fees=added_optional_fees,
            )
        except (ValidationError, PaystackServiceError) as exc:
            messages.error(request, f"Could not start Paystack payment: {exc}")
            return render(request, "parent_pay.html", base_context)

        auth_url = tx_data.get("authorization_url")
        if not auth_url:
            messages.error(request, "Paystack did not return an authorization URL.")
            return render(request, "parent_pay.html", base_context)

        request.session["pending_paystack_ref"] = tx_data.get("reference")
        request.session["pending_paystack_student_id"] = student.id
        return redirect(auth_url)

    response = render(request, "parent_pay.html", base_context)
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
def desk_home(request):
    school = _get_request_school(request)
    if not school:
        return redirect("add_school")

    profile = getattr(request.user, "staff_profile", None) or getattr(request.user, "staffprofile", None)
    role = getattr(profile, "role", "")
    is_owner = request.user.is_superuser or role == "OWNER"

    if not is_owner:
        if role == "REGISTRAR":
            return redirect("student_list")
        if role in ("BURSAR", "ACCOUNTANT"):
            return redirect("dashboard")
        return redirect("academics_home")

    current_term = get_current_term(school=school)
    active_students_count = Student.objects.filter(
        class_level__school=school, status=Student.STATUS_ACTIVE
    ).count()
    classes_count = ClassLevel.objects.filter(school=school).count()

    return render(
        request,
        "desk_home.html",
        {
            "school": school,
            "current_term": current_term,
            "active_students_count": active_students_count,
            "classes_count": classes_count,
            "hide_sidebar": True,
            "can_registry": True,
            "can_bursary": True,
            "can_academics": True,
        },
    )


@login_required
@require_registry_access
def registry_settings(request):
    school = _get_request_school(request)
    if not school:
        return redirect("add_school")

    if request.method == "POST":
        if "add_session" in request.POST:
            session_form = AcademicSessionForm(request.POST)
            if session_form.is_valid():
                session = session_form.save(commit=False)
                session.school = school
                session.save()
                messages.success(request, "Academic Session added.")
                return redirect("registry_settings")

        elif "make_current" in request.POST:
            with transaction.atomic():
                School.objects.select_for_update().get(pk=school.pk)
                term = get_object_or_404(Term, pk=request.POST.get("make_current"), session__school=school)
                Term.objects.filter(session__school=school, is_current=True).update(is_current=False)
                term.is_current = True
                term.save(update_fields=["is_current"])
            messages.success(request, f"{term} is now the current term.")
            return redirect("registry_settings")
        elif "add_term" in request.POST:
            term_form = TermForm(request.POST)
            term_form.fields["session"].queryset = AcademicSession.objects.filter(school=school)
            if term_form.is_valid():
                with transaction.atomic():
                    School.objects.select_for_update().get(pk=school.pk)
                    session = term_form.cleaned_data["session"]
                    if session.school_id != school.pk:
                        return HttpResponseForbidden("Choose a session from this school.")
                    if Term.objects.filter(session=session, name=term_form.cleaned_data["name"]).exists():
                        messages.error(request, "This term already exists in the selected session.")
                        return redirect("registry_settings")
                    new_term = term_form.save()
                    linked = auto_rollover_for_new_term(new_term, school=school)
                note = " Earlier unpaid invoices remain payable under their original numbers." if linked else ""
                messages.success(request, "Term added." + note + " Use New Term Registration to sync the roster.")
                return redirect("registry_settings")

        elif "add_class" in request.POST:
            class_form = ClassLevelForm(request.POST)
            if class_form.is_valid():
                class_level = class_form.save(commit=False)
                class_level.school = school
                class_level.save()
                messages.success(request, "Class / Arm added.")
                return redirect("registry_settings")
    else:
        session_form = AcademicSessionForm()
        term_form = TermForm()
        class_form = ClassLevelForm()

    sessions = AcademicSession.objects.filter(school=school)
    term_form.fields["session"].queryset = sessions
    terms = Term.objects.filter(session__school=school).select_related("session")
    classes = ClassLevel.objects.filter(school=school).order_by("name")

    return render(
        request,
        "registry_settings.html",
        {
            "school": school,
            "session_form": session_form,
            "term_form": term_form,
            "class_form": class_form,
            "sessions": sessions,
            "terms": terms,
            "classes": classes,
        },
    )


@login_required
@require_registry_access
def register_teacher(request):
    UserModel = get_user_model()
    school = _get_request_school(request)
    if not school:
        return redirect("add_school")

    ordered_terms = get_ordered_terms(school=school)
    current_term = get_current_term(school=school)
    class_levels = ClassLevel.objects.filter(school=school).order_by("name")
    subjects = Subject.objects.filter(school=school, is_active=True).order_by("name")

    caller_profile = getattr(request.user, "staff_profile", None)
    is_owner = request.user.is_superuser or getattr(caller_profile, "role", "") == StaffProfile.ROLE_OWNER
    available_roles = [
        (code, label)
        for code, label in StaffProfile.ROLE_CHOICES
        if code != StaffProfile.ROLE_OWNER or is_owner
    ]

    base_context = {
        "ordered_terms": ordered_terms,
        "current_term": current_term,
        "class_levels": class_levels,
        "subjects": subjects,
        "available_roles": available_roles,
    }

    if request.method == "POST":
        first_name = (request.POST.get("first_name") or "").strip()
        last_name = (request.POST.get("last_name") or "").strip()
        email = (request.POST.get("email") or "").strip().lower()
        phone = (request.POST.get("phone") or "").strip()
        username = (request.POST.get("username") or "").strip().lower()
        role = (request.POST.get("role") or StaffProfile.ROLE_TEACHER).strip()
        initial_password = (request.POST.get("initial_password") or "TeacherPass123!").strip()

        term_id_raw = (request.POST.get("term_id") or "").strip()
        selected_term = (
            next((t for t in ordered_terms if str(t.id) == term_id_raw), None)
            or current_term
        )

        class_teacher_ids = [
            int(cid) for cid in request.POST.getlist("class_teacher_ids") if cid.isdigit()
        ]
        subj_ids_raw = request.POST.getlist("assign_subject_id")
        subj_class_ids_raw = request.POST.getlist("assign_subject_class_id")

        if not first_name or not last_name:
            messages.error(request, "First name and last name are required.")
            return render(
                request,
                "register_teacher.html",
                {
                    **base_context,
                    "form_data": request.POST,
                    "selected_class_teacher_ids": class_teacher_ids,
                },
            )

        if not username:
            base_uname = re.sub(r"[^a-z0-9.]", "", f"{first_name}.{last_name}".lower()) or "teacher"
            username = base_uname
            counter = 1
            while UserModel.objects.filter(username=username).exists():
                counter += 1
                username = f"{base_uname}{counter}"
        elif UserModel.objects.filter(username=username).exists():
            messages.error(request, f"Username '{username}' is already taken.")
            return render(
                request,
                "register_teacher.html",
                {
                    **base_context,
                    "form_data": request.POST,
                    "selected_class_teacher_ids": class_teacher_ids,
                },
            )

        allowed_role_codes = {code for code, _ in available_roles}
        if role not in allowed_role_codes:
            role = StaffProfile.ROLE_TEACHER

        with transaction.atomic():
            user = UserModel.objects.create_user(
                username=username,
                email=email,
                password=initial_password,
                first_name=first_name,
                last_name=last_name,
            )
            StaffProfile.objects.update_or_create(
                user=user,
                defaults={
                    "school": school,
                    "role": role,
                    "phone_number": phone,
                },
            )

            ct_count = 0
            for cls_obj in ClassLevel.objects.filter(id__in=class_teacher_ids, school=school):
                ClassTeacherAssignment.objects.create(
                    school=school,
                    class_level=cls_obj,
                    term=selected_term,
                    teacher=user,
                    is_active=True,
                    start_date=timezone.localdate(),
                    handover_note="Assigned during staff registration",
                )
                ct_count += 1

            seen_pairs = set()
            st_count = 0
            for raw_sid, raw_cid in zip(subj_ids_raw, subj_class_ids_raw):
                if not (raw_sid.isdigit() and raw_cid.isdigit()):
                    continue
                pair = (int(raw_sid), int(raw_cid))
                if pair in seen_pairs:
                    continue
                subj_obj = Subject.objects.filter(id=pair[0], school=school).first()
                cls_obj = ClassLevel.objects.filter(id=pair[1], school=school).first()
                if subj_obj and cls_obj:
                    seen_pairs.add(pair)
                    SubjectTeacherAssignment.objects.create(
                        school=school,
                        teacher=user,
                        subject=subj_obj,
                        class_level=cls_obj,
                        term=selected_term,
                        is_active=True,
                        start_date=timezone.localdate(),
                        handover_note="Assigned during staff registration",
                    )
                    st_count += 1

        extras = []
        if ct_count:
            extras.append(f"{ct_count} class teacher role(s)")
        if st_count:
            extras.append(f"{st_count} subject assignment(s)")
        extra_str = f" with {' and '.join(extras)}" if extras else ""

        messages.success(
            request,
            f"Staff {first_name} {last_name} registered{extra_str} (Username: {username}, Password: {initial_password}).",
        )
        return redirect("academic_staff_hub")

    return render(
        request,
        "register_teacher.html",
        {
            **base_context,
            "form_data": {},
            "selected_class_teacher_ids": [],
        },
    )