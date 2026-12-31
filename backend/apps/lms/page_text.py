"""Per-page text extraction for submission PDFs (LA-01/LA-09).

Born-digital PDFs carry a text layer; scanned or handwritten pages do
not, which leaves screen-reader users with no way to read their own
work. This module builds a per-page plain-text alternative:

1. Embedded text is extracted with pypdf inside the resource-limited
   ``apps.lms.page_text_sandbox`` subprocess.
2. Pages whose embedded text is missing or thinner than
   ``EMBEDDED_TEXT_MIN_CHARS`` (scans are raster images) are rendered
   through the Phase-3 render sandbox and OCR'd full-page through the
   Phase-3 OCR sandbox (RapidOCR, ``mode="full"``), capped at
   ``MAX_OCR_PAGES`` pages per file so a large scan cannot monopolize
   the heavy worker.

Embedded text that extracts without error but is not text at all —
glyph-name echo from Type3 fonts lacking a ToUnicode mapping
(``/0/1 /2 /1/3``), or control-character soup — is detected by
``apps.lms.text_quality.is_garbage_text`` and DISCARDED rather than
served: the page is treated as having no usable text layer and falls
into the same OCR path as a scan, so the user either gets honest OCR
text (labelled as approximate) or an honest "no text could be
recovered" state — never confident garbage.

Extraction runs in the ``lms.extract_page_texts`` Celery task on the
dedicated ``extract`` queue — never in a request — and persists onto the shared
``SubmissionFile`` so every learner surface (exam review, PDF-assignment
review, page selection) reads one consistent result. OCR quality is a
best-effort reading-order approximation: printed text OCRs reliably,
handwriting does not; the UI labels OCR'd text accordingly.
"""

import json
import logging
import sys
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core.proc import (
    SandboxMemoryError,
    SandboxTimeoutError,
    run_sandboxed,
)
from apps.lms.models import SubmissionFile
from apps.lms.text_quality import is_garbage_text

logger = logging.getLogger(__name__)

_BACKEND_ROOT = Path(__file__).resolve().parents[2]

# Pages whose embedded text layer is thinner than this are treated as
# scanned/raster and fall back to OCR. A born-digital page with real
# content virtually always exceeds it; a scan yields nothing. Thickness
# is measured in NON-WHITESPACE characters: extraction layout inserts
# copious whitespace that carries no content, and a whitespace-padded
# page is thin in substance.
EMBEDDED_TEXT_MIN_CHARS = 40

# OCR is the expensive path (~seconds per page of CPU). The cap bounds
# worst-case extraction-worker time per file; pages beyond it keep whatever
# embedded text they have (usually none) and the UI reports the gap.
MAX_OCR_PAGES = 40

# Pages per OCR sandbox call: the engine's wall-clock timeout is
# per-call, so batches stay small enough to finish inside it.
OCR_BATCH_SIZE = 4

# Re-dispatch guard for the lazy endpoint path: a pending extraction
# older than this is presumed lost (worker died mid-task) and is
# dispatched again. The task itself is idempotent, so a duplicate
# delivery only repeats identical work.
REDISPATCH_AFTER_SECONDS = 15 * 60


class PageTextError(ValueError):
    """Page-text extraction could not be completed within its bounds."""


def extract_embedded_texts(data: bytes) -> list[str]:
    """Per-page embedded text layer via the rlimited pypdf sandbox."""
    timeout = settings.LMS_PDF_TIMEOUT_SECONDS
    max_memory = settings.LMS_PDF_MAX_MEMORY_BYTES
    cmd = [
        sys.executable,
        "-m",
        "apps.lms.page_text_sandbox",
        str(settings.LMS_MAX_FILE_PAGES),
        str(max_memory),
        str(timeout),
    ]
    try:
        stdout, _stderr, returncode = run_sandboxed(
            cmd,
            data,
            timeout=timeout,
            max_rss_bytes=max_memory,
            cwd=_BACKEND_ROOT,
        )
    except SandboxTimeoutError:
        raise PageTextError(f"PDF processing exceeded the {timeout}-second limit.") from None
    except SandboxMemoryError:
        raise PageTextError("PDF processing exceeded the memory limit.") from None
    result: object = None
    lines = [line for line in stdout.decode(errors="replace").splitlines() if line.strip()]
    if lines:
        try:
            result = json.loads(lines[-1])
        except ValueError:
            result = None
    if returncode != 0 or not isinstance(result, dict):
        raise PageTextError("PDF is corrupt or unreadable.")
    if not result.get("ok"):
        raise PageTextError(str(result.get("error") or "PDF is corrupt or unreadable."))
    texts = result.get("texts")
    if not isinstance(texts, list):
        raise PageTextError("PDF text extraction returned an inconsistent result.")
    return [str(t) for t in texts]


