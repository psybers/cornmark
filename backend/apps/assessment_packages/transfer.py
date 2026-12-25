"""Assessment-type serializers for portable packages.

The export side captures only reusable authoring configuration. The
import side recreates unpublished drafts through the existing domain
creation services wherever possible, then copies child configuration
with portable question/image references remapped onto the new rows.
Student work, membership, submissions, attempts, grades, releases,
extensions, synchronization state, and history have no representation
here by design.
"""

import copy
import re
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, cast

from django.conf import settings as django_settings
from django.db import transaction
from django.utils.dateparse import parse_datetime

from apps.assignments.models import Question, RubricEntry
from apps.courses.models import Course
from apps.exams.models import ExamTemplate, TemplateRevision, TemplateVersion
from apps.exams.render import template_page_dimensions
from apps.exams.services import (
    _leaf_question_ids,
)
from apps.exams.services import (
    _store_pdf as store_exam_pdf,
)
from apps.exams.services import (
    _validate_regions as validate_exam_regions,
)
from apps.exams.services import (
    _validate_settings as validate_exam_template_settings,
)
from apps.lms.models import Assignment
from apps.lms.pdf import PdfValidationError, validate_pdf_bytes
from apps.pdfassignments.models import PdfTemplate, PdfTemplateRevision, SubmissionFormat
from apps.pdfassignments.services import create_pdf_assignment
from apps.pdfassignments.templates import (
    _store_pdf as store_pdf_template_pdf,
)
from apps.pdfassignments.templates import (
    _validate_regions as validate_pdf_template_regions,
)
from apps.pdfassignments.templates import (
    _validate_settings as validate_pdf_template_settings,
)
from apps.projects import languages
from apps.projects.models import ManualCriterion, ProjectTest
from apps.projects.services import _validate_test_fields, create_project
from apps.quizzes.images import upload_quiz_image
from apps.quizzes.models import QuizQuestion, QuizQuestionMatchItem, QuizQuestionOption
from apps.quizzes.services import _image_url, _validate_leaf_payload, create_quiz

from .package import PackageError, PortableAssessment, asset_manifest_entry

_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,62}$")
_MAX_TITLE = 200
_MAX_TEXT = 200_000
_MAX_NODES = 500
_MAX_OPTIONS = 100
_MAX_TESTS = 200


def _bad(message: str) -> PackageError:
    return PackageError(message)


def _key(value: Any, field: str = "key") -> str:
    if not isinstance(value, str) or not _KEY_RE.fullmatch(value):
        raise _bad(f"Invalid portable {field}.")
    return value


def _text(value: Any, field: str, *, max_len: int = _MAX_TEXT, blank: bool = True) -> str:
    if not isinstance(value, str) or len(value) > max_len or (not blank and not value.strip()):
        raise _bad(f"Invalid {field}.")
    return value


def _bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise _bad(f"Invalid {field}.")
    return value


def _int(
    value: Any, field: str, *, minimum: int = 0, maximum: int = 1_000_000, null: bool = False
) -> int | None:
    if value is None and null:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum or value > maximum:
        raise _bad(f"Invalid {field}.")
    return value


def _decimal(
    value: Any, field: str, *, null: bool = False, positive: bool = False
) -> Decimal | None:
    if value is None and null:
        return None
    if not isinstance(value, str):
        raise _bad(f"Invalid {field}.")
    try:
        number = Decimal(value)
    except (InvalidOperation, ValueError):
        raise _bad(f"Invalid {field}.") from None
    if (
        not number.is_finite()
        or not isinstance(number.as_tuple().exponent, int)
        or -cast(int, number.as_tuple().exponent) > 2
        or number < 0
        or (positive and number <= 0)
    ):
        raise _bad(f"Invalid {field}.")
    return number


def _signed_decimal(value: Any, field: str, *, null: bool = False) -> Decimal | None:
    """Bounded two-decimal value that may legitimately be negative.

    Rubric penalties and manual base scores are signed unlike question
    maxima and project/test points. Publication-time cross-field rules
    still apply later; portable import must at least preserve the valid
    signed draft values produced by the normal editors.
    """
    if value is None and null:
        return None
    if not isinstance(value, str):
        raise _bad(f"Invalid {field}.")
    try:
        number = Decimal(value)
    except (InvalidOperation, ValueError):
        raise _bad(f"Invalid {field}.") from None
    if (
        not number.is_finite()
        or not isinstance(number.as_tuple().exponent, int)
        or -cast(int, number.as_tuple().exponent) > 2
        or abs(number) > Decimal("1000000")
    ):
        raise _bad(f"Invalid {field}.")
    return number


def _dt(value: Any, field: str) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _bad(f"Invalid {field}.")
    parsed = parse_datetime(value)
    if parsed is None:
        raise _bad(f"Invalid {field}.")
    return parsed


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _duration_seconds(value: timedelta | None) -> int | None:
    if value is None:
        return None
    return int(value.total_seconds())


def _duration(value: Any) -> timedelta | None:
    if value is None:
        return None
    seconds = _int(value, "cooldown", minimum=1, maximum=31_536_000)
    assert seconds is not None
    return timedelta(seconds=seconds)


def _json_copy(
    value: Any, field: str, *, allowed_type: type | tuple[type, ...] | None = None
) -> Any:
    copied = copy.deepcopy(value)
    if allowed_type is not None and not isinstance(copied, allowed_type):
        raise _bad(f"Invalid {field}.")
    return copied


# ---------------------------------------------------------------------------
# Shared outline/rubric transfer


