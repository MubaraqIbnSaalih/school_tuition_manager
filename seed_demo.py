"""
TAMS realistic Nigerian secondary-school demo data.

Run from the project root:
    python seed_demo.py
    python seed_demo.py --students-per-class 40
    python seed_demo.py --reset-demo-data

Safety:
- The default run is additive/idempotent; it does not delete existing records.
- --reset-demo-data deletes records belonging to the explicitly named demo school
  before rebuilding that demo. Do not use it against a live school.
- Existing user passwords and is_staff flags are never changed.
- Newly created demo users require DEMO_USER_PASSWORD to be set in the environment.
- --students-per-class means the number of students in each actual class arm/stream (for example, 40 in JSS1A and 40 in SS1A Science).
"""
from __future__ import annotations

import argparse
import hashlib
import os
import random
import re
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from django.contrib.auth import get_user_model  # noqa: E402
from django.db import transaction  # noqa: E402
from django.db.models import Q, Sum  # noqa: E402
from django.utils import timezone  # noqa: E402

from core.services import issue_inventory_to_student  # noqa: E402
from core.models import (  # noqa: E402
    AcademicIntervention,
    AcademicSession,
    AssessmentScheme,
    BankAccount,
    ClassLevel,
    ClassSubject,
    ClassTeacherAssignment,
    DailyAttendance,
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
    StudentSubject,
    Subject,
    SubjectScore,
    SubjectTeacherAssignment,
    Term,
    TermEnrollment,
    TermReportRemark,
)

RNG_SEED = 20261216
SCHOOL_NAME = "Matrix Bolt College"
ADMISSION_PREFIX = "MBC-DEMO"
CENTRE = Decimal("0.01")
ZERO = Decimal("0.00")

FIRST_NAMES = [
    "Adebayo", "Aisha", "Aminat", "Chinedu", "Chisom", "Daniel", "David",
    "Deborah", "Ebuka", "Emeka", "Esther", "Fatima", "Favour", "Hauwa",
    "Ibrahim", "Ifunanya", "James", "Joy", "Kelechi", "Maryam", "Michael",
    "Miriam", "Musa", "Nneka", "Obinna", "Olamide", "Oluwaseun", "Peter",
    "Precious", "Samuel", "Sarah", "Tobi", "Uche", "Zainab",
]
SURNAMES = [
    "Adebisi", "Adeyemi", "Afolabi", "Ahmed", "Anyanwu", "Balogun",
    "Bello", "Chukwu", "Danladi", "Eze", "Ibrahim", "Lawal", "Mohammed",
    "Nwachukwu", "Nwosu", "Okafor", "Okeke", "Oladipo", "Olawale",
    "Onyeka", "Suleiman", "Yusuf",
]
REMARKS = [
    "Shows good understanding and participates actively in class.",
    "A diligent learner who should maintain this level of commitment.",
    "Has made encouraging progress; more regular revision is advised.",
    "Should ask questions when concepts are unclear and complete all assignments.",
    "Capable of stronger performance with improved consistency.",
]

# Nigerian secondary-school subject offering. This is a flexible demo
# configuration, not a claim that every school must use this exact combination.
SUBJECTS = [
    "English Language", "Mathematics", "Basic Science", "Basic Technology",
    "Social Studies", "Civic Education", "Business Studies",
    "Agricultural Science", "Physical and Health Education",
    "Computer Studies", "Christian Religious Studies",
    "Islamic Religious Studies", "Creative and Cultural Arts",
    "French", "Home Economics",
    "Biology", "Chemistry", "Physics", "Further Mathematics",
    "Geography", "Economics", "Government", "Literature in English",
    "Commerce", "Financial Accounting",
]
JSS_SUBJECTS = [
    "English Language", "Mathematics", "Basic Science", "Basic Technology",
    "Social Studies", "Civic Education", "Business Studies",
    "Agricultural Science", "Physical and Health Education",
    "Computer Studies", "Creative and Cultural Arts", "French",
    "Home Economics",
]
SS_COMMON = ["English Language", "Mathematics", "Civic Education"]
SS_TRACKS = {
    "SCIENCE": ["Biology", "Chemistry", "Physics", "Further Mathematics", "Geography", "Agricultural Science"],
    "ARTS": ["Government", "Literature in English", "Economics", "Geography", "Christian Religious Studies"],
    "COMMERCIAL": ["Economics", "Commerce", "Financial Accounting", "Government", "Computer Studies"],
}
TRACKS = ("SCIENCE", "ARTS", "COMMERCIAL")


def money(value) -> Decimal:
    return Decimal(str(value)).quantize(CENTRE)


