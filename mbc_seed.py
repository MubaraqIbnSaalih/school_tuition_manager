"""MBC840 v1. Build a fresh, reproducible demo in an empty, isolated namespace."""

from datetime import datetime, timedelta
from random import Random
from django.contrib.auth import get_user_model
from django.utils import timezone
from core import models as m
import mbc_catalogue as catalogue

# Order matches class_names(). The second column is also the stable login name.
HOMEROOMS = [
    ("JSS 1A", "grace.nwosu"),
    ("JSS 1B", "ibrahim.danladi"),
    ("JSS 1C", "ada.okeke"),
    ("JSS 2A", "tunde.balogun"),
    ("JSS 2B", "chioma.eze"),
    ("JSS 2C", "yusuf.abubakar"),
    ("JSS 3A", "funke.alabi"),
    ("JSS 3B", "ngozi.okafor"),
    ("JSS 3C", "musa.garba"),
    ("SS 1A Science", "oluwaseun.ogunleye"),
    ("SS 1B Science", "amina.bello"),
    ("SS 1C Arts", "kelechi.umeh"),
    ("SS 1D Commercial", "segun.adebayo"),
    ("SS 2A Science", "bisi.adeola"),
    ("SS 2B Science", "chidi.okafor"),
    ("SS 2C Arts", "zainab.sani"),
    ("SS 2D Commercial", "kunle.adeleke"),
    ("SS 3A Science", "fatima.ahmed"),
    ("SS 3B Science", "peter.obioma"),
    ("SS 3C Arts", "tola.adeyemi"),
    ("SS 3D Commercial", "emeka.ugwu"),
]
SPECIALISTS = ("emeka.nwachukwu", "zainab.lawal", "rotimi.ojo", "damilola.ajayi")
OTHER = dict(
    proprietor="OWNER",
    bursar="BURSAR",
    registrar="REGISTRAR",
    headteacher="HEAD_TEACHER",
    viewer="VIEWER",
)
STAFF = {"demo_mbc_" + k: v for k, v in OTHER.items()}
STAFF.update({name: "TEACHER" for _, name in HOMEROOMS})
STAFF.update({name: "TEACHER" for name in SPECIALISTS})
# No numeric account aliases. Each name identifies exactly one account.
CODES = [
    "ENG",
    "MTH",
    "BSC",
    "BTE",
    "SOS",
    "CIV",
    "BUS",
    "AGR",
    "PHE",
    "CMP",
    "CRS",
    "IRS",
    "CCA",
    "FRE",
    "HEC",
    "BIO",
    "CHM",
    "PHY",
    "FMT",
    "GEO",
    "ECO",
    "GOV",
    "LIT",
    "COM",
    "ACC",
]
CODES = dict(zip(catalogue.SUBJECTS, CODES, strict=True))
OFFERS = {
    "Basic Science": "ibrahim.danladi",
    "Basic Technology": "rotimi.ojo",
    "Social Studies": "zainab.lawal",
    "Civic Education": "chioma.eze",
    "Business Studies": "yusuf.abubakar",
    "Agricultural Science": "chidi.okafor",
    "Physical and Health Education": "ada.okeke",
    "Computer Studies": "damilola.ajayi",
    "Christian Religious Studies": "funke.alabi",
    "Islamic Religious Studies": "amina.bello",
    "Creative and Cultural Arts": "ngozi.okafor",
    "French": "tola.adeyemi",
    "Home Economics": "bisi.adeola",
    "Biology": "fatima.ahmed",
    "Chemistry": "peter.obioma",
    "Physics": "oluwaseun.ogunleye",
    "Further Mathematics": "emeka.nwachukwu",
    "Geography": "chidi.okafor",
    "Economics": "kunle.adeleke",
    "Government": "zainab.sani",
    "Literature in English": "tola.adeyemi",
    "Commerce": "segun.adebayo",
    "Financial Accounting": "musa.garba",
}


def instructor(arm, subject):
    junior = arm.startswith("JSS")
    if subject == "Mathematics":
        return "tunde.balogun" if junior else "emeka.nwachukwu"
    if subject == "English Language":
        return "grace.nwosu" if junior else "tola.adeyemi"
    return OFFERS[subject]


def curriculum(arm):
    if arm.startswith("JSS"):
        return catalogue.JSS_SUBJECTS + ["Christian Religious Studies", "Islamic Religious Studies"]
    return catalogue.subjects_for_class(arm)


