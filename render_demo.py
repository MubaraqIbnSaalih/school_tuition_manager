"""Opt-in Render helper for the Matrix Bolt College demo, after migrations."""
import os
import re
from types import SimpleNamespace

DEMO_HOST = "school-tuition-manager.onrender.com"
SCHOOL = "Matrix Bolt College"


def main():
    action = os.environ.get("TAMS_DEMO_REFRESH", "").strip()
    if not action:
        return
    if os.environ.get("RENDER_EXTERNAL_HOSTNAME") != DEMO_HOST:
        raise SystemExit("Demo refresh refused. Check the demo hostname in render_demo.py.")
    if not os.environ.get("DATABASE_URL"):
        raise SystemExit("Demo refresh refused. DATABASE_URL is missing.")
    if action not in {"CHECK", "CHECK-REPORTS", "REPAIR-REPORTS"} and not re.fullmatch(r"(FILL|REBUILD)-MBC-840-[0-9]{2,6}", action):
        raise SystemExit("Unrecognised TAMS_DEMO_REFRESH value. Use CHECK first.")

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django
    django.setup()
    from django.db import connection, transaction
    from django.db.models import Count, Q
    from core.models import ClassLevel, School, Student
    import seed_demo as seed

    if connection.vendor != "postgresql":
        raise SystemExit("Django is not using PostgreSQL. Check DATABASE_URL and config/settings.py.")
    if seed.SCHOOL_NAME != SCHOOL or seed.ADMISSION_PREFIX != "MBC-DEMO":
        raise SystemExit("Unexpected seed target. Check the version of seed_demo.py.")
    expected = set(seed.class_names())
    if len(expected) != 21:
        raise SystemExit("Expected the seed version with 21 class arms.")

    def summary():
        classes = ClassLevel.objects.filter(school__name=SCHOOL)
        names = set(classes.values_list("name", flat=True))
        students = Student.objects.filter(class_level__school__name=SCHOOL)
        counts = dict(students.order_by().values_list("class_level__name").annotate(n=Count("pk")))
        new = students.filter(admission_number__startswith="MBC-DEMO/").count()
        old = students.filter(admission_number__startswith="MBC/2026/").count()
        print(f"[TAMS] PostgreSQL | schools={School.objects.count()} | Matrix Bolt College "
              f"classes={classes.count()} | students assigned to classes={students.count()} "
              f"| MBC-DEMO={new} | legacy={old}")
        print(f"[TAMS] Missing arms={len(expected - names)} | extra classes={len(names - expected)} "
              f"| arms with 40 students={sum(counts.get(k) == 40 for k in expected)}/21")
        return classes.count() == 21 and names == expected and new == 840 and all(
            counts.get(k) == 40 for k in expected
        )

    if action == "CHECK":
        summary()
        print("[TAMS] Check complete. No seed changes made.")
        return

    if action in {"CHECK-REPORTS", "REPAIR-REPORTS"}:
        from django.core.management import call_command
        from core.management.commands.repair_demo_reports import UnrecognisedCourses
        summary()
        try:
            call_command("repair_demo_reports", apply=action == "REPAIR-REPORTS")
        except UnrecognisedCourses as exc:
            # The atomic command has rolled back. Keep the previous results intact.
            print(f"[TAMS] REPAIR PAUSED. No report changes committed. {exc}")
            print("[TAMS] Remove TAMS_DEMO_REFRESH and review the listed subjects.")
            return
        print("[TAMS] Report action complete. Remove TAMS_DEMO_REFRESH from Render.")
        return

    rebuild = action.startswith("REBUILD-")
    with transaction.atomic():
        with connection.cursor() as cur:
            # Serialise concurrent deploys and commit the receipt with the seed.
            cur.execute("SELECT pg_try_advisory_xact_lock(706915421, 840)")
            if not cur.fetchone()[0]:
                raise RuntimeError("A demo refresh is already running. Wait for that build.")
            cur.execute("""CREATE TABLE IF NOT EXISTS tams_demo_refresh_log (
                request_key varchar(64) PRIMARY KEY,
                completed_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""")
            cur.execute("SELECT 1 FROM tams_demo_refresh_log WHERE request_key = %s", [action])
            if cur.fetchone():
                print(f"[TAMS] {action} already completed. Skipping.")
                return

        if not os.environ.get("DEMO_USER_PASSWORD", "").strip():
            raise RuntimeError("Set DEMO_USER_PASSWORD privately on Render before seeding.")
        if School.objects.exclude(name=SCHOOL).exists() or School.objects.count() > 1:
            raise RuntimeError("Refusing to seed a database with other schools or duplicate demo schools.")
        existing = School.objects.filter(name=SCHOOL).first()
        if Student.objects.exclude(
            Q(admission_number__startswith="MBC-DEMO/") | Q(admission_number__startswith="MBC/2026/")
        ).exists():
            raise RuntimeError("Unexpected student identifiers. Inspect the demo database before proceeding.")
        if not existing and Student.objects.exists():
            raise RuntimeError("Student records exist without the expected demo school.")
        if not rebuild and Student.objects.filter(admission_number__startswith="MBC/2026/").exists():
            raise RuntimeError("FILL stopped to avoid mixing legacy and new demo cohorts. See README.")
        print(f"[TAMS] Starting {action}. Keep this database free of edits until completion.")
        summary()
        seed.run(SimpleNamespace(school_name=SCHOOL, students_per_class=40, reset_demo_data=rebuild))
        exact = summary()
        if rebuild and not exact:
            raise RuntimeError("Rebuild did not produce exactly 21 arms of 40. Rolling back.")
        if not exact:
            print("[TAMS] FILL preserved existing records. The result differs from a fresh demo.")
        with connection.cursor() as cur:
            cur.execute("INSERT INTO tams_demo_refresh_log (request_key) VALUES (%s)", [action])
    print(f"[TAMS] {action} committed. Remove TAMS_DEMO_REFRESH from Render.")


if __name__ == "__main__":
    main()
