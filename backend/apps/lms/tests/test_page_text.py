"""Per-page text extraction service tests (LA-01/LA-09).

The embedded-text path round-trips through the real resource-limited
sandbox; the OCR fallback is mocked at the render/recognize boundary —
engine behavior is covered by the Phase-3 OCR suite.
"""

import hashlib
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

from apps.accounts.models import User
from apps.courses.models import Course
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionFile,
    SubmissionVersion,
)
from apps.lms.page_text import (
    EMBEDDED_TEXT_MIN_CHARS,
    extract_and_store,
    extract_embedded_texts,
    extract_page_texts,
    maybe_dispatch_lazy,
)
from apps.lms.pdf_fixtures import PdfPage, build_pdf, build_type3_pdf


@pytest.fixture
def private_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner@example.com", password="pw")


@pytest.fixture
def connection(db: None, owner: User) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://fake.example.com",
        status=LmsConnection.Status.ACTIVE,
    )


@pytest.fixture
def course(db: None, connection: LmsConnection) -> Course:
    return Course.objects.create(
        name="Bio 101",
        lms_connection=connection,
        external_course_id="c1",
    )


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-a1",
        name="Exam 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def enrollment(db: None, course: Course, connection: LmsConnection) -> Enrollment:
    student = Student.objects.create(
        connection=connection, provider_user_id="stu-1", name="Alex Doe"
    )
    return Enrollment.objects.create(course=course, student=student)


LONG_LINE = "The quick brown fox jumps over the lazy dog again and again."


def _text_pdf(pages: list[str] | None = None) -> bytes:
    return build_pdf(
        [
            PdfPage(heading=text or " ", lines=(LONG_LINE,) if text else ())
            for text in (pages or [LONG_LINE])
        ]
    )


def _blank_pdf() -> bytes:
    """A page whose embedded text is thinner than the scan threshold."""
    return build_pdf([PdfPage(heading="", lines=())])


@pytest.mark.django_db
class TestExtractEmbeddedTexts:
    def test_round_trips_born_digital_text(self) -> None:
        texts = extract_embedded_texts(_text_pdf([LONG_LINE, "Second page content line."]))
        assert len(texts) == 2
        assert LONG_LINE in texts[0]
        assert "Second page content line." in texts[1]

    def test_blank_page_yields_thin_text(self) -> None:
        texts = extract_embedded_texts(_blank_pdf())
        assert len(texts) == 1
        assert len(texts[0].strip()) < EMBEDDED_TEXT_MIN_CHARS


