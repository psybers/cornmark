"""P03-02 exam template tests: services, API authorization, render/crops."""

import base64
import io
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart
from django.utils import timezone
from PIL import Image
from rest_framework import exceptions

from apps.accounts.models import User
from apps.assignments import services as outline_services
from apps.courses.models import Course, CourseMember
from apps.exams import services
from apps.exams.models import ExamTemplate, RegionKind, ScanBatch, TemplateRevision
from apps.exams.render import RenderError, extract_crops, render_page_png
from apps.lms.fixtures import EXAM_PDF_3PAGE
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student, Submission
from apps.storage import default_store
from config.exceptions import ConflictError

PDF_BYTES = EXAM_PDF_3PAGE
BASE = "/api/v1/courses/{course}/assignments/{assignment}/exam-template"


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
        last_roster_sync_at=timezone.now(),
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
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="ta@example.com", password="pw")


@pytest.fixture
def outsider(db: None) -> User:
    return User.objects.create_user(email="outsider@example.com", password="pw")


@pytest.fixture
def template(private_root: Path, assignment: Assignment, instructor: User) -> ExamTemplate:
    return services.create_template(assignment=assignment, actor=instructor, pdf_bytes=PDF_BYTES)


def _member(course: Course, user: User, role: str) -> None:
    CourseMember.objects.create(course=course, user=user, role=role)


def _url(course: Course, assignment: Assignment) -> str:
    return BASE.format(course=course.pk, assignment=assignment.pk) + "/"


def _rev_url(course: Course, assignment: Assignment, revision: int) -> str:
    return _url(course, assignment) + f"revisions/{revision}/"


def _upload(data: bytes = PDF_BYTES, name: str = "blank.pdf") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, data, content_type="application/pdf")


# Normalized regions used by the raster-scan geometry tests. The scan
# image is 1224x1584 px; Pillow PDF coordinates are top-left origin,
# matching the normalized rect convention.
NAME_RECT = [0.1, 0.1, 0.5, 0.08]
ID_RECT = [0.1, 0.2, 0.5, 0.06]
BLANK_RECT = [0.6, 0.5, 0.2, 0.1]


def _raster_scan_pdf() -> bytes:
    """Image-only 'scanned' PDF with known markers at the region rects.

    Solid black fills the name rect, mid-gray fills the ID rect, and the
    blank-rect area stays white — so crop luminance proves the normalized
    geometry end-to-end (PDF → render → crop), not just PNG magic bytes.
    """
    from PIL import ImageDraw

    img = Image.new("RGB", (1224, 1584), "white")
    draw = ImageDraw.Draw(img)

    def box(rect: list[float]) -> tuple[int, int, int, int]:
        x, y, w, h = rect
        return (
            int(x * 1224),
            int(y * 1584),
            int((x + w) * 1224),
            int((y + h) * 1584),
        )

    draw.rectangle(box(NAME_RECT), fill="black")
    draw.rectangle(box(ID_RECT), fill=(160, 160, 160))
    buf = io.BytesIO()
    img.save(buf, "PDF", resolution=150.0)
    return buf.getvalue()


def _luminance(img: Image.Image) -> float:
    img = img.convert("L")
    hist = img.histogram()
    total = sum(hist)
    return sum(i * n for i, n in enumerate(hist)) / total


def _mean_luminance(png_bytes: bytes) -> float:
    return _luminance(Image.open(io.BytesIO(png_bytes)))


def _mean_luminance_png(img: Image.Image) -> float:
    return _luminance(img)


# --- render unit tests -------------------------------------------------


@pytest.mark.django_db
def test_render_page_png_returns_png() -> None:
    png = render_page_png(PDF_BYTES, 0)
    assert png.startswith(b"\x89PNG")


@pytest.mark.django_db
def test_render_page_out_of_range() -> None:
    with pytest.raises(RenderError):
        render_page_png(PDF_BYTES, 99)


