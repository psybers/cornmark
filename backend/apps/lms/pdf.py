"""Submission-PDF validation for the file-import job (P02-06).

Validates actual bytes — never provider metadata alone — before a file
is cached: byte/page limits, the ``%PDF-`` signature, encrypted and
corrupt documents, and a parseable page tree. ``pypdf`` is the selected
PDF processing library (see docs/decisions); limits come from
``settings.LMS_MAX_FILE_BYTES`` / ``settings.LMS_MAX_FILE_PAGES``.
"""

import io

from django.conf import settings
from pypdf import PdfReader
from pypdf.errors import PyPdfError

# The PDF header may be preceded by up to 1024 bytes of junk per the spec.
_PDF_HEADER_WINDOW = 1024
_PDF_SIGNATURE = b"%PDF-"


class PdfValidationError(ValueError):
    """The downloaded bytes are not an acceptable PDF (permanent failure)."""


def validate_pdf_bytes(data: bytes) -> int:
    """Validate ``data`` as a PDF; return its page count.

    Raises ``PdfValidationError`` with a safe, student-data-free message
    for every rejection so the reason can be persisted on the file record.
    """
    if len(data) > settings.LMS_MAX_FILE_BYTES:
        raise PdfValidationError(f"PDF exceeds the {settings.LMS_MAX_FILE_BYTES}-byte limit.")
    if _PDF_SIGNATURE not in data[:_PDF_HEADER_WINDOW]:
        raise PdfValidationError("File content is not a PDF.")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise PdfValidationError("PDF is encrypted and cannot be imported.")
        page_count = len(reader.pages)
    except PdfValidationError:
        raise
    except (PyPdfError, ValueError, OSError) as exc:
        raise PdfValidationError("PDF is corrupt or unreadable.") from exc
    if page_count == 0:
        raise PdfValidationError("PDF contains no pages.")
    if page_count > settings.LMS_MAX_FILE_PAGES:
        raise PdfValidationError(
            f"PDF has {page_count} pages, exceeding the {settings.LMS_MAX_FILE_PAGES}-page limit."
        )
    return page_count
