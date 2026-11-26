"""Payload builders translating published project snapshots into runner
contract requests (P16-01).

Phase 16's durable-execution layer (#144) owns attempt persistence and
job plumbing; this module is the pure translation between the immutable
``ProjectVersion.snapshot`` (P15) and the runner contract so that layer
stays thin. Everything produced here is re-validated by the runner —
these helpers only shape the data.
"""

from typing import Any


def tests_payload_from_snapshot(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """Reduce snapshot ``tests`` entries to runner contract test specs.

    Keeps the fields the sandbox needs to execute (kind, source, cases,
    target_function, timeout) plus the expectation fields the service
    evaluates (cases carry expected outputs/matchers verbatim — they are
    stripped again before anything enters the sandbox). Drops
    staff-only metadata (points, visibility, I/O flags, position).
    """
    tests: list[dict[str, Any]] = []
    for entry in snapshot.get("tests") or []:
        if not isinstance(entry, dict):
            continue
        spec: dict[str, Any] = {
            "id": str(entry.get("id")),
            "kind": entry.get("kind"),
            "name": str(entry.get("name") or ""),
            "timeout_seconds": int(entry.get("timeout_seconds") or 60),
        }
        if entry.get("kind") == "unit_test":
            spec["source"] = str(entry.get("source") or "")
        elif entry.get("kind") in ("cli", "function"):
            spec["cases"] = entry.get("cases") or []
        if entry.get("kind") == "function":
            spec["target_function"] = str(entry.get("target_function") or "")
        tests.append(spec)
    return tests


def merge_requirements(
    instructor_required: list[str] | None, student_requirements: str | None
) -> str:
    """Combine mandatory instructor packages with a student's additions.

    Instructor requirements are mandatory and always present; student
    requirements may only *add* to them. Exact pin/duplicate handling is
    left to pip's resolver — incompatible additions surface as an
    explicit ``dependency_resolution`` failure, per PLAN.md.
    """
    lines: list[str] = []
    for item in instructor_required or []:
        if isinstance(item, str) and item.strip():
            lines.append(item.strip())
    if student_requirements:
        for line in student_requirements.splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                lines.append(stripped)
    return "\n".join(lines) + ("\n" if lines else "")


def build_run_request(
    *,
    request_id: str,
    kind: str,
    language: str,
    runtime_version: str,
    archive_b64: str,
    requirements_text: str,
    snapshot: dict[str, Any] | None = None,
    entrypoint: str | None = None,
    environment_image: str | None = None,
) -> dict[str, Any]:
    """Assemble a complete ``POST /v1/runs`` payload."""
    payload: dict[str, Any] = {
        "request_id": request_id,
        "kind": kind,
        "language": language,
        "runtime_version": runtime_version,
        "archive_b64": archive_b64,
        "requirements": requirements_text,
    }
    if entrypoint:
        payload["entrypoint"] = entrypoint
    if environment_image:
        payload["environment_image"] = environment_image
    if kind == "evaluate":
        if snapshot is None:
            raise ValueError("evaluate requests require the published snapshot")
        payload["tests"] = tests_payload_from_snapshot(snapshot)
    return payload
