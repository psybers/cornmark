"""CornMark Django project package.

Importing the package exposes the Celery app so ``celery -A config``
can locate it (standard Django+Celery layout).
"""

from config.celery import app as celery_app

__all__ = ["celery_app"]
