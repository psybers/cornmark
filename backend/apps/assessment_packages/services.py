"""Portable assessment-package export/import services and job handlers."""

import hashlib
import logging
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any, cast

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.assessment_packages.models import (
    AssessmentPackageArtifact,
    AssessmentPackageImportResult,
)
from apps.assessment_packages.package import (
    PackageError,
    PortablePackage,
    read_package,
    write_package,
)
from apps.assessment_packages.transfer import EXPORTERS, IMPORTERS, validate_export_roundtrip
from apps.assignments.models import OutlinePublication, Question
from apps.courses.models import Course, CourseMember
from apps.exams.models import ExamTemplate
from apps.grading.models import GradingResult
from apps.jobs.models import Job, JobItem
from apps.jobs.registry import register_job_kind
from apps.jobs.services import create_job, sanitize_error
from apps.lms.models import Assignment
from apps.lms.services import create_unlinked_assignment
from apps.pdfassignments.models import PdfAssignment
from apps.projects.models import CodeProject
from apps.quizzes.models import Quiz
from apps.storage import default_store
from config.exceptions import ConflictError

logger = logging.getLogger(__name__)

KIND_EXPORT = "assessment_packages.export"
KIND_IMPORT = "assessment_packages.import"
ASSESSMENT_KIND_LABELS = {
    "exam": "Exam",
    "pdf_assignment": "Assignment",
    "quiz": "Quiz",
    "code_project": "Code project",
}


def package_error(exc: PackageError) -> exceptions.ValidationError:
    return exceptions.ValidationError({"file": str(exc)})


def exportable_assessments(course: Course) -> list[dict[str, Any]]:
    """Configured assessments in stable type/name order for pickers."""
    rows: list[dict[str, Any]] = []
    assignment_ids_with_profiles = (
        set(PdfAssignment.objects.filter(course=course).values_list("assignment_id", flat=True))
        | set(Quiz.objects.filter(course=course).values_list("assignment_id", flat=True))
        | set(CodeProject.objects.filter(course=course).values_list("assignment_id", flat=True))
    )
    exam_assignments = set(
        ExamTemplate.objects.filter(assignment__course=course).values_list(
            "assignment_id", flat=True
        )
    )
    outlined = set(
        Question.objects.filter(assignment__course=course).values_list("assignment_id", flat=True)
    )
    for assignment in Assignment.objects.filter(course=course).order_by("name", "id"):
        if assignment.id in assignment_ids_with_profiles:
            continue
        if assignment.id in exam_assignments or assignment.id in outlined:
            rows.append(
                {
                    "kind": "exam",
                    "id": assignment.id,
                    "assignment_id": assignment.id,
                    "name": assignment.name,
                    "points_possible": str(assignment.points_possible),
                }
            )
    for pdf in (
        PdfAssignment.objects.filter(course=course)
        .select_related("assignment")
        .order_by("assignment__name", "id")
    ):
        rows.append(
            {
                "kind": "pdf_assignment",
                "id": pdf.id,
                "assignment_id": pdf.assignment_id,
                "name": pdf.assignment.name,
                "points_possible": str(pdf.assignment.points_possible),
            }
        )
    for project in (
        CodeProject.objects.filter(course=course)
        .select_related("assignment")
        .order_by("assignment__name", "id")
    ):
        rows.append(
            {
                "kind": "code_project",
                "id": project.id,
                "assignment_id": project.assignment_id,
                "name": project.assignment.name,
                "points_possible": str(project.assignment.points_possible),
            }
        )
    for quiz in (
        Quiz.objects.filter(course=course)
        .select_related("assignment")
        .order_by("assignment__name", "id")
    ):
        rows.append(
            {
                "kind": "quiz",
                "id": quiz.id,
                "assignment_id": quiz.assignment_id,
                "name": quiz.assignment.name,
                "points_possible": str(quiz.assignment.points_possible),
            }
        )
    order = {"exam": 0, "pdf_assignment": 1, "code_project": 2, "quiz": 3}
    return sorted(rows, key=lambda row: (order[row["kind"]], row["name"].lower(), row["id"]))


