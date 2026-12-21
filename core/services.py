import re
import json
import uuid
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum, Q, F

from .models import (
    AcademicSession,
    BankAccount,
    ClassLevel,
    FeeCategory,
    FeeStructure,
    Guardian,
    InventoryIssue,
    InventoryItem,
    Payment,
    PaymentAllocation,
    School,
    StaffProfile,
    Student,
    StudentFee,
    Term,
    TermEnrollment,
)

ZERO = Decimal("0.00")

TERM_ORDER = {
    "First Term": 1,
    "Second Term": 2,
    "Third Term": 3,
}


# --- Role & Permission Helpers ---
def get_user_role(user) -> str:
    if not user or not user.is_authenticated:
        return ""
    if user.is_superuser:
        return StaffProfile.ROLE_OWNER
    profile = getattr(user, "staff_profile", None)
    if profile:
        return profile.role
    return StaffProfile.ROLE_BURSAR


def user_can_manage_finance(user) -> bool:
    """Owner/Superuser or Bursar can record/allocate payments, issue inventory, and run rollovers."""
    return get_user_role(user) in (StaffProfile.ROLE_OWNER, StaffProfile.ROLE_BURSAR)


def user_can_void_payments(user) -> bool:
    """Require an active account and an explicit finance role."""
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser:
        return True
    profile = getattr(user, "staff_profile", None)
    return bool(profile and profile.school_id and profile.can_void_payments
                and profile.school.enable_bursary_module)


def user_can_manage_student_status(user) -> bool:
    """Owner/Superuser or Registrar may change student enrollment status and run registration."""
    return get_user_role(user) in (
        StaffProfile.ROLE_OWNER,
        StaffProfile.ROLE_REGISTRAR,
    )


# --- Term & Session Ordering / Scope Resolution ---
def get_ordered_terms(school=None):
    qs = Term.objects.select_related("session")
    if school is not None:
        qs = qs.filter(session__school=school)
    terms = list(qs)
    terms.sort(key=lambda t: (t.session.name, TERM_ORDER.get(t.name, 99), t.id))
    return terms


def get_current_term(school=None, *, ordered=None):
    if ordered is None:
        ordered = get_ordered_terms(school=school)
    if not ordered:
        return None
    for term in reversed(ordered):
        if term.is_current:
            return term
    for term in reversed(ordered):
        if TermEnrollment.objects.filter(term=term).exists() or StudentFee.objects.filter(term=term).exists():
            return term
    return ordered[0]


def get_previous_term(target_term: Term, school=None):
    ordered = get_ordered_terms(school=school or target_term.session.school)
    for idx, t in enumerate(ordered):
        if t.id == target_term.id:
            return ordered[idx - 1] if idx > 0 else None
    return None


def resolve_scope_terms(
    scope_mode: str = "term",
    term_id=None,
    session_id=None,
    start_term_id=None,
    end_term_id=None,
    school=None,
):
    ordered = get_ordered_terms(school=school)
    if not ordered:
        return [], "No Terms Configured", "term"

    mode = (scope_mode or "term").strip().lower()
    if mode not in ("term", "session", "range", "all"):
        mode = "term"

    if mode == "all":
        return ordered, "All Sessions & Terms (Cumulative)", "all"

    if mode == "session":
        selected_session = None
        if str(session_id or "").isdigit():
            selected_session = AcademicSession.objects.filter(id=int(session_id)).first()
        if not selected_session:
            selected_session = ordered[-1].session
        scoped = [t for t in ordered if t.session_id == selected_session.id]
        return scoped, f"Full Session: {selected_session.name}", "session"

    if mode == "range":
        id_to_idx = {t.id: idx for idx, t in enumerate(ordered)}
        start_idx = id_to_idx.get(int(start_term_id)) if str(start_term_id or "").isdigit() else 0
        end_idx = (
            id_to_idx.get(int(end_term_id))
            if str(end_term_id or "").isdigit()
            else len(ordered) - 1
        )
        if start_idx is None:
            start_idx = 0
        if end_idx is None:
            end_idx = len(ordered) - 1
        if start_idx > end_idx:
            start_idx, end_idx = end_idx, start_idx
        scoped = ordered[start_idx : end_idx + 1]
        label = (
            f"Custom Range: {scoped[0]} → {scoped[-1]}"
            if len(scoped) > 1
            else f"Term: {scoped[0]}"
        )
        return scoped, label, "range"

    selected_term = None
    if str(term_id or "").isdigit():
        selected_term = next((t for t in ordered if t.id == int(term_id)), None)
    if not selected_term:
        selected_term = ordered[-1]
    return [selected_term], f"Term: {selected_term}", "term"


