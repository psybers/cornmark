"""PDF validation sandbox tests (P02-06).

``validate_pdf_bytes`` runs all pypdf work in a resource-limited
subprocess; these tests cover the in-process fast rejections plus the
wall-clock and RSS memory bounds enforced by the parent.
"""

from typing import Any

import pytest

from apps.lms.pdf import PdfValidationError, validate_pdf_bytes
from apps.lms.pdf_fixtures import PdfPage, build_pdf

PDF_BYTES = build_pdf([PdfPage(f"Page {i}", ("body",)) for i in range(3)])


def test_valid_pdf_returns_page_count() -> None:
    assert validate_pdf_bytes(PDF_BYTES) == 3


def test_non_pdf_signature_rejected_without_subprocess() -> None:
    with pytest.raises(PdfValidationError, match="not a PDF"):
        validate_pdf_bytes(b"this is not a pdf at all")


def test_byte_limit_rejected_without_subprocess(settings: Any) -> None:
    settings.LMS_MAX_FILE_BYTES = 8
    with pytest.raises(PdfValidationError, match="byte limit"):
        validate_pdf_bytes(PDF_BYTES)


def test_corrupt_pdf_with_signature_rejected() -> None:
    with pytest.raises(PdfValidationError, match="corrupt or unreadable"):
        validate_pdf_bytes(b"%PDF-1.4\nthis is not really a pdf")


def test_wall_clock_timeout_kills_sandbox(settings: Any) -> None:
    """A zero-second budget must abort the parse, not hang the worker."""
    settings.LMS_PDF_TIMEOUT_SECONDS = 0
    with pytest.raises(PdfValidationError, match="exceeded the 0-second limit"):
        validate_pdf_bytes(PDF_BYTES)


def test_rss_limit_kills_sandbox(settings: Any) -> None:
    """A 1-byte memory budget is exceeded by any live interpreter, so the
    parent must kill the child and report a bounded failure."""
    settings.LMS_PDF_MAX_MEMORY_BYTES = 1
    with pytest.raises(PdfValidationError, match="memory limit"):
        validate_pdf_bytes(PDF_BYTES)