@pytest.mark.django_db
def test_extract_crops_produces_kind_tagged_pngs() -> None:
    regions = [
        {"kind": RegionKind.NAME, "page": 0, "rect": [0.1, 0.1, 0.4, 0.05]},
        {"kind": RegionKind.ID, "page": 1, "rect": [0.6, 0.2, 0.3, 0.04]},
        {"kind": RegionKind.NAME, "page": 2, "rect": [0.1, 0.1, 0.4, 0.05]},
    ]
    crops = extract_crops(PDF_BYTES, page_index=1, regions=regions)
    assert [c["kind"] for c in crops] == [RegionKind.ID]
    assert crops[0]["png"].startswith(b"\x89PNG")


@pytest.mark.django_db
def test_extract_crops_rotation_applies() -> None:
    regions = [{"kind": RegionKind.NAME, "page": 0, "rect": [0.4, 0.45, 0.2, 0.1]}]
    rotated = extract_crops(PDF_BYTES, page_index=0, regions=regions, rotation_degrees=5.0)
    assert rotated[0]["png"].startswith(b"\x89PNG")


# --- render sandbox bounds ----------------------------------------------


@pytest.mark.django_db
def test_render_timeout_kills_sandbox(settings: Any) -> None:
    settings.EXAM_RENDER_TIMEOUT_SECONDS = 0
    with pytest.raises(RenderError, match="second limit"):
        render_page_png(PDF_BYTES, 0)


@pytest.mark.django_db
def test_render_memory_limit_kills_sandbox(settings: Any) -> None:
    settings.EXAM_RENDER_MAX_MEMORY_BYTES = 1
    with pytest.raises(RenderError, match="memory limit"):
        render_page_png(PDF_BYTES, 0)


@pytest.mark.django_db
def test_extract_crops_match_raster_scan_content() -> None:
    """Crop contents prove normalized geometry against a raster scan."""
    scan = _raster_scan_pdf()
    regions = [
        {"kind": RegionKind.NAME, "page": 0, "rect": NAME_RECT},
        {"kind": RegionKind.ID, "page": 0, "rect": ID_RECT},
        {"kind": RegionKind.NAME, "page": 0, "rect": BLANK_RECT},
    ]
    crops = extract_crops(scan, page_index=0, regions=regions)
    assert [c["kind"] for c in crops] == ["name", "id", "name"]
    name_lum = _mean_luminance(crops[0]["png"])
    id_lum = _mean_luminance(crops[1]["png"])
    blank_lum = _mean_luminance(crops[2]["png"])
    # Black name marker ≈ 0, gray ID marker ≈ 160, untouched area ≈ 255.
    assert name_lum < 60
    assert 120 < id_lum < 210
    assert blank_lum > 240
    assert name_lum < id_lum < blank_lum


@pytest.mark.django_db
def test_extract_crops_rotation_preserves_region_contents() -> None:
    """A small rotation still lands the marker inside its crop."""
    scan = _raster_scan_pdf()
    regions = [{"kind": RegionKind.NAME, "page": 0, "rect": NAME_RECT}]
    plain = extract_crops(scan, page_index=0, regions=regions)
    rotated = extract_crops(scan, page_index=0, regions=regions, rotation_degrees=5.0)
    # Both crops contain the black marker: rotation is applied around the
    # page center before cropping, so the rect still covers it.
    assert _mean_luminance(plain[0]["png"]) < 60
    assert _mean_luminance(rotated[0]["png"]) < 90


# --- service tests -----------------------------------------------------


@pytest.mark.django_db
def test_create_template_requires_roster_sync(assignment: Assignment, instructor: User) -> None:
    assignment.course.last_roster_sync_at = None
    assignment.course.save(update_fields=["last_roster_sync_at"])
    with pytest.raises(exceptions.ValidationError):
        services.create_template(assignment=assignment, actor=instructor, pdf_bytes=PDF_BYTES)