# --- Term Enrollment, Class Progression & New Term Registration ---
def _is_terminal_ss3_class(class_level: ClassLevel) -> bool:
    if not class_level or not class_level.name:
        return False
    normalized = re.sub(r"[^A-Z0-9]", "", class_level.name.upper())
    return bool(re.fullmatch(r"SSS?3(?:[A-Z]|[A-Z]?(?:SCIENCE|ARTS?|COMMERCIAL))?", normalized))


def get_next_class_level(class_level: ClassLevel, all_classes=None):
    """Maps JSS 1 -> JSS 2 -> JSS 3 -> SS 1 -> SS 2 -> SS 3; returns None for terminal SS 3."""
    if not class_level or _is_terminal_ss3_class(class_level):
        return None

    classes_list = (
        list(all_classes)
        if all_classes is not None
        else list(ClassLevel.objects.filter(school=class_level.school).order_by("name"))
    )
    by_norm = {re.sub(r"[^A-Z0-9]", "", c.name.upper()): c for c in classes_list}
    progression = {
        "JSS1": "JSS2",
        "JSS2": "JSS3",
        "JSS3": "SS1",
        "SS1": "SS2",
        "SS2": "SS3",
    }
    cur_norm = re.sub(r"[^A-Z0-9]", "", class_level.name.upper())
    next_norm = progression.get(cur_norm)
    if next_norm and next_norm in by_norm:
        return by_norm[next_norm]
    # Preserve the arm within a stage. Senior stream placement is a school decision.
    match = re.fullmatch(r"(JSS|SSS?)([123])([A-Z]*)", cur_norm)
    if match:
        stage, year, arm = match.groups()
        if stage == "JSS" and year == "3":
            senior = [c for key, c in by_norm.items() if re.fullmatch(r"SSS?1[A-Z]*", key)]
            if len(senior) == 1 and not arm:
                return senior[0]
            return None
        if year in ("1", "2"):
            return by_norm.get(f"{stage}{int(year)+1}{arm}")
    return class_level


def sync_student_latest_snapshot(student: Student):
    """Keeps Student.class_level and Student.status aligned with their latest chronological TermEnrollment."""
    school = student.class_level.school if student.class_level else None
    ordered = get_ordered_terms(school=school)
    order_map = {t.id: idx for idx, t in enumerate(ordered)}
    enrollments = list(student.enrollments.select_related("class_level", "term"))
    if not enrollments:
        return
    enrollments.sort(key=lambda e: order_map.get(e.term_id, -1))
    latest = enrollments[-1]
    changed = []
    if student.class_level_id != latest.class_level_id:
        student.class_level = latest.class_level
        changed.append("class_level")
    if student.status != latest.status:
        student.status = latest.status
        changed.append("status")
    if changed:
        student.save(update_fields=changed)


def preview_new_term_registration(target_term: Term, school=None):
    school = school or target_term.session.school
    prev_term = get_previous_term(target_term, school=school)
    all_classes = list(ClassLevel.objects.filter(school=school).order_by("name"))

    if not prev_term:
        return {
            "prev_term": None,
            "is_new_session": False,
            "candidates": [],
            "excluded_ss3_count": 0,
            "all_classes": all_classes,
        }

    is_new_session = prev_term.session_id != target_term.session_id
    prev_enrollments = list(
        TermEnrollment.objects.filter(
            term=prev_term,
            status=Student.STATUS_ACTIVE,
        )
        .select_related("student", "class_level")
        .order_by("class_level__name", "student__first_name", "student__last_name")
    )

    existing_classes = {
        e.student_id: e.class_level for e in
        TermEnrollment.objects.filter(term=target_term).select_related("class_level")
    }
    already_enrolled_ids = set(existing_classes)

    candidates = []
    excluded_ss3_count = 0

    for enr in prev_enrollments:
        if is_new_session and _is_terminal_ss3_class(enr.class_level):
            excluded_ss3_count += 1
            continue

        suggested_class = (
            get_next_class_level(enr.class_level, all_classes=all_classes)
            if is_new_session
            else enr.class_level
        )
        suggested_class = existing_classes.get(enr.student_id, suggested_class)

        candidates.append(
            {
                "student": enr.student,
                "prev_class": enr.class_level,
                "suggested_class": suggested_class,
                "already_registered": enr.student_id in already_enrolled_ids,
            }
        )

    return {
        "prev_term": prev_term,
        "is_new_session": is_new_session,
        "candidates": candidates,
        "excluded_ss3_count": excluded_ss3_count,
        "all_classes": all_classes,
    }


# --- Fee & Payment Calculation Helpers ---
def get_student_fee_paid_total(student_fee: StudentFee) -> Decimal:
    total = (
        student_fee.allocations.filter(payment__status=Payment.STATUS_ACTIVE).aggregate(
            total=Sum("amount_allocated")
        )["total"]
        or ZERO
    )
    return Decimal(total)


