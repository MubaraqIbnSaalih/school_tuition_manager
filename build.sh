#!/usr/bin/env bash
set -o errexit

pip install -r requirements.txt
python manage.py collectstatic --noinput
python manage.py migrate --noinput

# Opt in only on the disposable TAMS demo. Keep this out of Gunicorn startup.
if [[ -n "${TAMS_DEMO_REFRESH:-}" ]]; then
    python -u render_demo.py
fi
