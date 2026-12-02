"""Celery runs the daily reminder job. `celery -A config worker` and `celery -A config beat`."""

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("o3_pms")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