def get_student_fee_balance(student_fee: StudentFee) -> Decimal:
    return student_fee.net_amount - get_student_fee_paid_total(student_fee)


def get_payment_allocated_total(payment: Payment) -> Decimal:
    total = payment.allocations.aggregate(total=Sum("amount_allocated"))["total"] or ZERO
    return Decimal(total)


def get_payment_unallocated_amount(payment: Payment) -> Decimal:
    if payment.status == Payment.STATUS_VOID:
        return ZERO
    return payment.amount - get_payment_allocated_total(payment)


def banks_with_inflows(school):
    accounts = BankAccount.objects.filter(school=school).annotate(
        active_inflow=Sum("payments__amount", filter=Q(payments__status=Payment.STATUS_ACTIVE))
    ).order_by("bank_name", "account_number")
    for account in accounts:
        account.total_inflow = account.active_inflow or ZERO
    return list(accounts)


def get_bank_account_inflows(bank_account: BankAccount) -> Decimal:
    total = (
        Payment.objects.filter(
            bank_account=bank_account,
            status=Payment.STATUS_ACTIVE,
        ).aggregate(total=Sum("amount"))["total"]
        or ZERO
    )
    return Decimal(total)


def get_paystack_inflows() -> Decimal:
    total = (
        Payment.objects.filter(
            payment_method=Payment.METHOD_PAYSTACK,
            status=Payment.STATUS_ACTIVE,
        ).aggregate(total=Sum("amount"))["total"]
        or ZERO
    )
    return Decimal(total)


# --- Voiding Payments ---
@transaction.atomic
def void_payment(payment: Payment, reason: str, voided_by=None, *, school=None) -> Payment:
    """Cancel an active payment without losing its original allocations."""
    if not voided_by or not voided_by.is_authenticated or not voided_by.pk:
        raise PermissionDenied("A bursar or owner account is required.")
    # Recheck the current account in case its role changed after the form opened.
    actor = get_user_model().objects.select_related(
        "staff_profile__school"
    ).filter(pk=voided_by.pk).first()
    if not user_can_void_payments(actor):
        raise PermissionDenied("A bursar or owner account is required.")
    assigned = getattr(getattr(actor, "staff_profile", None), "school", None)
    if assigned is not None and school is not None and school != assigned:
        raise PermissionDenied("This account belongs to another school.")
    school = assigned or school
    if not school or not school.enable_bursary_module:
        raise PermissionDenied("Select an authorised school before voiding.")
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise ValueError("A void reason is required to void a payment.")

    # Lock just the payment row. Legacy records can be linked through
    # a guardian or an allocation instead of a direct student association.
    current = Payment.objects.select_for_update().get(pk=payment.pk)
    schools = set()
    if current.student_id and current.student.class_level_id:
        schools.add(current.student.class_level.school_id)
    if current.guardian_id:
        schools.add(current.guardian.school_id)
    for student_school, term_school in current.allocations.values_list(
        "student_fee__student__class_level__school_id", "student_fee__term__session__school_id"
    ):
        schools.add(term_school)
        if student_school is not None:
            schools.add(student_school)
    if schools != {school.pk} or (current.bank_account_id and current.bank_account.school_id != school.pk):
        raise PermissionDenied("The payment and its allocations must belong to this school.")

    # A repeated request must never overwrite the first cancellation.
    cancelled_at = timezone.now()
    changed = Payment.objects.filter(pk=current.pk, status=Payment.STATUS_ACTIVE).update(
        status=Payment.STATUS_VOID, void_reason=cleaned_reason,
        voided_by=voided_by, voided_at=cancelled_at,
    )
    if not changed:
        raise ValueError("This payment has already been voided.")
    payment.refresh_from_db()
    return payment


# --- Reports & Analytics ---
def with_active_payments(fees):
    """One row per invoice, even with instalments and cancelled receipts."""
    return fees.annotate(active_paid=Sum(
        "allocations__amount_allocated",
        filter=Q(allocations__payment__status=Payment.STATUS_ACTIVE),
    ))


def report_fees(term_ids=None):
    fees = StudentFee.objects.all()
    if term_ids is not None:
        fees = fees.filter(term_id__in=term_ids)
    return with_active_payments(fees).order_by("pk")


