"""Isolated Matrix Bolt College demonstration. Opt in via the demo launcher or Render."""

import os
import sys
from pathlib import Path
from django.core.exceptions import ImproperlyConfigured
from .settings import *  # noqa: F403

if (
    Path(sys.argv[0]).name in {"render_demo.py", "seed_demo.py"}
    or "seed_demo_school" in sys.argv[1:]
):
    raise ImproperlyConfigured(
        "Legacy seed commands are disabled for this demo. Use demo_school.py."
    )

DEMO_SCHEMA = "tams_mbc840_v1"
DEMO_HOST = "school-tuition-manager.onrender.com"
DEMO_ON_RENDER = bool(os.getenv("RENDER") or os.getenv("RENDER_EXTERNAL_HOSTNAME"))
if DEMO_ON_RENDER:
    if os.getenv("RENDER_EXTERNAL_HOSTNAME") != DEMO_HOST or not DATABASE_URL:
        raise ImproperlyConfigured(
            "Use this profile only on the designated Render demo with PostgreSQL."
        )
    db = DATABASES["default"]
    if not db["ENGINE"].endswith(".postgresql"):
        raise ImproperlyConfigured("The hosted demo requires PostgreSQL.")
    # Never fall back to the old public tables, even if the schema is missing.
    db.setdefault("OPTIONS", {})["options"] = "-c search_path=" + DEMO_SCHEMA
else:
    # Always use a separate file locally, even if the project has a DATABASE_URL.
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "tams_mbc840_v1.sqlite3",
        }
    }
    ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]
    SECURE_SSL_REDIRECT = SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = False
SESSION_COOKIE_NAME = "mbc840v1_session"
CSRF_COOKIE_NAME = "mbc840v1_csrftoken"
MEDIA_ROOT = BASE_DIR / "media" / DEMO_SCHEMA
PAYSTACK_SECRET_KEY = PAYSTACK_PUBLIC_KEY = ""