@pytest.mark.django_db
def test_create_template_stores_metadata_and_switches_mode(
    private_root: Path, assignment: Assignment, instructor: User
) -> None:
    tpl = services.create_template(assignment=assignment, actor=instructor, pdf_bytes=PDF_BYTES)
    rev = tpl.current_revision
    assert rev is not None
    assert rev.revision == 1
    assert rev.page_count == 3
    assert len(rev.page_dimensions) == 3
    assert rev.page_dimensions[0]["width_pt"] == pytest.approx(612.0)
    assert rev.page_dimensions[0]["height_pt"] == pytest.approx(792.0)
    assert len(rev.sha256) == 64
    stored = default_store.open(rev.object_key).read()
    assert stored == PDF_BYTES
    assignment.refresh_from_db()
    assert assignment.ingestion_mode == "uploaded_scans"


@pytest.mark.django_db
def test_create_template_rejects_non_pdf(assignment: Assignment, instructor: User) -> None:
    with pytest.raises(services.TemplateError):
        services.create_template(assignment=assignment, actor=instructor, pdf_bytes=b"not a pdf")


@pytest.mark.django_db
def test_create_template_rejects_second_template(
    private_root: Path, template: ExamTemplate, assignment: Assignment, instructor: User
) -> None:
    with pytest.raises(exceptions.ValidationError):
        services.create_template(assignment=assignment, actor=instructor, pdf_bytes=PDF_BYTES)


@pytest.mark.django_db
def test_create_revision_bumps_and_preserves_previous(
    template: ExamTemplate, instructor: User
) -> None:
    rev1 = template.current_revision
    assert rev1 is not None
    regions = [{"kind": RegionKind.NAME, "page": 0, "rect": [0.1, 0.1, 0.5, 0.08]}]
    rev2 = services.create_revision(
        template=template,
        actor=instructor,
        regions=regions,
        settings={"rotation_degrees": 2.0},
    )
    assert rev2.revision == 2
    assert rev2.regions == regions
    assert rev2.settings == {"rotation_degrees": 2.0}
    # carried forward
    assert rev2.object_key == rev1.object_key
    assert rev2.page_count == rev1.page_count
    template.refresh_from_db()
    assert template.current_revision_id == rev2.pk
    rev1.refresh_from_db()
    assert rev1.regions == []  # prior revision untouched