def get_category_breakdown(term_ids=None, *, fees=None, school=None):
    categories = FeeCategory.objects.order_by("name")
    if school is not None:
        categories = categories.filter(Q(school=school) | Q(school__isnull=True))
    fees_qs = report_fees(term_ids) if fees is None else fees

    by_cat = {
        cat.id: {
            "category": cat,
            "expected": ZERO,
            "collected": ZERO,
            "outstanding": ZERO,
            "rate": 0.0,
        }
        for cat in categories
    }

    for fee in fees_qs:
        entry = by_cat.get(fee.category_id)
        if not entry:
            continue
        paid = fee.active_paid or ZERO
        entry["expected"] += fee.net_amount
        entry["collected"] += paid

    rows = []
    for entry in by_cat.values():
        entry["outstanding"] = entry["expected"] - entry["collected"]
        entry["rate"] = (
            round(float(entry["collected"] / entry["expected"] * 100), 1)
            if entry["expected"] > ZERO
            else 0.0
        )
        rows.append(entry)
    return rows


def get_term_session_breakdown(term_ids=None, *, fees=None):
    terms_qs = Term.objects.select_related("session")
    if term_ids is not None:
        terms_qs = terms_qs.filter(id__in=term_ids)
    terms = list(terms_qs)
    terms.sort(key=lambda t: (t.session.name, TERM_ORDER.get(t.name, 99), t.id))

    if fees is None:
        fees = report_fees(term_ids)
    totals = {}
    for fee in fees:
        pair = totals.setdefault(fee.term_id, [ZERO, ZERO])
        pair[0] += fee.net_amount
        pair[1] += fee.active_paid or ZERO

    rows = []
    for term in terms:
        expected, collected = totals.get(term.pk, (ZERO, ZERO))
        outstanding = expected - collected
        rate = round(float(collected / expected * 100), 1) if expected > ZERO else 0.0
        rows.append(
            {
                "term": term,
                "expected": expected,
                "collected": collected,
                "outstanding": outstanding,
                "rate": rate,
            }
        )
    return rows


def get_scoped_class_student_details(term_ids, *, fees=None, school=None):
    classes = ClassLevel.objects.order_by("name")
    if school is not None:
        classes = classes.filter(school=school)
    if fees is None:
        fees = report_fees(term_ids or [])
    by_student = {}
    for fee in fees:
        by_student.setdefault(fee.student_id, []).append(fee)
    students = Student.objects.filter(class_level__in=classes).order_by(
        "class_level__name", "first_name", "last_name"
    )

    by_class = {
        cls.id: {
            "class_obj": cls,
            "students": [],
            "expected": ZERO,
            "collected": ZERO,
            "outstanding": ZERO,
            "rate": 0.0,
        }
        for cls in classes
    }

    for student in students:
        cls_entry = by_class.get(student.class_level_id)
        if not cls_entry:
            continue

        scoped_fees = by_student.get(student.pk, [])
        if not scoped_fees:
            continue

        st_expected = sum((f.net_amount for f in scoped_fees), ZERO)
        st_collected = sum((f.active_paid or ZERO for f in scoped_fees), ZERO)
        st_outstanding = st_expected - st_collected

        cls_entry["students"].append(
            {
                "student": student,
                "fees": scoped_fees,
                "expected": st_expected,
                "collected": st_collected,
                "outstanding": st_outstanding,
            }
        )
        cls_entry["expected"] += st_expected
        cls_entry["collected"] += st_collected

    result = []
    for entry in by_class.values():
        entry["outstanding"] = entry["expected"] - entry["collected"]
        entry["rate"] = (
            round(float(entry["collected"] / entry["expected"] * 100), 1)
            if entry["expected"] > ZERO
            else 0.0
        )
        result.append(entry)
    return result