def _ocr_pages(data: bytes, page_indexes: list[int]) -> dict[int, str]:
    """OCR full pages (0-based indexes); returns ``{index: text}``.

    Rendering and recognition both run in their resource-limited
    sandboxes. Detection order is the engine's reading-order
    approximation; per-page failures yield no entry so the page keeps
    whatever embedded text it had.
    """
    from apps.exams.ocr import recognize_crops
    from apps.exams.render import render_page_png

    out: dict[int, str] = {}
    for batch_start in range(0, len(page_indexes), OCR_BATCH_SIZE):
        batch = page_indexes[batch_start : batch_start + OCR_BATCH_SIZE]
        pngs: list[bytes] = []
        kept: list[int] = []
        for index in batch:
            try:
                pngs.append(render_page_png(data, index))
                kept.append(index)
            except Exception:
                logger.warning("page-text render failed for page %s", index + 1, exc_info=True)
        if not pngs:
            continue
        try:
            results = recognize_crops(pngs, tag="page-text", mode="full")
        except Exception:
            logger.warning("page-text OCR batch failed", exc_info=True)
            continue
        for index, result in zip(kept, results, strict=True):
            text = str(result.get("text") or "").strip()
            if text:
                out[index] = text
    return out


def _nonspace_len(text: str) -> int:
    """Content-bearing length: whitespace is extraction layout, not content."""
    return sum(1 for c in text if not c.isspace())


def extract_page_texts(data: bytes) -> list[dict[str, Any]]:
    """Build the per-page text list for a validated PDF.

    Returns ``[{page, text, source}]`` with 1-based ``page`` and
    ``source`` of ``"embedded"`` (born-digital text layer),
    ``"ocr"`` (recognized from the raster), or ``"none"`` (no text
    could be recovered — e.g. blank pages, undecodable text layers that
    OCR could not rescue, or OCR-capped overflow).
    """
    embedded = extract_embedded_texts(data)
    # Extraction-quality gate: text that is overwhelmingly glyph-name
    # echo or control-character soup is not a usable text layer. It is
    # discarded outright — never stored or served — and the page joins
    # the thin-text OCR path below, exactly as if it were a scan. The
    # judge is deliberately conservative (see apps.lms.text_quality), so
    # legitimate text is never rerouted this way.
    usable: list[str] = []
    garbage_pages: list[int] = []
    for index, text in enumerate(embedded):
        cleaned = text.strip()
        # The quality gate applies at ANY length — a short echo (the
        # detector's own evidence floor is 20 non-whitespace characters,
        # below the embedded-text thickness threshold) is still garbage
        # and must never be persisted, even in a thin/"none" entry.
        if cleaned and is_garbage_text(cleaned):
            cleaned = ""
            garbage_pages.append(index + 1)
        usable.append(cleaned)
    if garbage_pages:
        logger.info(
            "page-text extraction discarded undecodable embedded text "
            "(glyph-name echo or control-character soup) on pages %s",
            garbage_pages,
        )
    thin = [
        index for index, text in enumerate(usable) if _nonspace_len(text) < EMBEDDED_TEXT_MIN_CHARS
    ]
    ocr_indexes = thin[:MAX_OCR_PAGES]
    ocr_texts: dict[int, str] = {}
    if ocr_indexes:
        try:
            ocr_texts = _ocr_pages(data, ocr_indexes)
        except Exception:
            # OCR is the enhancement path — a wholesale engine failure
            # must not lose the embedded text already extracted.
            logger.warning("page-text OCR pass failed", exc_info=True)
    pages: list[dict[str, Any]] = []
    for index, cleaned in enumerate(usable):
        if _nonspace_len(cleaned) >= EMBEDDED_TEXT_MIN_CHARS:
            pages.append({"page": index + 1, "text": cleaned, "source": "embedded"})
        elif index in ocr_texts:
            pages.append({"page": index + 1, "text": ocr_texts[index], "source": "ocr"})
        else:
            pages.append({"page": index + 1, "text": cleaned, "source": "none"})
    return pages