@pytest.mark.django_db
@pytest.mark.parametrize(
    "regions",
    [
        [{"kind": "bogus", "page": 0, "rect": [0.1, 0.1, 0.2, 0.1]}],
        [{"kind": "name", "page": 9, "rect": [0.1, 0.1, 0.2, 0.1]}],
        [{"kind": "name", "page": 0, "rect": [0.9, 0.1, 0.2, 0.1]}],
        [{"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.0, 0.1]}],
        [{"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.2]}],
        [{"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.2, 0.1]}] * 201,
    ],
)
def test_create_revision_rejects_bad_regions(
    template: ExamTemplate, instructor: User, regions: list[Any]
) -> None:
    with pytest.raises(services.TemplateError):
        services.create_revision(template=template, actor=instructor, regions=regions)


@pytest.mark.django_db
@pytest.mark.parametrize("rotation", [11.0, -11.0, "abc"])
def test_create_revision_rejects_bad_rotation(
    template: ExamTemplate, instructor: User, rotation: Any
) -> None:
    with pytest.raises(services.TemplateError):
        services.create_revision(
            template=template, actor=instructor, settings={"rotation_degrees": rotation}
        )


@pytest.mark.django_db
def test_question_regions_validate_and_round_trip(
    template: ExamTemplate, assignment: Assignment, instructor: User
) -> None:
    leaf = outline_services.create_question(
        assignment=assignment, title="Q1", points=Decimal("5.00")
    )
    parent = outline_services.create_question(assignment=assignment, title="Part A")
    child = outline_services.create_question(
        assignment=assignment, title="Q1a", parent_id=parent.pk, points=Decimal("5.00")
    )
    regions = [
        {"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.5, 0.08]},
        {
            "kind": "question",
            "page": 0,
            "question_id": leaf.pk,
            "rect": [0.1, 0.3, 0.8, 0.4],
        },
        {
            "kind": "question",
            "page": 2,
            "question_id": child.pk,
            "rect": [0.1, 0.3, 0.8, 0.4],
        },
    ]
    rev = services.create_revision(template=template, actor=instructor, regions=regions)
    assert rev.regions[0] == {"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.5, 0.08]}
    assert rev.regions[1]["question_id"] == leaf.pk
    assert rev.regions[2]["question_id"] == child.pk
    # Question regions are grading-view hints, never identity evidence.
    assert [r["kind"] for r in services.identity_regions(rev.regions)] == ["name"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "question_region",
    [
        {"kind": "question", "page": 0, "rect": [0.1, 0.3, 0.8, 0.4]},
        {
            "kind": "question",
            "page": 0,
            "question_id": "not-an-int",
            "rect": [0.1, 0.3, 0.8, 0.4],
        },
    ],
)
def test_question_region_requires_question_id(
    template: ExamTemplate, assignment: Assignment, instructor: User, question_region: Any
) -> None:
    outline_services.create_question(assignment=assignment, title="Q1", points=Decimal("5.00"))
    with pytest.raises(services.TemplateError):
        services.create_revision(template=template, actor=instructor, regions=[question_region])


@pytest.mark.django_db
@pytest.mark.parametrize("which", ["parent", "foreign", "missing"])
def test_question_region_rejects_non_leaf_or_foreign_question(
    template: ExamTemplate, assignment: Assignment, instructor: User, which: str
) -> None:
    leaf = outline_services.create_question(
        assignment=assignment, title="Q1", points=Decimal("5.00")
    )
    parent = outline_services.create_question(assignment=assignment, title="Part A")
    outline_services.create_question(
        assignment=assignment, title="Q1a", parent_id=parent.pk, points=Decimal("5.00")
    )
    other_assignment = Assignment.objects.create(
        course=assignment.course,
        external_assignment_id="ext-other",
        name="Other exam",
        points_possible=Decimal("5"),
    )
    foreign = outline_services.create_question(
        assignment=other_assignment, title="Foreign", points=Decimal("5.00")
    )
    question_id = {"parent": parent.pk, "foreign": foreign.pk, "missing": 999999}[which]
    with pytest.raises(services.TemplateError):
        services.create_revision(
            template=template,
            actor=instructor,
            regions=[
                {
                    "kind": "question",
                    "page": 0,
                    "question_id": question_id,
                    "rect": [0.1, 0.3, 0.8, 0.4],
                }
            ],
        )
    # Sanity: the same shape with the real leaf is accepted.
    rev = services.create_revision(
        template=template,
        actor=instructor,
        regions=[
            {
                "kind": "question",
                "page": 0,
                "question_id": leaf.pk,
                "rect": [0.1, 0.3, 0.8, 0.4],
            }
        ],
    )
    assert rev.regions[0]["question_id"] == leaf.pk


@pytest.mark.django_db
def test_create_revision_with_new_pdf_creates_new_object(
    private_root: Path, template: ExamTemplate, instructor: User
) -> None:
    from apps.lms.pdf_fixtures import PdfPage, build_pdf

    new_pdf = build_pdf([PdfPage("New blank", ("v2",))])
    rev1 = template.current_revision
    assert rev1 is not None
    rev1_key = rev1.object_key
    rev2 = services.create_revision(template=template, actor=instructor, pdf_bytes=new_pdf)
    assert rev2.revision == 2
    assert rev2.page_count == 1
    assert rev2.object_key != rev1_key
    assert default_store.open(rev2.object_key).read() == new_pdf


# --- API authorization tests -------------------------------------------


@pytest.mark.django_db
def test_api_requires_login(client: Client, course: Course, assignment: Assignment) -> None:
    assert client.get(_url(course, assignment)).status_code in (401, 403)


@pytest.mark.django_db
def test_api_non_member_gets_404(
    client: Client, outsider: User, course: Course, assignment: Assignment
) -> None:
    client.force_login(outsider)
    assert client.get(_url(course, assignment)).status_code == 404


@pytest.mark.django_db
def test_api_ta_can_create_and_delete_template(
    client: Client,
    private_root: Path,
    ta: User,
    course: Course,
    assignment: Assignment,
) -> None:
    _member(course, ta, CourseMember.Role.TA)
    client.force_login(ta)

    assert client.get(_url(course, assignment)).status_code == 404
    response = client.post(_url(course, assignment), {"file": _upload()})
    assert response.status_code == 201, response.content
    assert response.json()["can_delete"] is True
    assignment.refresh_from_db()
    assert assignment.ingestion_mode == "uploaded_scans"

    assert client.delete(_url(course, assignment)).status_code == 204
    assert client.get(_url(course, assignment)).status_code == 404
    assignment.refresh_from_db()
    assert assignment.ingestion_mode == "lms_submissions"


@pytest.mark.django_db
def test_api_ta_can_read_but_cannot_manage_template_revisions(
    client: Client, ta: User, course: Course, assignment: Assignment, template: ExamTemplate
) -> None:
    _member(course, ta, CourseMember.Role.TA)
    client.force_login(ta)
    assert client.get(_url(course, assignment)).status_code == 200
    revision = template.current_revision
    assert revision is not None
    response = client.put(
        _rev_url(course, assignment, revision.pk),
        data={"settings": {"rotation_degrees": 1.0}},
        content_type="application/json",
    )
    assert response.status_code == 403


@pytest.mark.django_db
def test_delete_template_removes_versions_revisions_and_file(
    private_root: Path, template: ExamTemplate, assignment: Assignment
) -> None:
    revision = template.current_revision
    assert revision is not None
    object_key = revision.object_key
    assert default_store.exists(object_key)

    services.delete_exam_template(template=template)

    assert not ExamTemplate.objects.filter(pk=template.pk).exists()
    assert not TemplateRevision.objects.filter(pk=revision.pk).exists()
    assert not default_store.exists(object_key)
    assignment.refresh_from_db()
    assert assignment.ingestion_mode == "lms_submissions"


@pytest.mark.django_db
def test_delete_template_blocked_by_scan_batch(
    template: ExamTemplate, assignment: Assignment, instructor: User
) -> None:
    ScanBatch.objects.create(
        template=template,
        version=template.versions.first(),
        uploaded_by=instructor,
        object_key="scan-batches/test.pdf",
        sha256="0" * 64,
        page_count=3,
        packet_size=3,
    )
    with pytest.raises(ConflictError, match="scan batches"):
        services.delete_exam_template(template=template)
    assert ExamTemplate.objects.filter(pk=template.pk).exists()
    assert not services.exam_template_can_delete(template)


@pytest.mark.django_db
def test_delete_template_blocked_by_submission(
    template: ExamTemplate, assignment: Assignment, course: Course, connection: LmsConnection
) -> None:
    student = Student.objects.create(
        connection=connection, provider_user_id="s-delete", name="Alex Doe"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    with pytest.raises(ConflictError, match="submissions"):
        services.delete_exam_template(template=template)
    assert ExamTemplate.objects.filter(pk=template.pk).exists()
    assert not services.exam_template_can_delete(template)


@pytest.mark.django_db(transaction=True)
def test_delete_races_scan_upload_serializes(
    template: ExamTemplate, assignment: Assignment, instructor: User
) -> None:
    """Deletion and scan upload serialize without a lock-order deadlock.

    If upload wins, deletion must refuse because a batch now exists. If
    deletion wins, upload must receive a controlled conflict because the
    template is gone. Neither path may surface a database deadlock/500.
    """
    import threading

    from django.db import connection

    barrier = threading.Barrier(2)
    outcomes: dict[str, str] = {}

    def deleter() -> None:
        try:
            barrier.wait(timeout=10)
            services.delete_exam_template(template=template)
            outcomes["delete"] = "ok"
        except ConflictError:
            outcomes["delete"] = "conflict"
        except Exception as exc:
            outcomes["delete"] = f"err:{exc}"
        finally:
            connection.close()

    def uploader() -> None:
        try:
            barrier.wait(timeout=10)
            services.create_scan_batch(
                template=template,
                actor=instructor,
                pdf_bytes=PDF_BYTES,
                filename="scan.pdf",
            )
            outcomes["upload"] = "ok"
        except ConflictError:
            outcomes["upload"] = "conflict"
        except Exception as exc:
            outcomes["upload"] = f"err:{exc}"
        finally:
            connection.close()

    threads = [threading.Thread(target=deleter), threading.Thread(target=uploader)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert not any(value.startswith("err:") for value in outcomes.values())
    assert sorted(outcomes.values()) == ["conflict", "ok"]
    if outcomes["delete"] == "ok":
        assert not ExamTemplate.objects.filter(pk=template.pk).exists()
        assert not ScanBatch.objects.filter(template_id=template.pk).exists()
    else:
        assert ExamTemplate.objects.filter(pk=template.pk).exists()
        assert ScanBatch.objects.filter(template_id=template.pk).exists()


@pytest.mark.django_db
def test_delete_template_removes_missing_placeholder(
    template: ExamTemplate, assignment: Assignment, course: Course, connection: LmsConnection
) -> None:
    student = Student.objects.create(
        connection=connection, provider_user_id="s-missing", name="Alex Doe"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.MISSING
    )
    services.delete_exam_template(template=template)
    assert not Submission.objects.filter(assignment=assignment).exists()


@pytest.mark.django_db
def test_api_instructor_full_flow(
    client: Client,
    private_root: Path,
    instructor: User,
    course: Course,
    assignment: Assignment,
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)

    # GET before upload → 404
    assert client.get(_url(course, assignment)).status_code == 404

    # POST upload
    resp = client.post(_url(course, assignment), {"file": _upload()})
    assert resp.status_code == 201, resp.content
    body = resp.json()
    rev_id = body["current_revision"]["id"]
    assert body["current_revision"]["page_count"] == 3

    # GET returns template
    resp = client.get(_url(course, assignment))
    assert resp.status_code == 200
    assert resp.json()["id"] == body["id"]

    # PUT regions+settings → new revision
    resp = client.put(
        _rev_url(course, assignment, rev_id),
        data={
            "regions": [
                {"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.5, 0.08]},
                {"kind": "id", "page": 0, "rect": [0.1, 0.2, 0.5, 0.06]},
            ],
            "settings": {"rotation_degrees": 1.5},
        },
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    rev2 = resp.json()
    assert rev2["revision"] == 2
    assert len(rev2["regions"]) == 2

    # render page → PNG
    resp = client.get(_rev_url(course, assignment, rev_id) + "pages/0/render/")
    assert resp.status_code == 200
    assert resp["Content-Type"] == "image/png"
    assert resp.content.startswith(b"\x89PNG")
    # Rendered pages are immutable per URL → long private cache lifetime.
    assert "immutable" in resp["Cache-Control"]

    # preview crops with a "scan" PDF against rev2's regions
    resp = client.post(
        _rev_url(course, assignment, rev2["id"]) + "preview-crops/",
        {"file": _upload(), "page": "0"},
    )
    assert resp.status_code == 200, resp.content
    crops = resp.json()["crops"]
    assert [c["kind"] for c in crops] == ["name", "id"]
    assert crops[0]["image"].startswith("data:image/png;base64,")
    assert base64.b64decode(crops[0]["image"].split(",", 1)[1]).startswith(b"\x89PNG")


@pytest.mark.django_db
def test_api_revision_update_multipart_json_fields(
    client: Client,
    private_root: Path,
    instructor: User,
    course: Course,
    assignment: Assignment,
    template: ExamTemplate,
) -> None:
    """The UI always PUTs multipart FormData with JSON-encoded
    regions/settings (updateExamTemplateRevisionForm); the JSON-content-type
    path alone does not cover it."""
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    rev1 = template.current_revision
    assert rev1 is not None

    # Django's test client does not multipart-encode PUT bodies, so encode
    # explicitly the way the browser's FormData does.
    resp = client.put(
        _rev_url(course, assignment, rev1.id),
        data=encode_multipart(
            BOUNDARY,
            {
                "regions": '[{"kind":"name","page":0,"rect":[0.1,0.1,0.5,0.08]}]',
                "settings": '{"rotation_degrees":1.5}',
            },
        ),
        content_type=MULTIPART_CONTENT,
    )
    assert resp.status_code == 201, resp.content
    rev2 = resp.json()
    assert rev2["revision"] == 2
    assert rev2["regions"] == [{"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.5, 0.08]}]
    assert rev2["settings"] == {"rotation_degrees": 1.5}


@pytest.mark.django_db
def test_api_preview_crops_verify_scan_geometry(
    client: Client,
    private_root: Path,
    instructor: User,
    course: Course,
    assignment: Assignment,
    template: ExamTemplate,
) -> None:
    """Issue #22 evidence: crops previewed against a synthetic *scan*
    (rasterized image PDF) contain the expected marked content."""
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    rev1 = template.current_revision
    assert rev1 is not None
    regions = [
        {"kind": "name", "page": 0, "rect": NAME_RECT},
        {"kind": "id", "page": 0, "rect": ID_RECT},
    ]
    resp = client.put(
        _rev_url(course, assignment, rev1.id),
        data={"regions": regions, "settings": {"rotation_degrees": 0}},
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    rev2_id = resp.json()["id"]

    resp = client.post(
        _rev_url(course, assignment, rev2_id) + "preview-crops/",
        {"file": _upload(_raster_scan_pdf(), "scan.pdf"), "page": "0"},
    )
    assert resp.status_code == 200, resp.content
    crops = resp.json()["crops"]
    assert [c["kind"] for c in crops] == ["name", "id"]
    name_img = Image.open(io.BytesIO(base64.b64decode(crops[0]["image"].split(",", 1)[1])))
    id_img = Image.open(io.BytesIO(base64.b64decode(crops[1]["image"].split(",", 1)[1])))
    assert _mean_luminance_png(name_img) < 60
    assert 120 < _mean_luminance_png(id_img) < 210


@pytest.mark.django_db
def test_api_stale_revision_put_conflicts(
    client: Client,
    private_root: Path,
    instructor: User,
    course: Course,
    assignment: Assignment,
    template: ExamTemplate,
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    rev1_id = template.current_revision.id  # type: ignore[union-attr]
    payload = {"regions": [], "settings": {"rotation_degrees": 1.0}}
    first = client.put(
        _rev_url(course, assignment, rev1_id), data=payload, content_type="application/json"
    )
    assert first.status_code == 201
    # Same revision id again → the template moved on; must conflict, not 500.
    second = client.put(
        _rev_url(course, assignment, rev1_id), data=payload, content_type="application/json"
    )
    assert second.status_code == 409


@pytest.mark.django_db
def test_service_rejects_stale_expected_revision(template: ExamTemplate, instructor: User) -> None:
    from config.exceptions import ConflictError

    rev1 = template.current_revision
    assert rev1 is not None
    services.create_revision(template=template, actor=instructor, regions=[])
    with pytest.raises(ConflictError):
        services.create_revision(
            template=template,
            actor=instructor,
            expected_revision_id=rev1.id,
            regions=[],
        )


@pytest.mark.django_db
def test_api_rejects_oversized_upload_before_parse(
    client: Client,
    settings: Any,
    instructor: User,
    course: Course,
    assignment: Assignment,
) -> None:
    """The byte cap rejects before the file is buffered/parsed."""
    settings.LMS_MAX_FILE_BYTES = 16
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    resp = client.post(
        _url(course, assignment),
        {"file": _upload(b"%PDF-1.4 " + b"x" * 64)},
    )
    assert resp.status_code == 400
    assert "byte limit" in resp.json()["detail"] or "byte limit" in str(resp.json())


@pytest.mark.django_db
def test_api_rejects_oversized_multipart_before_parse(
    client: Client,
    settings: Any,
    instructor: User,
    course: Course,
    assignment: Assignment,
) -> None:
    """Content-Length over cap+framing is rejected before FILES parsing."""
    settings.LMS_MAX_FILE_BYTES = 1024
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    big = b"%PDF-1.4 " + b"x" * (80 * 1024)
    resp = client.post(_url(course, assignment), {"file": _upload(big)})
    assert resp.status_code == 400


def test_upload_gate_rejects_missing_or_invalid_content_length() -> None:
    """Chunked/invalid-length uploads are refused before parsing."""
    from django.http import HttpRequest
    from rest_framework.request import Request

    from apps.exams.api import _reject_oversized_upload_request

    for meta in ({}, {"CONTENT_LENGTH": "not-a-number"}, {"CONTENT_LENGTH": "-5"}):
        http_req = HttpRequest()
        http_req.META.update(meta)
        with pytest.raises(exceptions.ValidationError):
            _reject_oversized_upload_request(Request(http_req))


@pytest.mark.django_db
def test_api_rejects_bad_upload(
    client: Client,
    instructor: User,
    course: Course,
    assignment: Assignment,
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    resp = client.post(_url(course, assignment), {"file": _upload(b"junk")})
    assert resp.status_code == 400


@pytest.mark.django_db
def test_api_preview_rejects_invalid_scan_pdf(
    client: Client,
    private_root: Path,
    instructor: User,
    course: Course,
    assignment: Assignment,
    template: ExamTemplate,
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    rev_id = template.current_revision.id  # type: ignore[union-attr]
    url = _rev_url(course, assignment, rev_id) + "preview-crops/"
    resp = client.post(url, {"file": _upload(b"definitely not a pdf")})
    assert resp.status_code == 400


@pytest.mark.django_db
def test_api_requires_roster_sync(
    client: Client, instructor: User, course: Course, assignment: Assignment
) -> None:
    course.last_roster_sync_at = None
    course.save(update_fields=["last_roster_sync_at"])
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    resp = client.post(_url(course, assignment), {"file": _upload()})
    assert resp.status_code == 400


@pytest.mark.django_db
def test_api_cross_course_assignment_denied(
    client: Client,
    instructor: User,
    course: Course,
    assignment: Assignment,
    connection: LmsConnection,
) -> None:
    other = Course.objects.create(
        name="Other",
        lms_connection=connection,
        external_course_id="c2",
        last_roster_sync_at=timezone.now(),
    )
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    _member(other, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    # assignment belongs to `course`; hitting it under `other`'s URL → 404
    url = BASE.format(course=other.pk, assignment=assignment.pk) + "/"
    assert client.get(url).status_code == 404
    assert client.post(url, {"file": _upload()}).status_code == 404


@pytest.mark.django_db
def test_revision_unique_constraint(template: ExamTemplate) -> None:
    from django.db import IntegrityError, transaction

    rev1 = template.current_revision
    assert rev1 is not None
    version = rev1.version
    assert version is not None
    with pytest.raises(IntegrityError), transaction.atomic():
        TemplateRevision.objects.create(
            template=template,
            version=version,
            revision=rev1.revision,
            object_key="k",
            sha256="x" * 64,
            page_count=1,
            page_dimensions=[],
            regions=[],
            settings={},
        )


@pytest.mark.django_db
def test_ingestion_mode_field_choices(assignment: Assignment) -> None:
    assert assignment.ingestion_mode == "lms_submissions"
    field = Assignment._meta.get_field("ingestion_mode")
    choices = dict(field.choices or [])
    assert set(choices) == {"lms_submissions", "uploaded_scans", "student_uploads"}
