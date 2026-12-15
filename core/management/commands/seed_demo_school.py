from datetime import date, timedelta
from decimal import Decimal
import random

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from core.models import (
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
from core.services import (
    ZERO,
    get_student_fee_balance,
    issue_inventory_to_student,
    sync_student_latest_snapshot,
    void_payment,
)

User = get_user_model()

DEMO_PASSWORD = "DemoPass123!"

FIRST_NAMES_MALE = [
    "Oluwaseun", "Chinedu", "Yusuf", "Ayomide", "Chukwuebuka", "Tobi", "Somtochukwu",
    "Ibrahim", "Kelechi", "Femi", "Damilola", "Musa", "Emeka", "Adeola", "Segun",
    "Uche", "Tariq", "Babajide", "Obinna", "Victor", "Kunle", "Sadiq", "Kingsley", "Jide",
    "Idris", "Nonso", "Gbenga", "Abdullahi", "Rotimi", "Chibuzor", "Mubaraq", "Ridwan",
]

FIRST_NAMES_FEMALE = [
    "Temiloluwa", "Chidinma", "Zainab", "Halima", "Amaka", "Folasade", "Ngozi",
    "Aisha", "Simisola", "Chioma", "Maryam", "Inioluwa", "Adaeze", "Titilayo",
    "Khadijah", "Olamide", "Somadina", "Motunrayo", "Blessing", "Rukayat", "Ebere", "Funke",
    "Halimat", "Onyinye", "Morenike", "Hauwa", "Ifeoma", "Darasimi", "Boluwatife", "Zarah",
]

MIDDLE_NAMES = [
    "Tunde", "Grace", "Peter", "Aisha", "Tariq", "Daniel", "Zara", "David",
    "Ruth", "Paul", "Olu", "Chidi", "Bola", "Sani", "Kemi", "Nnamdi", "Ayo", "Fatima",
]

SURNAMES = [
    "Adebayo", "Okafor", "Ibrahim", "Balogun", "Eze", "Danladi", "Adeyemi",
    "Nwosu", "Abubakar", "Ogunleye", "Nwachukwu", "Suleiman", "Ajayi", "Okonkwo",
    "Bello", "Onwuka", "Alabi", "Usman", "Fasanya", "Chukwu", "Ojo", "Umeh", "Lawal",
]

TITLES = ["Mr.", "Mrs.", "Chief", "Dr.", "Alhaji", "Engr.", "Barr.", "Pastor"]

CLASS_ARMS = [
    "JSS 1A", "JSS 1B",
    "JSS 2A", "JSS 2B",
    "JSS 3A", "JSS 3B",
    "SS 1A", "SS 1B",
    "SS 2A", "SS 2B",
    "SS 3A", "SS 3B",
]

BASE_LEVEL_BY_ARM = {
    "JSS 1A": "JSS 1", "JSS 1B": "JSS 1",
    "JSS 2A": "JSS 2", "JSS 2B": "JSS 2",
    "JSS 3A": "JSS 3", "JSS 3B": "JSS 3",
    "SS 1A": "SS 1", "SS 1B": "SS 1",
    "SS 2A": "SS 2", "SS 2B": "SS 2",
    "SS 3A": "SS 3", "SS 3B": "SS 3",
}


def _get_or_create_student_fee(student, term, category, amount, discount=ZERO, reason=""):
    fee, created = StudentFee.objects.get_or_create(
        student=student,
        term=term,
        category=category,
        defaults={
            "amount": amount,
            "discount_amount": discount,
            "discount_reason": reason,
        },
    )
    if not created:
        fee.amount = amount
        fee.discount_amount = discount
        fee.discount_reason = reason
    fee.full_clean()
    fee.save()
    return fee


def _allocate_exact_to_student(
    student,
    total_amount,
    payment_method,
    bank_account,
    payer_name,
    recorded_by,
    notes,
    allocations_plan,
):
    payment = Payment.objects.create(
        student=student,
        guardian=student.guardian,
        payer_name=payer_name,
        amount=total_amount,
        payment_method=payment_method,
        bank_account=bank_account,
        recorded_by=recorded_by,
        notes=notes,
    )
    allocated_sum = ZERO
    for fee, amt in allocations_plan:
        if amt <= ZERO:
            continue
        rem = get_student_fee_balance(fee)
        if amt > rem:
            raise ValueError(f"Cannot allocate {amt} to {fee} (remaining balance: {rem})")
        alloc = PaymentAllocation(
            payment=payment,
            student_fee=fee,
            amount_allocated=amt,
        )
        alloc.full_clean()
        alloc.save()
        allocated_sum += amt

    if allocated_sum != total_amount:
        raise ValueError(
            f"Allocation mismatch on {payment.reference_number}: paid {total_amount}, allocated {allocated_sum}"
        )
    return payment


def _settle_term_fees(student, term, fee_map, rng, transfer_banks, staff_user, tag, mode="full"):
    created_fees = []
    for cat, amt, disc, reason in fee_map:
        f = _get_or_create_student_fee(student, term, cat, amt, disc, reason)
        created_fees.append(f)

    if mode == "unpaid" or Payment.objects.filter(notes__contains=tag).exists():
        return created_fees

    method_cycle = [
        Payment.METHOD_TRANSFER,
        Payment.METHOD_POS,
        Payment.METHOD_CASH,
        Payment.METHOD_PAYSTACK,
    ]
    method = rng.choice(method_cycle)
    bank = rng.choice(transfer_banks) if method == Payment.METHOD_TRANSFER else None

    if mode == "full":
        plan = [(f, get_student_fee_balance(f)) for f in created_fees if get_student_fee_balance(f) > ZERO]
        total_pay = sum((a for _, a in plan), ZERO)
    elif mode == "partial":
        primary = created_fees[0]
        rem = get_student_fee_balance(primary)
        part = (rem * Decimal("0.50")).quantize(Decimal("100.00"))
        if part <= ZERO or part >= rem:
            part = (rem / Decimal("2")).quantize(Decimal("0.01"))
        plan = [(primary, part)] if part > ZERO else []
        total_pay = part
    else:
        plan = []
        total_pay = ZERO

    if total_pay > ZERO and plan:
        _allocate_exact_to_student(
            student=student,
            total_amount=total_pay,
            payment_method=method,
            bank_account=bank,
            payer_name=student.guardian.name,
            recorded_by=staff_user,
            notes=f"{tag}: {term} settlement ({mode})",
            allocations_plan=plan,
        )

    return created_fees


def _ensure_staff_user(username, first_name, last_name, email, role, school, is_superuser=False):
    user, _ = User.objects.get_or_create(
        username=username,
        defaults={
            "first_name": first_name,
            "last_name": last_name,
            "email": email,
            "is_staff": True,
            "is_superuser": is_superuser,
        },
    )
    user.first_name = first_name
    user.last_name = last_name
    user.email = email
    user.set_password(DEMO_PASSWORD)
    user.is_staff = True
    if is_superuser:
        user.is_superuser = True
    user.save()

    profile, _ = StaffProfile.objects.get_or_create(user=user)
    profile.school = school
    profile.role = role
    profile.save()
    return user


def _seed_binary_attendance_for_class_term(
    class_level: ClassLevel,
    term: Term,
    students: list[Student],
    start_monday: date,
    num_weeks: int,
    actor,
    rng: random.Random,
):
    if not students:
        return
    for w in range(num_weeks):
        wk_start = start_monday + timedelta(days=7 * w)
        for day_offset in range(5):
            d = wk_start + timedelta(days=day_offset)
            for st in students:
                is_present = rng.random() < 0.89
                status_val = DailyAttendance.STATUS_PRESENT if is_present else DailyAttendance.STATUS_ABSENT
                units = Decimal("2.0") if is_present else Decimal("0.0")
                note_val = "" if is_present else "Absent"

                DailyAttendance.objects.update_or_create(
                    student=st,
                    term=term,
                    date=d,
                    defaults={
                        "class_level": class_level,
                        "status": status_val,
                        "units_present": units,
                        "max_daily_units": Decimal("2.0"),
                        "note": note_val,
                        "recorded_by": actor,
                    },
                )


def _pick_archetype(student_idx: int, rng: random.Random) -> str:
    roll = rng.random()
    if student_idx % 7 == 0 or roll < 0.18:
        return "high"
    if roll < 0.53:
        return "steady"
    if roll < 0.82:
        return "mixed"
    return "struggling"


def _seed_scores_for_term(
    student: Student,
    term: Term,
    registered_subjects: list[Subject],
    scheme: AssessmentScheme,
    actor,
    rng: random.Random,
    archetype: str = "steady",
) -> list[Decimal]:
    max_ca1 = float(scheme.max_ca1 or Decimal("15.00"))
    max_ca2 = float(scheme.max_ca2 or Decimal("15.00"))
    max_exam = float(scheme.max_exam or Decimal("70.00"))
    total_max = max_ca1 + max_ca2 + max_exam

    bands_by_arch = {
        "high": [(0.75, 0.95), (0.66, 0.86), (0.58, 0.78)],
        "steady": [(0.62, 0.78), (0.52, 0.72), (0.45, 0.65)],
        "mixed": [(0.76, 0.90), (0.50, 0.68), (0.28, 0.49)],
        "struggling": [(0.45, 0.62), (0.34, 0.50), (0.20, 0.42)],
    }
    weights_by_arch = {
        "high": [0.55, 0.30, 0.15],
        "steady": [0.25, 0.50, 0.25],
        "mixed": [0.30, 0.35, 0.35],
        "struggling": [0.15, 0.35, 0.50],
    }

    bands = bands_by_arch[archetype]
    weights = weights_by_arch[archetype]
    totals_generated = []

    for subj in registered_subjects:
        low_pct, high_pct = rng.choices(bands, weights=weights, k=1)[0]
        target_pct = max(0.18, min(0.96, rng.uniform(low_pct, high_pct) + rng.uniform(-0.04, 0.04)))
        target_total = round(target_pct * total_max, 1)

        ca1_ratio = min(1.0, max(0.20, target_pct * rng.uniform(0.88, 1.12)))
        ca2_ratio = min(1.0, max(0.20, target_pct * rng.uniform(0.85, 1.12)))
        ca1 = Decimal(str(round(min(max_ca1, max_ca1 * ca1_ratio), 1)))
        ca2 = Decimal(str(round(min(max_ca2, max_ca2 * ca2_ratio), 1)))

        ca_sum = float(ca1 + ca2)
        if ca_sum > target_total:
            scale = target_total / ca_sum if ca_sum > 0 else 0.0
            ca1 = Decimal(str(round(float(ca1) * scale, 1)))
            ca2 = Decimal(str(round(float(ca2) * scale, 1)))
            ca_sum = float(ca1 + ca2)

        exam = Decimal(str(round(min(max_exam, max(0.0, target_total - ca_sum)), 1)))

        score_obj, _ = SubjectScore.objects.get_or_create(
            student=student,
            subject=subj,
            term=term,
            defaults={"entered_by": actor},
        )
        score_obj.ca1_score = ca1
        score_obj.ca2_score = ca2
        score_obj.exam_score = exam
        if not score_obj.entered_by:
            score_obj.entered_by = actor
        score_obj.updated_by = actor
        score_obj.save()

        totals_generated.append(ca1 + ca2 + exam)

    return totals_generated


def _remarks_for_average(avg_pct: float) -> tuple[str, str]:
    if avg_pct >= 75.0:
        return (
            "Consistently strong grasp of topics, active class participation, and exemplary conduct.",
            "Outstanding academic performance at Matrix Bolt College. Keep up the high standards.",
        )
    if avg_pct >= 60.0:
        return (
            "Good effort and steady progress across most subjects; can push for more A1s.",
            "Solid result. Maintain consistency and aim for distinction in core subjects.",
        )
    if avg_pct >= 50.0:
        return (
            "Fair performance overall; needs more practice in weaker topic areas and timely assignments.",
            "Satisfactory standing. Focus on closing gaps in lower-scoring subjects.",
        )
    return (
        "Struggling in key subjects; requires closer attention to class notes, drills, and revision.",
        "Below expected standard. Extra academic support and guardian follow-up advised.",
    )


@transaction.atomic
def run_seed(student_count: int = 240, reset: bool = False):
    rng = random.Random(20261209)

    school, _ = School.objects.get_or_create(
        name="Matrix Bolt College",
        defaults={
            "address": "24 Innovation Crescent, Wuse II, Abuja FCT | matrixbolttech.com",
            "enable_bursary_module": True,
            "enable_academics_module": True,
        },
    )
    school.address = "24 Innovation Crescent, Wuse II, Abuja FCT | matrixbolttech.com"
    school.enable_bursary_module = True
    school.enable_academics_module = True
    school.save()

    owner_user = _ensure_staff_user(
        "matrix.owner", "Adebayo", "Fasanya", "owner@matrixbolttech.com",
        StaffProfile.ROLE_OWNER, school, is_superuser=True,
    )
    bursar_user = _ensure_staff_user(
        "matrix.bursar", "Chinedu", "Okonkwo", "bursar@matrixbolttech.com",
        StaffProfile.ROLE_BURSAR, school,
    )
    registrar_user = _ensure_staff_user(
        "matrix.registrar", "Hauwa", "Suleiman", "registrar@matrixbolttech.com",
        StaffProfile.ROLE_REGISTRAR, school,
    )
    head_teacher_user = _ensure_staff_user(
        "matrix.head", "Folasade", "Adeyemi", "headteacher@matrixbolttech.com",
        StaffProfile.ROLE_HEAD_TEACHER, school,
    )
    viewer_user = _ensure_staff_user(
        "matrix.auditor", "Rotimi", "Alabi", "auditor@matrixbolttech.com",
        StaffProfile.ROLE_VIEWER, school,
    )

    teacher_specs = [
        ("tunde.balogun", "Tunde", "Balogun", "tunde.balogun@matrixbolttech.com"),
        ("grace.nwosu", "Grace", "Nwosu", "grace.nwosu@matrixbolttech.com"),
        ("ibrahim.danladi", "Ibrahim", "Danladi", "ibrahim.danladi@matrixbolttech.com"),
        ("oluwaseun.ogunleye", "Oluwaseun", "Ogunleye", "oluwaseun.ogunleye@matrixbolttech.com"),
        ("chioma.eze", "Chioma", "Eze", "chioma.eze@matrixbolttech.com"),
        ("yusuf.abubakar", "Yusuf", "Abubakar", "yusuf.abubakar@matrixbolttech.com"),
        ("damilola.ajayi", "Damilola", "Ajayi", "damilola.ajayi@matrixbolttech.com"),
        ("kelechi.umeh", "Kelechi", "Umeh", "kelechi.umeh@matrixbolttech.com"),
        ("funke.alabi", "Funke", "Alabi", "funke.alabi@matrixbolttech.com"),
        ("musa.garba", "Musa", "Garba", "musa.garba@matrixbolttech.com"),
        ("ngozi.okafor", "Ngozi", "Okafor", "ngozi.okafor@matrixbolttech.com"),
        ("segun.adebayo", "Segun", "Adebayo", "segun.adebayo@matrixbolttech.com"),
        ("amina.bello", "Amina", "Bello", "amina.bello@matrixbolttech.com"),
    ]
    teachers = {}
    for uname, fn, ln, email in teacher_specs:
        teachers[uname] = _ensure_staff_user(
            uname, fn, ln, email, StaffProfile.ROLE_TEACHER, school
        )

    session_26_27, _ = AcademicSession.objects.get_or_create(school=school, name="2026/2027")
    first_term, _ = Term.objects.get_or_create(session=session_26_27, name="First Term")
    if hasattr(first_term, "is_current"):
        first_term.is_current = True
    if hasattr(first_term, "next_term_begins") and not first_term.next_term_begins:
        first_term.next_term_begins = date(2027, 1, 11)
    first_term.save()

    classes = {}
    for arm_name in CLASS_ARMS:
        cls_obj, _ = ClassLevel.objects.get_or_create(school=school, name=arm_name)
        classes[arm_name] = cls_obj

    scheme, _ = AssessmentScheme.objects.get_or_create(
        school=school,
        class_level=None,
        term=None,
        defaults={
            "max_ca1": Decimal("15.00"),
            "max_ca2": Decimal("15.00"),
            "max_exam": Decimal("70.00"),
            "midterm_uses_ca1_only": True,
        },
    )

    subject_defs = [
        ("Mathematics", "MTH", Decimal("2.0")),
        ("English Language", "ENG", Decimal("2.0")),
        ("Basic Science", "BSC", Decimal("1.5")),
        ("Civic & Social Studies", "CSS", Decimal("1.0")),
        ("Physics", "PHY", Decimal("2.0")),
        ("Chemistry", "CHM", Decimal("1.5")),
        ("Biology", "BIO", Decimal("1.5")),
        ("Further Mathematics", "FTH", Decimal("1.5")),
        ("Economics", "ECO", Decimal("1.5")),
        ("Government & Literature", "GOV", Decimal("1.5")),
        ("Computer & ICT", "ICT", Decimal("1.0")),
    ]
    subjects = {}
    for sname, scode, sweight in subject_defs:
        s_obj, _ = Subject.objects.get_or_create(
            school=school,
            name=sname,
            defaults={"code": scode, "credit_weight": sweight, "is_active": True},
        )
        subjects[sname] = s_obj

    junior_compulsory = ["Mathematics", "English Language", "Basic Science", "Civic & Social Studies"]
    senior_compulsory = ["Mathematics", "English Language"]
    for arm_name, cls_obj in classes.items():
        base_lvl = BASE_LEVEL_BY_ARM[arm_name]
        comp_names = junior_compulsory if base_lvl.startswith("JSS") else senior_compulsory
        for sname in comp_names:
            ClassSubject.objects.get_or_create(
                school=school,
                class_level=cls_obj,
                subject=subjects[sname],
                term=None,
                defaults={"is_compulsory": True},
            )

    ct_roster_map = {
        "JSS 1A": teachers["grace.nwosu"],
        "JSS 1B": teachers["ibrahim.danladi"],
        "JSS 2A": teachers["tunde.balogun"],
        "JSS 2B": teachers["chioma.eze"],
        "JSS 3A": teachers["funke.alabi"],
        "JSS 3B": teachers["yusuf.abubakar"],
        "SS 1A": teachers["oluwaseun.ogunleye"],
        "SS 1B": teachers["ngozi.okafor"],
        "SS 2A": teachers["musa.garba"],
        "SS 2B": teachers["amina.bello"],
        "SS 3A": teachers["segun.adebayo"],
        "SS 3B": teachers["kelechi.umeh"],
    }
    for arm_name, t_user in ct_roster_map.items():
        ClassTeacherAssignment.objects.get_or_create(
            school=school,
            class_level=classes[arm_name],
            term=first_term,
            teacher=t_user,
            is_active=True,
            defaults={
                "start_date": date(2026, 9, 14),
                "handover_note": f"Class teacher for {arm_name}",
            },
        )

    ClassTeacherAssignment.objects.get_or_create(
        school=school,
        class_level=classes["JSS 1A"],
        term=first_term,
        teacher=teachers["kelechi.umeh"],
        is_active=False,
        defaults={
            "start_date": date(2026, 9, 14),
            "end_date": date(2026, 10, 23),
            "handover_note": "Handed over mid-term to Grace Nwosu",
        },
    )

    subject_teacher_plan = [
        (teachers["tunde.balogun"], subjects["Mathematics"], CLASS_ARMS),
        (teachers["grace.nwosu"], subjects["English Language"], CLASS_ARMS),
        (teachers["ibrahim.danladi"], subjects["Basic Science"], ["JSS 1A", "JSS 1B", "JSS 2A", "JSS 2B", "JSS 3A", "JSS 3B"]),
        (teachers["chioma.eze"], subjects["Civic & Social Studies"], ["JSS 1A", "JSS 1B", "JSS 2A", "JSS 2B", "JSS 3A", "JSS 3B"]),
        (teachers["oluwaseun.ogunleye"], subjects["Physics"], ["SS 1A", "SS 1B", "SS 2A", "SS 2B", "SS 3A", "SS 3B"]),
        (teachers["ibrahim.danladi"], subjects["Chemistry"], ["SS 1A", "SS 1B", "SS 2A", "SS 2B", "SS 3A", "SS 3B"]),
        (teachers["ibrahim.danladi"], subjects["Biology"], ["SS 1A", "SS 1B", "SS 2A", "SS 2B", "SS 3A", "SS 3B"]),
        (teachers["tunde.balogun"], subjects["Further Mathematics"], ["SS 1A", "SS 1B", "SS 2A", "SS 2B", "SS 3A", "SS 3B"]),
        (teachers["yusuf.abubakar"], subjects["Economics"], ["SS 1A", "SS 1B", "SS 2A", "SS 2B", "SS 3A", "SS 3B"]),
        (teachers["chioma.eze"], subjects["Government & Literature"], ["SS 1A", "SS 1B", "SS 2A", "SS 2B", "SS 3A", "SS 3B"]),
        (teachers["damilola.ajayi"], subjects["Computer & ICT"], CLASS_ARMS),
    ]
    for t_user, subj_obj, arm_list in subject_teacher_plan:
        for arm_name in arm_list:
            SubjectTeacherAssignment.objects.get_or_create(
                school=school,
                teacher=t_user,
                subject=subj_obj,
                class_level=classes[arm_name],
                term=first_term,
                is_active=True,
                defaults={
                    "start_date": date(2026, 9, 14),
                    "handover_note": f"{subj_obj.name} ({arm_name})",
                },
            )

    categories_spec = [
        ("Tuition Fee", False, None),
        ("Development Levy", False, None),
        ("ICT & Laboratory Fee", False, None),
        ("School Bus (Transport)", True, None),
        ("Uniforms & Textbooks", True, None),
        ("Excursion & Club Dues", True, None),
    ]
    categories = {}
    for cat_name, is_opt, parent in categories_spec:
        cat_obj, _ = FeeCategory.objects.get_or_create(
            school=school,
            name=cat_name,
            defaults={"is_optional": is_opt, "parent_category": parent},
        )
        categories[cat_name] = cat_obj

    tuition_by_level = {
        "JSS 1": Decimal("145000.00"),
        "JSS 2": Decimal("150000.00"),
        "JSS 3": Decimal("165000.00"),
        "SS 1": Decimal("185000.00"),
        "SS 2": Decimal("190000.00"),
        "SS 3": Decimal("210000.00"),
    }

    for arm_name, cls_obj in classes.items():
        base_lvl = BASE_LEVEL_BY_ARM[arm_name]
        FeeStructure.objects.get_or_create(
            class_level=cls_obj,
            term=first_term,
            category=categories["Tuition Fee"],
            defaults={"amount": tuition_by_level[base_lvl]},
        )
        FeeStructure.objects.get_or_create(
            class_level=cls_obj,
            term=first_term,
            category=categories["Development Levy"],
            defaults={"amount": Decimal("25000.00")},
        )
        FeeStructure.objects.get_or_create(
            class_level=cls_obj,
            term=first_term,
            category=categories["ICT & Laboratory Fee"],
            defaults={"amount": Decimal("15000.00")},
        )
        FeeStructure.objects.get_or_create(
            class_level=cls_obj,
            term=first_term,
            category=categories["School Bus (Transport)"],
            defaults={"amount": Decimal("45000.00")},
        )

    gtbank, _ = BankAccount.objects.get_or_create(
        school=school,
        bank_name="GTBank",
        account_number="0418293012",
        defaults={"account_name": "Matrix Bolt College - Tuition", "is_active": True},
    )
    zenith, _ = BankAccount.objects.get_or_create(
        school=school,
        bank_name="Zenith Bank",
        account_number="1229048175",
        defaults={"account_name": "Matrix Bolt College - Levies", "is_active": True},
    )
    access, _ = BankAccount.objects.get_or_create(
        school=school,
        bank_name="Access Bank",
        account_number="0098765432",
        defaults={"account_name": "Matrix Bolt College - Operations", "is_active": True},
    )
    transfer_banks = [gtbank, zenith, access]

    guardians = []
    for g_idx in range(1, 121):
        surname = SURNAMES[(g_idx - 1) % len(SURNAMES)]
        g_first = rng.choice(FIRST_NAMES_MALE + FIRST_NAMES_FEMALE)
        title = TITLES[(g_idx - 1) % len(TITLES)]
        g_name = f"{title} {g_first} {surname}"
        phone = f"080{rng.randint(10000000, 99999999)}"
        email = f"{g_first.lower()}.{surname.lower()}{g_idx}@example.ng"
        g_obj, _ = Guardian.objects.get_or_create(
            school=school,
            name=g_name,
            defaults={"phone_number": phone, "email": email},
        )
        guardians.append(g_obj)

    if reset:
        SubjectScore.objects.filter(term=first_term).delete()
        DailyAttendance.objects.filter(term=first_term).delete()
        TermReportRemark.objects.filter(term=first_term).delete()

    def _assign_varied_subjects_for_student(st: Student, arm_name: str, student_idx: int):
        base_lvl = BASE_LEVEL_BY_ARM[arm_name]
        chosen = []
        if base_lvl.startswith("JSS"):
            chosen = [
                subjects["Mathematics"],
                subjects["English Language"],
                subjects["Basic Science"],
                subjects["Civic & Social Studies"],
            ]
            if student_idx % 2 == 0:
                chosen.append(subjects["Computer & ICT"])
            if student_idx % 3 == 0:
                chosen.append(subjects["Economics"])
        else:
            chosen = [subjects["Mathematics"], subjects["English Language"]]
            track = student_idx % 3
            if track == 0:
                chosen.extend([
                    subjects["Physics"],
                    subjects["Chemistry"],
                    subjects["Biology"],
                    subjects["Further Mathematics"],
                ])
            elif track == 1:
                chosen.extend([
                    subjects["Economics"],
                    subjects["Government & Literature"],
                    subjects["Computer & ICT"],
                    subjects["Biology"],
                ])
            else:
                chosen.extend([
                    subjects["Physics"],
                    subjects["Chemistry"],
                    subjects["Computer & ICT"],
                    subjects["Economics"],
                ])

        chosen_ids = {s.id for s in chosen}
        StudentSubject.objects.filter(student=st, term=None).exclude(subject_id__in=chosen_ids).update(is_active=False)
        for subj_obj in chosen:
            StudentSubject.objects.update_or_create(
                student=st,
                subject=subj_obj,
                term=None,
                defaults={"is_active": True, "assigned_by": registrar_user},
            )
        return chosen

    students_by_arm = {arm: [] for arm in CLASS_ARMS}
    created_students = []

    for i in range(1, student_count + 1):
        adm = f"MBC/2026/{i:03d}"
        arm_name = CLASS_ARMS[(i - 1) % len(CLASS_ARMS)]
        base_lvl = BASE_LEVEL_BY_ARM[arm_name]
        guardian = guardians[(i - 1) % len(guardians)]
        guardian_surname = guardian.name.split()[-1]

        is_female = (i % 2 == 0)
        gender_val = Student.GENDER_FEMALE if is_female else Student.GENDER_MALE
        first_name = rng.choice(FIRST_NAMES_FEMALE if is_female else FIRST_NAMES_MALE)
        middle_name = rng.choice(MIDDLE_NAMES)
        last_name = guardian_surname if (i % 3 == 0) else rng.choice(SURNAMES)

        is_withdrawn = (i % 30 == 0)
        status_val = Student.STATUS_WITHDRAWN if is_withdrawn else Student.STATUS_ACTIVE

        student, _ = Student.objects.get_or_create(
            admission_number=adm,
            defaults={
                "first_name": first_name,
                "middle_name": middle_name,
                "last_name": last_name,
                "gender": gender_val,
                "class_level": classes[arm_name],
                "guardian": guardian,
                "status": status_val,
            },
        )
        updates = []
        if student.class_level_id != classes[arm_name].id:
            student.class_level = classes[arm_name]
            updates.append("class_level")
        if student.status != status_val:
            student.status = status_val
            updates.append("status")
        if getattr(student, "gender", None) != gender_val:
            student.gender = gender_val
            updates.append("gender")
        if updates:
            student.save(update_fields=updates)

        TermEnrollment.objects.update_or_create(
            student=student,
            term=first_term,
            defaults={
                "class_level": classes[arm_name],
                "status": status_val,
                "carried_from_term": None,
            },
        )
        sync_student_latest_snapshot(student)

        if not is_withdrawn:
            students_by_arm[arm_name].append(student)
            reg_subjects = _assign_varied_subjects_for_student(student, arm_name, i)
            archetype = _pick_archetype(i, rng)
            generated_totals = _seed_scores_for_term(
                student,
                first_term,
                reg_subjects,
                scheme,
                teachers["tunde.balogun"],
                rng,
                archetype=archetype,
            )
            avg_score = (
                float(sum(generated_totals, ZERO)) / len(generated_totals)
                if generated_totals
                else 0.0
            )
            ct_remark, pr_remark = _remarks_for_average(avg_score)
            TermReportRemark.objects.update_or_create(
                student=student,
                term=first_term,
                defaults={
                    "class_teacher_remark": ct_remark,
                    "principal_remark": pr_remark,
                    "updated_by": head_teacher_user,
                },
            )

        tuition_amt = tuition_by_level[base_lvl]
        disc = Decimal("15000.00") if i % 10 == 0 else ZERO
        reason = "Sibling Discount" if disc > ZERO else ""

        student_fees = [
            (categories["Tuition Fee"], tuition_amt, disc, reason),
            (categories["Development Levy"], Decimal("25000.00"), ZERO, ""),
        ]
        if i % 2 == 0:
            student_fees.append((categories["ICT & Laboratory Fee"], Decimal("15000.00"), ZERO, ""))
        if i % 3 == 0:
            student_fees.append((categories["School Bus (Transport)"], Decimal("45000.00"), ZERO, ""))

        bucket = i % 5
        pay_mode = "unpaid" if bucket == 0 else ("partial" if bucket == 1 else "full")
        _settle_term_fees(
            student,
            first_term,
            student_fees,
            rng,
            transfer_banks,
            bursar_user,
            tag=f"SEED-MBC-26-T1-{i:03d}",
            mode=pay_mode,
        )
        created_students.append(student)

    attendance_start_monday = date(2026, 11, 2)
    for arm_name, arm_students in students_by_arm.items():
        _seed_binary_attendance_for_class_term(
            class_level=classes[arm_name],
            term=first_term,
            students=arm_students,
            start_monday=attendance_start_monday,
            num_weeks=5,
            actor=ct_roster_map[arm_name],
            rng=rng,
        )

    st_eight = created_students[7]
    f8_t1 = StudentFee.objects.filter(
        student=st_eight, term=first_term, category=categories["Tuition Fee"]
    ).first()
    if f8_t1 and get_student_fee_balance(f8_t1) >= Decimal("20000.00"):
        void_ref = Payment.objects.filter(notes__contains="SEED-MBC-VOID-008").first()
        if not void_ref:
            void_ref = _allocate_exact_to_student(
                student=st_eight,
                total_amount=Decimal("20000.00"),
                payment_method=Payment.METHOD_TRANSFER,
                bank_account=access,
                payer_name=st_eight.guardian.name,
                recorded_by=bursar_user,
                notes="SEED-MBC-VOID-008: Duplicate transfer entry",
                allocations_plan=[(f8_t1, Decimal("20000.00"))],
            )
        if void_ref.status != Payment.STATUS_VOID:
            void_payment(
                void_ref,
                reason="Duplicate bank alert; reversed during daily reconciliation",
                voided_by=owner_user,
            )

    uniform_item, _ = InventoryItem.objects.get_or_create(
        school=school,
        name="Complete School Uniform (Shirt, Trouser/Skirt, Cardigan)",
        defaults={
            "category": categories["Uniforms & Textbooks"],
            "unit_price": Decimal("28000.00"),
            "stock_quantity": 220,
        },
    )
    InventoryItem.objects.get_or_create(
        school=school,
        name="House Sports Wear & Canvas Set",
        defaults={
            "category": categories["Uniforms & Textbooks"],
            "unit_price": Decimal("14500.00"),
            "stock_quantity": 8,
        },
    )
    workbook_item, _ = InventoryItem.objects.get_or_create(
        school=school,
        name="Textbook & Workbook Bundle",
        defaults={
            "category": categories["Uniforms & Textbooks"],
            "unit_price": Decimal("18000.00"),
            "stock_quantity": 180,
        },
    )

    first_student = created_students[0]
    third_student = created_students[2]
    if not first_student.inventory_issues.filter(item=uniform_item, term=first_term).exists():
        issue_inventory_to_student(
            item=uniform_item,
            student=first_student,
            quantity=1,
            term=first_term,
            issued_by=bursar_user,
            bill_student=False,
        )
    if not third_student.inventory_issues.filter(item=workbook_item, term=first_term).exists():
        issue_inventory_to_student(
            item=workbook_item,
            student=third_student,
            quantity=1,
            term=first_term,
            issued_by=bursar_user,
            bill_student=True,
        )

    return {
        "school": school.name,
        "session": session_26_27.name,
        "term": first_term.name,
        "students": Student.objects.count(),
        "active_students": Student.objects.filter(status=Student.STATUS_ACTIVE).count(),
        "scores": SubjectScore.objects.count(),
        "attendance": DailyAttendance.objects.count(),
    }


class Command(BaseCommand):
    help = "Seed Matrix Bolt College demo data for pitching and live testing."

    def add_arguments(self, parser):
        parser.add_argument(
            "--count",
            type=int,
            default=240,
            help="Number of students to seed across all 12 class arms (default: 240).",
        )
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Clear existing scores, attendance, and remarks for the current term before seeding.",
        )

    def handle(self, *args, **options):
        summary = run_seed(student_count=options["count"], reset=options["reset"])
        self.stdout.write(
            self.style.SUCCESS(
                f"Seeded {summary['school']} ({summary['session']} — {summary['term']}): "
                f"{summary['students']} students ({summary['active_students']} active), "
                f"{summary['scores']} scores, {summary['attendance']} attendance records."
            )
        )
        self.stdout.write(
            f"Demo login password for seeded staff accounts: {DEMO_PASSWORD} "
            f"(e.g., matrix.owner, matrix.bursar, matrix.registrar, matrix.head, matrix.auditor, tunde.balogun)"
        )