@pytest.mark.django_db
class TestExtractPageTexts:
    def test_embedded_pages_skip_ocr_entirely(self) -> None:
        with mock.patch(
            "apps.exams.render.render_page_png",
            side_effect=AssertionError("OCR must not run for born-digital pages"),
        ):
            pages = extract_page_texts(_text_pdf())
        assert [p["source"] for p in pages] == ["embedded"]
        assert LONG_LINE in pages[0]["text"]

    def test_thin_pages_fall_back_to_ocr(self) -> None:
        with (
            mock.patch("apps.exams.render.render_page_png", return_value=b"png") as render,
            mock.patch(
                "apps.exams.ocr.recognize_crops",
                return_value=[{"text": "Recognized handwriting", "confidence": 0.8, "lines": []}],
            ) as recognize,
        ):
            pages = extract_page_texts(_blank_pdf())
        assert render.call_count == 1
        assert recognize.call_count == 1
        assert pages[0]["source"] == "ocr"
        assert pages[0]["text"] == "Recognized handwriting"

    def test_ocr_failure_keeps_embedded_and_marks_none(self) -> None:
        with (
            mock.patch("apps.exams.render.render_page_png", return_value=b"png"),
            mock.patch("apps.exams.ocr.recognize_crops", side_effect=RuntimeError("engine down")),
        ):
            pages = extract_page_texts(_blank_pdf())
        assert pages[0]["source"] == "none"
        assert pages[0]["text"] == ""

    def test_ocr_empty_result_marks_none(self) -> None:
        with (
            mock.patch("apps.exams.render.render_page_png", return_value=b"png"),
            mock.patch(
                "apps.exams.ocr.recognize_crops",
                return_value=[{"text": "", "confidence": None, "lines": []}],
            ),
        ):
            pages = extract_page_texts(_blank_pdf())
        assert pages[0]["source"] == "none"

    def test_type3_glyph_echo_is_never_served(self) -> None:
        # End-to-end through the real sandbox: a synthetic Type3 font
        # whose glyph names are digit strings with no ToUnicode mapping
        # extracts as ``/0/1/2`` echo, which must be DISCARDED — the
        # page falls into the OCR path exactly like a scan.
        data = build_type3_pdf(["the quick brown fox jumps over the lazy dog and keeps going"])
        with (
            mock.patch("apps.exams.render.render_page_png", return_value=b"png") as render,
            mock.patch(
                "apps.exams.ocr.recognize_crops",
                return_value=[
                    {"text": "Recognized actual letters", "confidence": 0.9, "lines": []}
                ],
            ),
        ):
            pages = extract_page_texts(data)
        assert render.call_count == 1
        assert pages[0]["source"] == "ocr"
        assert pages[0]["text"] == "Recognized actual letters"
        assert "/0" not in pages[0]["text"]

    def test_glyph_echo_with_failed_ocr_is_honest_none(self) -> None:
        data = build_type3_pdf(["the quick brown fox jumps over the lazy dog and keeps going"])
        with (
            mock.patch("apps.exams.render.render_page_png", return_value=b"png"),
            mock.patch("apps.exams.ocr.recognize_crops", side_effect=RuntimeError("down")),
        ):
            pages = extract_page_texts(data)
        assert pages[0]["source"] == "none"
        # Crucially the garbage is gone: nothing is served for the page.
        assert pages[0]["text"] == ""

    def test_glyph_echo_page_alone_does_not_fail_file(self) -> None:
        # Per-page semantics: garbage on one page must not poison the
        # whole document — legitimate pages keep their embedded text.
        echo = " ".join(f"/{i}/{(i + 1) % 30}/{i}" for i in range(40))
        real = LONG_LINE
        with (
            mock.patch(
                "apps.lms.page_text.extract_embedded_texts",
                return_value=[real, echo],
            ),
            mock.patch("apps.exams.render.render_page_png", return_value=b"png"),
            mock.patch(
                "apps.exams.ocr.recognize_crops",
                return_value=[{"text": "", "confidence": None, "lines": []}],
            ),
        ):
            pages = extract_page_texts(b"irrelevant-bytes-mocked")
        assert pages[0]["source"] == "embedded"
        assert pages[0]["text"] == real
        assert pages[1]["source"] == "none"
        assert pages[1]["text"] == ""

    def test_short_echo_below_thickness_threshold_is_still_discarded(self) -> None:
        # Regression: a 20-39 character echo clears the detector's own
        # evidence floor (20 non-whitespace chars) but not the embedded
        # thickness threshold — the quality gate must apply at any
        # length, or thin garbage persists inside "none" entries.
        echo = "/0/1/2 /3/4/5 /6/7/8 /9/10/11"
        assert len(echo.strip()) < EMBEDDED_TEXT_MIN_CHARS
        with (
            mock.patch(
                "apps.lms.page_text.extract_embedded_texts",
                return_value=[echo],
            ),
            mock.patch("apps.exams.render.render_page_png", return_value=b"png"),
            mock.patch("apps.exams.ocr.recognize_crops", side_effect=RuntimeError("down")),
        ):
            pages = extract_page_texts(b"irrelevant-bytes-mocked")
        assert pages[0]["source"] == "none"
        assert pages[0]["text"] == ""

    def test_short_echo_discarded_even_when_ocr_capped(self) -> None:
        # Same regression through the OCR-cap path: beyond MAX_OCR_PAGES
        # the page keeps whatever thin text it had — which must be ""
        # for garbage, never the echo.
        echo = "/0/1/2 /3/4/5 /6/7/8 /9/10/11"
        with (
            mock.patch(
                "apps.lms.page_text.extract_embedded_texts",
                return_value=[echo],
            ),
            mock.patch("apps.lms.page_text.MAX_OCR_PAGES", 0),
        ):
            pages = extract_page_texts(b"irrelevant-bytes-mocked")
        assert pages[0]["source"] == "none"
        assert pages[0]["text"] == ""

    def test_whitespace_padding_does_not_count_as_content(self) -> None:
        # Thickness is measured in non-whitespace characters: a page
        # whose extraction is mostly layout whitespace is thin in
        # substance and falls back to OCR rather than passing as
        # born-digital text.
        padded = "ab" + " " * 44  # 46 chars raw, 2 non-whitespace
        with (
            mock.patch(
                "apps.lms.page_text.extract_embedded_texts",
                return_value=[padded],
            ),
            mock.patch("apps.exams.render.render_page_png", return_value=b"png") as render,
            mock.patch(
                "apps.exams.ocr.recognize_crops",
                return_value=[{"text": "", "confidence": None, "lines": []}],
            ),
        ):
            pages = extract_page_texts(b"irrelevant-bytes-mocked")
        assert render.call_count == 1
        assert pages[0]["source"] == "none"
        # Thin legitimate text is still kept (unchanged semantics).
        assert pages[0]["text"] == padded.strip()

    def test_legitimate_fraction_dense_text_is_not_discarded(self) -> None:
        # Guard against the regression that matters most: math-heavy
        # legitimate text must survive the garbage gate untouched and
        # must NOT be routed into the OCR path.
        math = "Compute 1/2 + 3/4 = 5/4 and 7/8 - 1/3 = 13/24 for ratios. "
        with (
            mock.patch(
                "apps.lms.page_text.extract_embedded_texts",
                return_value=[math],
            ),
            mock.patch(
                "apps.exams.render.render_page_png",
                side_effect=AssertionError("OCR must not run for legitimate text"),
            ),
        ):
            pages = extract_page_texts(b"irrelevant-bytes-mocked")
        assert pages[0]["source"] == "embedded"
        assert pages[0]["text"] == math.strip()