def class_names():
    # Every actual class arm/stream is a ClassLevel. There are no standalone
    # year-group records such as "JSS 1" or "SS 1".
    names = []
    for year in (1, 2, 3):
        names.extend([f"JSS {year}A", f"JSS {year}B", f"JSS {year}C"])
    for year in (1, 2, 3):
        names.extend([
            f"SS {year}A Science",
            f"SS {year}B Science",
            f"SS {year}C Arts",
            f"SS {year}D Commercial",
        ])
    return names


def stream_track(name):
    if name.startswith("JSS"):
        return None
    match = re.search(r"\b[1-3]([ABCD])\b", name.upper())
    if not match:
        raise ValueError(f"Senior class {name!r} is missing its stream letter.")
    return {"A": "SCIENCE", "B": "SCIENCE", "C": "ARTS", "D": "COMMERCIAL"}[match.group(1)]


def stream_suffix(name):
    match = re.search(r"\b[1-3]([ABCD])\b", name.upper())
    if not match:
        raise ValueError(f"Class {name!r} is missing its arm/stream letter.")
    return match.group(1)


def get_or_create_school():
    school, created = School.objects.get_or_create(
        name=SCHOOL_NAME,
        defaults={
            "motto": "Knowledge, Character and Service",
            "address": "Demo address, Nigeria",
            "phone_number": "08000000000",
            "email": "demo@matrixbolt.example",
            "primary_color": "#1F5E34",
            "secondary_color": "#E06016",
            "enable_bursary_module": True,
            "enable_academics_module": True,
            "show_cgpa_on_reports": True,
            "show_gpa_insights": True,
            "show_stream_guidance": True,
            "enable_auto_remarks": True,
        },
    )
    return school


def reset_demo_school(school):
    """Delete only the explicitly selected demo school's data."""
    school_students = Student.objects.filter(
        Q(class_level__school=school) | Q(guardian__school=school)
    )
    non_demo_students = school_students.exclude(
        admission_number__startswith=f"{ADMISSION_PREFIX}/"
    ).exclude(admission_number__startswith="MBC/2026/")
    if non_demo_students.exists():
        raise RuntimeError(
            "Reset stopped: the demo school contains student records not created "
            "by this seed script. No records were deleted."
        )
    student_ids = list(school_students.values_list("id", flat=True).distinct())
    # Do not remove demo inventory that has been issued to non-demo students.
    external_issues = InventoryIssue.objects.filter(
        item__school=school
    ).exclude(student_id__in=student_ids)
    if external_issues.exists():
        raise RuntimeError(
            "Reset stopped: school inventory has issues linked to other students. "
            "Review those records before resetting."
        )

    payment_scope = Q(guardian__school=school)
    if student_ids:
        payment_scope |= (
            Q(student_id__in=student_ids)
            | Q(allocations__student_fee__student_id__in=student_ids)
        )

    scoped_payments = Payment.objects.filter(payment_scope).distinct()
    # Older versions of this demo seed generated REF- references and marked
    # synthetic payments in notes with SEED-. Recognise that explicit legacy
    # marker only within this school's payment scope.
    legacy_seed_payments = (
        Q(notes__startswith="SEED-26-T1-")
        | Q(notes__startswith="SEED-VOID-")
    )
    non_demo_payments = scoped_payments.exclude(
        reference_number__startswith="DEMO-"
    ).exclude(legacy_seed_payments)
    if non_demo_payments.exists():
        raise RuntimeError(
            "Reset stopped: this demo school has non-demo payment records. "
            "Review them manually before resetting; no student data was deleted."
        )

    # Remove dependent ledger rows first because allocations protect both
    # payment and fee records.
    if student_ids:
        PaymentAllocation.objects.filter(student_fee__student_id__in=student_ids).delete()
    scoped_payments.filter(
        Q(reference_number__startswith="DEMO-") | legacy_seed_payments
    ).delete()
    if student_ids:
        Student.objects.filter(id__in=student_ids).delete()

    # Term deletion cascades the school's historical academic/fee records.
    AcademicSession.objects.filter(school=school).delete()
    ClassTeacherAssignment.objects.filter(school=school).delete()
    SubjectTeacherAssignment.objects.filter(school=school).delete()
    ClassSubject.objects.filter(school=school).delete()
    AssessmentScheme.objects.filter(school=school).delete()
    FeeStructure.objects.filter(class_level__school=school).delete()
    InventoryItem.objects.filter(school=school).delete()
    FeeCategory.objects.filter(school=school).delete()
    BankAccount.objects.filter(school=school).delete()
    Guardian.objects.filter(school=school).delete()
    Subject.objects.filter(school=school).delete()
    ClassLevel.objects.filter(school=school).delete()
    # Demo staff accounts are retained so existing logins/passwords are not
    # unexpectedly destroyed; their profiles are reattached on the next run.


