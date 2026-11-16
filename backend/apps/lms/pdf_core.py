"""Pure pypdf parsing core for the PDF sandbox subprocess (P02-06).

Loaded by ``apps.lms.pdf_sandbox`` inside a resource-limited child
process, so this module must stay dependency-light: pypdf + stdlib
only, no Django imports.
"""

import io
from typing import Any, cast

from pypdf import PdfReader
from pypdf.errors import PyPdfError


class PdfParseError(ValueError):
    """The PDF bytes could not be parsed within the given bounds."""


def parse_pdf_page_count(data: bytes, max_pages: int) -> int:
    """Parse ``data`` as a PDF and return its page count.

    Raises ``PdfParseError`` with a safe message for encrypted,
    corrupt, empty, or over-``max_pages`` documents. All pypdf work —
    including the page-tree walk — happens here so the caller can run
    it under process-level CPU/memory/time limits.
    """
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise PdfParseError("PDF is encrypted and cannot be imported.")
        # Cheap pre-check before pypdf walks the page tree: for
        # non-encrypted files ``len(reader.pages)`` flattens every page
        # node, so a document *declaring* more pages than the limit is
        # rejected here without paying that walk. The flattened count
        # below remains authoritative — a wrong /Count cannot smuggle a
        # larger real tree past the limit.
        declared = _declared_page_count(reader)
        if declared is not None and declared > max_pages:
            raise PdfParseError(f"PDF has {declared} pages, exceeding the {max_pages}-page limit.")
        page_count = len(reader.pages)
    except PdfParseError:
        raise
    except (PyPdfError, ValueError, OSError) as exc:
        raise PdfParseError("PDF is corrupt or unreadable.") from exc
    if page_count == 0:
        raise PdfParseError("PDF contains no pages.")
    if page_count > max_pages:
        raise PdfParseError(f"PDF has {page_count} pages, exceeding the {max_pages}-page limit.")
    return page_count


def _declared_page_count(reader: PdfReader) -> int | None:
    """Return the page tree's declared ``/Count`` without flattening it.

    Returns None when the value is absent or unreadable — the flattened
    ``len(reader.pages)`` check then decides alone.
    """
    try:
        pages = cast(Any, reader.root_object["/Pages"])
        count = pages.get("/Count") if pages is not None else None
    except Exception:
        return None
    return count if isinstance(count, int) and not isinstance(count, bool) else None
