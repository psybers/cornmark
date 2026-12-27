"""ADR 0058 multi-version exam template tests.

Covers TemplateVersion creation paths (blank/copy/reorder), the
marker-region requirement once an exam has multiple versions,
applicable-question CAS updates, batch version assignment, and the
version-aware API surface.
"""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.assignments import services as outline_services
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.exams import ocr, services
from apps.exams.models import BatchStatus, ExamTemplate, ScanBatch, TemplateVersion
from apps.jobs.models import JobItem
from apps.lms.fixtures import EXAM_PDF_3PAGE
from apps.lms.models import Assignment, LmsConnection
from apps.lms.pdf_fixtures import PdfPage, build_pdf

PDF_BYTES = EXAM_PDF_3PAGE
SCAN_5PAGE = build_pdf([PdfPage(f"Scan p{i}") for i in range(5)])
VERSIONS_URL = "/api/v1/courses/{course}/assignments/{assignment}/exam-template/versions/"
TEMPLATE_URL = "/api/v1/courses/{course}/assignments/{assignment}/exam-template/"
BATCHES_URL = "/api/v1/courses/{course}/assignments/{assignment}/exam-batches/"

NAME_REGION = {"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.5, 0.08]}
ID_REGION = {"kind": "id", "page": 0, "rect": [0.1, 0.2, 0.5, 0.06]}
MARKER_REGION = {"kind": "marker", "page": 0, "rect": [0.6, 0.02, 0.3, 0.04]}
Q_REGION = {"kind": "question", "page": 1, "rect": [0.1, 0.1, 0.8, 0.2]}


@pytest.fixture
def private_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="vowner@example.com", password="pw")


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
        last_roster_sync_at=timezone.now(),
    )


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-v1",
        name="Exam 1",
        points_possible=Decimal("20"),
    )


@pytest.fixture
def leaf(assignment: Assignment) -> Question:
    return outline_services.create_question(
        assignment=assignment, title="Part A", points=Decimal("10.00")
    )


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="vinstructor@example.com", password="pw")


@pytest.fixture
def members(course: Course, instructor: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)


@pytest.fixture
def template(
    private_root: Path, assignment: Assignment, instructor: User, leaf: Question
) -> ExamTemplate:
    # ``leaf`` is a dependency so the outline question exists before the
    # template snapshots its applicable-question set.
    return services.create_template(assignment=assignment, actor=instructor, pdf_bytes=PDF_BYTES)


def _version(template: ExamTemplate) -> TemplateVersion:
    version = template.versions.order_by("position", "id").first()
    assert version is not None
    return version


def _give_marker(version: TemplateVersion, actor: User, text: str = "Version A") -> None:
    """Mark the version's marker region + expected text (required for
    multi-version exams)."""
    services.update_version_meta(version=version, actor=actor, marker_texts=[text])
    version.refresh_from_db()
    rev = version.current_revision
    assert rev is not None
    services.create_revision(
        version=version,
        actor=actor,
        expected_revision_id=rev.pk,
        regions=[NAME_REGION, MARKER_REGION],
    )


def test_create_template_creates_default_version(template: ExamTemplate, leaf: Question) -> None:
    version = _version(template)
    assert version.label == "A"
    assert version.position == 0
    assert version.current_revision is not None
    assert version.current_revision.version_id == version.pk
    assert template.current_revision_id == version.current_revision_id
    assert version.applicable_questions == [leaf.pk]


def test_blank_version_requires_markers_on_all_versions(
    template: ExamTemplate, instructor: User
) -> None:
    """Creating a second version is blocked until every version has a
    marker region + expected text (ADR 0058)."""
    with pytest.raises(services.TemplateError, match="marker"):
        services.create_version_from_pdf(
            template=template,
            actor=instructor,
            pdf_bytes=PDF_BYTES,
            marker_texts=["Version B"],
        )
    _give_marker(_version(template), instructor)
    version, warnings = services.create_version_from_pdf(
        template=template,
        actor=instructor,
        pdf_bytes=PDF_BYTES,
        copy_mode="index",
        source_version_id=_version(template).pk,
        marker_texts=["Version B"],
    )
    assert version.label != "A"
    assert warnings == []
    assert services.version_has_marker(version)


def test_blank_version_without_marker_fails_when_multiple(
    template: ExamTemplate, instructor: User
) -> None:
    _give_marker(_version(template), instructor)
    with pytest.raises(services.TemplateError, match="marker"):
        services.create_version_from_pdf(
            template=template,
            actor=instructor,
            pdf_bytes=PDF_BYTES,
            copy_mode="index",
            source_version_id=_version(template).pk,
            marker_texts=[],
        )