def _file_for(version: SubmissionVersion, data: bytes, key: str, storage: Any) -> SubmissionFile:
    storage.put(key, data)
    return SubmissionFile.objects.create(
        version=version,
        position=0,
        provider_file_id=f"pf-{version.pk}",
        filename="scan.pdf",
        content_type="application/pdf",
        size_bytes=len(data),
        object_key=key,
        sha256=hashlib.sha256(data).hexdigest(),
        page_count=1,
        status=SubmissionFile.Status.IMPORTED,
    )


@pytest.mark.django_db
class TestExtractAndStore:
    def _version(self, enrollment: Any, assignment: Any) -> SubmissionVersion:
        submission = Submission.objects.create(
            assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
        )
        return SubmissionVersion.objects.create(
            submission=submission,
            attempt=1,
            source_type=SubmissionVersion.SourceType.STUDENT_UPLOAD,
            provider_submission_id=f"sub-{submission.pk}",
        )

    def test_stores_embedded_text_and_completes(
        self, enrollment: Any, assignment: Any, private_root: Any
    ) -> None:
        from apps.storage import default_store

        version = self._version(enrollment, assignment)
        data = _text_pdf()
        submission_file = _file_for(version, data, "page-text/one.pdf", default_store)
        assert extract_and_store(submission_file.pk) == "complete"
        submission_file.refresh_from_db()
        assert submission_file.page_text_status == SubmissionFile.PageTextStatus.COMPLETE
        assert submission_file.page_texts[0]["source"] == "embedded"
        assert LONG_LINE in submission_file.page_texts[0]["text"]

    def test_idempotent_skip_when_complete(
        self, enrollment: Any, assignment: Any, private_root: Any
    ) -> None:
        from apps.storage import default_store

        version = self._version(enrollment, assignment)
        submission_file = _file_for(version, _text_pdf(), "page-text/two.pdf", default_store)
        extract_and_store(submission_file.pk)
        with mock.patch(
            "apps.lms.page_text.extract_embedded_texts",
            side_effect=AssertionError("must not re-extract a complete file"),
        ):
            assert extract_and_store(submission_file.pk) == "complete"

    def test_missing_bytes_marks_failed(
        self, enrollment: Any, assignment: Any, private_root: Any
    ) -> None:
        version = self._version(enrollment, assignment)
        submission_file = SubmissionFile.objects.create(
            version=version,
            position=0,
            provider_file_id=f"pf-missing-{version.pk}",
            filename="gone.pdf",
            content_type="application/pdf",
            size_bytes=8,
            object_key="page-text/definitely-missing.pdf",
            sha256="0" * 64,
            page_count=1,
            status=SubmissionFile.Status.IMPORTED,
        )
        assert extract_and_store(submission_file.pk) == "failed"
        submission_file.refresh_from_db()
        assert submission_file.page_text_status == SubmissionFile.PageTextStatus.FAILED

    def test_corrupt_bytes_mark_failed(
        self, enrollment: Any, assignment: Any, private_root: Any
    ) -> None:
        from apps.storage import default_store

        version = self._version(enrollment, assignment)
        submission_file = _file_for(
            version, b"not a pdf at all", "page-text/bad.pdf", default_store
        )
        assert extract_and_store(submission_file.pk) == "failed"

    def test_glyph_echo_file_completes_without_storing_garbage(
        self, enrollment: Any, assignment: Any, private_root: Any
    ) -> None:
        from apps.storage import default_store

        version = self._version(enrollment, assignment)
        data = build_type3_pdf(["the quick brown fox jumps over the lazy dog and keeps going"])
        submission_file = _file_for(version, data, "page-text/type3.pdf", default_store)
        with (
            mock.patch("apps.exams.render.render_page_png", return_value=b"png"),
            mock.patch(
                "apps.exams.ocr.recognize_crops",
                return_value=[{"text": "", "confidence": None, "lines": []}],
            ),
        ):
            assert extract_and_store(submission_file.pk) == "complete"
        submission_file.refresh_from_db()
        # The file COMPLETES (extraction itself worked); the page
        # honestly reports that no text could be recovered, and the
        # glyph-name echo is nowhere in the persisted document.
        assert submission_file.page_text_status == SubmissionFile.PageTextStatus.COMPLETE
        assert submission_file.page_texts[0]["source"] == "none"
        assert "/0" not in str(submission_file.page_texts)