def ensure_staff(school):
    User = get_user_model()
    password = os.environ.get("DEMO_USER_PASSWORD")
    roles = [
        ("proprietor", "Proprietor", StaffProfile.ROLE_OWNER),
        ("bursar", "Bursar", StaffProfile.ROLE_BURSAR),
        ("registrar", "Registrar", StaffProfile.ROLE_REGISTRAR),
        ("headteacher", "Head Teacher", StaffProfile.ROLE_HEAD_TEACHER),
        ("teacher1", "Teacher One", StaffProfile.ROLE_TEACHER),
        ("teacher2", "Teacher Two", StaffProfile.ROLE_TEACHER),
        ("teacher3", "Teacher Three", StaffProfile.ROLE_TEACHER),
        ("viewer", "Auditor", StaffProfile.ROLE_VIEWER),
    ]
    result = []
    for suffix, full_name, role in roles:
        username = f"demo_mbc_{suffix}"
        user = User.objects.filter(username=username).first()
        newly_created = user is None
        if newly_created:
            if not password:
                raise RuntimeError(
                    "Set DEMO_USER_PASSWORD before creating demo staff accounts."
                )
            user = User.objects.create_user(
                username=username,
                password=password,
                email=f"{username}@matrixbolt.example",
                first_name=full_name.split()[0],
                last_name="Demo",
            )
        profile, profile_created = StaffProfile.objects.get_or_create(
            user=user,
            defaults={"school": school, "role": role},
        )
        if newly_created:
            profile.school = school
            profile.role = role
            profile.save(update_fields=["school", "role"])
        elif profile.school_id != school.id:
            raise RuntimeError(
                f"Username {username!r} already belongs to another or unassigned account. "
                "The existing account was not modified."
            )
        # Existing demo staff roles/passwords are left untouched on reruns.
        result.append(user)
    return {u.username.rsplit("_", 1)[-1]: u for u in result}


def ensure_terms(school):
    definitions = [
        ("2024/2025", [
            ("First Term", date(2024, 9, 16), date(2024, 12, 13)),
            ("Second Term", date(2025, 1, 13), date(2025, 4, 11)),
            ("Third Term", date(2025, 4, 28), date(2025, 7, 18)),
        ]),
        ("2025/2026", [
            ("First Term", date(2025, 9, 15), date(2025, 12, 12)),
            ("Second Term", date(2026, 1, 12), date(2026, 4, 10)),
            ("Third Term", date(2026, 4, 27), date(2026, 7, 17)),
        ]),
        ("2026/2027", [
            ("First Term", date(2026, 9, 14), date(2026, 12, 11)),
        ]),
    ]
    terms = []
    for session_name, term_defs in definitions:
        session, _ = AcademicSession.objects.get_or_create(school=school, name=session_name)
        for term_name, start, end in term_defs:
            term, _ = Term.objects.get_or_create(
                session=session, name=term_name,
                defaults={"term_commenced": start, "next_term_begins": end + timedelta(days=30)},
            )
            # Preserve existing dates and user edits on repeat runs.
            terms.append(term)
    current = terms[-1]
    Term.objects.filter(session__school=school).exclude(pk=current.pk).update(is_current=False)
    current.is_current = True
    current.save(update_fields=["is_current"])
    school.next_term_begins = current.next_term_begins
    school.save(update_fields=["next_term_begins"])
    return terms


def ensure_classes_and_subjects(school):
    classes = {}
    for name in class_names():
        classes[name], _ = ClassLevel.objects.get_or_create(school=school, name=name)
    subjects = {}
    for name in SUBJECTS:
        code = "".join(part[0] for part in name.split()).upper()[:8]
        subjects[name], _ = Subject.objects.get_or_create(
            school=school, name=name,
            defaults={"code": code, "credit_weight": Decimal("1.0"), "is_active": True},
        )
    return classes, subjects


def class_stage(name):
    return "JSS" if name.startswith("JSS") else "SS"


def class_year(name):
    match = re.search(r"\b([1-3])", name)
    if not match:
        raise ValueError(f"Could not determine year level from class name {name!r}.")
    return int(match.group(1))


