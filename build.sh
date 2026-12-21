#!/usr/bin/env bash
set -e
pip install -r requirements.txt
python manage.py collectstatic --noinput

if [[ "${DJANGO_SETTINGS_MODULE:-}" == "config.mbc_demo" ]]; then
    python -u demo_school.py --prepare
else
    python manage.py migrate --noinput
    if [[ -n "${TAMS_DEMO_REFRESH:-}" ]]; then
        python -u render_demo.py
    fi
fi