def _resolve_export_source(course: Course, kind: str, object_id: int) -> tuple[Any, Assignment]:
    if kind == "exam":
        assignment = Assignment.objects.filter(course=course, pk=object_id).first()
        if assignment is None or (
            not ExamTemplate.objects.filter(assignment=assignment).exists()
            and not Question.objects.filter(assignment=assignment).exists()
        ):
            raise exceptions.ValidationError({"assessments": "Selected exam was not found."})
        if (
            hasattr(assignment, "pdf_assignment")
            or hasattr(assignment, "quiz")
            or hasattr(assignment, "code_project")
        ):
            raise exceptions.ValidationError({"assessments": "Selected exam was not found."})
        return assignment, assignment
    model, _related = {
        "pdf_assignment": (PdfAssignment, "assignment"),
        "quiz": (Quiz, "assignment"),
        "code_project": (CodeProject, "assignment"),
    }.get(kind, (None, None))
    if model is None:
        raise exceptions.ValidationError({"assessments": "Unsupported assessment type."})
    obj = (
        cast(Any, model)
        .objects.filter(course=course, pk=object_id)
        .select_related("assignment")
        .first()
    )
    if obj is None:
        raise exceptions.ValidationError({"assessments": "Selected assessment was not found."})
    return obj, obj.assignment


def _teaching_defaults(course: Course) -> dict[str, Any]:
    return {
        "rubric_default_scoring_mode": course.rubric_default_scoring_mode,
        "rubric_default_allow_negative": course.rubric_default_allow_negative,
        "rubric_default_allow_over_max": course.rubric_default_allow_over_max,
        "regrade_request_window_days": course.regrade_request_window_days,
        "regrade_request_window_unlimited": course.regrade_request_window_unlimited,
    }