def subjects_for_class(name, student_index=0):
    if class_stage(name) == "JSS":
        # Religious education is a choice; students are not forced to take both.
        religion = "Islamic Religious Studies" if student_index % 3 == 0 else "Christian Religious Studies"
        return [s for s in JSS_SUBJECTS if s not in (
            "Creative and Cultural Arts", "French", "Home Economics"
        )] + ["Creative and Cultural Arts", religion, "French", "Home Economics"]
    return SS_COMMON + SS_TRACKS[stream_track(name)]


def create_students(school, classes, guardians, students_per_class, rng):
    students_by_class = {name: [] for name in classes}
    guardian_list = list(guardians)
    serial = 1
    for class_name, class_obj in classes.items():
        for idx in range(students_per_class):
            admission = f"{ADMISSION_PREFIX}/{serial:05d}"
            guardian = guardian_list[(serial * 7) % len(guardian_list)] if serial % 9 else None
            student, created = Student.objects.get_or_create(
                admission_number=admission,
                defaults={
                    "class_level": class_obj,
                    "guardian": guardian,
                    "first_name": rng.choice(FIRST_NAMES),
                    "middle_name": rng.choice(FIRST_NAMES) if idx % 4 == 0 else "",
                    "last_name": rng.choice(SURNAMES),
                    "gender": Student.GENDER_FEMALE if idx % 2 else Student.GENDER_MALE,
                    "status": Student.STATUS_ACTIVE,
                },
            )
            # Admission numbers are globally unique. Never accidentally attach
            # another school's student to this demo cohort.
            if not created:
                belongs_to_school = bool(
                    student.class_level_id
                    and student.class_level.school_id == school.id
                )
                if not belongs_to_school or student.class_level_id != class_obj.id:
                    raise RuntimeError(
                        f"Admission number collision or class mismatch for {admission}. "
                        "No existing student record was modified."
                    )
            students_by_class[class_name].append(student)
            serial += 1
    return students_by_class


def build_enrolments(students_by_class, terms, classes):
    for class_name, students in students_by_class.items():
        current_index = class_year(class_name) + (3 if class_name.startswith("SS") else 0)
        for student in students:
            for term in terms:
                session_year = int(term.session.name[:4])
                years_back = 2026 - session_year
                historical_index = current_index - years_back
                if historical_index < 1:
                    # New entrants have no fabricated secondary-school history.
                    continue
                suffix = stream_suffix(class_name)
                if historical_index <= 3:
                    # JSS has A-C. Senior D (Commercial) students are
                    # represented as coming from JSS C in this synthetic history.
                    jss_suffix = "C" if suffix == "D" else suffix
                    historical_name = f"JSS {historical_index}{jss_suffix}"
                else:
                    track = stream_track(class_name)
                    historical_name = f"SS {historical_index - 3}{suffix} {track.title()}"
                historical_class = classes[historical_name]
                TermEnrollment.objects.get_or_create(
                    student=student, term=term,
                    defaults={
                        "class_level": historical_class,
                        "status": Student.STATUS_ACTIVE,
                    },
                )


def ensure_fees(school, classes, terms):
    categories = {}
    category_names = [
        ("Tuition", False), ("Development Levy", False), ("ICT and Laboratory", False),
        ("Examination Fee", False), ("Sports and Clubs", False),
        ("Excursion", True), ("Uniform", True), ("Textbooks", True),
        ("Transport", True),
    ]
    for name, optional in category_names:
        categories[name], _ = FeeCategory.objects.get_or_create(
            school=school, name=name,
            defaults={"is_optional": optional},
        )
    for class_name, cls in classes.items():
        year = class_year(class_name)
        base = 45000 if class_stage(class_name) == "JSS" else 55000
        for term in terms:
            for cat_name, _ in category_names:
                if cat_name in ("Excursion", "Uniform", "Textbooks", "Transport"):
                    continue
                amount = {
                    "Tuition": base,
                    "Development Levy": 12000 if year == 1 else 8000,
                    "ICT and Laboratory": 10000 if class_stage(class_name) == "SS" else 5000,
                    "Examination Fee": 5000,
                    "Sports and Clubs": 3500,
                }[cat_name]
                FeeStructure.objects.get_or_create(
                    class_level=cls, term=term, category=categories[cat_name],
                    defaults={"amount": money(amount)},
                )
    return categories