def extract_and_store(file_id: int) -> str:
    """Extract and persist page texts for one submission file.

    Idempotent and redelivery-safe: files already ``complete`` are
    skipped, and concurrent duplicate executions write identical
    content. Returns the resulting status.
    """
    from apps.storage import UnsafeObjectKeyError, default_store

    submission_file = SubmissionFile.objects.filter(pk=file_id).first()
    if submission_file is None:
        return "missing"
    if submission_file.page_text_status == SubmissionFile.PageTextStatus.COMPLETE:
        return "complete"
    if submission_file.status != SubmissionFile.Status.IMPORTED or not submission_file.object_key:
        # Nothing to extract from yet — a redelivery after the import
        # finalizes will pick it up via the lazy dispatch path.
        return submission_file.page_text_status
    # Provenance capture: extraction reads these bytes, and every write
    # below is conditional on the row still pointing at the SAME object.
    # A packet page-order rewrite re-points active submission files at
    # new content-addressed bytes mid-extraction; an unconditional write
    # would persist text extracted from the OLD page order against the
    # new file — misaligned at best, an anonymous-grading identity leak
    # (ADR 0066) when the name/ID page moved. The rewrite itself resets
    # the extraction state, so a mismatched write is simply dropped and
    # the lazy path re-extracts from the new bytes.
    source_object_key = submission_file.object_key
    source_sha256 = submission_file.sha256

    def _provenance_filter() -> Any:
        return SubmissionFile.objects.filter(
            pk=file_id, object_key=source_object_key, sha256=source_sha256
        )

    try:
        data = default_store.open(submission_file.object_key).read()
    except (FileNotFoundError, UnsafeObjectKeyError):
        logger.warning("page-text extraction: bytes missing for file %s", file_id)
        _provenance_filter().update(
            page_text_status=SubmissionFile.PageTextStatus.FAILED,
        )
        return "failed"
    try:
        pages = extract_page_texts(data)
    except Exception:
        logger.warning("page-text extraction failed for file %s", file_id, exc_info=True)
        _provenance_filter().update(
            page_text_status=SubmissionFile.PageTextStatus.FAILED,
        )
        return "failed"
    updated = _provenance_filter().update(
        page_texts=pages,
        page_text_status=SubmissionFile.PageTextStatus.COMPLETE,
    )
    if not updated:
        logger.info(
            "page-text extraction for file %s dropped: source bytes changed "
            "mid-extraction (packet rewrite); re-extraction is re-armed",
            file_id,
        )
    return "complete"


def dispatch_extraction(file_id: int, *, post_commit: bool = True) -> None:
    """Publish the extraction task for one file.

    ``post_commit`` defers the publish to after the surrounding
    transaction commits (recoverable-dispatch-intent pattern); the lazy
    endpoint path is already outside any write transaction.
    """
    from apps.lms.tasks import extract_page_texts_task

    def _publish() -> None:
        SubmissionFile.objects.filter(pk=file_id).update(
            page_text_status=SubmissionFile.PageTextStatus.PENDING,
            page_text_dispatched_at=timezone.now(),
        )
        extract_page_texts_task.delay(file_id)

    if post_commit:
        transaction.on_commit(_publish)
    else:
        _publish()


def maybe_dispatch_lazy(submission_file: SubmissionFile) -> None:
    """Lazy extraction trigger for learner-facing reads.

    Covers content created before extraction existed (and any lost
    dispatch): when the file has no completed extraction and is not
    freshly pending, dispatch now. Extraction only runs for files a
    learner actually opens, so historical scans never bulk-OCR.
    """
    if submission_file.status != SubmissionFile.Status.IMPORTED:
        return
    if not submission_file.object_key:
        return
    status = submission_file.page_text_status
    if status == SubmissionFile.PageTextStatus.COMPLETE:
        return
    # The freshness window covers FAILED as well as PENDING: a corrupt or
    # OCR-hostile scan must not re-run the heavy extraction pipeline on
    # every read. Transient failures still self-heal — at most one retry
    # per window per file — and each dispatch refreshes the timestamp.
    if status in (SubmissionFile.PageTextStatus.PENDING, SubmissionFile.PageTextStatus.FAILED):
        dispatched = submission_file.page_text_dispatched_at
        if dispatched is not None:
            age = (timezone.now() - dispatched).total_seconds()
            if age < REDISPATCH_AFTER_SECONDS:
                return
    dispatch_extraction(submission_file.pk, post_commit=False)


