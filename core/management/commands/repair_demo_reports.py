"""Reconcile synthetic academic records. Never call this from a report or a migration."""
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP
import random
import re

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from core.academic_services import _score_for_mode, get_assessment_scheme
from core.models import (
    ClassSubject, School, StaffProfile, Student, StudentSubject, Subject,
    SubjectScore, TermEnrollment,
)

DEMO = "Matrix Bolt College"
COMBINED = {"Civic & Social Studies", "Civic and Social Studies"}
SPLIT = {"Civic Education", "Social Studies"}
FIELDS = ("ca1_score", "ca2_score", "exam_score")


# Exact course names from the earlier 504-student Matrix Bolt fixture.
# Preserve distinct subject IDs and reject unrelated courses.
LEGACY_SUBJECTS = {
    "Computer & ICT", "Government & Literature", "Cultural & Creative Arts",
    "Animal Husbandry", "Data Processing", "Marketing",
}


class UnrecognisedCourses(CommandError):
    """Abort the academic transaction while allowing a safe code deployment."""


def guard():
    schools = list(School.objects.all()[:2])
    if len(schools) != 1 or schools[0].name != DEMO:
        raise CommandError("Requires an isolated Matrix Bolt College demo database.")
    school = schools[0]
    if not StaffProfile.objects.filter(
        school=school, user__username__in=["demo_mbc_proprietor", "matrix.owner"]
    ).exists():
        raise CommandError("Expected demo staff are missing.")
    students = dict(Student.objects.order_by().values_list("pk", "admission_number"))
    if not students or any(not re.fullmatch(r"(MBC-DEMO/[0-9]{5}|MBC/2026/[0-9]{3,5})", n or "")
                           for n in students.values()):
        raise CommandError("Unexpected student identifiers or an empty roster. No changes made.")
    if Student.objects.exclude(class_level__school=school).exists():
        raise CommandError("Unassigned student or school mismatch. No changes made.")
    return school, students


def catalogue(school, students):
    enrolments = {}
    for row in TermEnrollment.objects.order_by().select_related("class_level", "term__session"):
        if (row.class_level.school_id != school.pk or row.term.session.school_id != school.pk
                or row.term.session.name not in {"2024/2025", "2025/2026", "2026/2027"}):
            raise CommandError("Unexpected school or academic session. Review the demo before proceeding.")
        enrolments[row.student_id, row.term_id] = (row.class_level, row.term)
    if set(students) != {s for s, t in enrolments}:
        raise CommandError("Some demo students have no term enrolment. Check the roster first.")
    return enrolments


def registrations(enrolments, active, excluded):
    # Match get_student_registered_subjects in bulk, including explicit exemptions.
    compulsory = defaultdict(set)
    assigned = defaultdict(set)
    dropped = defaultdict(set)
    scored = defaultdict(set)
    for cls, term, subject in ClassSubject.objects.filter(is_compulsory=True).order_by().values_list(
            "class_level_id", "term_id", "subject_id"):
        compulsory[cls, term].add(subject)
    for student, term, subject, enabled in StudentSubject.objects.order_by().values_list(
            "student_id", "term_id", "subject_id", "is_active"):
        (assigned if enabled else dropped)[student, term].add(subject)
    for student, term, subject in SubjectScore.objects.order_by().values_list(
            "student_id", "term_id", "subject_id"):
        scored[student, term].add(subject)
    result = {}
    for (student, term), (cls, _) in enrolments.items():
        base = compulsory[cls.pk, None] | compulsory[cls.pk, term]
        add = assigned[student, None] | assigned[student, term]
        remove = dropped[student, None] | dropped[student, term]
        ids = ((base - remove) | add) if base or add or remove else scored[student, term]
        if not (ids & active) and (student, term) not in excluded:
            raise CommandError("An enrolled student has no active subjects. Check academic setup first.")
        result[student, term] = ids & active
    return result


def retire_duplicate(subject, enrolments, targets):
    # Preserve combined-only cohorts and previously marked history. In mixed
    # classes an individual term exemption takes precedence over compulsory rows.
    by_class, by_student = defaultdict(set), defaultdict(set)
    for key, (cls, term) in enrolments.items():
        sid, tid = key
        for scope in (None, tid):
            by_class[cls.pk, scope].add(key)
            by_student[sid, scope].add(key)
    obsolete = []
    for item in ClassSubject.objects.filter(subject_id=subject, is_compulsory=True):
        keys = by_class[item.class_level_id, item.term_id]
        if keys and keys <= targets:
            obsolete.append(item.pk)
    ClassSubject.objects.filter(pk__in=obsolete).update(is_compulsory=False)

    preserve = set()
    deactivate = []
    for item in StudentSubject.objects.filter(subject_id=subject, is_active=True):
        keys = by_student[item.student_id, item.term_id]
        if keys & targets:
            deactivate.append(item.pk)
            preserve.update(keys - targets)
    StudentSubject.objects.filter(pk__in=deactivate).update(is_active=False)
    # Move any historical exception to its own term before disabling a standing
    # duplicate. Active rows override inactive ones in the application's resolver.
    for student, term in sorted(preserve):
        StudentSubject.objects.update_or_create(student_id=student, subject_id=subject,
                                              term_id=term, defaults={"is_active": True})
    existing = set(StudentSubject.objects.filter(subject_id=subject).order_by().values_list(
        "student_id", "term_id"))
    StudentSubject.objects.bulk_create([
        StudentSubject(student_id=s, term_id=t, subject_id=subject, is_active=False)
        for s, t in sorted(targets - existing)
    ], batch_size=300)