def ensure_student_fees(students_by_class, terms, categories, rng):
    fees = []
    for class_name, students in students_by_class.items():
        for student in students:
            for term in terms:
                enrollment = student.enrollments.filter(term=term).select_related("class_level").first()
                if enrollment is None:
                    continue
                enrolled_class = enrollment.class_level
                enrolled_name = enrolled_class.name
                year = class_year(enrolled_name)
                stage = class_stage(enrolled_name)
                base = 45000 if stage == "JSS" else 55000
                categories_to_bill = [
                    ("Tuition", base),
                    ("Development Levy", 12000 if year == 1 else 8000),
                    ("ICT and Laboratory", 10000 if stage == "SS" else 5000),
                    ("Examination Fee", 5000),
                    ("Sports and Clubs", 3500),
                ]
                if student.pk % 11 == 0:
                    categories_to_bill.append(("Excursion", 6000))
                if student.pk % 13 == 0:
                    categories_to_bill.append(("Textbooks", 9000))
                for cat_name, amount in categories_to_bill:
                    discount = ZERO
                    reason = ""
                    if cat_name == "Tuition" and student.pk % 29 == 0:
                        discount = money(amount * Decimal("0.15"))
                        reason = "Demo bursary support"
                    fee, _ = StudentFee.objects.get_or_create(
                        student=student, term=term, category=categories[cat_name],
                        defaults={
                            # The model's normal invoice generator uses only six
                            # random hex characters, which is too small for a
                            # large demo dataset. Use a stable, per-fee identifier
                            # so reruns remain idempotent and collisions are
                            # practically eliminated.
                            "invoice_number": (
                                "D-" + hashlib.sha256(
                                    f"tams-demo-fee:{student.pk}:{term.pk}:{categories[cat_name].pk}".encode("utf-8")
                                ).hexdigest()[:30].upper()
                            ),
                            "amount": money(amount),
                            "discount_amount": discount,
                            "discount_reason": reason,
                        },
                    )
                    fees.append(fee)
    return fees


def settle_fees(fees, bank_accounts, bursar, rng):
    # Several payment records per student/term; all allocations are bounded by
    # payment amount and outstanding fee balance.
    grouped = {}
    for fee in fees:
        grouped.setdefault((fee.student_id, fee.term_id), []).append(fee)
    methods = [Payment.METHOD_CASH, Payment.METHOD_TRANSFER, Payment.METHOD_POS]
    student_map = Student.objects.select_related("guardian").in_bulk(
        {student_id for student_id, _ in grouped}
    )
    paid_totals = dict(
        PaymentAllocation.objects.filter(
            student_fee__in=fees,
            payment__status=Payment.STATUS_ACTIVE,
        )
        .values("student_fee_id")
        .annotate(total=Sum("amount_allocated"))
        .values_list("student_fee_id", "total")
    )
    for (student_id, term_id), student_fees in grouped.items():
        student = student_map[student_id]
        pattern = student_id % 10
        if pattern in (0, 1):  # unpaid household
            continue
        if pattern in (2, 3, 4):  # part payment / instalments
            target_ratio = Decimal("0.35") if pattern == 2 else Decimal("0.65")
            instalments = 2
        elif pattern == 5:
            target_ratio, instalments = Decimal("0.85"), 2
        else:
            target_ratio, instalments = Decimal("1.00"), 1
        outstanding = []
        for fee in student_fees:
            paid = money(paid_totals.get(fee.id, ZERO))
            balance = max(ZERO, fee.net_amount - paid)
            if balance:
                outstanding.append([fee, balance])
        total_due = sum((b for _, b in outstanding), ZERO)
        to_pay = money(total_due * target_ratio)
        for instalment in range(instalments):
            if to_pay <= ZERO:
                break
            chunk = money(to_pay / Decimal(instalments - instalment))
            if chunk <= ZERO:
                break
            method = rng.choice(methods)
            bank = rng.choice(bank_accounts) if method == Payment.METHOD_TRANSFER else None
            payment, created = Payment.objects.get_or_create(
                reference_number=f"DEMO-{student_id}-{term_id}-{instalment+1}",
                defaults={
                    "student_id": student_id,
                    "guardian": student.guardian,
                    "payer_name": student.guardian.name if student.guardian_id else "Parent / Guardian",
                    "amount": chunk,
                    "payment_datetime": timezone.make_aware(datetime.combine(
                        date(2026, 9, 20) + timedelta(days=(student_id + instalment * 17) % 75),
                        datetime.min.time()
                    )),
                    "payment_method": method,
                    "bank_account": bank,
                    "recorded_by": bursar,
                    "notes": "Synthetic TAMS demo transaction",
                },
            )
            if not created:
                continue
            remaining = payment.amount
            for fee, balance in outstanding:
                allocation = min(balance, remaining)
                if allocation > ZERO:
                    PaymentAllocation.objects.create(
                        payment=payment, student_fee=fee, amount_allocated=allocation
                    )
                    balance -= allocation
                    remaining -= allocation
                if remaining <= ZERO:
                    break
            to_pay -= chunk