# --- Debtors & Term Balance Rollover ---
def get_debtors_grouped_by_class(
    class_id=None,
    term_id=None,
    category_id=None,
    exclude_rollover: bool = False,
    school=None,
):
    fees_qs = StudentFee.objects.select_related(
        "student__class_level",
        "student__guardian",
        "term__session",
        "category",
    )
    if school is not None:
        fees_qs = fees_qs.filter(term__session__school=school)

    if class_id:
        fees_qs = fees_qs.filter(student__class_level_id=class_id)
    if term_id:
        fees_qs = fees_qs.filter(term_id=term_id)
    if category_id:
        fees_qs = fees_qs.filter(category_id=category_id)
    # Rollover balances are represented by a dedicated fee category; the
    # StudentFee model does not have an is_rolled_over database field.
    # Filtering on that nonexistent field raises FieldError at runtime.
    rollover_category_name = "Previous Term Arrears"

    by_student = {}
    # Discard fully paid gross invoices before instantiating related models.
    # Apply discounts and check the exact net balance below.
    candidates = with_active_payments(fees_qs).filter(
        Q(active_paid__isnull=True) | Q(active_paid__lt=F("amount"))
    )
    for fee in candidates.order_by("pk").iterator(chunk_size=500):
        is_roll = fee.category.name.strip().casefold() == rollover_category_name.casefold()
        if exclude_rollover and is_roll:
            continue
        paid = fee.active_paid or ZERO
        bal = fee.net_amount - paid
        if bal <= ZERO:
            continue
        st = fee.student
        entry = by_student.setdefault(
            st.id,
            {
                "student": st,
                "class_name": st.class_level.name if st.class_level else "Unassigned",
                "class_id": st.class_level_id or 0,
                "guardian_name": st.guardian.name if st.guardian else "—",
                "guardian_phone": st.guardian.phone_number if st.guardian else "—",
                "total_billed": ZERO,
                "total_paid": ZERO,
                "balance": ZERO,
                "rolled_over_balance": ZERO,
                "rolled_over_amount": ZERO,
                "has_rolled_over_debt": False,
                "unpaid_items": [],
            },
        )
        entry["total_billed"] += fee.net_amount
        entry["total_paid"] += paid
        entry["balance"] += bal
        if is_roll:
            entry["has_rolled_over_debt"] = True
            entry["rolled_over_balance"] += bal
            entry["rolled_over_amount"] += bal

        entry["unpaid_items"].append(
            {
                "fee": fee,
                "balance": bal,
                "is_rollover": is_roll,
                "label": f"{fee.category.name} ({fee.term.session.name} {fee.term.name}): ₦{bal:,.2f}",
            }
        )

    flat_debtors = sorted(
        by_student.values(),
        key=lambda d: (d["class_name"], -d["balance"], d["student"].first_name),
    )

    by_class = {}
    for d in flat_debtors:
        cls_obj = d["student"].class_level
        grp = by_class.setdefault(
            d["class_name"],
            {
                "class_level": cls_obj,
                "class_name": d["class_name"],
                "class_id": d["class_id"],
                "debtors": [],
                "total_billed": ZERO,
                "total_paid": ZERO,
                "total_balance": ZERO,
                "rolled_over_total": ZERO,
                "rolled_student_count": 0,
            },
        )
        grp["debtors"].append(d)
        grp["total_billed"] += d["total_billed"]
        grp["total_paid"] += d["total_paid"]
        grp["total_balance"] += d["balance"]
        grp["rolled_over_total"] += d["rolled_over_balance"]
        if d["has_rolled_over_debt"]:
            grp["rolled_student_count"] += 1

    grouped_sections = sorted(by_class.values(), key=lambda g: g["class_name"])
    return grouped_sections, flat_debtors


def billing_term_ids(term):
    """Follow explicit links only. Never infer links for legacy arrears invoices."""
    ids = [term.pk]
    if not term.previous_billing_term_id:
        return ids
    terms = get_ordered_terms(school=term.session.school)
    prior = {t.pk: t for t in terms}
    order = {t.pk: i for i, t in enumerate(terms)}
    while term.previous_billing_term_id:
        previous = prior.get(term.previous_billing_term_id)
        if not previous or order[previous.pk] >= order[term.pk]:
            raise ValueError("Invalid billing term order. Ask the bursar to review the term links.")
        ids.append(previous.pk)
        term = previous
    return ids


@transaction.atomic
def rollover_term_balances(source_term: Term, target_term: Term, school=None):
    """Reference original invoices so a payment always settles one obligation."""
    school = school or source_term.session.school
    if source_term.session.school_id != school.pk or target_term.session.school_id != school.pk:
        raise ValueError("Both terms must belong to the same school.")
    if get_previous_term(target_term, school=school) != source_term:
        raise ValueError("Only the immediately preceding term can be linked.")
    target = Term.objects.select_for_update().get(pk=target_term.pk)
    if target.previous_billing_term_id == source_term.pk:
        return False
    if target.previous_billing_term_id or StudentFee.objects.filter(
        term=target, category__name__iexact="Previous Term Arrears"
    ).exists():
        raise ValueError("This term already has a billing link or arrears invoices. Review these first.")
    target.previous_billing_term = source_term
    target.save(update_fields=["previous_billing_term"])
    target_term.previous_billing_term = source_term
    return True


def auto_rollover_for_new_term(new_term: Term, school=None):
    school = school or new_term.session.school
    prev_term = get_previous_term(new_term, school=school)
    return bool(prev_term and rollover_term_balances(prev_term, new_term, school=school))