def export_outline(assignment: Assignment) -> dict[str, Any]:
    questions = list(
        Question.objects.filter(assignment=assignment)
        .select_related("parent")
        .prefetch_related("rubric_entries")
        .order_by("position", "id")
    )
    key_by_id = {question.id: f"q{index}" for index, question in enumerate(questions, start=1)}
    nodes: list[dict[str, Any]] = []
    for question in questions:
        entries = sorted(
            question.rubric_entries.all(), key=lambda entry: (entry.position, entry.id)
        )
        entry_keys = {entry.id: f"r{index}" for index, entry in enumerate(entries, start=1)}
        nodes.append(
            {
                "key": key_by_id[question.id],
                "parent_key": key_by_id.get(question.parent_id)
                if question.parent_id is not None
                else None,
                "title": question.title,
                "points": str(question.points) if question.points is not None else None,
                "scoring_mode": question.scoring_mode,
                "manual_base": str(question.manual_base)
                if question.manual_base is not None
                else None,
                "allow_negative": question.allow_negative,
                "allow_over_max": question.allow_over_max,
                "position": question.position,
                "rubric": [
                    {
                        "key": entry_keys[entry.id],
                        "parent_key": entry_keys.get(entry.parent_id)
                        if entry.parent_id is not None
                        else None,
                        "kind": entry.kind,
                        "title": entry.title,
                        "description": entry.description,
                        "points": str(entry.points) if entry.points is not None else None,
                        "position": entry.position,
                    }
                    for entry in entries
                ],
            }
        )
    return {"questions": nodes}


def _validate_outline(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, dict) or not isinstance(raw.get("questions"), list):
        raise _bad("Outline payload is invalid.")
    nodes = raw["questions"]
    if len(nodes) > _MAX_NODES:
        raise _bad("Outline contains too many questions.")
    keys: set[str] = set()
    normalized: list[dict[str, Any]] = []
    for raw_node in nodes:
        if not isinstance(raw_node, dict):
            raise _bad("Outline question entries must be objects.")
        key = _key(raw_node.get("key"), "question key")
        if key in keys:
            raise _bad("Outline contains duplicate question keys.")
        keys.add(key)
        mode = raw_node.get("scoring_mode")
        if mode not in {"additive", "deductive", "manual"}:
            raise _bad("Outline scoring mode is invalid.")
        rubric = raw_node.get("rubric") or []
        if not isinstance(rubric, list) or len(rubric) > _MAX_OPTIONS:
            raise _bad("Outline rubric is invalid.")
        entries: list[dict[str, Any]] = []
        entry_keys: set[str] = set()
        for raw_entry in rubric:
            if not isinstance(raw_entry, dict):
                raise _bad("Rubric entries must be objects.")
            entry_key = _key(raw_entry.get("key"), "rubric key")
            if entry_key in entry_keys:
                raise _bad("Rubric contains duplicate keys.")
            entry_keys.add(entry_key)
            if raw_entry.get("kind") not in {"item", "group"}:
                raise _bad("Rubric entry kind is invalid.")
            entries.append(
                {
                    "key": entry_key,
                    "parent_key": raw_entry.get("parent_key"),
                    "kind": raw_entry.get("kind"),
                    "title": _text(
                        raw_entry.get("title"), "rubric title", max_len=_MAX_TITLE, blank=False
                    ),
                    "description": _text(raw_entry.get("description") or "", "rubric description"),
                    "points": _signed_decimal(raw_entry.get("points"), "rubric points", null=True),
                    "position": _int(raw_entry.get("position"), "rubric position", maximum=10000)
                    or 0,
                }
            )
        normalized.append(
            {
                "key": key,
                "parent_key": raw_node.get("parent_key"),
                "title": _text(
                    raw_node.get("title"), "question title", max_len=_MAX_TITLE, blank=False
                ),
                "points": _decimal(raw_node.get("points"), "question points", null=True),
                "scoring_mode": mode,
                "manual_base": _signed_decimal(
                    raw_node.get("manual_base"), "manual base", null=True
                ),
                "allow_negative": _bool(raw_node.get("allow_negative"), "allow_negative"),
                "allow_over_max": _bool(raw_node.get("allow_over_max"), "allow_over_max"),
                "position": _int(raw_node.get("position"), "question position", maximum=10000) or 0,
                "rubric": entries,
            }
        )
    for node in normalized:
        parent = node["parent_key"]
        if parent is not None and (parent not in keys or parent == node["key"]):
            raise _bad("Outline parent reference is invalid.")
    # Reject cycles by ensuring repeated parent walks reach a root.
    parents = {node["key"]: node["parent_key"] for node in normalized}
    for key in keys:
        seen = {key}
        parent = parents[key]
        while parent is not None:
            if parent in seen:
                raise _bad("Outline contains a cycle.")
            seen.add(parent)
            parent = parents[parent]
    sibling_positions: set[tuple[str | None, int]] = set()
    for node in normalized:
        marker = (cast(str | None, node["parent_key"]), cast(int, node["position"]))
        if marker in sibling_positions:
            raise _bad("Outline positions are invalid.")
        sibling_positions.add(marker)

    # Preserve the normal outline/rubric invariants for hand-edited packages:
    # only leaves have points or rubric configuration, groups are one level
    # deep and never scored, item signs match the scoring mode, and manual
    # bases obey the leaf's bounds overrides. The draft may still be
    # publish-incomplete (for example a null manual base); publication remains
    # the later authoritative completeness check.
    parent_keys = {node["parent_key"] for node in normalized if node["parent_key"] is not None}
    for node in normalized:
        key = cast(str, node["key"])
        is_leaf = key not in parent_keys
        rubric = cast(list[dict[str, Any]], node["rubric"])
        if not is_leaf and node["points"] is not None:
            raise _bad("Outline parent questions cannot carry points.")
        if not is_leaf and rubric:
            raise _bad("Outline parent questions cannot carry rubric entries.")
        mode = cast(str, node["scoring_mode"])
        if mode == "manual" and rubric:
            raise _bad("Manual-scored questions cannot carry rubric entries.")
        manual_base = cast(Decimal | None, node["manual_base"])
        leaf_max = cast(Decimal | None, node["points"])
        if mode == "manual" and manual_base is not None:
            if manual_base < 0 and not node["allow_negative"]:
                raise _bad("Manual base cannot be negative unless negative scores are allowed.")
            if leaf_max is not None and manual_base > leaf_max and not node["allow_over_max"]:
                raise _bad("Manual base exceeds the leaf maximum.")
        entry_keys = {cast(str, entry["key"]) for entry in rubric}
        rubric_positions: set[tuple[str | None, int]] = set()
        for entry in rubric:
            parent_key = entry["parent_key"]
            if parent_key is not None:
                parent_key = _key(parent_key, "rubric parent key")
                if parent_key not in entry_keys:
                    raise _bad("Rubric parent reference is invalid.")
                entry["parent_key"] = parent_key
            marker = (cast(str | None, entry["parent_key"]), cast(int, entry["position"]))
            if marker in rubric_positions:
                raise _bad("Rubric positions are invalid.")
            rubric_positions.add(marker)
            if entry["kind"] == "group":
                if entry["parent_key"] is not None or entry["points"] is not None:
                    raise _bad("Rubric groups cannot be nested or carry points.")
            elif entry["points"] is None:
                raise _bad("Rubric items require points.")
        entry_by_key = {cast(str, entry["key"]): entry for entry in rubric}
        for entry in rubric:
            parent_key = entry["parent_key"]
            if parent_key is not None and entry_by_key[parent_key]["kind"] != "group":
                raise _bad("Only rubric groups can contain items.")
            if entry["kind"] != "item":
                continue
            points = cast(Decimal, entry["points"])
            if mode == "additive" and points < 0:
                raise _bad("Additive rubric items cannot be negative.")
            if mode == "deductive" and points > 0:
                raise _bad("Deductive rubric items cannot be positive.")
    return normalized