def seed_voided_payments(students_by_class, terms, proprietor):
    """Create a small, idempotent sample of voided demo transactions."""
    students = [student for group in students_by_class.values() for student in group]
    for student in students[::31]:
        term = next(
            (term for term in reversed(terms)
             if student.enrollments.filter(term=term).exists()),
            None,
        )
        if term is None:
            continue
        Payment.objects.get_or_create(
            reference_number=f"DEMO-VOID-{student.pk}-{term.pk}",
            defaults={
                "student": student,
                "guardian": student.guardian,
                "payer_name": student.guardian.name if student.guardian_id else "Parent / Guardian",
                "amount": money(5000 + (student.pk % 6) * 1000),
                "payment_datetime": timezone.make_aware(datetime.combine(
                    term.term_commenced or date(2026, 9, 14), datetime.min.time()
                )),
                "payment_method": Payment.METHOD_CASH,
                "recorded_by": proprietor,
                "status": Payment.STATUS_VOID,
                "voided_by": proprietor,
                "void_reason": "Synthetic demo transaction created as voided for demonstration.",
                "notes": "Synthetic demo transaction; voided for demonstration.",
            },
        )


def ensure_academic_setup(school, classes, subjects, terms, staff):
    teachers = [staff["teacher1"], staff["teacher2"], staff["teacher3"]]
    for term in terms:
        AssessmentScheme.objects.get_or_create(
            school=school, class_level=None, term=term,
            defaults={
                "max_ca1": Decimal("15.00"),
                "max_ca2": Decimal("15.00"),
                "max_exam": Decimal("70.00"),
                "midterm_uses_ca1_only": True,
            },
        )
        for class_name, cls in classes.items():
            stage = class_stage(class_name)
            common = JSS_SUBJECTS if stage == "JSS" else SS_COMMON + SS_TRACKS[stream_track(class_name)]
            for subject_name in common:
                ClassSubject.objects.get_or_create(
                    school=school, class_level=cls, subject=subjects[subject_name],
                    term=term, defaults={"is_compulsory": True},
                )
            ClassTeacherAssignment.objects.get_or_create(
                school=school, class_level=cls, term=term,
                teacher=teachers[classes[class_name].id % len(teachers)],
                defaults={"is_active": True, "start_date": term.term_commenced or date.today()},
            )
            for idx, subject_name in enumerate(
                JSS_SUBJECTS if stage == "JSS" else SS_COMMON + SS_TRACKS[stream_track(class_name)]
            ):
                SubjectTeacherAssignment.objects.get_or_create(
                    school=school, teacher=teachers[(idx + cls.id) % len(teachers)],
                    subject=subjects[subject_name], class_level=cls, term=term,
                    defaults={"is_active": True, "start_date": term.term_commenced or date.today()},
                )


def seed_subject_registrations_and_scores(students_by_class, subjects, terms, staff, rng):
    profile_by_index = ("high", "steady", "mixed", "support")
    for class_name, students in students_by_class.items():
        for term in terms:
            for index, student in enumerate(students):
                enrollment = student.enrollments.filter(term=term).select_related("class_level").first()
                if enrollment is None:
                    continue
                enrolled_class_name = enrollment.class_level.name
                stage = class_stage(enrolled_class_name)
                subject_names = subjects_for_class(enrolled_class_name, student.pk)
                # Every student gets a term-specific registration, with a small
                # number of elective differences to avoid identical transcripts.
                for subject_name in subject_names:
                    StudentSubject.objects.get_or_create(
                        student=student, subject=subjects[subject_name], term=term,
                        defaults={"is_active": True, "assigned_by": staff["registrar"]},
                    )
                profile = profile_by_index[(student.pk + term.id) % len(profile_by_index)]
                for subject_index, subject_name in enumerate(subject_names):
                    # Stable but varied profiles; scores are within the 15/15/70 scheme.
                    if profile == "high":
                        total = rng.randint(76, 96)
                    elif profile == "steady":
                        total = rng.randint(58, 78)
                    elif profile == "mixed":
                        total = rng.randint(42, 88) if subject_index % 3 == 0 else rng.randint(50, 72)
                    else:
                        total = rng.randint(28, 58)
                    ca1 = min(15, max(0, round(total * rng.uniform(0.10, 0.18))))
                    ca2 = min(15, max(0, round(total * rng.uniform(0.10, 0.18))))
                    exam = min(70, max(0, total - ca1 - ca2))
                    # A few genuine incomplete results exercise pending-subject states.
                    if (student.pk + subject_index + term.id) % 97 == 0:
                        exam_value = None
                    else:
                        exam_value = money(exam)
                    SubjectScore.objects.get_or_create(
                        student=student, subject=subjects[subject_name], term=term,
                        defaults={
                            "ca1_score": money(ca1),
                            "ca2_score": money(ca2),
                            "exam_score": exam_value,
                            "teacher_remark": rng.choice(REMARKS),
                            "entered_by": staff["teacher1"],
                            "updated_by": staff["teacher1"],
                        },
                    )
                TermReportRemark.objects.get_or_create(
                    student=student, term=term,
                    defaults={
                        "class_teacher_remark": rng.choice(REMARKS),
                        "principal_remark": "Continue to work hard and maintain good conduct.",
                        "updated_by": staff["headteacher"],
                    },
                )


