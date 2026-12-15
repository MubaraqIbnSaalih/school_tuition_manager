from datetime import date, timedelta
import argparse
import os
import random
import sys
from decimal import Decimal
from pathlib import Path
import django

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from django.contrib.auth import get_user_model  # noqa: E402
from django.core.files import File  # noqa: E402
from django.db import transaction  # noqa: E402

from core.models import (  # noqa: E402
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
from core.services import (  # noqa: E402
    ZERO,
    get_student_fee_balance,
    issue_inventory_to_student,
    sync_student_latest_snapshot,
    void_payment,
)

User = get_user_model()

FIRST_NAMES_MALE = [
    "Oluwaseun", "Chinedu", "Yusuf", "Ayomide", "Chukwuebuka", "Tobi", "Somtochukwu",
    "Ibrahim", "Kelechi", "Femi", "Damilola", "Musa", "Emeka", "Adeola", "Segun",
    "Uche", "Tariq", "Babajide", "Obinna", "Victor", "Kunle", "Sadiq", "Kingsley", "Jide",
    "Idris", "Nonso", "Gbenga", "Abdullahi", "Rotimi", "Chibuzor", "Mubaraq", "Sule",
]

FIRST_NAMES_FEMALE = [
    "Temiloluwa", "Chidinma", "Zainab", "Halima", "Amaka", "Folasade", "Ngozi",
    "Aisha", "Simisola", "Chioma", "Maryam", "Inioluwa", "Adaeze", "Titilayo",
    "Khadijah", "Olamide", "Somadina", "Motunrayo", "Blessing", "Rukayat", "Ebere", "Funke",
    "Halimat", "Onyinye", "Morenike", "Hauwa", "Ifeoma", "Darasimi", "Zarah", "Bolanle",
]

MIDDLE_NAMES = [
    "Tunde", "Grace", "Peter", "Aisha", "Tariq", "Daniel", "Zara", "David",
    "Ruth", "Paul", "Olu", "Chidi", "Bola", "Sani", "Kemi", "Nnamdi", "Ayo", "Fatima",
]

SURNAMES = [
    "Adebayo", "Okafor", "Ibrahim", "Balogun", "Eze", "Danladi", "Adeyemi",
    "Nwosu", "Abubakar", "Ogunleye", "Nwachukwu", "Suleiman", "Ajayi", "Okonkwo",
    "Bello", "Onwuka", "Alabi", "Usman", "Fasanya", "Chukwu", "Ojo", "Umeh",
    "Lawal", "Mohammed", "Olawale", "Ndiaye", "Bakare", "Igwe",
]

TITLES = ["Mr.", "Mrs.", "Chief", "Dr.", "Alhaji", "Engr.", "Barr.", "Pastor", "Hajia"]

SCHOOL_ADDRESSES = [
    "18 Bode Thomas Street, Surulere, Lagos State",
    "42 Aminu Kano Crescent, Wuse II, Abuja",
    "9 Ring Road, Challenge, Ibadan, Oyo State",
    "27 Wetheral Road, Owerri, Imo State",
    "15 Trans-Amadi Industrial Layout Road, Port Harcourt, Rivers State",
]

# 21 arms across JSS 1-3 and SS 1-3 (Science x2, Arts, Commercial per senior level)
CLASS_ARMS = [
    "JSS 1A", "JSS 1B", "JSS 1C",
    "JSS 2A", "JSS 2B", "JSS 2C",
    "JSS 3A", "JSS 3B", "JSS 3C",
    "SS 1A (Science)", "SS 1B (Science)", "SS 1C (Arts)", "SS 1D (Commercial)",
    "SS 2A (Science)", "SS 2B (Science)", "SS 2C (Arts)", "SS 2D (Commercial)",
    "SS 3A (Science)", "SS 3B (Science)", "SS 3C (Arts)", "SS 3D (Commercial)",
]

BASE_LEVEL_BY_ARM = {
    "JSS 1A": "JSS 1", "JSS 1B": "JSS 1", "JSS 1C": "JSS 1",
    "JSS 2A": "JSS 2", "JSS 2B": "JSS 2", "JSS 2C": "JSS 2",
    "JSS 3A": "JSS 3", "JSS 3B": "JSS 3", "JSS 3C": "JSS 3",
    "SS 1A (Science)": "SS 1", "SS 1B (Science)": "SS 1", "SS 1C (Arts)": "SS 1", "SS 1D (Commercial)": "SS 1",
    "SS 2A (Science)": "SS 2", "SS 2B (Science)": "SS 2", "SS 2C (Arts)": "SS 2", "SS 2D (Commercial)": "SS 2",
    "SS 3A (Science)": "SS 3", "SS 3B (Science)": "SS 3", "SS 3C (Arts)": "SS 3", "SS 3D (Commercial)": "SS 3",
}

TRACK_BY_ARM = {
    arm: ("SCIENCE" if "Science" in arm else ("ARTS" if "Arts" in arm else ("COMMERCIAL" if "Commercial" in arm else "JSS")))
    for arm in CLASS_ARMS
}


def _attach_logo_if_available(school: School, explicit_logo_path: str = ""):
    candidates = []
    if explicit_logo_path:
        candidates.append(Path(explicit_logo_path))
    candidates.extend([
        BASE_DIR / "static" / "img" / "matrix_bolt_logo.png",
        BASE_DIR / "static" / "img" / "logo.png",
        BASE_DIR / "static" / "images" / "logo.png",
        BASE_DIR / "media" / "logo.png",
    ])
    for path in candidates:
        if path.exists() and path.is_file():
            with path.open("rb") as f:
                school.logo.save(path.name, File(f), save=True)
            return path
    return None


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


def _ensure_staff_user(username, first_name, last_name, email, role, school):
    user, _ = User.objects.get_or_create(
        username=username,
        defaults={
            "first_name": first_name,
            "last_name": last_name,
            "email": email,
            "is_staff": True,
        },
    )
    user.first_name = first_name
    user.last_name = last_name
    user.email = email
    user.set_password("DemoPass123!")
    user.is_staff = True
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
    student_ids = [s.id for s in students]
    DailyAttendance.objects.filter(term=term, student_id__in=student_ids).delete()

    rows = []
    for w in range(num_weeks):
        wk_start = start_monday + timedelta(days=7 * w)
        for day_offset in range(5):
            d = wk_start + timedelta(days=day_offset)
            for st in students:
                is_present = rng.random() < 0.88
                rows.append(
                    DailyAttendance(
                        student=st,
                        term=term,
                        date=d,
                        class_level=class_level,
                        status=DailyAttendance.STATUS_PRESENT if is_present else DailyAttendance.STATUS_ABSENT,
                        units_present=Decimal("2.0") if is_present else Decimal("0.0"),
                        max_daily_units=Decimal("2.0"),
                        note="" if is_present else "Absent",
                        recorded_by=actor,
                    )
                )
    DailyAttendance.objects.bulk_create(rows, batch_size=1000)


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
        "high": [(0.74, 0.94), (0.66, 0.85), (0.58, 0.78)],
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
            "Outstanding academic performance. Keep up the high standards.",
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
def run_seed(student_count: int = 504, reset: bool = False, logo_path: str = ""):
    rng = random.Random(20261209)

    school, _ = School.objects.get_or_create(
        name="Matrix Bolt College",
        defaults={"address": rng.choice(SCHOOL_ADDRESSES)},
    )
    if not school.address:
        school.address = rng.choice(SCHOOL_ADDRESSES)
        school.save(update_fields=["address"])

    attached_logo = _attach_logo_if_available(school, logo_path)

    updated_school = False
    if hasattr(school, "enable_bursary_module") and not school.enable_bursary_module:
        school.enable_bursary_module = True
        updated_school = True
    if hasattr(school, "enable_academics_module") and not school.enable_academics_module:
        school.enable_academics_module = True
        updated_school = True
    if updated_school:
        school.save()

    owner_user = _ensure_staff_user(
        "adebayo.fasanya", "Adebayo", "Fasanya", "adebayo.fasanya@matrixboltcollege.edu.ng", StaffProfile.ROLE_OWNER, school
    )
    bursar_user = _ensure_staff_user(
        "chinedu.okonkwo", "Chinedu", "Okonkwo", "chinedu.okonkwo@matrixboltcollege.edu.ng", StaffProfile.ROLE_BURSAR, school
    )
    registrar_user = _ensure_staff_user(
        "hauwa.suleiman", "Hauwa", "Suleiman", "hauwa.suleiman@matrixboltcollege.edu.ng", StaffProfile.ROLE_REGISTRAR, school
    )
    head_teacher_user = _ensure_staff_user(
        "folasade.adeyemi", "Folasade", "Adeyemi", "folasade.adeyemi@matrixboltcollege.edu.ng", StaffProfile.ROLE_HEAD_TEACHER, school
    )

    teacher_specs = [
        ("tunde.balogun", "Tunde", "Balogun", "tunde.balogun@matrixboltcollege.edu.ng"),
        ("grace.nwosu", "Grace", "Nwosu", "grace.nwosu@matrixboltcollege.edu.ng"),
        ("ibrahim.danladi", "Ibrahim", "Danladi", "ibrahim.danladi@matrixboltcollege.edu.ng"),
        ("oluwaseun.ogunleye", "Oluwaseun", "Ogunleye", "oluwaseun.ogunleye@matrixboltcollege.edu.ng"),
        ("chioma.eze", "Chioma", "Eze", "chioma.eze@matrixboltcollege.edu.ng"),
        ("yusuf.abubakar", "Yusuf", "Abubakar", "yusuf.abubakar@matrixboltcollege.edu.ng"),
        ("damilola.ajayi", "Damilola", "Ajayi", "damilola.ajayi@matrixboltcollege.edu.ng"),
        ("kelechi.umeh", "Kelechi", "Umeh", "kelechi.umeh@matrixboltcollege.edu.ng"),
        ("funke.alabi", "Funke", "Alabi", "funke.alabi@matrixboltcollege.edu.ng"),
        ("musa.garba", "Musa", "Garba", "musa.garba@matrixboltcollege.edu.ng"),
        ("ngozi.okafor", "Ngozi", "Okafor", "ngozi.okafor@matrixboltcollege.edu.ng"),
        ("segun.adebayo", "Segun", "Adebayo", "segun.adebayo@matrixboltcollege.edu.ng"),
        ("amina.bello", "Amina", "Bello", "amina.bello@matrixboltcollege.edu.ng"),
        ("emeka.nwachukwu", "Emeka", "Nwachukwu", "emeka.nwachukwu@matrixboltcollege.edu.ng"),
        ("zainab.lawal", "Zainab", "Lawal", "zainab.lawal@matrixboltcollege.edu.ng"),
        ("rotimi.ojo", "Rotimi", "Ojo", "rotimi.ojo@matrixboltcollege.edu.ng"),
    ]
    teachers = {}
    for uname, fn, ln, email in teacher_specs:
        teachers[uname] = _ensure_staff_user(
            uname, fn, ln, email, StaffProfile.ROLE_TEACHER, school
        )

    session_26_27, _ = AcademicSession.objects.get_or_create(school=school, name="2026/2027")
    current_term, _ = Term.objects.get_or_create(session=session_26_27, name="First Term")
    if hasattr(current_term, "next_term_begins") and not current_term.next_term_begins:
        current_term.next_term_begins = date(2027, 1, 11)
        current_term.save(update_fields=["next_term_begins"])

    Term.objects.filter(session__school=school).exclude(id=current_term.id).delete()
    AcademicSession.objects.filter(school=school).exclude(id=session_26_27.id).delete()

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
        ("Basic Technology", "BTC", Decimal("1.5")),
        ("Civic Education", "CIV", Decimal("1.0")),
        ("Social Studies", "SOS", Decimal("1.0")),
        ("Christian Religious Studies", "CRS", Decimal("1.0")),
        ("Islamic Religious Studies", "IRS", Decimal("1.0")),
        ("Business Studies", "BST", Decimal("1.0")),
        ("Cultural & Creative Arts", "CCA", Decimal("1.0")),
        ("Physics", "PHY", Decimal("2.0")),
        ("Chemistry", "CHM", Decimal("1.5")),
        ("Biology", "BIO", Decimal("1.5")),
        ("Further Mathematics", "FTH", Decimal("1.5")),
        ("Economics", "ECO", Decimal("1.5")),
        ("Government", "GOV", Decimal("1.5")),
        ("Literature in English", "LIT", Decimal("1.5")),
        ("Financial Accounting", "ACC", Decimal("1.5")),
        ("Commerce", "COM", Decimal("1.5")),
        ("Data Processing", "DPR", Decimal("1.5")),
        ("Marketing", "MKT", Decimal("1.0")),
        ("Animal Husbandry", "ANH", Decimal("1.0")),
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

    jss_arms = [a for a in CLASS_ARMS if BASE_LEVEL_BY_ARM[a].startswith("JSS")]
    ss_arms = [a for a in CLASS_ARMS if BASE_LEVEL_BY_ARM[a].startswith("SS")]
    science_arms = [a for a in ss_arms if TRACK_BY_ARM[a] == "SCIENCE"]
    arts_arms = [a for a in ss_arms if TRACK_BY_ARM[a] == "ARTS"]
    commercial_arms = [a for a in ss_arms if TRACK_BY_ARM[a] == "COMMERCIAL"]

    for arm_name, cls_obj in classes.items():
        if arm_name in jss_arms:
            comp_list = [
                "Mathematics", "English Language", "Basic Science", "Basic Technology",
                "Civic Education", "Social Studies", "Business Studies", "Cultural & Creative Arts",
            ]
        else:
            comp_list = ["Mathematics", "English Language", "Data Processing"]
            track = TRACK_BY_ARM[arm_name]
            if track == "SCIENCE":
                comp_list.extend(["Physics", "Chemistry", "Biology"])
            elif track == "ARTS":
                comp_list.extend(["Government", "Literature in English"])
            elif track == "COMMERCIAL":
                comp_list.extend(["Economics", "Financial Accounting", "Commerce"])

        for sname in comp_list:
            ClassSubject.objects.get_or_create(
                school=school,
                class_level=cls_obj,
                subject=subjects[sname],
                term=None,
                defaults={"is_compulsory": True},
            )

    ct_cycle = [
        teachers["grace.nwosu"], teachers["ibrahim.danladi"], teachers["tunde.balogun"],
        teachers["chioma.eze"], teachers["funke.alabi"], teachers["yusuf.abubakar"],
        teachers["oluwaseun.ogunleye"], teachers["ngozi.okafor"], teachers["musa.garba"],
        teachers["amina.bello"], teachers["segun.adebayo"], teachers["kelechi.umeh"],
        teachers["emeka.nwachukwu"], teachers["zainab.lawal"], teachers["rotimi.ojo"],
        teachers["damilola.ajayi"],
    ]
    ct_roster_map = {}
    for idx, arm_name in enumerate(CLASS_ARMS):
        t_user = ct_cycle[idx % len(ct_cycle)]
        ct_roster_map[arm_name] = t_user
        ClassTeacherAssignment.objects.get_or_create(
            school=school,
            class_level=classes[arm_name],
            term=current_term,
            teacher=t_user,
            is_active=True,
            defaults={
                "start_date": date(2026, 9, 14),
                "handover_note": f"Class teacher for {arm_name}",
            },
        )

    subject_teacher_plan = [
        (teachers["tunde.balogun"], subjects["Mathematics"], CLASS_ARMS, "Main Mathematics"),
        (teachers["emeka.nwachukwu"], subjects["Mathematics"], ["JSS 1A", "JSS 1B", "JSS 1C", "SS 1A (Science)", "SS 1B (Science)"], "Co-teacher / drills support"),
        (teachers["grace.nwosu"], subjects["English Language"], CLASS_ARMS, "English Language"),
        (teachers["ibrahim.danladi"], subjects["Basic Science"], jss_arms, "Basic Science"),
        (teachers["rotimi.ojo"], subjects["Basic Technology"], jss_arms, "Basic Technology"),
        (teachers["chioma.eze"], subjects["Civic Education"], jss_arms, "Civic Education"),
        (teachers["zainab.lawal"], subjects["Social Studies"], jss_arms, "Social Studies"),
        (teachers["funke.alabi"], subjects["Christian Religious Studies"], jss_arms + arts_arms, "CRS"),
        (teachers["amina.bello"], subjects["Islamic Religious Studies"], jss_arms, "IRS"),
        (teachers["yusuf.abubakar"], subjects["Business Studies"], jss_arms, "Business Studies"),
        (teachers["ngozi.okafor"], subjects["Cultural & Creative Arts"], jss_arms, "CCA"),
        (teachers["oluwaseun.ogunleye"], subjects["Physics"], science_arms, "Physics"),
        (teachers["ibrahim.danladi"], subjects["Chemistry"], science_arms, "Chemistry"),
        (teachers["ngozi.okafor"], subjects["Biology"], science_arms + arts_arms, "Biology"),
        (teachers["tunde.balogun"], subjects["Further Mathematics"], ["SS 1A (Science)", "SS 1B (Science)"], "Further Maths — Pure component"),
        (teachers["emeka.nwachukwu"], subjects["Further Mathematics"], ["SS 1A (Science)", "SS 1B (Science)"], "Further Maths — Applied component"),
        (teachers["tunde.balogun"], subjects["Further Mathematics"], ["SS 2A (Science)", "SS 2B (Science)", "SS 3A (Science)", "SS 3B (Science)"], "Further Mathematics"),
        (teachers["yusuf.abubakar"], subjects["Economics"], arts_arms + commercial_arms, "Economics"),
        (teachers["chioma.eze"], subjects["Government"], arts_arms, "Government"),
        (teachers["grace.nwosu"], subjects["Literature in English"], arts_arms, "Literature in English"),
        (teachers["musa.garba"], subjects["Financial Accounting"], commercial_arms, "Financial Accounting"),
        (teachers["segun.adebayo"], subjects["Commerce"], commercial_arms, "Commerce"),
        (teachers["damilola.ajayi"], subjects["Data Processing"], ss_arms, "Data Processing"),
        (teachers["segun.adebayo"], subjects["Marketing"], commercial_arms, "Marketing"),
        (teachers["rotimi.ojo"], subjects["Animal Husbandry"], science_arms, "Animal Husbandry"),
        (teachers["damilola.ajayi"], subjects["Computer & ICT"], jss_arms, "Computer & ICT"),
    ]
    for t_user, subj_obj, arm_list, note_txt in subject_teacher_plan:
        for arm_name in arm_list:
            SubjectTeacherAssignment.objects.get_or_create(
                school=school,
                teacher=t_user,
                subject=subj_obj,
                class_level=classes[arm_name],
                term=current_term,
                is_active=True,
                defaults={
                    "start_date": date(2026, 9, 14),
                    "handover_note": f"{note_txt} ({arm_name})",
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
            term=current_term,
            category=categories["Tuition Fee"],
            defaults={"amount": tuition_by_level[base_lvl]},
        )
        FeeStructure.objects.get_or_create(
            class_level=cls_obj,
            term=current_term,
            category=categories["Development Levy"],
            defaults={"amount": Decimal("25000.00")},
        )
        FeeStructure.objects.get_or_create(
            class_level=cls_obj,
            term=current_term,
            category=categories["ICT & Laboratory Fee"],
            defaults={"amount": Decimal("15000.00")},
        )
        FeeStructure.objects.get_or_create(
            class_level=cls_obj,
            term=current_term,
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
    for g_idx in range(1, 181):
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
        SubjectScore.objects.filter(term=current_term).delete()
        DailyAttendance.objects.filter(term=current_term).delete()
        TermReportRemark.objects.filter(term=current_term).delete()

    def _assign_varied_subjects_for_student(st: Student, arm_name: str, student_idx: int):
        base_lvl = BASE_LEVEL_BY_ARM[arm_name]
        track = TRACK_BY_ARM[arm_name]
        chosen = []

        if base_lvl.startswith("JSS"):
            chosen = [
                subjects["Mathematics"],
                subjects["English Language"],
                subjects["Basic Science"],
                subjects["Basic Technology"],
                subjects["Civic Education"],
                subjects["Social Studies"],
                subjects["Business Studies"],
                subjects["Cultural & Creative Arts"],
                subjects["Christian Religious Studies"] if student_idx % 2 == 0 else subjects["Islamic Religious Studies"],
            ]
            if student_idx % 2 == 0:
                chosen.append(subjects["Computer & ICT"])
        elif track == "SCIENCE":
            chosen = [
                subjects["Mathematics"],
                subjects["English Language"],
                subjects["Physics"],
                subjects["Chemistry"],
                subjects["Biology"],
                subjects["Data Processing"],
            ]
            if student_idx % 2 == 0:
                chosen.append(subjects["Further Mathematics"])
            if student_idx % 3 == 0:
                chosen.append(subjects["Animal Husbandry"])
        elif track == "ARTS":
            chosen = [
                subjects["Mathematics"],
                subjects["English Language"],
                subjects["Government"],
                subjects["Literature in English"],
                subjects["Christian Religious Studies"] if student_idx % 2 == 0 else subjects["Economics"],
                subjects["Data Processing"],
            ]
            if student_idx % 3 == 0:
                chosen.append(subjects["Biology"])
        else:
            chosen = [
                subjects["Mathematics"],
                subjects["English Language"],
                subjects["Economics"],
                subjects["Financial Accounting"],
                subjects["Commerce"],
                subjects["Data Processing"],
            ]
            if student_idx % 2 == 0:
                chosen.append(subjects["Marketing"])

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

        is_withdrawn = (i % 40 == 0)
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
            term=current_term,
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
                current_term,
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
                term=current_term,
                defaults={
                    "class_teacher_remark": ct_remark,
                    "principal_remark": pr_remark,
                    "updated_by": head_teacher_user,
                },
            )

        tuition_amt = tuition_by_level[base_lvl]
        disc = Decimal("15000.00") if i % 12 == 0 else ZERO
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
            current_term,
            student_fees,
            rng,
            transfer_banks,
            bursar_user,
            tag=f"SEED-26-T1-{i:03d}",
            mode=pay_mode,
        )
        created_students.append(student)

    attendance_start_monday = date(2026, 11, 2)
    for arm_name, arm_students in students_by_arm.items():
        _seed_binary_attendance_for_class_term(
            class_level=classes[arm_name],
            term=current_term,
            students=arm_students,
            start_monday=attendance_start_monday,
            num_weeks=5,
            actor=ct_roster_map[arm_name],
            rng=rng,
        )

    st_eight = created_students[7]
    f8_t1 = StudentFee.objects.filter(
        student=st_eight, term=current_term, category=categories["Tuition Fee"]
    ).first()
    if f8_t1 and get_student_fee_balance(f8_t1) >= Decimal("20000.00"):
        void_ref = Payment.objects.filter(notes__contains="SEED-VOID-008").first()
        if not void_ref:
            void_ref = _allocate_exact_to_student(
                student=st_eight,
                total_amount=Decimal("20000.00"),
                payment_method=Payment.METHOD_TRANSFER,
                bank_account=access,
                payer_name=st_eight.guardian.name,
                recorded_by=bursar_user,
                notes="SEED-VOID-008: Duplicate transfer entry",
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
            "stock_quantity": 350,
        },
    )
    InventoryItem.objects.get_or_create(
        school=school,
        name="House Sports Wear & Canvas Set",
        defaults={
            "category": categories["Uniforms & Textbooks"],
            "unit_price": Decimal("14500.00"),
            "stock_quantity": 12,
        },
    )
    workbook_item, _ = InventoryItem.objects.get_or_create(
        school=school,
        name="Textbook & Workbook Bundle",
        defaults={
            "category": categories["Uniforms & Textbooks"],
            "unit_price": Decimal("18000.00"),
            "stock_quantity": 300,
        },
    )

    first_student = created_students[0]
    third_student = created_students[2]
    if not first_student.inventory_issues.filter(item=uniform_item, term=current_term).exists():
        issue_inventory_to_student(
            item=uniform_item,
            student=first_student,
            quantity=1,
            term=current_term,
            issued_by=bursar_user,
            bill_student=False,
        )
    if not third_student.inventory_issues.filter(item=workbook_item, term=current_term).exists():
        issue_inventory_to_student(
            item=workbook_item,
            student=third_student,
            quantity=1,
            term=current_term,
            issued_by=bursar_user,
            bill_student=True,
        )

    print(f"Seed completed for {school.name} — {school.address} ({session_26_27.name} — {current_term.name}):")
    if attached_logo:
        print(f"  Logo attached from: {attached_logo}")
    else:
        print("  Logo: none found (pass --logo-path path/to/logo.png if needed)")
    print(f"  Classes/Arms: {ClassLevel.objects.filter(school=school).count()} | Subjects: {Subject.objects.filter(school=school).count()}")
    print(f"  Students: {Student.objects.count()} (Active: {Student.objects.filter(status=Student.STATUS_ACTIVE).count()})")
    print(f"  SubjectScores: {SubjectScore.objects.count()} | DailyAttendance Rows: {DailyAttendance.objects.count()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed Matrix Bolt College (~500 students) demo data.")
    parser.add_argument("--count", type=int, default=504, help="Number of students to seed.")
    parser.add_argument("--reset", action="store_true", help="Clear existing scores, attendance, and remarks first.")
    parser.add_argument("--logo-path", type=str, default="", help="Path to logo image file to attach to school.")
    args = parser.parse_args()
    run_seed(student_count=args.count, reset=args.reset, logo_path=args.logo_path)