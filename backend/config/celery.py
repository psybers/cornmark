"""Celery application entry point for Gradely.

Workers run ``celery -A config worker``; configuration lives in Django
settings under the ``CELERY_`` namespace (ADR 0009/0013). Task messages
carry internal record IDs only — never files, identity text, or secrets.
"""

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("gradely")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