def seed_attendance(students_by_class, terms, staff, rng):
    for class_name, students in students_by_class.items():
        for term in terms:
            enrolled_ids = {
                candidate.pk
                for candidate in students
                if candidate.enrollments.filter(term=term).exists()
            }
            if not enrolled_ids:
                continue
            start = term.term_commenced or date(2026, 9, 14)
            school_days = []
            cursor = start
            while len(school_days) < 40:
                if cursor.weekday() < 5:
                    school_days.append(cursor)
                cursor += timedelta(days=1)
            for student in students:
                if student.id not in enrolled_ids:
                    continue
                enrollment = student.enrollments.filter(term=term).first()
                if enrollment is None:
                    continue
                for day in school_days:
                    roll = rng.random()
                    if roll < 0.91:
                        status, units, note = DailyAttendance.STATUS_PRESENT, Decimal("2.0"), ""
                    elif roll < 0.95:
                        status, units, note = DailyAttendance.STATUS_HALF_DAY, Decimal("1.0"), "Left early"
                    elif roll < 0.985:
                        status, units, note = DailyAttendance.STATUS_ABSENT, ZERO, "Absent"
                    else:
                        status, units, note = DailyAttendance.STATUS_EXCUSED, ZERO, "Approved absence"
                    DailyAttendance.objects.get_or_create(
                        student=student, term=term, date=day,
                        defaults={
                            "class_level": enrollment.class_level,
                            "status": status,
                            "units_present": units,
                            "max_daily_units": Decimal("2.0"),
                            "note": note,
                            "recorded_by": staff["teacher1"],
                        },
                    )


def seed_inventory(school, categories, students_by_class, terms, staff):
    items = [
        ("School Tie", "UNIFORM", 3500, 180),
        ("Mathematics Textbook", "TEXT", 6500, 95),
        ("Laboratory Coat", "LAB", 9000, 55),
        ("Exercise Book Pack", "BOOK", 2500, 240),
        ("School Diary", "DIARY", 1800, 160),
    ]
    inventory = []
    for name, sku, price, qty in items:
        item, _ = InventoryItem.objects.get_or_create(
            sku=f"MBC-DEMO-{sku}",
            defaults={
                "school": school,
                "name": name,
                "unit_price": money(price),
                "stock_quantity": qty,
                "category": categories.get("Uniform" if sku == "UNIFORM" else "Textbooks"),
            },
        )
        if item.school_id != school.id:
            raise RuntimeError(f"Inventory SKU collision: {item.sku}")
        inventory.append(item)
    all_students = [s for group in students_by_class.values() for s in group]
    for idx, student in enumerate(all_students[::17]):
        item = inventory[idx % len(inventory)]
        term = terms[-1]
        existing_issue = InventoryIssue.objects.filter(
            item=item, student=student, term=term
        ).first()
        if existing_issue is None:
            issue = issue_inventory_to_student(
                item=item,
                student=student,
                quantity=1,
                term=term,
                issued_by=staff["bursar"],
                bill_student=True,
            )


def seed_interventions(school, students_by_class, subjects, terms, staff):
    all_students = [s for group in students_by_class.values() for s in group]
    for student in all_students:
        if student.pk % 23 == 0:
            class_name = student.class_level.name
            if class_stage(class_name) == "JSS":
                subject_name = "Mathematics"
            else:
                track_subject = {
                    "SCIENCE": "Physics",
                    "ARTS": "Government",
                    "COMMERCIAL": "Financial Accounting",
                }[stream_track(class_name)]
                subject_name = track_subject
            AcademicIntervention.objects.get_or_create(
                school=school, student=student, term=terms[-1],
                subject=subjects[subject_name],
                defaults={
                    "concern": "Needs additional practice with foundational concepts and multi-step questions.",
                    "action_plan": "Provide guided practice twice weekly and review progress after four weeks.",
                    "assigned_to": staff["teacher2"],
                    "review_date": date(2026, 11, 20),
                    "status": AcademicIntervention.STATUS_OPEN,
                    "created_by": staff["headteacher"],
                },
            )


