"""Start the isolated SQLite demo or prepare the same demo for Render."""

import argparse
import getpass
import os
from pathlib import Path
import sys
import json

EXPECTED = {
    "roster": "18f5692aa900d884",
    "results": "273d05f3f2ab7660",
    "attendance": "7de78eba5f5648cc",
    "finance": "aeccb2fc3797ca79",
}
PREVIOUS = dict(EXPECTED, finance="23673b63e8ba1258")
MARKER = "tams_mbc840_v1_seed"


def credentials():
    from django.conf import settings

    values = []
    for key, label in [("DEMO_USER_PASSWORD", "Teacher"), ("DEMO_ADMIN_PASSWORD", "Management")]:
        password = os.getenv(key, "")
        if not settings.DEMO_ON_RENDER and sys.stdin.isatty():
            password = getpass.getpass(label + " demo password (12+ characters): ")
            if password != getpass.getpass("Confirm password: "):
                raise SystemExit("Passwords did not match. Run again.")
        if len(password.strip()) < 12 or password != password.strip():
            raise SystemExit(f"Set {key} privately to 12+ characters without outer spaces.")
        values.append(password)
    if values[0] == values[1]:
        raise SystemExit("Use different teacher and management demo passwords.")
    return values


def prepare(check=False):
    from django.conf import settings
    from django.db import connection, transaction
    from django.core.management import call_command
    from django.apps import apps
    from django.contrib.auth import get_user_model
    from mbc_verify import signature, validate
    from mbc_seed import populate
    from mbc_paystack import apply_samples

    if settings.SETTINGS_MODULE != "config.mbc_demo":
        raise SystemExit("Refusing to touch the default database.")
    pg = settings.DEMO_ON_RENDER
    if pg:
        if connection.vendor != "postgresql" or settings.DEMO_SCHEMA != "tams_mbc840_v1":
            raise SystemExit("Unexpected database target.")
        with connection.cursor() as cur:
            cur.execute("SHOW search_path")
            if cur.fetchone()[0] != settings.DEMO_SCHEMA:
                raise SystemExit("Unsafe schema path. Refusing to run.")
            cur.execute("SELECT pg_try_advisory_lock(706915421, 841)")
            if not cur.fetchone()[0]:
                raise SystemExit("Another demo build is running.")
            if not check:
                cur.execute("CREATE SCHEMA IF NOT EXISTS tams_mbc840_v1")
            cur.execute("SELECT current_schema()")
            if cur.fetchone()[0] != settings.DEMO_SCHEMA:
                raise SystemExit("Dedicated demo schema unavailable.")
    else:
        expected_path = Path(__file__).resolve().with_name("tams_mbc840_v1.sqlite3")
        if (
            connection.vendor != "sqlite"
            or expected_path.is_symlink()
            or Path(connection.settings_dict["NAME"]).resolve() != expected_path
            or (check and not expected_path.exists())
        ):
            raise SystemExit(
                "Missing or unexpected local demo database. Start with python demo_school.py"
            )
    tables = set(connection.introspection.table_names())
    baseline = None
    exists = MARKER in tables
    if check and not exists:
        raise SystemExit("This is not a prepared MBC840 demo.")
    if tables and not exists:
        raise SystemExit("Unrecognised tables in the demo namespace. No data will be removed.")
    if not exists:
        passwords = credentials()
        with connection.cursor() as cur:
            cur.execute(
                "CREATE TABLE tams_mbc840_v1_seed (version integer PRIMARY KEY, snapshot text NOT NULL)"
            )
    else:
        with connection.cursor() as cur:
            cur.execute("SELECT snapshot FROM tams_mbc840_v1_seed WHERE version=1")
            baseline = cur.fetchone()
        if not baseline:
            if check:
                raise SystemExit("Demo build is incomplete.")
            passwords = credentials()
        elif json.loads(baseline[0]) not in (EXPECTED, PREVIOUS):
            raise SystemExit("Unknown seed version. Refusing to mix demo data.")
    if not check:
        call_command("migrate", interactive=False, verbosity=0)
    if not baseline:
        with transaction.atomic():
            models = [
                get_user_model(),
                *apps.get_app_config("core").get_models(),
                *apps.get_app_config("student_photos").get_models(),
            ]
            if any(model.objects.exists() for model in models):
                raise SystemExit("This namespace already has school data. Refusing to mix seeds.")
            populate(*passwords)
            if not apply_samples():
                raise RuntimeError("Unexpected Paystack sample records. Rolling back demo data.")
            validate()
            sums = signature()
            if sums != EXPECTED:
                print(sums)
                raise RuntimeError("Snapshot mismatch. Rolling back demo data.")
            with connection.cursor() as cur:
                cur.execute(
                    "INSERT INTO tams_mbc840_v1_seed (version,snapshot) VALUES (1,%s)",
                    [json.dumps(sums)],
                )
        print("[MBC840] Fresh data committed with 21 simulated Paystack payments.")
    elif json.loads(baseline[0]) == PREVIOUS:
        if check:
            raise SystemExit("[MBC840] Paystack sample update pending. Run python demo_school.py --prepare first.")
        with transaction.atomic():
            if not apply_samples():
                print("[MBC840] Paystack examples skipped. A target receipt is missing or edited. "
                      "No payments changed. Existing demo preserved.")
                return
            sums = signature()
            with connection.cursor() as cur:
                cur.execute(
                    "UPDATE tams_mbc840_v1_seed SET snapshot=%s WHERE version=1 AND snapshot=%s",
                    [json.dumps(EXPECTED), baseline[0]],
                )
                if cur.rowcount != 1:
                    raise RuntimeError("Demo marker changed during the update. Rolling back.")
        print("[MBC840] Updated 21 simulated Paystack payments. No money moved.")
    else:
        print("[MBC840] Already prepared. Preserved users, passwords and edits.")
        sums = signature()
    print("[MBC840] " + " ".join(f"{key}={value}" for key, value in sums.items()), flush=True)
    if sums != EXPECTED:
        print("[MBC840] CHANGED since installation. No reset performed.")
        if check:
            raise SystemExit(2)
    else:
        if check:
            validate()
        print("[MBC840] MATCH")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true", help="Compare data without writing")
    modes.add_argument(
        "--prepare", action="store_true", help="Prepare only, without starting a local server"
    )
    args = parser.parse_args()
    os.environ["DJANGO_SETTINGS_MODULE"] = "config.mbc_demo"
    import django

    django.setup()
    from django.conf import settings
    from django.db import connections
    from django.core.management import call_command

    if settings.DEMO_ON_RENDER and not (args.prepare or args.check):
        raise SystemExit("Render must use --prepare or --check.")
    try:
        prepare(args.check)
    finally:
        connections.close_all()
    if not args.check and not args.prepare:
        call_command("runserver", "127.0.0.1:8000", use_reloader=False)


if __name__ == "__main__":
    main()