@transaction.atomic
def import_outline(raw: Any, target_assignment: Assignment) -> dict[str, int]:
    """Create the draft outline; return portable question key → new id."""
    nodes = _validate_outline(raw)
    created: dict[str, int] = {}
    objects: dict[str, Question] = {}
    remaining = {node["key"]: node for node in nodes}
    while remaining:
        ready = [
            key
            for key, node in remaining.items()
            if node["parent_key"] is None or node["parent_key"] in objects
        ]
        if not ready:
            raise _bad("Outline contains a cycle.")
        for key in ready:
            node = remaining.pop(key)
            parent = objects.get(node["parent_key"])
            question = Question.objects.create(
                assignment=target_assignment,
                parent=parent,
                title=node["title"],
                points=node["points"],
                scoring_mode=node["scoring_mode"],
                manual_base=node["manual_base"],
                allow_negative=node["allow_negative"],
                allow_over_max=node["allow_over_max"],
                rubric_defaults_inherited=False,
                position=node["position"],
            )
            objects[key] = question
            created[key] = question.id
    for node in nodes:
        question = objects[node["key"]]
        entries = node["rubric"]
        entry_objects: dict[str, RubricEntry] = {}
        remaining_entries = {entry["key"]: entry for entry in entries}
        while remaining_entries:
            ready = [
                key
                for key, entry in remaining_entries.items()
                if entry["parent_key"] is None or entry["parent_key"] in entry_objects
            ]
            if not ready:
                raise _bad("Rubric contains a cycle or invalid parent reference.")
            for key in ready:
                entry = remaining_entries.pop(key)
                parent_key = entry["parent_key"]
                if parent_key is not None and parent_key not in entry_objects:
                    raise _bad("Rubric parent reference is invalid.")
                entry_objects[key] = RubricEntry.objects.create(
                    question=question,
                    parent=entry_objects.get(parent_key),
                    kind=entry["kind"],
                    title=entry["title"],
                    description=entry["description"],
                    points=entry["points"],
                    position=entry["position"],
                )
    return created


def leaf_keys_in_order(raw_outline: Any) -> list[str]:
    nodes = _validate_outline(raw_outline)
    parent_keys = {node["parent_key"] for node in nodes if node["parent_key"] is not None}
    return [
        node["key"]
        for node in sorted(nodes, key=lambda n: (n["position"], n["key"]))
        if node["key"] not in parent_keys
    ]


# ---------------------------------------------------------------------------
# Portable settings/profile documents


def _common_policy_settings(obj: Any) -> dict[str, Any]:
    return {
        "open_at": _iso(obj.open_at),
        "due_at": _iso(obj.due_at),
        "regrade_request_window_days": obj.regrade_request_window_days,
        "regrade_request_window_unlimited": obj.regrade_request_window_unlimited,
        "allow_late_submissions": obj.allow_late_submissions,
        "late_cutoff_at": _iso(obj.late_cutoff_at),
        "late_penalty": copy.deepcopy(obj.late_penalty or {}),
    }


def _profile_kwargs(settings_obj: dict[str, Any], *, include_settings: bool) -> dict[str, Any]:
    """Decode policy fields, defaulting to ordinary inheritance when omitted."""
    if not include_settings:
        return {
            "open_at": None,
            "due_at": None,
            "allow_late_submissions": False,
            "late_cutoff_at": None,
            "late_penalty": None,
            "regrade_request_window_days": None,
            "regrade_request_window_unlimited": False,
        }
    if not isinstance(settings_obj, dict):
        raise _bad("Assessment settings are invalid.")
    return {
        "open_at": _dt(settings_obj.get("open_at"), "open_at"),
        "due_at": _dt(settings_obj.get("due_at"), "due_at"),
        "allow_late_submissions": bool(settings_obj.get("allow_late_submissions") or False),
        "late_cutoff_at": _dt(settings_obj.get("late_cutoff_at"), "late_cutoff_at"),
        "late_penalty": _json_copy(
            settings_obj.get("late_penalty") or {}, "late_penalty", allowed_type=dict
        ),
        "regrade_request_window_days": _int(
            settings_obj.get("regrade_request_window_days"),
            "regrade window",
            maximum=3650,
            null=True,
        ),
        "regrade_request_window_unlimited": bool(
            settings_obj.get("regrade_request_window_unlimited") or False
        ),
    }


def _group_kwargs(settings_obj: dict[str, Any], *, include_settings: bool) -> dict[str, Any]:
    if not include_settings:
        return {"group_submissions": False, "group_max_size": None}
    return {
        "group_submissions": bool(settings_obj.get("group_submissions") or False),
        "group_max_size": _int(
            settings_obj.get("group_max_size"), "group max size", minimum=2, maximum=1000, null=True
        ),
    }


# ---------------------------------------------------------------------------
# Exam