# --- Inventory Issuance ---
@transaction.atomic
def issue_inventory_to_student(
    item: InventoryItem,
    student: Student,
    quantity: int,
    term: Term = None,
    issued_by=None,
    bill_student: bool = False,
) -> InventoryIssue:
    if quantity <= 0:
        raise ValueError("Quantity issued must be greater than zero.")
    # Another request may already have issued stock since the form loaded.
    item = InventoryItem.objects.select_for_update().get(pk=item.pk, school_id=item.school_id)
    if item.school_id != (
        student.class_level.school_id if student.class_level_id else
        (student.guardian.school_id if student.guardian_id else None)
    ):
        raise ValueError("The inventory item and student must belong to the same school.")
    if term is not None and term.session.school_id != item.school_id:
        raise ValueError("The selected term must belong to the inventory item's school.")
    if item.stock_quantity < quantity:
        raise ValueError(
            f"Insufficient stock for {item.name}. Available: {item.stock_quantity}, requested: {quantity}."
        )

    item.stock_quantity -= quantity
    item.save(update_fields=["stock_quantity"])

    student_fee = None
    if bill_student:
        if not term:
            raise ValueError("Select a Term when billing issued inventory to the student.")
        category = item.category
        if category and category.school_id != item.school_id:
            raise ValueError("The inventory fee category must belong to the item's school.")
        if not category:
            category, _ = FeeCategory.objects.get_or_create(
                school=item.school,
                name="Uniforms & Supplies",
                defaults={"is_optional": True},
            )
        charge_amount = item.unit_price * Decimal(quantity)
        student_fee = StudentFee.objects.select_for_update().filter(
            student=student,
            term=term,
            category=category,
        ).first()
        if student_fee:
            student_fee.amount += charge_amount
            student_fee.save(update_fields=["amount"])
        else:
            student_fee = StudentFee.objects.create(
                student=student,
                term=term,
                category=category,
                amount=charge_amount,
            )

    unit_price_val = Decimal(str(getattr(item, "unit_price", ZERO) or ZERO))
    issue_kwargs = {
        "item": item,
        "student": student,
        "term": term,
        "quantity": quantity,
        "unit_price_at_issue": unit_price_val,
        "issued_by": issued_by,
        # The model defaults this to True, but unbilled stock issues must
        # explicitly record False so reports do not treat them as student charges.
        "billed_to_student": bool(bill_student),
    }
    model_fields = {f.name for f in InventoryIssue._meta.get_fields()}
    if "total_amount" in model_fields:
        issue_kwargs["total_amount"] = unit_price_val * Decimal(quantity)
    elif "total_price" in model_fields:
        issue_kwargs["total_price"] = unit_price_val * Decimal(quantity)
    if "student_fee" in model_fields and student_fee is not None:
        issue_kwargs["student_fee"] = student_fee

    return InventoryIssue.objects.create(**issue_kwargs)


# --- Paystack Initialization, Verification & Webhook Processing ---
PAYSTACK_DEFAULT_INITIALIZE_URL = "https://api.paystack.co/transaction/initialize"
PAYSTACK_DEFAULT_VERIFY_URL = "https://api.paystack.co/transaction/verify/{reference}"


class PaystackServiceError(Exception):
    """Raised when communicating with or parsing responses from Paystack fails."""


def naira_to_kobo(amount: Decimal) -> int:
    if amount is None or amount <= ZERO:
        raise ValidationError("Payment amount must be greater than zero.")
    return int((amount * Decimal("100")).quantize(Decimal("1")))


def kobo_to_naira(amount_kobo) -> Decimal:
    return (Decimal(str(amount_kobo or 0)) / Decimal("100")).quantize(Decimal("0.01"))


def generate_paystack_reference(prefix: str = "PSK") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:14].upper()}"


