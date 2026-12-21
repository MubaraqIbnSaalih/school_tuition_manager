"""Compare actual stored business data across SQLite and PostgreSQL."""

import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.db.models import Sum, Q, F
from core import models as m
from mbc_seed import HOMEROOMS, STAFF


# Administrative dates, sessions, authentication data, media and PINs are outside
# the dataset signature. Referential IDs are replaced with portable keys.
def canonical(x):
    if isinstance(x, Decimal):
        return format(x.normalize(), "f")
    if isinstance(x, datetime):
        return x.astimezone(timezone.utc).isoformat()
    return str(x)


def signature():
    user = get_user_model()
    keys = {
        user: "username",
        m.School: "name",
        m.Guardian: "phone_number",
        m.Student: "admission_number",
        m.ClassLevel: "name",
        m.AcademicSession: "name",
        m.Term: "name",
        m.Subject: "name",
        m.BankAccount: "account_number",
        m.FeeCategory: "name",
        m.InventoryItem: "sku",
        m.StudentFee: "invoice_number",
        m.Payment: "reference_number",
    }
    maps = {
        model: dict(model.objects.order_by().values_list("pk", field))
        for model, field in keys.items()
    }
    maps[m.Term] = {
        pk: session + "/" + name
        for pk, session, name in m.Term.objects.order_by().values_list(
            "pk", "session__name", "name"
        )
    }
    skip = {
        "password",
        "created_at",
        "updated_at",
        "date_joined",
        "last_login",
        "allocated_at",
        "logo",
        "principal_signature",
        "official_stamp",
    }
    groups = {
        "roster": [
            user,
            m.School,
            m.StaffProfile,
            m.Guardian,
            m.Student,
            m.ClassLevel,
            m.AcademicSession,
            m.Term,
            m.TermEnrollment,
            m.Subject,
            m.ClassTeacherAssignment,
            m.SubjectTeacherAssignment,
        ],
        "results": [
            m.AssessmentScheme,
            m.ClassSubject,
            m.StudentSubject,
            m.SubjectScore,
            m.TermReportRemark,
            m.AcademicIntervention,
        ],
        "attendance": [m.DailyAttendance, m.TermAttendanceSummary],
        "finance": [
            m.BankAccount,
            m.FeeCategory,
            m.FeeStructure,
            m.StudentFee,
            m.Payment,
            m.PaymentAllocation,
            m.InventoryItem,
            m.InventoryIssue,
        ],
    }
    sums = {}
    for group, models in groups.items():
        digest = hashlib.sha256()
        for model in models:
            fields = [f for f in model._meta.fields if not f.primary_key and f.name not in skip]
            refs = [(i, maps[f.related_model]) for i, f in enumerate(fields) if f.is_relation]
            rows = []
            for values in (
                model.objects.order_by()
                .values_list(*(f.attname for f in fields))
                .iterator(chunk_size=2000)
            ):
                row = list(values)
                for i, lookup in refs:
                    if row[i] is not None:
                        row[i] = lookup[row[i]]
                data = json.dumps(row, default=canonical, separators=(",", ":"), sort_keys=True)
                rows.append(hashlib.sha256(data.encode()).digest())
            digest.update(model._meta.label.encode())
            for item in sorted(rows):
                digest.update(item)
        sums[group] = digest.hexdigest()[:16]
    return sums


def validate():
    from core.academic_services import _score_for_mode
    from mbc_catalogue import subjects_for_class
    from django.db.models import Count

    school = m.School.objects.get(name="Matrix Bolt College")
    current = m.Term.objects.get(is_current=True)
    classes = set(dict(HOMEROOMS))

    def require(ok, text):
        if not ok:
            raise RuntimeError("Seed validation failed: " + text)

    require(m.ClassLevel.objects.count() == 21 and m.Term.objects.count() == 7, "arms or terms")
    expected = {k: 40 for k in classes}
    for model, query in [
        (m.Student, m.Student.objects.all()),
        (m.TermEnrollment, m.TermEnrollment.objects.filter(term=current)),
    ]:
        actual = dict(
            query.filter(status="ACTIVE")
            .order_by()
            .values_list("class_level__name")
            .annotate(n=Count("pk"))
        )
        require(actual == expected and query.count() == 840, model.__name__ + " roster")
    profiles = dict(
        m.StaffProfile.objects.filter(school=school, user__is_active=True).values_list(
            "user__username", "role"
        )
    )
    require(profiles == STAFF, "staff list")
    for term in m.Term.objects.all():
        pairs = m.ClassTeacherAssignment.objects.filter(is_active=True, term=term).values_list(
            "class_level__name", "teacher__username"
        )
        require(sorted(pairs) == sorted(HOMEROOMS), "class teachers")
        subject_rows = m.SubjectTeacherAssignment.objects.filter(is_active=True, term=term)
        require(
            sorted(subject_rows.values_list("class_level_id", "subject_id"))
            == sorted(
                m.ClassSubject.objects.filter(term=term).values_list("class_level_id", "subject_id")
            ),
            "subject coverage",
        )
    reports = 0
    for term in m.Term.objects.all():
        scheme = m.AssessmentScheme.objects.get(term=term, school=school)
        expected_subjects = set()
        enrolled = m.TermEnrollment.objects.filter(term=term).values_list(
            "student_id", "student__admission_number", "class_level__name"
        )
        for sid, admission, arm in enrolled:
            serial = int(admission.split("/")[-1])
            reports += 1
            expected_subjects.update((sid, subject) for subject in subjects_for_class(arm, serial))
        actual = list(
            m.StudentSubject.objects.filter(term=term, is_active=True).values_list(
                "student_id", "subject__name"
            )
        )
        require(
            set(actual) == expected_subjects and len(actual) == len(expected_subjects),
            "subject registrations",
        )
        remaining = expected_subjects.copy()
        for row in (
            m.SubjectScore.objects.filter(term=term)
            .select_related("subject")
            .iterator(chunk_size=1000)
        ):
            key = (row.student_id, row.subject.name)
            require(
                key in remaining and _score_for_mode(row, scheme, is_midterm=False)[0],
                "invalid or duplicate mark",
            )
            remaining.remove(key)
        require(not remaining, "pending marks")
    require(reports == 4800, "term report count")
    require(
        not m.StudentFee.objects.annotate(
            paid=Sum(
                "allocations__amount_allocated", filter=Q(allocations__payment__status="ACTIVE")
            )
        )
        .filter(paid__gt=F("amount") - F("discount_amount"))
        .exists(),
        "excess fee credits",
    )
    require(
        not m.Payment.objects.annotate(paid=Sum("allocations__amount_allocated"))
        .filter(Q(paid__isnull=True) | ~Q(paid=F("amount")))
        .exists(),
        "unbalanced payments",
    )
    require(
        m.DailyAttendance.objects.count() == 40 * m.TermEnrollment.objects.count(), "attendance"
    )
    print(
        f"[MBC840] 21 arms x 40 | 21 unique class teachers + 4 subject-only | reports={reports} pending=0 | excess=0",
        flush=True,
    )