def validate_export_roundtrip(kind: str, payload: dict[str, Any]) -> None:
    """Reject exported content exceeding importer-enforced structural caps.

    Importers bound hostile packages with count/size caps (outline nodes,
    rubric entries, template versions, quiz images, project tests). Real
    course content is almost always far smaller, but without this preflight
    an extreme source assessment would export successfully and then fail to
    import — producing a package CornMark itself refuses. Validation reuses
    the importer's own outline/quiz validators so the two sides cannot drift.
    """
    if kind in {"exam", "pdf_assignment"}:
        _validate_outline(payload.get("outline"))
    if kind == "exam":
        template = payload.get("template") or {}
        if len(template.get("versions") or []) > 100:
            raise _bad(
                "This exam has too many template versions to export; "
                "the portable format supports at most 100."
            )
    elif kind == "quiz":
        _validate_quiz_questions(payload.get("questions"))
        if len(payload.get("images") or []) > 100:
            raise _bad(
                "This quiz has too many images to export; "
                "the portable format supports at most 100 per quiz."
            )
    elif kind == "code_project":
        tests = payload.get("tests") or []
        criteria = payload.get("manual_criteria") or []
        if len(tests) > _MAX_TESTS or len(criteria) > _MAX_TESTS:
            raise _bad("This project has too many tests or criteria to export.")


def export_exam(
    assignment: Assignment, *, include_settings: bool, next_asset_id: Any
) -> tuple[dict[str, Any], dict[str, bytes]]:
    template = getattr(assignment, "exam_template", None)
    versions: list[dict[str, Any]] = []
    files: dict[str, bytes] = {}
    questions = list(Question.objects.filter(assignment=assignment).order_by("position", "id"))
    key_by_id = {question.id: f"q{index}" for index, question in enumerate(questions, start=1)}
    if template is not None:
        for version in template.versions.select_related("current_revision").order_by(
            "position", "id"
        ):
            revision_doc: dict[str, Any] | None = None
            revision = version.current_revision
            if revision is not None:
                asset_id = next_asset_id()
                from apps.storage import default_store

                data = default_store.open(revision.object_key).read()
                meta = asset_manifest_entry(
                    asset_id=asset_id,
                    assessment_key="",
                    filename=f"{assignment.name}-version-{version.label}.pdf",
                    content_type="application/pdf",
                    data=data,
                    extension="pdf",
                )
                files[asset_id] = data
                regions = []
                for region in revision.regions or []:
                    copied = copy.deepcopy(region)
                    if copied.get("kind") == "question":
                        copied["question_key"] = key_by_id.get(copied.pop("question_id", None))
                    regions.append(copied)
                revision_doc = {
                    "asset_id": asset_id,
                    "asset": meta,
                    "page_count": revision.page_count,
                    "page_dimensions": copy.deepcopy(revision.page_dimensions),
                    "regions": regions,
                    "settings": copy.deepcopy(revision.settings or {}),
                    "processing_version": revision.processing_version,
                }
            versions.append(
                {
                    "key": f"v{len(versions) + 1}",
                    "label": version.label,
                    "position": version.position,
                    "marker_texts": list(version.marker_texts or []),
                    "applicable_question_keys": [
                        key_by_id[qid]
                        for qid in (version.applicable_questions or [])
                        if qid in key_by_id
                    ],
                    "revision": revision_doc,
                    "is_current": template.current_revision_id == version.current_revision_id,
                }
            )
    payload = {
        "outline": export_outline(assignment),
        "template": {"versions": versions} if template is not None else None,
    }
    settings_obj = (
        {
            "regrade_request_window_days": assignment.regrade_request_window_days,
            "regrade_request_window_unlimited": assignment.regrade_request_window_unlimited,
        }
        if include_settings
        else {}
    )
    return {"payload": payload, "settings": settings_obj}, files