def test_create_version_reorder_remaps_regions(
    template: ExamTemplate, instructor: User, leaf: Question
) -> None:
    version_a = _version(template)
    _give_marker(version_a, instructor)
    version_a.refresh_from_db()
    rev = version_a.current_revision
    assert rev is not None
    services.create_revision(
        version=version_a,
        actor=instructor,
        expected_revision_id=rev.pk,
        regions=[NAME_REGION, MARKER_REGION, {**Q_REGION, "question_id": leaf.pk}],
    )

    # perm[new] = source: new page order [2, 0, 1].
    version_b = services.create_version_reorder(
        template=template,
        actor=instructor,
        source_version_id=version_a.pk,
        page_order=[2, 0, 1],
        marker_texts=["Version B"],
    )
    rev_b = version_b.current_revision
    assert rev_b is not None
    assert rev_b.page_count == 3
    by_kind = {(r["kind"], r.get("page")): r for r in rev_b.regions}
    # name was on source page 0 → new page 1; question on source page 1
    # → new page 2; marker on source page 0 → new page 1.
    assert ("name", 1) in by_kind
    assert ("marker", 1) in by_kind
    q = by_kind[("question", 2)]
    assert q["question_id"] == leaf.pk
    assert version_b.applicable_questions == version_a.applicable_questions
    # The reordered blank PDF is a different object than the source's.
    assert rev_b.sha256 != rev.sha256


def test_create_version_from_pdf_permutation_remaps_regions(
    template: ExamTemplate, instructor: User, leaf: Question
) -> None:
    version_a = _version(template)
    _give_marker(version_a, instructor)
    version_a.refresh_from_db()
    rev = version_a.current_revision
    assert rev is not None
    services.create_revision(
        version=version_a,
        actor=instructor,
        expected_revision_id=rev.pk,
        regions=[NAME_REGION, MARKER_REGION, {**Q_REGION, "question_id": leaf.pk}],
    )

    # perm[new] = source: new page order [2, 0, 1].
    version_b, warnings = services.create_version_from_pdf(
        template=template,
        actor=instructor,
        pdf_bytes=EXAM_PDF_3PAGE,
        source_version_id=version_a.pk,
        copy_mode="permutation",
        page_order=[2, 0, 1],
        marker_texts=["Version B"],
    )
    assert warnings == []
    rev_b = version_b.current_revision
    assert rev_b is not None
    assert rev_b.page_count == 3
    by_kind = {(r["kind"], r.get("page")): r for r in rev_b.regions}
    # Same remap as create_version_reorder: name/marker on source page 0
    # → new page 1; question on source page 1 → new page 2.
    assert ("name", 1) in by_kind
    assert ("marker", 1) in by_kind
    q = by_kind[("question", 2)]
    assert q["question_id"] == leaf.pk
    assert version_b.applicable_questions == version_a.applicable_questions


def test_create_version_from_pdf_permutation_rejects_bad_order(
    template: ExamTemplate, instructor: User
) -> None:
    version_a = _version(template)
    _give_marker(version_a, instructor)
    for bad in ([0, 1], [0, 0, 1], [0, 1, 3], [0, 1, "x"], "not-a-list"):
        with pytest.raises(services.TemplateError, match="page_order"):
            services.create_version_from_pdf(
                template=template,
                actor=instructor,
                pdf_bytes=EXAM_PDF_3PAGE,
                source_version_id=version_a.pk,
                copy_mode="permutation",
                page_order=bad,
                marker_texts=["Version B"],
            )


def test_create_version_from_pdf_permutation_requires_source(
    template: ExamTemplate, instructor: User
) -> None:
    with pytest.raises(services.TemplateError, match="source_version_id"):
        services.create_version_from_pdf(
            template=template,
            actor=instructor,
            pdf_bytes=EXAM_PDF_3PAGE,
            copy_mode="permutation",
            page_order=[0, 1, 2],
            marker_texts=["Version B"],
        )


def test_create_version_reorder_rejects_bad_permutation(
    template: ExamTemplate, instructor: User
) -> None:
    _give_marker(_version(template), instructor)
    with pytest.raises(services.TemplateError, match="permutation"):
        services.create_version_reorder(
            template=template,
            actor=instructor,
            source_version_id=_version(template).pk,
            page_order=[0, 1],  # wrong length
            marker_texts=["Version B"],
        )