def scan(school, students, enrolments, apply):
    import seed_demo
    names = dict(Subject.objects.filter(school=school, is_active=True).values_list("pk", "name"))
    # Rosters are historical. A pupil who left later can still have an active
    # earlier term. Keep inactive rows in scope for the duplicate history guard.
    excluded = set(TermEnrollment.objects.exclude(status=Student.STATUS_ACTIVE)
                   .order_by().values_list("student_id", "term_id"))
    registered = registrations(enrolments, set(names), excluded)
    split = {pk for pk, name in names.items() if name in SPLIT}
    combined = {pk for pk, name in names.items() if name in COMBINED}
    duplicates = defaultdict(set)
    allowed = set(seed_demo.SUBJECTS) | COMBINED | LEGACY_SUBJECTS
    unknown = Counter()
    schemes = {}
    creates, updates = [], []
    stats = dict(reports=len(enrolments) - len(excluded), duplicates=0,
                 skipped_inactive=len(excluded), missing_rows=0,
                 missing_ca1=0, missing_ca2=0, missing_exam=0, pending=0)
    for tid in sorted({t for _, t in enrolments}):
        rows = SubjectScore.objects.filter(term_id=tid).order_by()
        if apply:
            rows = rows.select_for_update()
        scores = {(r.student_id, r.subject_id): r for r in rows}
        for (student, term_id), ids in registered.items():
            if tid != term_id or (student, term_id) in excluded:
                continue
            cls, term = enrolments[student, tid]
            if (cls.pk, tid) not in schemes:
                schemes[cls.pk, tid] = get_assessment_scheme(school, cls, term)
            scheme = schemes[cls.pk, tid]
            maxima = (scheme.max_ca1, scheme.max_ca2, scheme.max_exam)
            if min(maxima) < 0 or sum(maxima) <= 0:
                raise CommandError("Invalid assessment maxima. No changes committed.")
            pending = False
            for subject in sorted(ids):
                row = scores.get((student, subject))
                if (subject in combined and len(split) == 2 and split <= ids and
                        (not row or all(getattr(row, field) is None for field in FIELDS))):
                    duplicates[subject].add((student, tid))
                    stats["duplicates"] += 1
                    pending = True
                    continue
                if row and _score_for_mode(row, scheme, is_midterm=False)[0]:
                    continue
                pending = True
                if names[subject] not in allowed:
                    unknown[names[subject]] += 1
                    continue
                if not row:
                    stats["missing_rows"] += 1
                    row = SubjectScore(student_id=student, term_id=tid, subject_id=subject)
                rng = random.Random(f"TAMS-demo/{students[student]}/{tid}/{names[subject]}")
                # Synthetic components only. Never replace an entered mark, including 0.
                for field, maximum, label in zip(FIELDS, maxima, ("ca1", "ca2", "exam")):
                    if maximum > 0 and getattr(row, field) is None:
                        stats["missing_" + label] += 1
                        value = maximum * Decimal(rng.randint(42, 93)) / 100
                        setattr(row, field, value.quantize(Decimal(".01"), rounding=ROUND_HALF_UP))
                if apply:
                    row.updated_at = timezone.now()
                    (updates if row.pk else creates).append(row)
            stats["pending"] += int(pending)
    if unknown:
        # Aggregate diagnostics only, without admission numbers or student names.
        summary = ", ".join(f"{ascii(name)} ({count})" for name, count in sorted(unknown.items()))
        if apply:
            raise UnrecognisedCourses(f"Unrecognised pending subjects: {summary}")
        stats["unrecognised_subjects"] = summary
    if apply:
        for subject, targets in duplicates.items():
            retire_duplicate(subject, enrolments, targets)
        SubjectScore.objects.bulk_create(creates, batch_size=250)
        SubjectScore.objects.bulk_update(updates, [*FIELDS, "updated_at"], batch_size=200)
        if duplicates:
            for subject, targets in duplicates.items():
                for key in targets:
                    registered[key].discard(subject)
            if registrations(enrolments, set(names), excluded) != registered:
                raise CommandError("Registration verification failed. Rolled back.")
    return stats


class Command(BaseCommand):
    help = "Check Matrix Bolt College synthetic reports. Use --apply to repair demo data only."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")

    @transaction.atomic
    def handle(self, *args, **options):
        from django.db import connection
        apply = options["apply"]
        if connection.vendor == "postgresql" and apply:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_try_advisory_xact_lock(706915421, 840)")
                if not cursor.fetchone()[0]:
                    raise CommandError("Another demo update is in progress.")
        school, students = guard()
        enrolments = catalogue(school, students)
        def report(label, stats):
            self.stdout.write("[TAMS] " + label + " " + " ".join(f"{k}={v}" for k,v in stats.items()))
        report("Before", scan(school, students, enrolments, apply))
        if not apply:
            self.stdout.write("[TAMS] Preview only. No changes made.")
            return
        after = scan(school, students, enrolments, False)
        report("After", after)
        if after["pending"]:
            raise CommandError("Incomplete demo results remain. Rolled back.")
        self.stdout.write("[TAMS] Demo reports verified. GPA and ranks refresh when reports open.")