def create_staff(school, teacher_password, admin_password):
    people = {}
    for name, role in STAFF.items():
        teacher = role == "TEACHER"
        first, last = name.split(".") if teacher else (name.removeprefix("demo_mbc_"), "Demo")
        user = get_user_model().objects.create_user(
            username=name,
            email=name + "@matrixbolt.example",
            first_name=first.title(),
            last_name=last.title(),
            password=teacher_password if teacher else admin_password,
        )
        m.StaffProfile.objects.update_or_create(user=user, defaults=dict(school=school, role=role))
        people[name] = user
    return people


def add(model, rows):
    if rows:
        model.objects.bulk_create(rows, batch_size=400)


def academic_setup(school, terms, classes, subjects, people):
    for term in terms:
        m.AssessmentScheme.objects.create(school=school, term=term, midterm_uses_ca1_only=True)
        offered, teachers, assignments = [], [], []
        for arm, teacher in HOMEROOMS:
            shared = dict(school=school, class_level=classes[arm], term=term)
            teachers.append(
                m.ClassTeacherAssignment(
                    **shared, teacher=people[teacher], start_date=term.term_commenced
                )
            )
            for name in curriculum(arm):
                elective = arm.startswith("JSS") and name.endswith("Religious Studies")
                offered.append(
                    m.ClassSubject(**shared, subject=subjects[name], is_compulsory=not elective)
                )
                assignments.append(
                    m.SubjectTeacherAssignment(
                        **shared,
                        teacher=people[instructor(arm, name)],
                        subject=subjects[name],
                        start_date=term.term_commenced,
                    )
                )
        add(m.ClassSubject, offered)
        add(m.ClassTeacherAssignment, teachers)
        add(m.SubjectTeacherAssignment, assignments)