def test_update_version_questions_cas_and_scope(
    template: ExamTemplate, instructor: User, assignment: Assignment
) -> None:
    version = _version(template)
    other = outline_services.create_question(
        assignment=assignment, title="Part B", points=Decimal("10.00")
    )
    with pytest.raises(exceptions.APIException):
        services.update_version_questions(
            version=version,
            actor=instructor,
            expected_revision=version.revision + 5,
            question_ids=[version.applicable_questions[0]],
        )
    with pytest.raises(services.TemplateError, match="leaf"):
        services.update_version_questions(
            version=version,
            actor=instructor,
            expected_revision=version.revision,
            question_ids=[999999],
        )
    updated = services.update_version_questions(
        version=version,
        actor=instructor,
        expected_revision=version.revision,
        question_ids=[other.pk],
    )
    assert updated.applicable_questions == [other.pk]
    assert updated.revision == version.revision + 1


def test_outline_sync_keeps_version_applicable_sets(
    template: ExamTemplate, instructor: User, assignment: Assignment, leaf: Question
) -> None:
    """ADR 0058: outline leaf add/remove propagates to every version's
    applicable-question set via ``sync_applicable_question`` — new
    leaves apply everywhere by default, deleted leaves are pruned."""
    version_a = _version(template)
    _give_marker(version_a, instructor)
    version_b, _ = services.create_version_from_pdf(
        template=template,
        actor=instructor,
        pdf_bytes=PDF_BYTES,
        copy_mode="index",
        source_version_id=version_a.pk,
        marker_texts=["Version B"],
        applicable_questions=[leaf.pk],
    )

    new_leaf = outline_services.create_question(
        assignment=assignment, title="Part C", points=Decimal("5.00")
    )
    for version in (version_a, version_b):
        version.refresh_from_db()
        assert new_leaf.pk in version.applicable_questions

    # Deleting a leaf prunes it from every version's set.
    outline_services.delete_question(question=new_leaf)
    for version in (version_a, version_b):
        version.refresh_from_db()
        assert new_leaf.pk not in version.applicable_questions

    # Deleting a parent prunes every leaf in its subtree too.
    parent = outline_services.create_question(assignment=assignment, title="Group")
    child = outline_services.create_question(
        assignment=assignment, title="Child", points=Decimal("2.00"), parent_id=parent.pk
    )
    outline_services.delete_question(question=parent, confirm_subtree=True)
    for version in (version_a, version_b):
        version.refresh_from_db()
        assert child.pk not in version.applicable_questions


def test_set_batch_version_before_split_only(template: ExamTemplate, instructor: User) -> None:
    version_a = _version(template)
    _give_marker(version_a, instructor)
    version_b, _ = services.create_version_from_pdf(
        template=template,
        actor=instructor,
        pdf_bytes=PDF_BYTES,
        copy_mode="index",
        source_version_id=version_a.pk,
        marker_texts=["Version B"],
    )
    batch, created = services.create_scan_batch(
        template=template, actor=instructor, pdf_bytes=PDF_BYTES
    )
    assert created
    assert batch.version_id == version_a.pk
    batch = services.set_batch_version(batch=batch, version=version_b, actor=instructor)
    assert batch.version_id == version_b.pk
    assert batch.packet_size == version_b.current_revision.page_count  # type: ignore[union-attr]

    # Once packets exist the version is locked.
    from apps.jobs.models import JobItem
    from apps.jobs.services import create_job

    job, _ = create_job(
        kind=services.KIND_BATCH_SPLIT, actor=None, course=template.assignment.course
    )
    item = JobItem.objects.get(job=job, key=str(batch.pk))
    services.split_scan_batch(item, job)
    batch.refresh_from_db()
    assert batch.packets.exists()
    with pytest.raises(services.TemplateError, match="packets"):
        services.set_batch_version(batch=batch, version=version_a, actor=instructor)


def test_batch_dedup_is_per_version(template: ExamTemplate, instructor: User) -> None:
    version_a = _version(template)
    _give_marker(version_a, instructor)
    version_b, _ = services.create_version_from_pdf(
        template=template,
        actor=instructor,
        pdf_bytes=PDF_BYTES,
        copy_mode="index",
        source_version_id=version_a.pk,
        marker_texts=["Version B"],
    )
    batch_a, created_a = services.create_scan_batch(
        template=template, actor=instructor, pdf_bytes=PDF_BYTES
    )
    batch_b, created_b = services.create_scan_batch(
        template=template, actor=instructor, pdf_bytes=PDF_BYTES, version=version_b
    )
    assert created_a and created_b
    assert batch_a.pk != batch_b.pk
    assert batch_b.version_id == version_b.pk


