"""Frozen academic and school definitions for Matrix Bolt College v1."""

from datetime import date, timedelta
from decimal import Decimal
import re
from core.models import AcademicSession, Term, ClassLevel, Subject, School

SCHOOL_NAME = "Matrix Bolt College"
SURNAMES = [
    "Adebisi",
    "Adeyemi",
    "Afolabi",
    "Ahmed",
    "Anyanwu",
    "Balogun",
    "Bello",
    "Chukwu",
    "Danladi",
    "Eze",
    "Ibrahim",
    "Lawal",
    "Mohammed",
    "Nwachukwu",
    "Nwosu",
    "Okafor",
    "Okeke",
    "Oladipo",
    "Olawale",
    "Onyeka",
    "Suleiman",
    "Yusuf",
]
SUBJECTS = [
    "English Language",
    "Mathematics",
    "Basic Science",
    "Basic Technology",
    "Social Studies",
    "Civic Education",
    "Business Studies",
    "Agricultural Science",
    "Physical and Health Education",
    "Computer Studies",
    "Christian Religious Studies",
    "Islamic Religious Studies",
    "Creative and Cultural Arts",
    "French",
    "Home Economics",
    "Biology",
    "Chemistry",
    "Physics",
    "Further Mathematics",
    "Geography",
    "Economics",
    "Government",
    "Literature in English",
    "Commerce",
    "Financial Accounting",
]
JSS_SUBJECTS = [
    "English Language",
    "Mathematics",
    "Basic Science",
    "Basic Technology",
    "Social Studies",
    "Civic Education",
    "Business Studies",
    "Agricultural Science",
    "Physical and Health Education",
    "Computer Studies",
    "Creative and Cultural Arts",
    "French",
    "Home Economics",
]
SS_COMMON = ["English Language", "Mathematics", "Civic Education"]
SS_TRACKS = {
    "SCIENCE": [
        "Biology",
        "Chemistry",
        "Physics",
        "Further Mathematics",
        "Geography",
        "Agricultural Science",
    ],
    "ARTS": [
        "Government",
        "Literature in English",
        "Economics",
        "Geography",
        "Christian Religious Studies",
    ],
    "COMMERCIAL": [
        "Economics",
        "Commerce",
        "Financial Accounting",
        "Government",
        "Computer Studies",
    ],
}


def class_names():
    # Every actual class arm/stream is a ClassLevel. There are no standalone
    # year-group records such as "JSS 1" or "SS 1".
    names = []
    for year in (1, 2, 3):
        names.extend([f"JSS {year}A", f"JSS {year}B", f"JSS {year}C"])
    for year in (1, 2, 3):
        names.extend(
            [
                f"SS {year}A Science",
                f"SS {year}B Science",
                f"SS {year}C Arts",
                f"SS {year}D Commercial",
            ]
        )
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


def ensure_terms(school):
    definitions = [
        (
            "2024/2025",
            [
                ("First Term", date(2024, 9, 16), date(2024, 12, 13)),
                ("Second Term", date(2025, 1, 13), date(2025, 4, 11)),
                ("Third Term", date(2025, 4, 28), date(2025, 7, 18)),
            ],
        ),
        (
            "2025/2026",
            [
                ("First Term", date(2025, 9, 15), date(2025, 12, 12)),
                ("Second Term", date(2026, 1, 12), date(2026, 4, 10)),
                ("Third Term", date(2026, 4, 27), date(2026, 7, 17)),
            ],
        ),
        (
            "2026/2027",
            [
                ("First Term", date(2026, 9, 14), date(2026, 12, 11)),
            ],
        ),
    ]
    terms = []
    for session_name, term_defs in definitions:
        session, _ = AcademicSession.objects.get_or_create(school=school, name=session_name)
        for term_name, start, end in term_defs:
            term, _ = Term.objects.get_or_create(
                session=session,
                name=term_name,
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
            school=school,
            name=name,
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
        religion = (
            "Islamic Religious Studies" if student_index % 3 == 0 else "Christian Religious Studies"
        )
        return [
            s
            for s in JSS_SUBJECTS
            if s not in ("Creative and Cultural Arts", "French", "Home Economics")
        ] + ["Creative and Cultural Arts", religion, "French", "Home Economics"]
    return SS_COMMON + SS_TRACKS[stream_track(name)]
