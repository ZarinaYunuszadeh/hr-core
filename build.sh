#!/usr/bin/env bash
set -o errexit
pip install -r requirements.txt
python manage.py collectstatic --no-input
python manage.py migrate
# Birinchi ishga tushirishda namuna kompaniya va loginlar yaratiladi (takror ishga tushsa, o‘zgarmaydi)
if [ -n "$DEMO_PASSWORD" ]; then
  python manage.py seed_demo --password "$DEMO_PASSWORD"
fi