@transaction.atomic
def run(args):
    rng = random.Random(RNG_SEED)
    school = get_or_create_school()
    if args.reset_demo_data:
        if args.school_name != SCHOOL_NAME:
            raise SystemExit("Reset is restricted to the exact built-in demo school name.")
        reset_demo_school(school)

    staff = ensure_staff(school)
    terms = ensure_terms(school)
    classes, subjects = ensure_classes_and_subjects(school)
    guardians = []
    for idx in range(max(30, args.students_per_class * 2)):
        guardian, _ = Guardian.objects.get_or_create(
            school=school,
            name=f"{rng.choice(FIRST_NAMES)} {rng.choice(SURNAMES)}",
            defaults={
                "phone_number": f"080{idx:08d}",
                "email": f"guardian{idx+1}@example.test" if idx % 3 == 0 else "",
            },
        )
        guardians.append(guardian)

    students_by_class = create_students(
        school, classes, guardians, args.students_per_class, rng
    )
    build_enrolments(students_by_class, terms, classes)
    categories = ensure_fees(school, classes, terms)
    fees = ensure_student_fees(students_by_class, terms, categories, rng)
    bank_accounts = []
    for bank_name, account_number in (
        ("Demo Bank", "0000000001"),
        ("Example Microfinance Bank", "0000000002"),
    ):
        account, _ = BankAccount.objects.get_or_create(
            school=school, bank_name=bank_name, account_number=account_number,
            defaults={"account_name": "Matrix Bolt College Demo"},
        )
        bank_accounts.append(account)

    ensure_academic_setup(school, classes, subjects, terms, staff)
    seed_subject_registrations_and_scores(
        students_by_class, subjects, terms, staff, rng
    )
    seed_attendance(students_by_class, terms, staff, rng)
    settle_fees(fees, bank_accounts, staff["bursar"], rng)
    seed_voided_payments(students_by_class, terms, staff["proprietor"])
    seed_inventory(school, categories, students_by_class, terms, staff)
    seed_interventions(school, students_by_class, subjects, terms, staff)

    print("\nTAMS demo data is ready.")
    print(f"School: {school.name}")
    print(f"Class levels: {ClassLevel.objects.filter(school=school).count()}")
    print(f"Students: {Student.objects.filter(admission_number__startswith=f'{ADMISSION_PREFIX}/').count()}")
    print(f"Academic sessions: {AcademicSession.objects.filter(school=school).count()}")
    print(f"Terms: {Term.objects.filter(session__school=school).count()}")
    print(f"Student fees: {StudentFee.objects.filter(student__admission_number__startswith=f'{ADMISSION_PREFIX}/').count()}")
    print(f"Payments: {Payment.objects.filter(reference_number__startswith='DEMO-', student__admission_number__startswith=f'{ADMISSION_PREFIX}/').distinct().count()}")
    print(f"Scores: {SubjectScore.objects.filter(student__admission_number__startswith=f'{ADMISSION_PREFIX}/').count()}")
    print(f"Attendance records: {DailyAttendance.objects.filter(student__admission_number__startswith=f'{ADMISSION_PREFIX}/').count()}")
    print("\nDemo accounts (only newly created accounts receive the default password):")
    for username in [u.username for u in staff.values()]:
        print(f"  {username}")
    print("Existing staff passwords are preserved. Set DEMO_USER_PASSWORD before the first run.")
    print("These are synthetic records. Do not use them as real school or payment data.")


def parse_args():
    parser = argparse.ArgumentParser(description="Create realistic TAMS Nigerian secondary-school demo data.")
    parser.add_argument(
        "--students-per-class", type=int, default=40,
        help="Number of students in each actual class arm/stream (default: 40 per class).",
    )
    parser.add_argument("--school-name", default=SCHOOL_NAME)
    parser.add_argument(
        "--reset-demo-data", action="store_true",
        help="Delete and rebuild only the built-in Matrix Bolt College demo data.",
    )
    args = parser.parse_args()
    if not 8 <= args.students_per_class <= 80:
        parser.error("--students-per-class must be between 8 and 80.")
    if args.school_name != SCHOOL_NAME:
        parser.error("This version intentionally targets only the built-in demo school.")
    return args


if __name__ == "__main__":
    run(parse_args())