def roster(school, classes):
    # Stable identities with unique first/last combinations within each arm.
    boys = "Adewale Chinedu David Daniel Tobi Uche Musa Ibrahim Samuel Peter Adebayo Yusuf Chidi Emeka Michael James Victor Elijah John Olumide".split()
    girls = "Maryam Hauwa Joy Grace Chioma Ada Funke Aisha Sarah Deborah Fatima Esther Zainab Kemi Chisom Aminat Precious Ngozi Tola Bukola".split()
    students = []
    for i, (arm, _) in enumerate(HOMEROOMS):
        for j in range(40):
            k = i * 40 + j + 1
            first = (girls if j % 2 else boys)[(j // 2 + i * 7) % 20]
            last = catalogue.SURNAMES[(k * 7 + i * 3) % len(catalogue.SURNAMES)]
            students.append(
                m.Student(
                    first_name=first,
                    last_name=last,
                    middle_name=girls[(j // 2 + i * 7 + 9) % 20] if k % 4 == 0 else "",
                    gender="F" if j % 2 else "M",
                    admission_number=f"MBC-DEMO/{k:05d}",
                    class_level=classes[arm],
                )
            )
    guardians = [
        m.Guardian(
            school=school,
            name="Guardian " + s.last_name,
            phone_number=f"080{k:08d}",
            email=f"guardian{k}@example.test",
        )
        for k, s in enumerate(students, 1)
        if k % 13
    ]
    add(m.Guardian, guardians)
    contacts = iter(guardians)
    for k, s in enumerate(students, 1):
        if k % 13:
            s.guardian = next(contacts)
    add(m.Student, students)
    return students


def historical(arm, term, serial):
    year = (
        catalogue.class_year(arm)
        + (0 if arm.startswith("JSS") else 3)
        - (2026 - int(term.session.name[:4]))
    )
    if year < 1:
        return None
    suffix = catalogue.stream_suffix(arm)
    if year <= 3:
        return f"JSS {year}{suffix if suffix!='D' else 'ABC'[serial%3]}"
    return f"SS {year-3}{suffix} {catalogue.stream_track(arm).title()}"


def moment(term, days):
    return timezone.make_aware(
        datetime.combine(term.term_commenced + timedelta(days=days), datetime.min.time()).replace(
            hour=10
        )
    )


def academics(group, term, ti, classes, subjects, people):
    enroll, regs, marks, att, help_rows = [], [], [], [], []
    class_teacher = dict(HOMEROOMS)
    for k, s, arm in group:
        teacher = people[class_teacher[arm]]
        enroll.append(m.TermEnrollment(student=s, term=term, class_level=classes[arm]))
        rng = Random(202600000 + k * 100 + ti)
        for subject in catalogue.subjects_for_class(arm, k):
            row = dict(student=s, term=term, subject=subjects[subject])
            regs.append(
                m.StudentSubject(**row, is_active=True, assigned_by=people["demo_mbc_registrar"])
            )
            by = people[instructor(arm, subject)]
            base = [81, 68, 59, 43, 73, 54, 65, 62][k % 8]
            total = max(20, min(96, base + int(35 * rng.random()) - 17 + ti // 3))
            ca1 = min(15, round(total * (0.115 + 0.075 * rng.random())))
            ca2 = min(15, round(total * (0.12 + 0.07 * rng.random())))
            exam = min(70, total - ca1 - ca2)
            marks.append(
                m.SubjectScore(
                    **row,
                    ca1_score=ca1,
                    ca2_score=ca2,
                    exam_score=exam,
                    entered_by=by,
                    updated_by=by,
                )
            )
            if ti == 6 and subject == "Mathematics" and total < 45:
                help_rows.append(
                    m.AcademicIntervention(
                        **row,
                        school=classes[arm].school,
                        concern="Mathematics result below 45%.",
                        action_plan="Weekly revision and a follow-up quiz.",
                        assigned_to=by,
                        created_by=teacher,
                        review_date=term.term_commenced + timedelta(days=75),
                    )
                )
        for day in range(40):
            roll = rng.random()
            # The current weekly register treats any presence as two units.
            state, units = ("PRESENT", 2) if roll < 0.96 else ("ABSENT", 0)
            att.append(
                m.DailyAttendance(
                    student=s,
                    term=term,
                    class_level=classes[arm],
                    date=term.term_commenced + timedelta(days=day + 2 * (day // 5)),
                    status=state,
                    units_present=units,
                    max_daily_units=2,
                    recorded_by=teacher,
                )
            )
    for model, items in [
        (m.TermEnrollment, enroll),
        (m.StudentSubject, regs),
        (m.SubjectScore, marks),
        (m.DailyAttendance, att),
        (m.AcademicIntervention, help_rows),
    ]:
        add(model, items)


def basic_fees(arm):
    junior = arm.startswith("JSS")
    return {
        "Tuition": 45000 if junior else 55000,
        "Development Levy": 12000 if catalogue.class_year(arm) == 1 else 8000,
        "ICT and Laboratory": 5000 if junior else 10000,
        "Examination Fee": 5000,
        "Sports and Clubs": 3500,
    }


def finance_setup(school, terms, classes):
    names = list(basic_fees("JSS 1A")) + ["Excursion", "Uniform", "Textbooks", "Transport"]
    categories = {
        n: m.FeeCategory.objects.create(school=school, name=n, is_optional=i >= 5)
        for i, n in enumerate(names)
    }
    add(
        m.FeeStructure,
        [
            m.FeeStructure(class_level=cls, term=t, category=categories[n], amount=a)
            for arm, cls in classes.items()
            for t in terms
            for n, a in basic_fees(arm).items()
        ],
    )
    banks = [
        m.BankAccount.objects.create(
            school=school,
            bank_name=name,
            account_name="Matrix Bolt College Demo",
            account_number=f"{i:010d}",
        )
        for i, name in enumerate(["Demo Bank", "Example Bank"], 1)
    ]
    stock = [
        m.InventoryItem.objects.create(
            school=school,
            name=name,
            sku="MBC-DEMO-" + code,
            unit_price=price,
            stock_quantity=120,
            category=categories[cat],
        )
        for name, code, price, cat in [
            ("School Tie", "TIE", 3500, "Uniform"),
            ("Mathematics Textbook", "MATH", 6500, "Textbooks"),
            ("Laboratory Coat", "LAB", 9000, "Uniform"),
            ("Exercise Book Pack", "BOOK", 2500, "Textbooks"),
        ]
    ]
    return categories, banks, stock


def finances(group, term, ti, people, setup):
    categories, banks, stock = setup
    fees, payments, links, issues = [], [], [], []
    bursar = people["demo_mbc_bursar"]
    for k, s, arm in group:
        bill = basic_fees(arm)
        if k % 11 == 0:
            bill["Excursion"] = 6000
        if ti == 6 and k % 17 == 0:
            item = stock[(k // 17) % len(stock)]
            item.stock_quantity -= 1
            issues.append(
                m.InventoryIssue(
                    student=s,
                    item=item,
                    quantity=1,
                    term=term,
                    unit_price_at_issue=item.unit_price,
                    issued_by=bursar,
                    issued_at=moment(term, 1),
                )
            )
            bill[item.category.name] = item.unit_price
        balances = []
        for index, (name, amount) in enumerate(bill.items(), 1):
            discount = amount * 15 // 100 if name == "Tuition" and k % 29 == 0 else 0
            fee = m.StudentFee(
                student=s,
                term=term,
                category=categories[name],
                amount=amount,
                invoice_number=f"D-{ti+1}-{k:05d}-{index:02d}",
                discount_amount=discount,
                discount_reason="Demo bursary support" if discount else "",
            )
            fees.append(fee)
            balances.append([fee, amount - discount])
        pct = [0, 0, 35, 65, 65, 85, 100, 100, 100, 100][k % 10] if ti == 6 else 100
        total = sum(b for _, b in balances) * pct // 100
        pieces = ([total // 2, total - total // 2] if 0 < pct < 100 else [total]) if total else []
        for idx, amount in enumerate(pieces, 1):
            method = ["Cash", "Bank Transfer", "POS"][(k + ti + idx) % 3]
            pay = m.Payment(
                student=s,
                guardian=s.guardian,
                payer_name=s.guardian.name if s.guardian else "Guardian",
                reference_number=f"DEMO-{ti+1}-{k:05d}-{idx}",
                amount=amount,
                payment_method=method,
                bank_account=banks[k % 2] if method == "Bank Transfer" else None,
                payment_datetime=moment(term, 2 + (k % 5) + (idx - 1) * 28),
                recorded_by=bursar,
                notes="Synthetic TAMS demo transaction",
            )
            payments.append(pay)
            rest = amount
            for line in balances:
                take = min(rest, line[1])
                if take:
                    links.append((pay, line[0], take))
                    rest -= take
                    line[1] -= take
            if rest:
                raise ValueError("Unallocated demo payment")
        if ti == 6 and k % 40 == 6:
            # A cancelled duplicate with retained allocations and one real receipt.
            first = payments[-1]
            void = m.Payment(
                student=s,
                guardian=s.guardian,
                payer_name=first.payer_name,
                reference_number=f"DEMO-VOID-{k:05d}",
                amount=first.amount,
                payment_method=first.payment_method,
                bank_account=first.bank_account,
                payment_datetime=first.payment_datetime + timedelta(minutes=5),
                recorded_by=bursar,
                status="VOID",
                voided_by=bursar,
                voided_at=first.payment_datetime + timedelta(minutes=12),
                void_reason="Duplicate of " + first.reference_number,
                notes="Synthetic demonstration",
            )
            payments.append(void)
            links.extend([(void, f, b) for p, f, b in links[-len(bill) :] if p is first])
    add(m.InventoryIssue, issues)
    add(m.StudentFee, fees)
    add(m.Payment, payments)
    add(
        m.PaymentAllocation,
        [
            m.PaymentAllocation(payment=p, student_fee=f, amount_allocated=amt)
            for p, f, amt in links
        ],
    )


def populate(teacher_password, admin_password):
    from django.conf import settings
    from django.db import connection

    if (
        settings.SETTINGS_MODULE != "config.mbc_demo"
        or not connection.in_atomic_block
        or m.School.objects.exists()
    ):
        raise RuntimeError("Use demo_school.py with a fresh, isolated database.")
    if list(dict(HOMEROOMS)) != catalogue.class_names() or len(STAFF) != 30:
        raise ValueError("Unexpected roster version.")
    school = catalogue.get_or_create_school()
    print("[MBC840] Creating separate staff logins ...", flush=True)
    people = create_staff(school, teacher_password, admin_password)
    terms = catalogue.ensure_terms(school)
    classes, subjects = catalogue.ensure_classes_and_subjects(school)
    for name, subject in subjects.items():
        subject.code = CODES[name]
    m.Subject.objects.bulk_update(list(subjects.values()), ["code"])
    academic_setup(school, terms, classes, subjects, people)
    students = roster(school, classes)
    setup = finance_setup(school, terms, classes)
    for ti, term in enumerate(terms):
        print(f"[MBC840] Building {term} ...", flush=True)
        rows = []
        for k, s in enumerate(students, 1):
            name = historical(s.class_level.name, term, k)
            if name:
                rows.append((k, s, name))
        for start in range(0, len(rows), 80):
            group = rows[start : start + 80]
            academics(group, term, ti, classes, subjects, people)
            finances(group, term, ti, people, setup)
    m.InventoryItem.objects.bulk_update(setup[-1], ["stock_quantity"])