@transaction.atomic
def import_exam(
    assessment: PortableAssessment,
    *,
    course: Course,
    assignment: Assignment,
    actor: Any,
    include_settings: bool,
    assets: dict[str, Any],
) -> dict[str, Any]:
    from apps.exams.services import require_roster_synced

    require_roster_synced(course)
    payload = assessment.payload
    id_map = import_outline(payload.get("outline"), assignment)
    if include_settings:
        assignment.regrade_request_window_days = _int(
            assessment.settings.get("regrade_request_window_days"),
            "regrade window",
            maximum=3650,
            null=True,
        )
        assignment.regrade_request_window_unlimited = bool(
            assessment.settings.get("regrade_request_window_unlimited") or False
        )
        assignment.save(
            update_fields=["regrade_request_window_days", "regrade_request_window_unlimited"]
        )
    raw_template = payload.get("template")
    if raw_template in (None, {}):
        return {"template_copied": False}
    if (
        not isinstance(raw_template, dict)
        or not isinstance(raw_template.get("versions"), list)
        or len(raw_template["versions"]) > 100
    ):
        raise _bad("Exam template payload is invalid.")
    leaf_ids = set(_leaf_question_ids(assignment))
    template = ExamTemplate.objects.create(assignment=assignment, created_by=actor)
    current_revision = None
    current_is_set = False
    for raw_version in raw_template["versions"]:
        if not isinstance(raw_version, dict):
            raise _bad("Exam template versions must be objects.")
        label = _text(raw_version.get("label"), "version label", max_len=100, blank=False).strip()
        marker_texts = raw_version.get("marker_texts") or []
        if (
            not isinstance(marker_texts, list)
            or len(marker_texts) > 20
            or any(not isinstance(v, str) or len(v) > 200 for v in marker_texts)
        ):
            raise _bad("Exam version marker texts are invalid.")
        applicable_keys = raw_version.get("applicable_question_keys") or []
        if not isinstance(applicable_keys, list):
            raise _bad("Exam applicable questions are invalid.")
        reverse = {key: new_id for key, new_id in id_map.items()}
        applicable = []
        for raw_key in applicable_keys:
            key = _key(raw_key, "question key")
            if key not in reverse or reverse[key] not in leaf_ids:
                raise _bad("Exam applicable question reference is invalid.")
            if reverse[key] not in applicable:
                applicable.append(reverse[key])
        version = TemplateVersion.objects.create(
            template=template,
            label=label,
            position=_int(raw_version.get("position"), "version position", maximum=1000) or 0,
            marker_texts=marker_texts,
            applicable_questions=applicable,
            created_by=actor,
        )
        raw_revision = raw_version.get("revision")
        if raw_revision is not None:
            if not isinstance(raw_revision, dict):
                raise _bad("Exam template revision is invalid.")
            asset_id = _key(raw_revision.get("asset_id"), "asset id")
            asset = assets.get(asset_id)
            if asset is None or asset.content_type != "application/pdf":
                raise _bad("Exam template PDF asset is missing.")
            try:
                actual_pages = validate_pdf_bytes(asset.data)
            except PdfValidationError as exc:
                raise _bad(str(exc)) from None
            page_count = _int(raw_revision.get("page_count"), "page count", minimum=1, maximum=1000)
            if page_count != actual_pages:
                raise _bad("Exam template page count does not match the PDF.")
            try:
                dimensions = template_page_dimensions(asset.data)
            except Exception:
                raise _bad("Exam template PDF could not be rendered for page geometry.") from None
            if dimensions != raw_revision.get("page_dimensions"):
                raise _bad("Exam template page geometry does not match the PDF.")
            regions_in = copy.deepcopy(raw_revision.get("regions") or [])
            if not isinstance(regions_in, list):
                raise _bad("Exam template regions are invalid.")
            for region in regions_in:
                if isinstance(region, dict) and region.get("kind") == "question":
                    key = region.pop("question_key", None)
                    portable_key = _key(key, "question key")
                    region["question_id"] = id_map.get(portable_key)
            regions = validate_exam_regions(regions_in, page_count, assignment)
            object_key, digest = store_exam_pdf(course.id, assignment.id, asset.data)
            if digest != asset.sha256:
                raise _bad("Exam template checksum validation failed.")
            revision = TemplateRevision.objects.create(
                template=template,
                version=version,
                revision=1,
                object_key=object_key,
                sha256=digest,
                page_count=page_count,
                page_dimensions=dimensions,
                regions=regions,
                settings=validate_exam_template_settings(raw_revision.get("settings") or {}),
                processing_version=_text(
                    raw_revision.get("processing_version") or "p03-02",
                    "processing version",
                    max_len=64,
                ),
                created_by=actor,
            )
            version.current_revision = revision
            version.save(update_fields=["current_revision", "updated_at"])
            if raw_version.get("is_current") is True and not current_is_set:
                current_revision = revision
                current_is_set = True
    if current_revision is None:
        current_revision = (
            TemplateRevision.objects.filter(template=template)
            .order_by("version__position", "id")
            .first()
        )
    template.current_revision = current_revision
    template.save(update_fields=["current_revision", "updated_at"])
    Assignment.objects.filter(pk=assignment.pk).update(ingestion_mode="uploaded_scans")
    return {"template_copied": True}


# ---------------------------------------------------------------------------
# PDF assignments


def export_pdf_assignment(
    pdf: Any, *, include_settings: bool, next_asset_id: Any
) -> tuple[dict[str, Any], dict[str, bytes]]:
    files: dict[str, bytes] = {}
    template_doc = None
    if pdf.submission_format == SubmissionFormat.FIXED:
        template = getattr(pdf, "template", None)
        revision = template.current_revision if template is not None else None
        if revision is not None:
            asset_id = next_asset_id()
            from apps.storage import default_store

            data = default_store.open(revision.object_key).read()
            meta = asset_manifest_entry(
                asset_id=asset_id,
                assessment_key="",
                filename=f"{pdf.assignment.name}-template.pdf",
                content_type="application/pdf",
                data=data,
                extension="pdf",
            )
            files[asset_id] = data
            questions = list(
                Question.objects.filter(assignment=pdf.assignment).order_by("position", "id")
            )
            key_by_id = {
                question.id: f"q{index}" for index, question in enumerate(questions, start=1)
            }
            regions = []
            for region in revision.regions or []:
                copied = copy.deepcopy(region)
                copied["question_key"] = key_by_id.get(copied.pop("question_id", None))
                regions.append(copied)
            template_doc = {
                "asset_id": asset_id,
                "asset": meta,
                "page_count": revision.page_count,
                "page_dimensions": copy.deepcopy(revision.page_dimensions),
                "regions": regions,
                "settings": copy.deepcopy(revision.settings or {}),
                "processing_version": revision.processing_version,
            }
    payload = {
        "description": pdf.description,
        "submission_format": pdf.submission_format,
        "outline": export_outline(pdf.assignment),
        "template": template_doc,
    }
    settings_obj = _common_policy_settings(pdf) if include_settings else {}
    if include_settings:
        settings_obj.update(
            {"group_submissions": pdf.group_submissions, "group_max_size": pdf.group_max_size}
        )
    return {"payload": payload, "settings": settings_obj}, files