def validate_teaching_defaults(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise PackageError("Teaching defaults are invalid.")
    mode = raw.get("rubric_default_scoring_mode")
    days = raw.get("regrade_request_window_days")
    if mode not in {"additive", "deductive", "manual"}:
        raise PackageError("Teaching defaults are invalid.")
    if not isinstance(days, int) or isinstance(days, bool) or days < 0 or days > 3650:
        raise PackageError("Teaching defaults are invalid.")
    return {
        "rubric_default_scoring_mode": mode,
        "rubric_default_allow_negative": bool(raw.get("rubric_default_allow_negative") or False),
        "rubric_default_allow_over_max": bool(raw.get("rubric_default_allow_over_max") or False),
        "regrade_request_window_days": days,
        "regrade_request_window_unlimited": bool(
            raw.get("regrade_request_window_unlimited") or False
        ),
    }


def _rewrite_and_collect_asset_meta(
    value: Any, assessment_key: str, metas: list[dict[str, Any]]
) -> None:
    """Fix exporter-generated asset paths and collect metadata in payload order."""
    if isinstance(value, dict):
        asset = value.get("asset")
        if isinstance(asset, dict) and isinstance(asset.get("id"), str):
            old_path = str(asset.get("path") or "")
            suffix = old_path.rsplit(asset["id"], 1)[-1]
            asset["path"] = f"assets/{assessment_key}/{asset['id']}{suffix}"
            if asset not in metas:
                metas.append(asset)
        for child in value.values():
            if child is not asset:
                _rewrite_and_collect_asset_meta(child, assessment_key, metas)
    elif isinstance(value, list):
        for child in value:
            _rewrite_and_collect_asset_meta(child, assessment_key, metas)


def build_package_bytes(
    *, course: Course, refs: list[dict[str, Any]], include_settings: bool
) -> bytes:
    """Serialize selected configured assessments into one portable package."""
    if not refs or len(refs) > 100:
        raise exceptions.ValidationError({"assessments": "Select between 1 and 100 assessments."})
    counter = 0

    def next_asset_id() -> str:
        nonlocal counter
        counter += 1
        return f"asset{counter}"

    manifest_assessments: list[dict[str, Any]] = []
    files: dict[str, bytes] = {}
    seen: set[tuple[str, int]] = set()
    for index, ref in enumerate(refs, start=1):
        kind = ref.get("kind")
        raw_id = ref.get("id")
        try:
            object_id = int(cast(Any, raw_id))
        except (TypeError, ValueError):
            raise exceptions.ValidationError(
                {"assessments": "Invalid assessment selection."}
            ) from None
        if (str(kind), object_id) in seen:
            raise exceptions.ValidationError(
                {"assessments": "The same assessment is selected more than once."}
            )
        seen.add((str(kind), object_id))
        source, assignment = _resolve_export_source(course, str(kind), object_id)
        exporter = EXPORTERS[str(kind)]
        exported, asset_files = exporter(
            source, include_settings=include_settings, next_asset_id=next_asset_id
        )
        files.update(asset_files)
        # Fail fast on importer-enforced structural caps and on the package
        # byte budget as soon as the running total crosses it, rather than
        # buffering an unbounded selection into worker memory first. Assets
        # are stored uncompressed, so input bytes bound the archive size.
        try:
            validate_export_roundtrip(str(kind), exported["payload"])
        except PackageError as exc:
            raise package_error(exc) from exc
        total_bytes = sum(len(data) for data in files.values())
        compressed_limit = int(getattr(settings, "ASSESSMENT_PACKAGE_MAX_BYTES", 150 * 1024 * 1024))
        if total_bytes > compressed_limit:
            raise exceptions.ValidationError(
                {
                    "assessments": (
                        "The selected assessments exceed the package size limit; "
                        "export fewer assessments at once."
                    )
                }
            )
        key = f"a{index}"
        asset_metas: list[dict[str, Any]] = []
        _rewrite_and_collect_asset_meta(exported["payload"], key, asset_metas)
        manifest_assessments.append(
            {
                "key": key,
                "kind": kind,
                "name": assignment.name,
                "points_possible": str(assignment.points_possible),
                "settings": exported["settings"],
                "payload": exported["payload"],
                "assets": asset_metas,
            }
        )
    try:
        return write_package(
            assessments=manifest_assessments,
            assets=files,
            includes_settings=include_settings,
            teaching_defaults=_teaching_defaults(course),
        )
    except PackageError as exc:
        raise package_error(exc) from exc


def create_export(
    *, course: Course, actor: User, refs: list[dict[str, Any]], include_settings: bool
) -> tuple[AssessmentPackageArtifact, Job, bool]:
    """Create the durable export artifact row plus its generation job."""
    # Validate selection synchronously so ordinary mistakes do not become
    # asynchronous job failures; workers re-resolve everything at execution.
    for ref in refs:
        raw_id = ref.get("id")
        try:
            object_id = int(cast(Any, raw_id))
        except (TypeError, ValueError):
            raise exceptions.ValidationError(
                {"assessments": "Invalid assessment selection."}
            ) from None
        _resolve_export_source(course, str(ref.get("kind")), object_id)
    artifact = AssessmentPackageArtifact.objects.create(
        course=course,
        owner=actor,
        kind=AssessmentPackageArtifact.Kind.EXPORT,
        include_settings=include_settings,
        summary={"assessments": refs},
        expires_at=timezone.now()
        + timedelta(hours=settings.ASSESSMENT_PACKAGE_EXPORT_RETENTION_HOURS),
    )
    job, created = create_job(
        kind=KIND_EXPORT,
        course=course,
        actor=actor,
        dedup_suffix=str(artifact.id),
        item_keys=[f"export:{artifact.id}"],
    )
    artifact.job = job
    artifact.save(update_fields=["job"])
    return artifact, job, created


def _handle_export_item(item: JobItem, job: Job) -> None:
    artifact_id = int(str(item.key).rsplit(":", 1)[-1])
    artifact = AssessmentPackageArtifact.objects.filter(pk=artifact_id, job=job).first()
    if artifact is None:
        raise ValueError("Export artifact is missing.")
    if artifact.object_key:
        return
    refs = artifact.summary.get("assessments") or []
    data = build_package_bytes(
        course=artifact.course,
        refs=refs,
        include_settings=bool(artifact.include_settings),
    )
    object_key = f"assessment-packages/exports/{artifact.course_id}/{artifact.id}.cornmark.zip"
    default_store.put(object_key, data)
    artifact.object_key = object_key
    artifact.filename = f"cornmark-assessments-{artifact.id}.cornmark.zip"
    artifact.size_bytes = len(data)
    artifact.sha256 = hashlib.sha256(data).hexdigest()
    artifact.save(update_fields=["object_key", "filename", "size_bytes", "sha256"])


def _summary_counts(kind: str, payload: dict[str, Any]) -> dict[str, int]:
    if kind in {"exam", "pdf_assignment"}:
        counts = {"questions": len((payload.get("outline") or {}).get("questions") or [])}
        if kind == "exam":
            versions = ((payload.get("template") or {}).get("versions")) or []
            counts["template_versions"] = len(versions)
        elif payload.get("template"):
            counts["template_versions"] = 1
        return counts
    if kind == "quiz":
        images = payload.get("images") or []
        return {"questions": len(payload.get("questions") or []), "images": len(images)}
    return {
        "tests": len(payload.get("tests") or []),
        "manual_criteria": len(payload.get("manual_criteria") or []),
    }


def inspection_summary(package: PortablePackage) -> dict[str, Any]:
    return {
        "includes_settings": package.includes_settings,
        "has_teaching_defaults": package.teaching_defaults is not None,
        "assessments": [
            {
                "key": assessment.key,
                "kind": assessment.kind,
                "kind_label": ASSESSMENT_KIND_LABELS[assessment.kind],
                "name": assessment.name,
                "points_possible": assessment.points_possible,
                "asset_count": len(assessment.asset_ids),
                "counts": _summary_counts(assessment.kind, assessment.payload),
            }
            for assessment in package.assessments
        ],
    }


def stage_import(
    *, course: Course, actor: User, filename: str, data: bytes
) -> AssessmentPackageArtifact:
    """Validate and privately stage an uploaded package for inspection."""
    try:
        package = read_package(data)
    except PackageError as exc:
        raise package_error(exc) from exc
    object_key = f"assessment-packages/imports/{course.id}/{uuid.uuid4().hex}.cornmark.zip"
    default_store.put(object_key, data)
    return AssessmentPackageArtifact.objects.create(
        course=course,
        owner=actor,
        kind=AssessmentPackageArtifact.Kind.IMPORT,
        object_key=object_key,
        filename=filename[:255],
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        summary=inspection_summary(package),
        expires_at=timezone.now()
        + timedelta(hours=settings.ASSESSMENT_PACKAGE_IMPORT_RETENTION_HOURS),
    )


def artifact_expired(artifact: AssessmentPackageArtifact) -> bool:
    return not artifact.object_key or timezone.now() >= artifact.expires_at


def _load_staged_package(artifact: AssessmentPackageArtifact) -> PortablePackage:
    if artifact_expired(artifact):
        raise PackageError("This staged import has expired; upload the package again.")
    try:
        data = default_store.open(artifact.object_key).read()
    except FileNotFoundError:
        raise PackageError(
            "This staged import is no longer available; upload the package again."
        ) from None
    package = read_package(data)
    if hashlib.sha256(data).hexdigest() != artifact.sha256:
        raise PackageError("Staged package checksum validation failed.")
    return package


def validate_target_clean(assignment: Assignment) -> None:
    """Target must be unused by every assessment/config workflow."""
    if (
        assignment.ingestion_mode in ("uploaded_scans", "student_uploads")
        or Question.objects.filter(assignment=assignment).exists()
        or hasattr(assignment, "exam_template")
        or hasattr(assignment, "pdf_assignment")
        or hasattr(assignment, "quiz")
        or hasattr(assignment, "code_project")
        or OutlinePublication.objects.filter(assignment=assignment).exists()
        or GradingResult.objects.filter(version__submission__assignment=assignment).exists()
    ):
        raise ConflictError("Target assignment is already configured or has grading work.")


def start_import(
    *,
    artifact: AssessmentPackageArtifact,
    actor: User,
    selections: list[dict[str, Any]],
    apply_teaching_defaults: bool,
) -> tuple[Job, bool]:
    """Plan and enqueue per-assessment imports.

    New CornMark-native assignments are created inside each item's atomic
    import transaction, so a failed assessment never leaves a half-created
    profile behind. Creating new assignments remains instructor-only, as
    with the existing local-assignment endpoint.
    """
    try:
        package = _load_staged_package(artifact)
    except PackageError as exc:
        raise package_error(exc) from exc
    package_by_key = {assessment.key: assessment for assessment in package.assessments}
    if not selections or len(selections) > len(package_by_key):
        raise exceptions.ValidationError({"selections": "Select at least one assessment."})
    if len({str(s.get("assessment_key")) for s in selections}) != len(selections):
        raise exceptions.ValidationError(
            {"selections": "The same assessment is selected more than once."}
        )
    membership = CourseMember.objects.filter(course=artifact.course, user=actor).first()
    if apply_teaching_defaults and (
        membership is None or membership.role != CourseMember.Role.INSTRUCTOR
    ):
        raise exceptions.PermissionDenied("Only instructors can apply course teaching defaults.")
    plan: dict[str, Any] = {}
    used_targets: set[int] = set()
    for selection in selections:
        key = str(selection.get("assessment_key") or "")
        assessment = package_by_key.get(key)
        if assessment is None:
            raise exceptions.ValidationError(
                {"selections": "A selected assessment is not in the package."}
            )
        create_new = bool(selection.get("create_new") or False)
        target_id = None
        if create_new:
            if membership is None or membership.role != CourseMember.Role.INSTRUCTOR:
                raise exceptions.PermissionDenied(
                    "Only instructors can create new CornMark assignments."
                )
            if (
                getattr(artifact.course, "lti_link", None) is None
                and artifact.course.lms_connection_id is not None
            ):
                raise exceptions.ValidationError(
                    {
                        "selections": (
                            "New CornMark assignments require an LTI-linked course "
                            "or a course with no LMS connection."
                        )
                    }
                )
        else:
            try:
                target_id = int(cast(Any, selection.get("target_assignment_id")))
            except (TypeError, ValueError):
                raise exceptions.ValidationError(
                    {"selections": "Choose a target assignment."}
                ) from None
            target = Assignment.objects.filter(course=artifact.course, pk=target_id).first()
            if target is None:
                raise exceptions.ValidationError(
                    {"selections": "Target assignment was not found in this course."}
                )
            if target_id in used_targets:
                raise exceptions.ValidationError(
                    {"selections": "Each assessment needs a different target assignment."}
                )
            validate_target_clean(target)
            used_targets.add(target_id)
        plan[key] = {
            "create_new": create_new,
            "target_assignment_id": target_id,
            "name": assessment.name,
            "points_possible": assessment.points_possible,
        }
    with transaction.atomic():
        results = []
        for selection in selections:
            key = str(selection.get("assessment_key"))
            assessment = package_by_key[key]
            target_id = plan[key]["target_assignment_id"]
            results.append(
                AssessmentPackageImportResult(
                    artifact=artifact,
                    assessment_key=key,
                    assessment_kind=assessment.kind,
                    assessment_name=assessment.name,
                    target_assignment_id=target_id,
                )
            )
        AssessmentPackageImportResult.objects.bulk_create(results)
        artifact.summary = {
            **artifact.summary,
            "plan": plan,
            "apply_teaching_defaults": bool(apply_teaching_defaults),
        }
        artifact.save(update_fields=["summary"])
        job, created = create_job(
            kind=KIND_IMPORT,
            course=artifact.course,
            actor=actor,
            dedup_suffix=str(artifact.id),
            item_keys=[str(selection.get("assessment_key")) for selection in selections],
        )
        artifact.job = job
        artifact.save(update_fields=["job"])
        for result, item in zip(
            AssessmentPackageImportResult.objects.filter(artifact=artifact).order_by("id"),
            job.items.order_by("position"),
            strict=True,
        ):
            result.job_item = item
            result.save(update_fields=["job_item"])
    return job, created


def _create_target_assignment(course: Course, name: str, points: str) -> Assignment:
    try:
        points_dec = Decimal(points)
    except Exception:
        raise PackageError("Assessment points are invalid.") from None
    return create_unlinked_assignment(course=course, name=name[:255], points_possible=points_dec)


def _apply_teaching_defaults(course: Course, raw: Any) -> None:
    defaults = validate_teaching_defaults(raw)
    for field, value in defaults.items():
        setattr(course, field, value)
    course.save(update_fields=list(defaults.keys()))


def _membership_role(user_id: int | None, course: Course) -> str | None:
    if user_id is None:
        return None
    membership = CourseMember.objects.filter(course=course, user_id=user_id).first()
    return membership.role if membership is not None else None


def _handle_import_item(item: JobItem, job: Job) -> None:
    artifact = AssessmentPackageArtifact.objects.filter(
        job=job, kind=AssessmentPackageArtifact.Kind.IMPORT
    ).first()
    if artifact is None:
        raise ValueError("Import artifact is missing.")
    result = AssessmentPackageImportResult.objects.filter(
        artifact=artifact, assessment_key=item.key
    ).first()
    if result is None:
        raise ValueError("Import result is missing.")
    if result.status == AssessmentPackageImportResult.Status.SUCCEEDED:
        return
    try:
        with transaction.atomic():
            package = _load_staged_package(artifact)
            assessment = next((a for a in package.assessments if a.key == item.key), None)
            if assessment is None:
                raise PackageError("Selected assessment is no longer present in the package.")
            plan = (artifact.summary.get("plan") or {}).get(item.key) or {}
            if (
                item.position == 0
                and artifact.summary.get("apply_teaching_defaults")
                and package.teaching_defaults is not None
            ):
                if (
                    _membership_role(job.requested_by_id, artifact.course)
                    != CourseMember.Role.INSTRUCTOR
                ):
                    raise exceptions.PermissionDenied(
                        "Only instructors can apply course teaching defaults."
                    )
                _apply_teaching_defaults(artifact.course, package.teaching_defaults)
            if plan.get("create_new"):
                if (
                    _membership_role(job.requested_by_id, artifact.course)
                    != CourseMember.Role.INSTRUCTOR
                ):
                    raise exceptions.PermissionDenied(
                        "Only instructors can create new CornMark assignments."
                    )
                target = _create_target_assignment(
                    artifact.course,
                    str(plan.get("name") or assessment.name),
                    str(plan.get("points_possible") or assessment.points_possible),
                )
                result.target_assignment = target
            else:
                target = Assignment.objects.select_for_update().get(
                    pk=int(cast(Any, plan.get("target_assignment_id"))), course=artifact.course
                )
            validate_target_clean(target)
            actor = job.requested_by
            imported = IMPORTERS[assessment.kind](
                assessment,
                course=artifact.course,
                assignment=target,
                actor=actor,
                include_settings=package.includes_settings,
                assets=package.assets,
            )
            result.created_object_id = target.id if assessment.kind == "exam" else imported.id
            result.status = AssessmentPackageImportResult.Status.SUCCEEDED
            result.error = ""
            result.save(
                update_fields=[
                    "target_assignment",
                    "created_object_id",
                    "status",
                    "error",
                    "updated_at",
                ]
            )
    except Exception as exc:
        error = sanitize_error(exc)
        AssessmentPackageImportResult.objects.filter(pk=result.pk).update(
            status=AssessmentPackageImportResult.Status.FAILED,
            error=error,
            updated_at=timezone.now(),
        )
        raise


def _mark_abandoned_imports(job: Job, keys: list[str] | Any, reason: str) -> None:
    AssessmentPackageImportResult.objects.filter(
        artifact__job=job,
        assessment_key__in=list(keys),
        status=AssessmentPackageImportResult.Status.PENDING,
    ).update(
        status=AssessmentPackageImportResult.Status.SKIPPED,
        error=f"Import was {reason} before this assessment ran.",
        updated_at=timezone.now(),
    )


register_job_kind(KIND_EXPORT, _handle_export_item, queue="heavy")
register_job_kind(
    KIND_IMPORT,
    _handle_import_item,
    queue="heavy",
    on_abandoned=_mark_abandoned_imports,
    member_roles=("instructor", "ta"),
)