def test_marker_texts_normalize_dedupe_and_match_any(
    template: ExamTemplate, instructor: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR 0079: one version accepts several marker texts so identical
    forms differing only in printed letter share a single version."""
    version_a = _version(template)
    services.update_version_meta(
        version=version_a,
        actor=instructor,
        marker_texts=["Version A", "version a", "Version C", "  ", "Ver-D"],
    )
    version_a.refresh_from_db()
    assert version_a.marker_texts == ["versiona", "versionc", "verd"]
    rev = version_a.current_revision
    assert rev is not None
    services.create_revision(
        version=version_a,
        actor=instructor,
        expected_revision_id=rev.pk,
        regions=[NAME_REGION, MARKER_REGION],
    )
    version_a.refresh_from_db()
    assert services.version_has_marker(version_a)

    version_b, _ = services.create_version_from_pdf(
        template=template,
        actor=instructor,
        pdf_bytes=PDF_BYTES,
        copy_mode="index",
        source_version_id=version_a.pk,
        marker_texts=["Version B"],
    )

    monkeypatch.setattr(services, "extract_crops", lambda *a, **k: [{"png": b"png"}])
    monkeypatch.setattr(
        ocr,
        "recognize_crops",
        lambda crops, tag="": [{"text": "Version C"}],
    )
    result = services.suggest_batch_version(template=template, pdf_bytes=PDF_BYTES)
    # "Version C" is one of version A's accepted texts; B does not match.
    assert result["suggestion"] is not None
    assert result["suggestion"]["version_id"] == version_a.pk
    assert result["ambiguous"] is False
    by_id = {c["version_id"]: c for c in result["candidates"]}
    assert by_id[version_a.pk]["matched"] is True
    assert by_id[version_b.pk]["matched"] is False


def test_detect_batch_version_maps_suggestion_states(
    template: ExamTemplate, instructor: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    version_a = _version(template)
    _give_marker(version_a, instructor)
    version_b, _ = services.create_version_from_pdf(
        template=template,
        actor=instructor,
        pdf_bytes=PDF_BYTES,
        copy_mode="index",
        source_version_id=version_a.pk,
        marker_texts=["Version B"],
    )

    monkeypatch.setattr(
        services,
        "suggest_batch_version",
        lambda **kwargs: {
            "suggestion": {
                "version_id": version_b.pk,
                "label": "B",
                "matched": True,
                "read": "Version B",
            },
            "ambiguous": False,
            "candidates": [],
        },
    )
    version, detection = services.detect_batch_version(template=template, pdf_bytes=PDF_BYTES)
    assert version is not None and version.pk == version_b.pk
    assert detection["status"] == "detected"
    assert detection["label"] == "B"

    monkeypatch.setattr(
        services,
        "suggest_batch_version",
        lambda **kwargs: {"suggestion": None, "ambiguous": True, "candidates": []},
    )
    version, detection = services.detect_batch_version(template=template, pdf_bytes=PDF_BYTES)
    assert version is None
    assert detection["status"] == "ambiguous"

    monkeypatch.setattr(
        services,
        "suggest_batch_version",
        lambda **kwargs: {"suggestion": None, "ambiguous": False, "candidates": []},
    )
    version, detection = services.detect_batch_version(template=template, pdf_bytes=PDF_BYTES)
    assert version is None
    assert detection["status"] == "not_detected"


def test_held_scan_batch_waits_for_version_choice(template: ExamTemplate, instructor: User) -> None:
    batch, created = services.create_scan_batch(
        template=template,
        actor=instructor,
        pdf_bytes=PDF_BYTES,
        hold_for_version=True,
        version_detection={"status": "not_detected", "detail": "No version marker matched."},
    )
    assert created
    assert batch.version_id is None
    assert batch.packet_size is None
    assert batch.split_revision_id is None
    assert batch.version_hold is True
    assert batch.version_detection["status"] == "not_detected"
    with pytest.raises(services.TemplateError, match="version selection"):
        services.enqueue_batch_split(batch, actor=instructor)

    version = _version(template)
    batch = services.set_batch_version(batch=batch, version=version, actor=instructor)
    assert batch.version_id == version.pk
    assert batch.version_hold is False
    assert batch.packet_size == version.current_revision.page_count  # type: ignore[union-attr]
    assert batch.version_detection["status"] == "manual"


def test_held_scan_batch_dedupes_per_template(template: ExamTemplate, instructor: User) -> None:
    first, created_first = services.create_scan_batch(
        template=template,
        actor=instructor,
        pdf_bytes=PDF_BYTES,
        hold_for_version=True,
        version_detection={"status": "ambiguous"},
    )
    second, created_second = services.create_scan_batch(
        template=template,
        actor=instructor,
        pdf_bytes=PDF_BYTES,
        hold_for_version=True,
        version_detection={"status": "not_detected"},
    )
    assert created_first and not created_second
    assert first.pk == second.pk
    assert second.version_detection == {"status": "ambiguous"}


def test_held_scan_batch_enters_page_correction_on_incompatible_version_choice(
    template: ExamTemplate, instructor: User
) -> None:
    batch, _created = services.create_scan_batch(
        template=template,
        actor=instructor,
        pdf_bytes=SCAN_5PAGE,
        hold_for_version=True,
        version_detection={"status": "ambiguous"},
    )
    batch = services.set_batch_version(batch=batch, version=_version(template), actor=instructor)
    assert batch.version_hold is False
    assert batch.page_correction_hold is True
    assert batch.packet_size == 3
    with pytest.raises(services.TemplateError, match="page-layout correction"):
        services.enqueue_batch_split(batch, actor=instructor)


def test_detected_version_mismatch_holds_when_allowed(
    template: ExamTemplate, instructor: User
) -> None:
    version_a = _version(template)
    _give_marker(version_a, instructor)
    version_b, _ = services.create_version_from_pdf(
        template=template,
        actor=instructor,
        pdf_bytes=SCAN_5PAGE,
        source_version_id=version_a.pk,
        copy_mode="index",
        marker_texts=["Version B"],
    )
    detection = {
        "status": "detected",
        "version_id": version_b.pk,
        "label": "B",
        "read": "Version B",
        "detail": "Detected version B.",
    }
    batch, created = services.create_scan_batch(
        template=template,
        actor=instructor,
        pdf_bytes=PDF_BYTES,
        version=version_b,
        version_detection=detection,
        hold_on_version_mismatch=True,
    )
    assert created
    assert batch.version_id is None
    assert batch.version_hold is True
    assert batch.version_detection["status"] == "incompatible"
    assert batch.version_detection["version_id"] == version_b.pk
    assert "not a multiple" in batch.version_detection["detail"]

    explicit, created_explicit = services.create_scan_batch(
        template=template,
        actor=instructor,
        pdf_bytes=PDF_BYTES,
        version=version_b,
    )
    assert created_explicit
    assert explicit.version_id == version_b.pk
    assert explicit.version_hold is False
    assert explicit.page_correction_hold is True


def test_detected_mismatch_reupload_dedupes_confirmed_correction_hold(
    template: ExamTemplate, instructor: User
) -> None:
    """Once an incompatible detected version is manually confirmed, its
    correction-held batch is the dedup target for the same bytes — the
    detection path must not recreate a duplicate version-held batch."""
    version_a = _version(template)
    _give_marker(version_a, instructor)
    version_b, _ = services.create_version_from_pdf(
        template=template,
        actor=instructor,
        pdf_bytes=SCAN_5PAGE,
        source_version_id=version_a.pk,
        copy_mode="index",
        marker_texts=["Version B"],
    )
    detection = {
        "status": "detected",
        "version_id": version_b.pk,
        "label": "B",
        "read": "Version B",
        "detail": "Detected version B.",
    }
    first, created_first = services.create_scan_batch(
        template=template,
        actor=instructor,
        pdf_bytes=PDF_BYTES,
        version=version_b,
        version_detection=detection,
        hold_on_version_mismatch=True,
    )
    assert created_first and first.version_hold
    first = services.set_batch_version(batch=first, version=version_b, actor=instructor)
    assert first.page_correction_hold

    second, created_second = services.create_scan_batch(
        template=template,
        actor=instructor,
        pdf_bytes=PDF_BYTES,
        version=version_b,
        version_detection=detection,
        hold_on_version_mismatch=True,
    )

    assert not created_second
    assert second.pk == first.pk
    assert ScanBatch.objects.filter(template=template, sha256=first.sha256).count() == 1


def test_update_version_meta_replaces_marker_texts(
    template: ExamTemplate, instructor: User
) -> None:
    version = _version(template)
    services.update_version_meta(version=version, actor=instructor, marker_texts=["One", "Two"])
    version.refresh_from_db()
    assert version.marker_texts == ["one", "two"]
    # Clearing the list is allowed pre-multi-version and disables
    # suggestion for this version.
    services.update_version_meta(version=version, actor=instructor, marker_texts=[])
    version.refresh_from_db()
    assert version.marker_texts == []
    assert services.version_has_marker(version) is False


# --- API -----------------------------------------------------------------


def _versions_url(course: Course, assignment: Assignment) -> str:
    return VERSIONS_URL.format(course=course.pk, assignment=assignment.pk)


def _template_url(course: Course, assignment: Assignment) -> str:
    return TEMPLATE_URL.format(course=course.pk, assignment=assignment.pk)


def _batches_url(course: Course, assignment: Assignment) -> str:
    return BATCHES_URL.format(course=course.pk, assignment=assignment.pk)


def test_api_template_includes_versions(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    template: ExamTemplate,
) -> None:
    client.force_login(instructor)
    resp = client.get(_template_url(course, assignment))
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["versions"]) == 1
    assert body["versions"][0]["label"] == "A"
    assert body["versions"][0]["applicable_questions"]


def test_api_create_version_reorder_and_patch(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    template: ExamTemplate,
) -> None:
    client.force_login(instructor)
    version_a = _version(template)
    _give_marker(version_a, instructor)

    resp = client.post(
        _versions_url(course, assignment),
        data={
            "mode": "reorder",
            "source_version_id": version_a.pk,
            "page_order": [2, 0, 1],
            "marker_texts": ["Version B"],
            "label": "B",
        },
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.json()
    version_b = resp.json()["version"]
    assert version_b["label"] == "B"
    assert version_b["has_marker"] is True

    resp = client.patch(
        f"{_versions_url(course, assignment)}{version_b['id']}/",
        data={
            "label": "Beta",
            "marker_texts": ["Version B", "Version Beta"],
            "expected_revision": version_b["revision"],
        },
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["label"] == "Beta"
    assert resp.json()["marker_texts"] == ["versionb", "versionbeta"]


def test_api_legacy_marker_text_fallback(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    template: ExamTemplate,
) -> None:
    """A singular ``marker_text`` still maps to a one-item list (ADR 0078)."""
    client.force_login(instructor)
    version_a = _version(template)
    _give_marker(version_a, instructor)

    resp = client.post(
        _versions_url(course, assignment),
        data={
            "mode": "reorder",
            "source_version_id": version_a.pk,
            "page_order": [2, 0, 1],
            "marker_text": "Version B",
        },
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.json()
    assert resp.json()["version"]["marker_texts"] == ["versionb"]

    version_id = resp.json()["version"]["id"]
    resp = client.patch(
        f"{_versions_url(course, assignment)}{version_id}/",
        data={"marker_text": "Version Beta"},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.json()
    assert resp.json()["marker_texts"] == ["versionbeta"]


def test_marker_texts_rejects_non_string_entries(template: ExamTemplate, instructor: User) -> None:
    version = _version(template)
    with pytest.raises(services.TemplateError, match="strings"):
        services.update_version_meta(version=version, actor=instructor, marker_texts=["ok", None])


def test_api_version_questions_put(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    template: ExamTemplate,
    leaf: Question,
) -> None:
    client.force_login(instructor)
    version = _version(template)
    url = f"{_versions_url(course, assignment)}{version.pk}/questions/"
    resp = client.put(
        url,
        data={"question_ids": [], "expected_revision": version.revision},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["applicable_questions"] == []
    version.refresh_from_db()
    assert version.applicable_questions == []


def test_api_batch_upload_accepts_version_id(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    template: ExamTemplate,
    private_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client.force_login(instructor)

    def _unexpected_detect(**kwargs: Any) -> Any:
        raise AssertionError("Explicit version_id must skip marker detection.")

    monkeypatch.setattr(services, "detect_batch_version", _unexpected_detect)
    version_a = _version(template)
    _give_marker(version_a, instructor)
    version_b, _ = services.create_version_from_pdf(
        template=template,
        actor=instructor,
        pdf_bytes=PDF_BYTES,
        copy_mode="index",
        source_version_id=version_a.pk,
        marker_texts=["Version B"],
    )
    upload = SimpleUploadedFile("scan.pdf", PDF_BYTES, content_type="application/pdf")
    resp = client.post(
        _batches_url(course, assignment),
        data={"file": upload, "version_id": str(version_b.pk)},
    )
    assert resp.status_code == 201, resp.json()
    assert resp.json()["version"] == version_b.pk
    assert resp.json()["version_label"] == "B"


def _two_marked_versions(
    template: ExamTemplate, instructor: User
) -> tuple[TemplateVersion, TemplateVersion]:
    version_a = _version(template)
    _give_marker(version_a, instructor)
    version_b, _ = services.create_version_from_pdf(
        template=template,
        actor=instructor,
        pdf_bytes=PDF_BYTES,
        copy_mode="index",
        source_version_id=version_a.pk,
        marker_texts=["Version B"],
    )
    return version_a, version_b


def test_api_batch_upload_auto_detects_version(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    template: ExamTemplate,
    private_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client.force_login(instructor)
    _version_a, version_b = _two_marked_versions(template, instructor)
    monkeypatch.setattr(
        services,
        "detect_batch_version",
        lambda **kwargs: (
            version_b,
            {
                "status": "detected",
                "version_id": version_b.pk,
                "label": "B",
                "read": "Version B",
                "detail": "Detected version B.",
            },
        ),
    )
    upload = SimpleUploadedFile("scan.pdf", PDF_BYTES, content_type="application/pdf")
    resp = client.post(_batches_url(course, assignment), data={"file": upload})
    assert resp.status_code == 201, resp.json()
    body = resp.json()
    assert body["version"] == version_b.pk
    assert body["version_hold"] is False
    assert body["version_detection"]["status"] == "detected"
    batch = ScanBatch.objects.get()
    assert batch.version_id == version_b.pk
    assert JobItem.objects.filter(key=str(batch.pk)).exists()


def test_api_batch_upload_holds_ambiguous_detection_until_version_choice(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    template: ExamTemplate,
    private_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client.force_login(instructor)
    version_a, _version_b = _two_marked_versions(template, instructor)
    monkeypatch.setattr(
        services,
        "detect_batch_version",
        lambda **kwargs: (
            None,
            {
                "status": "ambiguous",
                "version_id": None,
                "label": "",
                "read": "",
                "detail": "Version detection was ambiguous.",
            },
        ),
    )
    upload = SimpleUploadedFile("scan.pdf", PDF_BYTES, content_type="application/pdf")
    resp = client.post(_batches_url(course, assignment), data={"file": upload})
    assert resp.status_code == 201, resp.json()
    body = resp.json()
    assert body["version"] is None
    assert body["version_hold"] is True
    assert body["version_detection"]["status"] == "ambiguous"
    assert body["job_id"] is None
    batch = ScanBatch.objects.get()
    assert batch.status == BatchStatus.QUEUED
    assert not JobItem.objects.filter(key=str(batch.pk)).exists()

    put = client.put(
        f"{_batches_url(course, assignment)}{batch.pk}/version/",
        data={"version_id": str(version_a.pk)},
        content_type="application/json",
    )
    assert put.status_code == 200, put.json()
    body = put.json()
    assert body["version"] == version_a.pk
    assert body["version_hold"] is False
    batch.refresh_from_db()
    assert batch.packet_size == version_a.current_revision.page_count  # type: ignore[union-attr]
    assert batch.version_detection["status"] == "manual"
    assert JobItem.objects.filter(key=str(batch.pk)).exists()


def test_api_batch_upload_holds_incompatible_detected_version(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    template: ExamTemplate,
    private_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client.force_login(instructor)
    version_a = _version(template)
    _give_marker(version_a, instructor)
    version_b, _ = services.create_version_from_pdf(
        template=template,
        actor=instructor,
        pdf_bytes=SCAN_5PAGE,
        source_version_id=version_a.pk,
        copy_mode="index",
        marker_texts=["Version B"],
    )
    monkeypatch.setattr(
        services,
        "detect_batch_version",
        lambda **kwargs: (
            version_b,
            {
                "status": "detected",
                "version_id": version_b.pk,
                "label": "B",
                "read": "Version B",
                "detail": "Detected version B.",
            },
        ),
    )
    upload = SimpleUploadedFile("scan.pdf", PDF_BYTES, content_type="application/pdf")
    resp = client.post(_batches_url(course, assignment), data={"file": upload})
    assert resp.status_code == 201, resp.json()
    body = resp.json()
    assert body["version"] is None
    assert body["version_hold"] is True
    assert body["version_detection"]["status"] == "incompatible"
    assert body["version_detection"]["version_id"] == version_b.pk
    assert "not a multiple" in body["version_detection"]["detail"]
    batch = ScanBatch.objects.get()
    assert batch.status == BatchStatus.QUEUED
    assert not JobItem.objects.filter(key=str(batch.pk)).exists()

    put = client.put(
        f"{_batches_url(course, assignment)}{batch.pk}/version/",
        data={"version_id": str(version_a.pk)},
        content_type="application/json",
    )
    assert put.status_code == 200, put.json()
    assert put.json()["version"] == version_a.pk
    assert put.json()["version_hold"] is False
    assert JobItem.objects.filter(key=str(batch.pk)).exists()


def test_api_batch_upload_detection_error_holds_batch(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    template: ExamTemplate,
    private_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client.force_login(instructor)
    _two_marked_versions(template, instructor)

    def _boom(**kwargs: Any) -> Any:
        raise RuntimeError("OCR backend unavailable")

    monkeypatch.setattr(services, "detect_batch_version", _boom)
    upload = SimpleUploadedFile("scan.pdf", PDF_BYTES, content_type="application/pdf")
    resp = client.post(_batches_url(course, assignment), data={"file": upload})
    assert resp.status_code == 201, resp.json()
    body = resp.json()
    assert body["version_hold"] is True
    assert body["version_detection"]["status"] == "error"
    assert body["version_detection"]["detail"] == "Version detection failed."


def test_api_versions_require_instructor(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    template: ExamTemplate,
) -> None:
    outsider = User.objects.create_user(email="voutsider@example.com", password="pw")
    client.force_login(outsider)
    assert client.get(_versions_url(course, assignment)).status_code == 404


# --- Fail-closed revision resolution (ADR 0058/0066) -------------------------


def _split(batch: Any) -> None:
    from apps.jobs.models import JobItem
    from apps.jobs.services import create_job

    job, _ = create_job(
        kind=services.KIND_BATCH_SPLIT, actor=None, course=batch.template.assignment.course
    )
    item = JobItem.objects.get(job=job, key=str(batch.pk))
    services.split_scan_batch(item, job)


def _two_versions(template: ExamTemplate, instructor: User) -> tuple[Any, Any]:
    version_a = _version(template)
    if not version_a.marker_texts:
        _give_marker(version_a, instructor)
    version_b, _warnings = services.create_version_from_pdf(
        template=template,
        actor=instructor,
        pdf_bytes=PDF_BYTES,
        copy_mode="index",
        source_version_id=version_a.pk,
        marker_texts=["Version B"],
    )
    return version_a, version_b


def test_packet_revision_fail_closed_pinned_version_missing_revision(
    private_root: Path, template: ExamTemplate, instructor: User
) -> None:
    """A packet pinned to a version whose current revision is missing
    must resolve to None — never the template-level pointer, which
    tracks the DEFAULT version's layout. Under anonymous grading the
    wrong form's regions would misplace (or omit) redaction."""
    version_a, version_b = _two_versions(template, instructor)
    batch, _created = services.create_scan_batch(
        template=template, actor=instructor, pdf_bytes=PDF_BYTES, version=version_b
    )
    _split(batch)
    packet = batch.packets.get(packet_index=0)
    assert packet.version_id == version_b.pk
    # Sanity: resolution works while the revision exists.
    assert services.packet_current_revision(packet) is not None
    # The pinned (non-default) version loses its current revision while
    # the template-level pointer still tracks the default version.
    TemplateVersion.objects.filter(pk=version_b.pk).update(current_revision=None)
    template.refresh_from_db()
    assert template.current_revision_id is not None
    packet.refresh_from_db()
    assert services.packet_current_revision(packet) is None
    # The default version is unaffected.
    version_a.refresh_from_db()
    assert version_a.current_revision_id is not None


def test_batch_revision_resolution_fail_closed_version_hold(
    private_root: Path, template: ExamTemplate, instructor: User
) -> None:
    """A version-held batch has NO determined version — resolving it
    through the default version would apply the wrong form's geometry
    to a scan that may belong to another version (ADR 0082)."""
    _version_a, _version_b = _two_versions(template, instructor)
    batch, _created = services.create_scan_batch(
        template=template,
        actor=instructor,
        pdf_bytes=PDF_BYTES,
        hold_for_version=True,
    )
    assert batch.version_hold
    assert batch.version_id is None
    assert services.batch_version(batch) is None
    assert services.batch_current_revision(batch) is None
    # Once staff pin a version, resolution works through that version.
    version_a = _version(template)
    batch = services.set_batch_version(batch=batch, version=version_a, actor=instructor)
    assert services.batch_version(batch) is not None
    assert services.batch_current_revision(batch) is not None


def test_packet_revision_legacy_fallback_without_versions(
    private_root: Path, assignment: Assignment, instructor: User
) -> None:
    """Pre-version legacy rows (template/revision/packet/batch without
    any TemplateVersion) still resolve through the template-level
    pointer — the fallback is preserved where it is legitimate."""
    from apps.exams.models import ExamPacket, TemplateRevision
    from apps.lms.models import SubmissionFile  # noqa: F401  (import sanity)

    object_key = "legacy-template.pdf"
    from apps.storage import default_store

    default_store.put(object_key, PDF_BYTES)
    template = ExamTemplate.objects.create(assignment=assignment, created_by=instructor)
    revision = TemplateRevision.objects.create(
        template=template,
        version=None,
        revision=1,
        object_key=object_key,
        sha256="0" * 64,
        page_count=3,
        page_dimensions=[],
        regions=[],
        settings={},
        created_by=instructor,
    )
    template.current_revision = revision
    template.save(update_fields=["current_revision"])
    batch = ScanBatch.objects.create(
        template=template,
        version=None,
        uploaded_by=instructor,
        object_key=object_key,
        sha256="1" * 64,
        page_count=3,
        page_dimensions=[],
        status="ready",
        packet_size=3,
    )
    packet = ExamPacket.objects.create(
        batch=batch,
        packet_index=0,
        template=template,
        version=None,
        assignment=assignment,
        page_map=[0, 1, 2],
        object_key=object_key,
        sha256="2" * 64,
        size_bytes=100,
    )
    assert not template.versions.exists()
    resolved = services.packet_current_revision(packet)
    assert resolved is not None
    assert resolved.pk == revision.pk
    batch_resolved = services.batch_current_revision(batch)
    assert batch_resolved is not None
    assert batch_resolved.pk == revision.pk