@transaction.atomic
def import_pdf_assignment(
    assessment: PortableAssessment,
    *,
    course: Course,
    assignment: Assignment,
    actor: Any,
    include_settings: bool,
    assets: dict[str, Any],
) -> Any:
    payload = assessment.payload
    submission_format = payload.get("submission_format")
    if submission_format not in SubmissionFormat.values:
        raise _bad("PDF assignment submission format is invalid.")
    kwargs = _profile_kwargs(assessment.settings, include_settings=include_settings)
    kwargs.update(_group_kwargs(assessment.settings, include_settings=include_settings))
    pdf = create_pdf_assignment(
        course=course,
        assignment=assignment,
        description=_text(payload.get("description") or "", "description"),
        submission_format=submission_format,
        **kwargs,
    )
    id_map = import_outline(payload.get("outline"), assignment)
    raw_template = payload.get("template")
    if raw_template is None:
        return pdf
    if submission_format != SubmissionFormat.FIXED or not isinstance(raw_template, dict):
        raise _bad("PDF assignment template payload is invalid.")
    asset_id = _key(raw_template.get("asset_id"), "asset id")
    asset = assets.get(asset_id)
    if asset is None or asset.content_type != "application/pdf":
        raise _bad("PDF template asset is missing.")
    try:
        actual_pages = validate_pdf_bytes(asset.data)
    except PdfValidationError as exc:
        raise _bad(str(exc)) from None
    page_count = _int(raw_template.get("page_count"), "page count", minimum=1, maximum=1000)
    if page_count != actual_pages:
        raise _bad("PDF template page count does not match the PDF.")
    try:
        dimensions = template_page_dimensions(asset.data)
    except Exception:
        raise _bad("PDF template could not be rendered for page geometry.") from None
    if dimensions != raw_template.get("page_dimensions"):
        raise _bad("PDF template geometry does not match the PDF.")
    regions_in = copy.deepcopy(raw_template.get("regions") or [])
    if not isinstance(regions_in, list):
        raise _bad("PDF template regions are invalid.")
    for region in regions_in:
        if isinstance(region, dict):
            key = _key(region.pop("question_key", None), "question key")
            region["question_id"] = id_map.get(key)
    leaf_regions = validate_pdf_template_regions(regions_in, page_count, assignment)
    template = PdfTemplate.objects.create(pdf=pdf, created_by=actor)
    object_key, digest = store_pdf_template_pdf(course.id, assignment.id, asset.data)
    revision = PdfTemplateRevision.objects.create(
        template=template,
        revision=1,
        object_key=object_key,
        sha256=digest,
        page_count=page_count,
        page_dimensions=dimensions,
        regions=leaf_regions,
        settings=validate_pdf_template_settings(raw_template.get("settings") or {}),
        processing_version=_text(
            raw_template.get("processing_version") or "m9-p30", "processing version", max_len=64
        ),
        created_by=actor,
    )
    template.current_revision = revision
    template.save(update_fields=["current_revision", "updated_at"])
    return pdf


# ---------------------------------------------------------------------------
# Quizzes


def export_quiz(
    quiz: Any, *, include_settings: bool, next_asset_id: Any
) -> tuple[dict[str, Any], dict[str, bytes]]:
    files: dict[str, bytes] = {}
    image_docs = []
    replacements: dict[str, str] = {}
    from apps.storage import default_store

    for image in quiz.images.all().order_by("id"):
        asset_id = next_asset_id()
        data = default_store.open(image.object_key).read()
        ext = {
            "image/png": "png",
            "image/jpeg": "jpg",
            "image/gif": "gif",
            "image/webp": "webp",
        }.get(image.content_type, "img")
        meta = asset_manifest_entry(
            asset_id=asset_id,
            assessment_key="",
            filename=image.filename or f"quiz-image.{ext}",
            content_type=image.content_type,
            data=data,
            extension=ext,
        )
        files[asset_id] = data
        image_docs.append({"asset_id": asset_id, "asset": meta})
        replacements[f"cornmark-quiz-image:{image.id}"] = f"cornmark-asset://{asset_id}"

    def portable_markdown(text: str) -> str:
        out = text or ""
        for image in quiz.images.all():
            out = out.replace(
                _image_url(quiz.course_id, quiz.id, image.id), f"cornmark-quiz-image:{image.id}"
            )
        for token, replacement in replacements.items():
            out = out.replace(token, replacement)
        return out

    questions: list[dict[str, Any]] = []
    for question in quiz.questions.prefetch_related("options", "match_items").order_by(
        "position", "id"
    ):
        questions.append(
            {
                "key": f"q{len(questions) + 1}",
                "parent_key": None,
                "position": question.position,
                "title": question.title,
                "body": portable_markdown(question.body),
                "question_type": question.question_type,
                "selection_mode": question.selection_mode,
                "randomize_options": question.randomize_options,
                "points": str(question.points) if question.points is not None else None,
                "expected": copy.deepcopy(question.expected),
                "allowed_file_types": copy.deepcopy(question.allowed_file_types),
                "options": [
                    {
                        "position": option.position,
                        "text": option.text,
                        "is_correct": option.is_correct,
                    }
                    for option in question.options.all()
                ],
                "match_items": [
                    {"position": item.position, "left": item.left, "right": item.right}
                    for item in question.match_items.all()
                ],
                "_source_parent_id": question.parent_id,
                "_source_id": question.id,
            }
        )
    source_keys = {q["_source_id"]: q["key"] for q in questions}
    for question in questions:
        question["parent_key"] = source_keys.get(question.pop("_source_parent_id"))
        question.pop("_source_id")
    payload = {
        "description": portable_markdown(quiz.description),
        "time_limit_minutes": quiz.time_limit_minutes,
        "paginate_by_group": quiz.paginate_by_group,
        "shuffle_questions": quiz.shuffle_questions,
        "questions": questions,
        "images": image_docs,
    }
    return {
        "payload": payload,
        "settings": _common_policy_settings(quiz) if include_settings else {},
    }, files


