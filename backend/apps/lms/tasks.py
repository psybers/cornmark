"""Celery tasks for the lms app."""

import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(name="lms.extract_page_texts")  # type: ignore[untyped-decorator]
def extract_page_texts_task(file_id: int) -> str:
    """Extract per-page text for one submission file (LA-01, heavy queue).

    Thin wrapper over ``apps.lms.page_text.extract_and_store`` — the
    service owns idempotency so redelivered or duplicated deliveries are
    safe. Routed to the dedicated extract queue: OCR is CPU-bound and
    ordinary late-acked work is process-separated from durable job
    triggers (ADR 0148).
    """
    from apps.lms.page_text import extract_and_store

    try:
        return extract_and_store(file_id)
    except Exception:
        logger.exception("extract_page_texts failed for file %s", file_id)
        return "error"