def _paystack_request(method: str, url: str, payload: dict | None = None) -> dict:
    secret_key = getattr(settings, "PAYSTACK_SECRET_KEY", "")
    if not secret_key:
        raise PaystackServiceError("PAYSTACK_SECRET_KEY is not configured in .env / settings.")

    headers = {
        "Authorization": f"Bearer {secret_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "SchoolTuitionManager/1.0 (Django; +https://paystack.com)",
    }
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = Request(url, data=body, headers=headers, method=method)

    try:
        with urlopen(req, timeout=20) as resp:
            parsed = json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise PaystackServiceError(f"Paystack HTTP {exc.code}: {detail}") from exc
    except (URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise PaystackServiceError(f"Could not reach Paystack API: {exc}") from exc

    if not parsed.get("status"):
        raise PaystackServiceError(parsed.get("message") or "Paystack returned an error status.")

    return parsed.get("data") or {}


def initialize_paystack_transaction(
    *,
    student: Student,
    amount_naira: Decimal,
    callback_url: str,
    email: str,
    payer_name: str = "",
    student_fee: StudentFee | None = None,
    selected_fee_ids: list[int] | None = None,
    added_optional_fees: list[dict] | None = None,
    reference: str | None = None,
) -> dict:
    clean_email = (email or "").strip()
    if not clean_email:
        raise ValidationError("A payer or guardian email address is required for Paystack checkout.")

    amount_kobo = naira_to_kobo(amount_naira)
    ref = (reference or "").strip() or generate_paystack_reference()

    school = student.class_level.school if student.class_level else (student.guardian.school if student.guardian_id else None)
    resolved_payer = (
        (payer_name or "").strip()
        or (student.guardian.name if student.guardian and student.guardian.name else "")
        or f"{student.first_name} {student.last_name}".strip()
    )

    custom_fields = [
        {
            "display_name": "Student",
            "variable_name": "student_name",
            "value": f"{student.first_name} {student.last_name}".strip(),
        },
        {
            "display_name": "Admission Number",
            "variable_name": "admission_number",
            "value": student.admission_number,
        },
    ]
    if student_fee and student_fee.invoice_number:
        custom_fields.append(
            {
                "display_name": "Invoice Number",
                "variable_name": "invoice_number",
                "value": student_fee.invoice_number,
            }
        )

    metadata = {
        "student_id": student.id,
        "admission_number": student.admission_number,
        "payer_name": resolved_payer,
        "school_id": school.id if school else None,
        "invoice_number": student_fee.invoice_number if student_fee else None,
        "student_fee_id": student_fee.id if student_fee else None,
        "selected_fee_ids": selected_fee_ids or [],
        "added_optional_fees": added_optional_fees or [],
        "custom_fields": custom_fields,
    }

    payload = {
        "email": clean_email,
        "amount": amount_kobo,
        "currency": getattr(settings, "PAYSTACK_CURRENCY", "NGN"),
        "reference": ref,
        "callback_url": callback_url,
        "metadata": metadata,
    }

    init_url = getattr(settings, "PAYSTACK_INITIALIZE_URL", PAYSTACK_DEFAULT_INITIALIZE_URL)
    return _paystack_request("POST", init_url, payload=payload)


def verify_paystack_transaction(reference: str) -> dict:
    clean_ref = (reference or "").strip()
    if not clean_ref:
        raise ValidationError("Missing Paystack payment reference.")

    verify_template = getattr(
        settings,
        "PAYSTACK_VERIFY_URL",
        PAYSTACK_DEFAULT_VERIFY_URL,
    )
    return _paystack_request("GET", verify_template.format(reference=clean_ref))


@transaction.atomic
def process_paystack_charge_success(event_data: dict) -> Payment:
    reference = (event_data.get("reference") or "").strip()
    if not reference:
        raise ValueError("Paystack payload missing transaction reference.")

    existing = (
        Payment.objects.select_for_update()
        .filter(Q(reference_number=reference) | Q(notes__icontains=reference))
        .first()
    )
    if existing:
        return existing

    amount_kobo = event_data.get("amount") or 0
    amount_naira = kobo_to_naira(amount_kobo)
    if amount_naira <= ZERO:
        raise ValueError("Paystack payment amount must be greater than zero.")

    metadata = event_data.get("metadata") or {}
    student_id = metadata.get("student_id")
    admission_number = (metadata.get("admission_number") or "").strip()
    invoice_number = (metadata.get("invoice_number") or "").strip()
    selected_fee_ids = metadata.get("selected_fee_ids") or []
    added_optional_fees = metadata.get("added_optional_fees") or []
    customer = event_data.get("customer") or {}
    payer_email = (customer.get("email") or "").strip()

    student = None
    if student_id:
        student = Student.objects.filter(id=student_id).select_related("guardian", "class_level").first()
    if not student and admission_number:
        student = (
            Student.objects.filter(admission_number__iexact=admission_number)
            .select_related("guardian", "class_level")
            .first()
        )

    guardian = student.guardian if student else None
    if not guardian and payer_email:
        guardian = Guardian.objects.filter(email__iexact=payer_email).first()

    payer_name = (
        (metadata.get("payer_name") or "").strip()
        or (guardian.name if guardian else "")
        or payer_email
        or "Paystack Payer"
    )

    payment = Payment.objects.create(
        student=student,
        guardian=guardian,
        payer_name=payer_name,
        amount=amount_naira,
        payment_method=Payment.METHOD_PAYSTACK,
        notes=f"Paid via Paystack (Ref: {reference})",
    )

    created_optional_fees = []
    if student and isinstance(added_optional_fees, list):
        default_term = get_current_term(
            school=student.class_level.school if student.class_level else None
        )
        for opt in added_optional_fees:
            cat_id = opt.get("category_id")
            term_id = opt.get("term_id") or (default_term.id if default_term else None)
            opt_amt = _parse_or_decimal(opt.get("amount"))
            if not cat_id or not term_id or opt_amt is None or opt_amt <= ZERO:
                continue
            cat_obj = FeeCategory.objects.filter(id=cat_id, is_optional=True).first()
            term_obj = Term.objects.filter(id=term_id).first()
            if not cat_obj or not term_obj:
                continue
            sf, created = StudentFee.objects.get_or_create(
                student=student,
                term=term_obj,
                category=cat_obj,
                defaults={"amount": opt_amt},
            )
            if not created and sf.amount < opt_amt:
                sf.amount = opt_amt
                sf.full_clean()
                sf.save()
            elif created:
                sf.full_clean()
                sf.save()
            created_optional_fees.append(sf)

    remaining_to_allocate = amount_naira
    target_fees = []

    if created_optional_fees:
        target_fees.extend(created_optional_fees)

    if selected_fee_ids and student:
        id_list = [int(fid) for fid in selected_fee_ids if str(fid).isdigit()]
        selected_qs = list(
            StudentFee.objects.filter(student=student, id__in=id_list).order_by("term__id", "id")
        )
        selected_qs.sort(key=lambda f: (1 if getattr(f.category, "is_optional", False) else 0, f.term_id, f.id))
        target_fees.extend(selected_qs)
    elif invoice_number:
        inv = StudentFee.objects.filter(invoice_number__iexact=invoice_number).first()
        if inv:
            target_fees.append(inv)
    elif student and not created_optional_fees:
        all_st_fees = list(StudentFee.objects.filter(student=student).order_by("term__id", "id"))
        all_st_fees.sort(key=lambda f: (1 if getattr(f.category, "is_optional", False) else 0, f.term_id, f.id))
        target_fees.extend(all_st_fees)

    seen_fee_ids = set()
    for fee in target_fees:
        if fee.id in seen_fee_ids:
            continue
        seen_fee_ids.add(fee.id)
        if remaining_to_allocate <= ZERO:
            break
        fee_bal = get_student_fee_balance(fee)
        if fee_bal <= ZERO:
            continue
        alloc_amt = min(remaining_to_allocate, fee_bal)
        alloc = PaymentAllocation(
            payment=payment,
            student_fee=fee,
            amount_allocated=alloc_amt,
        )
        alloc.full_clean()
        alloc.save()
        remaining_to_allocate -= alloc_amt

    return payment


def _parse_or_decimal(val):
    if val is None or val == "":
        return None
    try:
        return Decimal(str(val)).quantize(Decimal("0.01"))
    except Exception:
        return None


# --- Parent Portal Fee Selection, Minimum Deposit & Paystack Sync ---
MINIMUM_DEPOSIT_RATIO = Decimal("0.50")


def get_student_portal_fee_items(student: Student, term: Term | None = None):
    fees_qs = (
        StudentFee.objects.filter(student=student)
        .select_related("term__session", "category")
        .annotate(active_paid=Sum("allocations__amount_allocated", filter=Q(allocations__payment__status=Payment.STATUS_ACTIVE)))
        .order_by("term__id", "id")
    )
    if term is not None:
        fees_qs = fees_qs.filter(term_id__in=billing_term_ids(term))

    existing_items = []
    billed_category_ids = set()
    compulsory_balance = ZERO
    total_open_balance = ZERO

    for fee in fees_qs:
        if term is None or fee.term_id == term.pk:
            billed_category_ids.add(fee.category_id)
        bal = fee.net_amount - (fee.active_paid or ZERO)
        if bal <= ZERO:
            continue
        is_opt = bool(getattr(fee.category, "is_optional", False))
        total_open_balance += bal
        if not is_opt:
            compulsory_balance += bal

        existing_items.append(
            {
                "fee": fee,
                "balance": bal,
                "is_optional": is_opt,
            }
        )

    school = student.class_level.school if student.class_level else (student.guardian.school if student.guardian_id else None)
    opt_categories_qs = FeeCategory.objects.filter(is_optional=True).order_by("name")
    if school is not None:
        opt_categories_qs = opt_categories_qs.filter(school=school)

    available_optional = []
    for cat in opt_categories_qs:
        if cat.id in billed_category_ids:
            continue
        suggested_amount = ZERO
        if term is not None and student.class_level is not None:
            fs = FeeStructure.objects.filter(
                class_level=student.class_level,
                term=term,
                category=cat,
            ).first()
            if fs:
                suggested_amount = fs.amount
        available_optional.append(
            {
                "category": cat,
                "suggested_amount": suggested_amount,
            }
        )

    base_for_min = compulsory_balance if compulsory_balance > ZERO else total_open_balance
    raw_min = (base_for_min * MINIMUM_DEPOSIT_RATIO).quantize(Decimal("0.01"))
    minimum_deposit = min(raw_min, total_open_balance) if total_open_balance > ZERO else ZERO

    return {
        "existing_items": existing_items,
        "available_optional": available_optional,
        "compulsory_balance": compulsory_balance,
        "total_open_balance": total_open_balance,
        "minimum_deposit": minimum_deposit,
    }