def page_text_document(submission_file: SubmissionFile) -> dict[str, Any]:
    """Learner API document for one file's page-text extraction state.

    Triggers the lazy dispatch first, so the first view of pre-existing
    content starts extraction and later polls pick up the result.
    ``pages`` is empty until extraction completes; the UI distinguishes
    pending/failed/empty states from the status field.
    """
    maybe_dispatch_lazy(submission_file)
    submission_file.refresh_from_db(fields=["page_text_status", "page_texts"])
    return {
        "status": submission_file.page_text_status,
        "pages": submission_file.page_texts
        if submission_file.page_text_status == SubmissionFile.PageTextStatus.COMPLETE
        else [],
    }


# Redacted page entries carry this source; the UI renders an honest
# explanation instead of text. Distinct from ``none`` (no text could be
# recovered) — the text exists but is deliberately withheld.
REDACTED_SOURCE = "redacted"


def _staff_redacted_pages(submission_file: SubmissionFile) -> set[int] | None:
    """1-based page numbers whose text must be withheld from staff (ADR 0066).

    Only uploaded-exam scans carry marked identity regions; LMS-imported
    and student-uploaded files (including fixed-length PDF-assignment
    submissions — their templates have question regions only, never
    name/ID) return an empty set. For packet-backed scans the template
    page carrying any name/ID region maps 1:1 onto the packet page at
    the same index, so the full-page extracted text of those pages
    would contain the handwritten identity. Returns ``None`` when the
    mapping cannot be determined (packet link lost to SET_NULL, or no
    current template revision): fail closed, every page is redacted.
    """
    from apps.exams.services import identity_regions, packet_current_revision
    from apps.lms.models import SubmissionVersion

    version = submission_file.version
    if version.source_type != SubmissionVersion.SourceType.UPLOADED_EXAM:
        return set()
    packet = version.exam_packet
    if packet is None:
        return None
    revision = packet_current_revision(packet)
    if revision is None:
        return None
    pages: set[int] = set()
    for region in identity_regions(revision.regions):
        # Strict validation, fail closed: a missing key previously
        # became ``-1 + 1 = 0`` which never matches a 1-based page, so
        # malformed region data silently disabled redaction entirely.
        # Booleans are rejected explicitly (``True`` is an int in
        # Python) and out-of-range pages indicate corrupt region data —
        # either way the safe answer is to redact everything.
        page = region.get("page")
        if isinstance(page, bool) or not isinstance(page, int):
            return None
        if page < 0 or page >= revision.page_count:
            return None
        pages.add(page + 1)
    return pages


def staff_page_text_document(submission_file: SubmissionFile, *, course: Any) -> dict[str, Any]:
    """Staff API document for one file's page-text extraction state.

    Same extraction/lazy-dispatch path as the learner document, but
    while the course anonymizes grading the text of any scan page whose
    template page carries a marked name/ID region is blanked — the
    full-page OCR/embedded text of those pages would leak the student's
    handwritten identity into a second, non-pixel channel (ADR 0066).
    When the page mapping cannot be determined the document fails
    closed and every page is redacted. Redacted entries keep their page
    number with empty text and source ``redacted`` so the UI can
    explain the gap honestly.
    """
    from apps.exams.services import anonymous_grading

    document = page_text_document(submission_file)
    if not anonymous_grading(course) or not document["pages"]:
        return document
    redacted_pages = _staff_redacted_pages(submission_file)
    if redacted_pages is not None and not redacted_pages:
        return document

    def _apply(entry: dict[str, Any]) -> dict[str, Any]:
        try:
            page_no = int(entry.get("page", -1))
        except (TypeError, ValueError):
            page_no = -1
        if redacted_pages is None or page_no in redacted_pages:
            return {"page": entry.get("page"), "text": "", "source": REDACTED_SOURCE}
        return entry

    return {**document, "pages": [_apply(entry) for entry in document["pages"]]}
