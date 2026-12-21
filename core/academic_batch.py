"""Request-local bulk reads for a single school's academic calculations."""

from collections import defaultdict, namedtuple
from django.db.models import Q

from .models import (
    AssessmentScheme,
    ClassLevel,
    ClassSubject,
    StudentSubject,
    Subject,
    SubjectScore,
    TermEnrollment,
)
from .services import get_ordered_terms

# A lightweight row avoids creating another Subject object per mark.
_Mark = namedtuple("_Mark", "subject subject_id ca1_score ca2_score exam_score")


class AcademicBatch:
    """Keep lookups local to the requested pupils and terms. Never cache across requests."""

    def __init__(self, school, students, term=None, *, terms=None, current_only=False):
        self.school = school
        if current_only and term is not None:
            self.terms = [term]
        else:
            self.terms = list(terms) if terms is not None else get_ordered_terms(school=school)
        if term is not None:
            self.terms = self.through(term)
            if not any(t.pk == term.pk for t in self.terms):
                self.terms.append(term)
        tids = [t.pk for t in self.terms]
        ids = [s.pk for s in students]
        self.classes = {c.pk: c for c in ClassLevel.objects.filter(school=school)}
        for cls in self.classes.values():
            cls.school = school
        self.enrolled = {
            (sid, tid): cid
            for sid, tid, cid in TermEnrollment.objects.filter(student_id__in=ids, term_id__in=tids)
            .order_by()
            .values_list("student_id", "term_id", "class_level_id")
        }
        self.subjects = {
            s.pk: s for s in Subject.objects.filter(school=school, is_active=True).order_by("name")
        }
        scope = Q(term_id__in=tids) | Q(term__isnull=True)
        self.compulsory = defaultdict(set)
        for cid, tid, sub in (
            ClassSubject.objects.filter(
                scope,
                class_level_id__in=self.classes.keys(),
                is_compulsory=True,
            )
            .order_by()
            .values_list("class_level_id", "term_id", "subject_id")
        ):
            self.compulsory[cid, tid].add(sub)
        self.overrides = defaultdict(lambda: (set(), set()))
        for sid, tid, sub, enabled in (
            StudentSubject.objects.filter(
                scope,
                student_id__in=ids,
            )
            .order_by()
            .values_list("student_id", "term_id", "subject_id", "is_active")
            .iterator(chunk_size=2000)
        ):
            self.overrides[sid, tid][int(enabled)].add(sub)
        self.marks = defaultdict(dict)
        scores = (
            SubjectScore.objects.filter(student_id__in=ids, term_id__in=tids)
            .order_by()
            .values_list("student_id", "term_id", "subject_id", "ca1_score", "ca2_score", "exam_score")
        )
        for sid, tid, sub, ca1, ca2, exam in scores.iterator(chunk_size=2000):
            if sub in self.subjects:
                self.marks[sid, tid][sub] = _Mark(self.subjects[sub], sub, ca1, ca2, exam)
        self.schemes = {}
        self.fallback = None
        for scheme in AssessmentScheme.objects.filter(school=school):
            if self.fallback is None:
                self.fallback = scheme
            self.schemes.setdefault((scheme.class_level_id, scheme.term_id), scheme)
        if self.fallback is None:
            self.fallback = AssessmentScheme(school=school)

    def through(self, term):
        for i, candidate in enumerate(self.terms):
            if candidate.pk == term.pk:
                return self.terms[: i + 1]
        return self.terms

    def class_for(self, student, term):
        cid = self.enrolled.get((student.pk, term.pk), student.class_level_id)
        return self.classes.get(cid)

    def scheme(self, cls, term):
        cid = cls.pk if cls else None
        for key in ((cid, term.pk), (cid, None), (None, term.pk), (None, None)):
            if key in self.schemes:
                return self.schemes[key]
        return self.fallback

    def registered(self, student, term):
        # Follow get_student_registered_subjects, including explicit exemptions,
        # standing assignments and the fallback for a scores-only legacy record.
        sid, tid = student.pk, term.pk
        cid = self.enrolled.get((sid, tid), student.class_level_id)
        if cid is not None and cid not in self.classes:
            return set()
        base = self.compulsory.get((cid, None), set()) | self.compulsory.get((cid, tid), set())
        removed, added = set(), set()
        for key in ((sid, None), (sid, tid)):
            if key in self.overrides:
                off, on = self.overrides[key]
                removed.update(off)
                added.update(on)
        if not (base or removed or added):
            return set(self.marks.get((sid, tid), {}))
        return ((base - removed) | added) & self.subjects.keys()

    def scores(self, student, term, registered=None):
        if registered is None:
            registered = self.registered(student, term)
        raw = self.marks.get((student.pk, term.pk), {})
        return [row for key, row in raw.items() if key in registered]