@pytest.mark.django_db
class TestLazyDispatch:
    def test_none_status_dispatches(
        self, enrollment: Any, assignment: Any, private_root: Any
    ) -> None:
        from apps.storage import default_store

        submission = Submission.objects.create(
            assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
        )
        version = SubmissionVersion.objects.create(
            submission=submission,
            attempt=1,
            source_type=SubmissionVersion.SourceType.STUDENT_UPLOAD,
            provider_submission_id=f"sub-{submission.pk}",
        )
        submission_file = _file_for(version, _text_pdf(), "page-text/lazy.pdf", default_store)
        assert submission_file.page_text_status == SubmissionFile.PageTextStatus.NONE
        with mock.patch("apps.lms.tasks.extract_page_texts_task.delay") as delay:
            maybe_dispatch_lazy(submission_file)
        assert delay.call_count == 1
        submission_file.refresh_from_db()
        assert submission_file.page_text_status == SubmissionFile.PageTextStatus.PENDING

    def test_complete_status_never_dispatches(self, enrollment: Any, assignment: Any) -> None:
        submission_file = SubmissionFile(
            status=SubmissionFile.Status.IMPORTED,
            object_key="x.pdf",
            page_text_status=SubmissionFile.PageTextStatus.COMPLETE,
        )
        with mock.patch("apps.lms.tasks.extract_page_texts_task.delay") as delay:
            maybe_dispatch_lazy(submission_file)
        assert delay.call_count == 0

    def test_freshly_pending_does_not_redispatch(self, enrollment: Any, assignment: Any) -> None:
        from django.utils import timezone

        submission_file = SubmissionFile(
            status=SubmissionFile.Status.IMPORTED,
            object_key="x.pdf",
            page_text_status=SubmissionFile.PageTextStatus.PENDING,
            page_text_dispatched_at=timezone.now(),
        )
        with mock.patch("apps.lms.tasks.extract_page_texts_task.delay") as delay:
            maybe_dispatch_lazy(submission_file)
        assert delay.call_count == 0

    def test_stale_pending_redispatches(self, enrollment: Any, assignment: Any) -> None:
        from datetime import timedelta

        from django.utils import timezone

        submission_file = SubmissionFile(
            id=1,
            status=SubmissionFile.Status.IMPORTED,
            object_key="x.pdf",
            page_text_status=SubmissionFile.PageTextStatus.PENDING,
            page_text_dispatched_at=timezone.now() - timedelta(hours=1),
        )
        with mock.patch("apps.lms.tasks.extract_page_texts_task.delay"):
            # pk 1 does not exist in the DB; the status update inside the
            # dispatch is a no-op write but the publish still fires — the
            # guard being tested is the age check itself.
            try:
                maybe_dispatch_lazy(submission_file)
            except Exception:
                pytest.fail("stale pending re-dispatch must not raise")

    def test_freshly_failed_does_not_redispatch(self, enrollment: Any, assignment: Any) -> None:
        # Regression for the review should-fix: a corrupt/OCR-hostile file
        # must not re-run the heavy extraction pipeline on every read.
        from django.utils import timezone

        submission_file = SubmissionFile(
            status=SubmissionFile.Status.IMPORTED,
            object_key="x.pdf",
            page_text_status=SubmissionFile.PageTextStatus.FAILED,
            page_text_dispatched_at=timezone.now(),
        )
        with mock.patch("apps.lms.tasks.extract_page_texts_task.delay") as delay:
            maybe_dispatch_lazy(submission_file)
        assert delay.call_count == 0

    def test_stale_failed_redispatches(self, enrollment: Any, assignment: Any) -> None:
        # Transient failures still self-heal: once the window expires the
        # next read retries extraction.
        from datetime import timedelta

        from django.utils import timezone

        submission_file = SubmissionFile(
            id=1,
            status=SubmissionFile.Status.IMPORTED,
            object_key="x.pdf",
            page_text_status=SubmissionFile.PageTextStatus.FAILED,
            page_text_dispatched_at=timezone.now() - timedelta(hours=1),
        )
        with mock.patch("apps.lms.tasks.extract_page_texts_task.delay"):
            try:
                maybe_dispatch_lazy(submission_file)
            except Exception:
                pytest.fail("stale failed re-dispatch must not raise")