def _validate_quiz_questions(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or len(raw) > _MAX_NODES:
        raise _bad("Quiz question payload is invalid.")
    keys: set[str] = set()
    out: list[dict[str, Any]] = []
    valid_types = set(QuizQuestion.Type.values)
    for raw_question in raw:
        if not isinstance(raw_question, dict):
            raise _bad("Quiz questions must be objects.")
        key = _key(raw_question.get("key"), "question key")
        if key in keys:
            raise _bad("Quiz contains duplicate question keys.")
        keys.add(key)
        question_type = raw_question.get("question_type")
        if question_type is not None and question_type not in valid_types:
            raise _bad("Quiz question type is invalid.")
        selection_mode = raw_question.get("selection_mode")
        if selection_mode is not None and selection_mode not in {"single", "multi"}:
            raise _bad("Quiz selection mode is invalid.")
        options = raw_question.get("options") or []
        match_items = raw_question.get("match_items") or []
        if (
            not isinstance(options, list)
            or len(options) > _MAX_OPTIONS
            or not isinstance(match_items, list)
            or len(match_items) > _MAX_OPTIONS
        ):
            raise _bad("Quiz options or matches are invalid.")
        if any(not isinstance(o, dict) for o in options) or any(
            not isinstance(m, dict) for m in match_items
        ):
            raise _bad("Quiz options or matches are invalid.")
        if question_type is None:
            if (
                raw_question.get("points") is not None
                or raw_question.get("expected") is not None
                or raw_question.get("selection_mode") is not None
                or raw_question.get("randomize_options")
                or options
                or match_items
                or raw_question.get("allowed_file_types") is not None
            ):
                raise _bad("Grouping quiz questions cannot carry leaf fields.")
            clean_leaf = {
                "points": None,
                "selection_mode": None,
                "randomize_options": False,
                "expected": None,
                "options": None,
                "match_items": None,
                "allowed_file_types": None,
            }
        else:
            # Reuse the authoritative quiz cross-field validator rather
            # than trusting a hand-edited package merely because its ZIP
            # checksums match. Exported drafts are already valid under
            # these rules; publication totals remain a later separate rule.
            clean_leaf = _validate_leaf_payload(
                question_type=question_type,
                selection_mode=selection_mode,
                randomize_options=raw_question.get("randomize_options"),
                points=raw_question.get("points"),
                expected=raw_question.get("expected"),
                options=options,
                match_items=match_items,
                allowed_file_types=raw_question.get("allowed_file_types"),
            )
        out.append(
            {
                "key": key,
                "parent_key": raw_question.get("parent_key"),
                "position": _int(raw_question.get("position"), "question position", maximum=10000)
                or 0,
                "title": _text(
                    raw_question.get("title"), "question title", max_len=_MAX_TITLE, blank=False
                ),
                "body": _text(raw_question.get("body") or "", "question body"),
                "question_type": question_type,
                "selection_mode": clean_leaf["selection_mode"],
                "randomize_options": clean_leaf["randomize_options"],
                "points": clean_leaf["points"],
                "expected": copy.deepcopy(clean_leaf["expected"]),
                "allowed_file_types": copy.deepcopy(clean_leaf["allowed_file_types"]),
                "options": copy.deepcopy(clean_leaf["options"]) or [],
                "match_items": copy.deepcopy(clean_leaf["match_items"]) or [],
            }
        )
    for node in out:
        parent = node["parent_key"]
        if parent is not None:
            parent = _key(parent, "question parent key")
            if parent not in keys or parent == node["key"]:
                raise _bad("Quiz parent reference is invalid.")
            node["parent_key"] = parent
    parents = {node["key"]: node["parent_key"] for node in out}
    by_key = {node["key"]: node for node in out}
    for key in keys:
        seen = {key}
        parent = parents[key]
        while parent is not None:
            if parent in seen:
                raise _bad("Quiz question tree contains a cycle.")
            seen.add(parent)
            parent = parents[parent]
    for node in out:
        parent_key = node["parent_key"]
        if parent_key is not None and by_key[parent_key]["question_type"] is not None:
            raise _bad("Only grouping quiz questions can have sub-questions.")
    sibling_positions: set[tuple[str | None, int]] = set()
    for node in out:
        marker = (cast(str | None, node["parent_key"]), cast(int, node["position"]))
        if marker in sibling_positions:
            raise _bad("Quiz question positions are invalid.")
        sibling_positions.add(marker)
    return out


@transaction.atomic
def import_quiz(
    assessment: PortableAssessment,
    *,
    course: Course,
    assignment: Assignment,
    actor: Any,
    include_settings: bool,
    assets: dict[str, Any],
) -> Any:
    payload = assessment.payload
    nodes = _validate_quiz_questions(payload.get("questions"))
    kwargs = _profile_kwargs(assessment.settings, include_settings=include_settings)
    quiz = create_quiz(
        course=course,
        assignment=assignment,
        description="",
        time_limit_minutes=_int(
            payload.get("time_limit_minutes"), "time limit", minimum=1, maximum=10080, null=True
        ),
        paginate_by_group=bool(payload.get("paginate_by_group") or False),
        shuffle_questions=bool(payload.get("shuffle_questions") or False),
        **kwargs,
    )
    # Upload all images first so Markdown can be rewritten onto the new
    # authorized serving URLs before question rows are created.
    raw_images = payload.get("images") or []
    if not isinstance(raw_images, list) or len(raw_images) > 100:
        raise _bad("Quiz image payload is invalid.")
    image_url_by_asset: dict[str, str] = {}
    for raw_image in raw_images:
        if not isinstance(raw_image, dict):
            raise _bad("Quiz image entries must be objects.")
        asset_id = _key(raw_image.get("asset_id"), "asset id")
        asset = assets.get(asset_id)
        if asset is None:
            raise _bad("Quiz image asset is missing.")
        image = upload_quiz_image(
            quiz=quiz,
            data=asset.data,
            filename=asset.filename,
            content_type=asset.content_type,
            user=actor,
        )
        if image.sha256 != asset.sha256 or image.size_bytes != len(asset.data):
            raise _bad("Quiz image checksum validation failed.")
        image_url_by_asset[asset_id] = _image_url(course.id, quiz.id, image.id)

    def rewrite(text: str) -> str:
        out = text or ""
        for asset_id, url in image_url_by_asset.items():
            out = out.replace(f"cornmark-asset://{asset_id}", url)
        if "cornmark-asset://" in out:
            raise _bad("Quiz content references an unknown image asset.")
        return out

    quiz.description = rewrite(_text(payload.get("description") or "", "description"))
    quiz.save(update_fields=["description", "updated_at"])
    objects: dict[str, QuizQuestion] = {}
    remaining = {node["key"]: node for node in nodes}
    while remaining:
        ready = [
            key
            for key, node in remaining.items()
            if node["parent_key"] is None or node["parent_key"] in objects
        ]
        if not ready:
            raise _bad("Quiz question tree contains a cycle.")
        for key in ready:
            node = remaining.pop(key)
            objects[key] = QuizQuestion.objects.create(
                quiz=quiz,
                parent=objects.get(node["parent_key"]),
                position=node["position"],
                title=node["title"],
                body=rewrite(node["body"]),
                question_type=node["question_type"],
                selection_mode=node["selection_mode"],
                randomize_options=node["randomize_options"],
                points=node["points"],
                expected=node["expected"],
                allowed_file_types=node["allowed_file_types"],
            )
    for node in nodes:
        question = objects[node["key"]]
        for option in node["options"]:
            QuizQuestionOption.objects.create(question=question, **option)
        for item in node["match_items"]:
            QuizQuestionMatchItem.objects.create(question=question, **item)
    return quiz


# ---------------------------------------------------------------------------
# Code projects


def export_project(
    project: Any, *, include_settings: bool, next_asset_id: Any
) -> tuple[dict[str, Any], dict[str, bytes]]:
    payload = {
        "language": project.language,
        "required_packages": copy.deepcopy(project.required_packages),
        "allow_student_dependencies": project.allow_student_dependencies,
        "description": project.description,
        "tests": [
            {
                "name": test.name,
                "kind": test.kind,
                "points": str(test.points),
                "visibility": test.visibility,
                "timeout_seconds": test.timeout_seconds,
                "source": test.source,
                "cases": copy.deepcopy(test.cases),
                "target_function": test.target_function,
                "revealed_fields": copy.deepcopy(test.revealed_fields),
                "position": test.position,
            }
            for test in project.tests.all().order_by("position", "id")
        ],
        "manual_criteria": [
            {
                "name": criterion.name,
                "max_points": str(criterion.max_points),
                "position": criterion.position,
            }
            for criterion in project.manual_criteria.all().order_by("position", "id")
        ],
    }
    settings_obj = _common_policy_settings(project) if include_settings else {}
    if include_settings:
        settings_obj.update(
            {
                "attempt_limit": project.attempt_limit,
                "cooldown_seconds": _duration_seconds(project.cooldown),
                "group_submissions": project.group_submissions,
                "group_max_size": project.group_max_size,
            }
        )
    return {"payload": payload, "settings": settings_obj}, {}


@transaction.atomic
def import_project(
    assessment: PortableAssessment,
    *,
    course: Course,
    assignment: Assignment,
    actor: Any,
    include_settings: bool,
    assets: dict[str, Any],
) -> Any:
    payload = assessment.payload
    kwargs = _profile_kwargs(assessment.settings, include_settings=include_settings)
    kwargs.update(_group_kwargs(assessment.settings, include_settings=include_settings))
    if include_settings:
        kwargs["attempt_limit"] = _int(
            assessment.settings.get("attempt_limit"),
            "attempt limit",
            minimum=1,
            maximum=1000,
            null=True,
        )
        kwargs["cooldown"] = _duration(assessment.settings.get("cooldown_seconds"))
    else:
        kwargs.update({"attempt_limit": None, "cooldown": None})
    project = create_project(
        course=course,
        assignment=assignment,
        language=_text(payload.get("language"), "language", max_len=32, blank=False),
        required_packages=copy.deepcopy(payload.get("required_packages") or []),
        allow_student_dependencies=bool(payload.get("allow_student_dependencies") or False),
        description=_text(payload.get("description") or "", "description"),
        **kwargs,
    )
    tests = payload.get("tests") or []
    criteria = payload.get("manual_criteria") or []
    if (
        not isinstance(tests, list)
        or len(tests) > _MAX_TESTS
        or not isinstance(criteria, list)
        or len(criteria) > _MAX_TESTS
    ):
        raise _bad("Project tests or criteria are invalid.")
    if (
        len(tests) > django_settings.CODE_PROJECT_MAX_TESTS
        or len(criteria) > django_settings.CODE_PROJECT_MAX_CRITERIA
    ):
        raise _bad("Project tests or criteria exceed the configured limits.")
    valid_kinds = set(ProjectTest.Kind.values)
    valid_visibility = set(ProjectTest.Visibility.values)
    lang = languages.get_language(project.language)
    for raw_test in tests:
        if not isinstance(raw_test, dict):
            raise _bad("Project tests must be objects.")
        kind = raw_test.get("kind")
        visibility = raw_test.get("visibility")
        if kind not in valid_kinds or visibility not in valid_visibility:
            raise _bad("Project test kind or visibility is invalid.")
        # The authoritative project validator owns case schemas, timeout
        # bounds, source/target-function rules, and reveal vocabularies.
        clean_points, clean_cases, clean_revealed = _validate_test_fields(
            lang=lang,
            name=_text(raw_test.get("name"), "test name", max_len=200, blank=False),
            kind=kind,
            points=raw_test.get("points"),
            visibility=visibility,
            timeout_seconds=_int(
                raw_test.get("timeout_seconds"), "timeout", minimum=1, maximum=3600
            )
            or 60,
            source=_text(raw_test.get("source") or "", "test source", max_len=200_000),
            cases=copy.deepcopy(raw_test.get("cases") or []),
            target_function=_text(
                raw_test.get("target_function") or "", "target function", max_len=200
            ),
            revealed_fields=copy.deepcopy(raw_test.get("revealed_fields") or []),
        )
        ProjectTest.objects.create(
            project=project,
            name=_text(raw_test.get("name"), "test name", max_len=200, blank=False).strip(),
            kind=kind,
            points=clean_points,
            visibility=visibility,
            timeout_seconds=_int(
                raw_test.get("timeout_seconds"), "timeout", minimum=1, maximum=3600
            )
            or 60,
            source=_text(raw_test.get("source") or "", "test source", max_len=200_000),
            cases=clean_cases,
            target_function=_text(
                raw_test.get("target_function") or "", "target function", max_len=200
            ).strip(),
            revealed_fields=clean_revealed,
            position=_int(raw_test.get("position"), "test position", maximum=10000) or 0,
        )
    for raw_criterion in criteria:
        if not isinstance(raw_criterion, dict):
            raise _bad("Manual criteria must be objects.")
        ManualCriterion.objects.create(
            project=project,
            name=_text(raw_criterion.get("name"), "criterion name", max_len=200, blank=False),
            max_points=_decimal(
                raw_criterion.get("max_points"), "criterion max points", positive=True
            )
            or Decimal("1"),
            position=_int(raw_criterion.get("position"), "criterion position", maximum=10000) or 0,
        )
    return project


EXPORTERS = {
    "exam": export_exam,
    "pdf_assignment": export_pdf_assignment,
    "quiz": export_quiz,
    "code_project": export_project,
}

IMPORTERS = {
    "exam": import_exam,
    "pdf_assignment": import_pdf_assignment,
    "quiz": import_quiz,
    "code_project": import_project,
}
