"""Runner execution contract — request validation and response shape.

The application submits one ``POST /v1/runs`` request per execution
("evaluate" runs the published test set; "prepare" only builds the
package environment and returns frozen resolved versions). The contract
is deliberately small and typed:

- ``archive_b64`` — base64 ZIP of the submission's source files;
- ``requirements`` — merged instructor+student dependency manifest text
  (already policy-validated app-side; re-validated here by the language
  runtime);
- ``tests`` — the published test snapshot reduced to execution fields
  (expected outputs/matchers are needed *here* for evaluation but are
  stripped again before anything enters the sandbox);
- ``entrypoint`` — optional CLI entrypoint override.

``language`` selects the registered :mod:`cornmark_runner.languages`
runtime (``python`` today); ``runtime_version`` is that language's
runtime pin (e.g. ``"3.13"``). Language-specific validation — runtime
version shape, entrypoint rules — is delegated to the runtime.

Everything crossing this boundary is JSON with explicit size bounds.
Record IDs (``request_id``, test ``id``) are opaque correlation strings;
no credentials, documents, or secrets ever appear in the contract.
"""

import base64
import binascii
import json
import re
from dataclasses import dataclass, field
from typing import Any

from cornmark_runner import languages
from cornmark_runner.languages.base import LanguageError, LanguageRuntime

MAX_REQUEST_BYTES = 24 * 1024 * 1024
MAX_REQUIREMENTS_CHARS = 256 * 1024
MAX_TESTS = 250
MAX_TEST_SOURCE_CHARS = 512 * 1024
MAX_TESTS_JSON_BYTES = 4 * 1024 * 1024
MAX_CASES_PER_TEST = 200
MAX_REQUEST_ID_LENGTH = 128
MAX_ENTRYPOINT_LENGTH = 512
MIN_TIMEOUT_SECONDS = 1
MAX_TIMEOUT_SECONDS = 3600

_REQUEST_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_LANGUAGE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
# Docker image references the app may name for a prebuilt environment
# (ADR 0044): repository/path segments plus tag, no scheme or digest.
_ENVIRONMENT_IMAGE = re.compile(r"^[a-z0-9][a-z0-9._/-]{0,127}:[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$")
_KINDS = ("evaluate", "prepare")
_TEST_KINDS = ("unit_test", "cli", "function")


def is_request_id(value: str) -> bool:
    """True when ``value`` is safe to use as a ``request_id``.

    The pattern alone would accept ``"."``/``".."`` (dot-only names are
    id-safe characters but are path-navigation specials), so those are
    rejected explicitly — debug records are keyed by request id on the
    filesystem.
    """
    return _REQUEST_ID.fullmatch(value) is not None and value not in {".", ".."}


class ContractError(ValueError):
    """The request violated the runner contract."""

    def __init__(self, message: str, *, status: int = 400, code: str = "invalid_request") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


@dataclass(frozen=True)
class TestSpec:
    """One test's execution payload (full fidelity, incl. expectations)."""

    id: str
    kind: str
    name: str = ""
    source: str = ""
    cases: list[dict[str, Any]] = field(default_factory=list)
    target_function: str = ""
    timeout_seconds: int = 60


@dataclass(frozen=True)
class RunRequest:
    request_id: str
    kind: str
    language: str
    runtime_version: str
    archive: bytes
    requirements: str
    tests: list[TestSpec]
    entrypoint: str | None
    # Optional prebuilt environment image (ADR 0044): when set, the exec
    # stage runs on it and ``requirements`` carries ONLY student-added
    # packages — the image already contains the project's mandated set.
    environment_image: str | None = None


@dataclass(frozen=True)
class EnvironmentRequest:
    """``POST /v1/environments`` payload: build/cache one env image."""

    request_id: str
    language: str
    runtime_version: str
    requirements: str


def _fail(message: str) -> None:
    raise ContractError(message)


def _require_str(payload: dict[str, Any], key: str, *, required: bool = True) -> Any:
    if key not in payload:
        if required:
            _fail(f"missing required field '{key}'.")
        return None
    value = payload[key]
    if not isinstance(value, str):
        _fail(f"field '{key}' must be a string.")
    return value


def _language_runtime(payload: dict[str, Any]) -> tuple[LanguageRuntime, str]:
    """Resolve the ``language``/``runtime_version`` pair to a runtime.

    Returns ``(runtime, runtime_version)``; raises ``ContractError`` for
    malformed or unregistered languages and runtime versions the
    language rejects.
    """
    language = _require_str(payload, "language")
    if not _LANGUAGE.match(language):
        _fail("language must be a lowercase identifier.")
    try:
        runtime = languages.get_language(language)
    except KeyError:
        _fail(f"unsupported language {language!r}.")
    runtime_version = _require_str(payload, "runtime_version")
    try:
        runtime_version = runtime.validate_runtime_version(runtime_version)
    except LanguageError as exc:
        _fail(str(exc))
    return runtime, runtime_version


def _parse_test(raw: Any, index: int) -> TestSpec:
    where = f"tests[{index}]"
    if not isinstance(raw, dict):
        _fail(f"{where} must be an object.")
    allowed = {
        "id",
        "kind",
        "name",
        "source",
        "cases",
        "target_function",
        "timeout_seconds",
    }
    unknown = set(raw.keys()) - allowed
    if unknown:
        _fail(f"{where} has unknown fields {sorted(unknown)}.")
    test_id = raw.get("id")
    if not isinstance(test_id, str) or not _REQUEST_ID.match(test_id):
        _fail(f"{where}.id must be an id-safe string.")
    kind = raw.get("kind")
    if kind not in _TEST_KINDS:
        _fail(f"{where}.kind must be one of {sorted(_TEST_KINDS)}.")
    name = raw.get("name", "")
    if not isinstance(name, str) or len(name) > 200:
        _fail(f"{where}.name must be a string of at most 200 chars.")
    source = raw.get("source", "")
    if not isinstance(source, str) or len(source) > MAX_TEST_SOURCE_CHARS:
        _fail(f"{where}.source must be a string of at most {MAX_TEST_SOURCE_CHARS} chars.")
    target = raw.get("target_function", "")
    if not isinstance(target, str) or len(target) > 200:
        _fail(f"{where}.target_function must be a string of at most 200 chars.")
    cases = raw.get("cases", [])
    if not isinstance(cases, list) or len(cases) > MAX_CASES_PER_TEST:
        _fail(f"{where}.cases must be a list of at most {MAX_CASES_PER_TEST} items.")
    try:
        cases_size = len(json.dumps(cases).encode("utf-8"))
    except (TypeError, ValueError):
        _fail(f"{where}.cases must be JSON-serializable.")
    if cases_size > MAX_TESTS_JSON_BYTES:
        _fail(f"{where}.cases payload is too large.")
    timeout = raw.get("timeout_seconds", 60)
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, int)
        or not MIN_TIMEOUT_SECONDS <= timeout <= MAX_TIMEOUT_SECONDS
    ):
        _fail(f"{where}.timeout_seconds must be an integer in bounds.")
    if kind == "unit_test" and not source.strip():
        _fail(f"{where}: unit_test requires 'source'.")
    if kind == "function" and not target.strip():
        _fail(f"{where}: function tests require 'target_function'.")
    if kind in ("cli", "function") and not cases:
        _fail(f"{where}: {kind} tests require at least one case.")
    if kind == "unit_test" and cases:
        _fail(f"{where}: unit_test does not take 'cases'.")
    return TestSpec(
        id=test_id,
        kind=kind,
        name=name,
        source=source,
        cases=cases,
        target_function=target,
        timeout_seconds=timeout,
    )


def parse_request(body: bytes | dict[str, Any], *, max_archive_bytes: int) -> RunRequest:
    """Parse and validate a run request body.

    ``max_archive_bytes`` is the *decoded* archive cap supplied by
    configuration; the base64 envelope is checked before decoding.
    """
    if isinstance(body, (bytes, bytearray)):
        if len(body) > MAX_REQUEST_BYTES:
            raise ContractError("request body is too large.", status=413, code="too_large")
        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            _fail("request body is not valid JSON.")
    else:
        payload = body
    if not isinstance(payload, dict):
        _fail("request body must be a JSON object.")
    allowed = {
        "request_id",
        "kind",
        "language",
        "runtime_version",
        "archive_b64",
        "requirements",
        "entrypoint",
        "tests",
        "environment_image",
    }
    unknown = set(payload.keys()) - allowed
    if unknown:
        _fail(f"unknown fields {sorted(unknown)}.")

    request_id = _require_str(payload, "request_id")
    if not is_request_id(request_id):
        _fail("request_id must be an id-safe string.")
    kind = _require_str(payload, "kind")
    if kind not in _KINDS:
        _fail(f"kind must be one of {list(_KINDS)}.")
    runtime, runtime_version = _language_runtime(payload)
    archive_b64 = _require_str(payload, "archive_b64")
    # ~4/3 expansion; check the encoded length first so an oversize
    # payload is rejected before allocating the decoded bytes.
    if len(archive_b64) > (max_archive_bytes * 4 // 3) + 8:
        raise ContractError("archive exceeds the size limit.", status=413, code="too_large")
    try:
        archive = base64.b64decode(archive_b64, validate=True)
    except (binascii.Error, ValueError):
        _fail("archive_b64 is not valid base64.")
    if len(archive) > max_archive_bytes:
        raise ContractError("archive exceeds the size limit.", status=413, code="too_large")
    requirements = _require_str(payload, "requirements", required=False) or ""
    if len(requirements) > MAX_REQUIREMENTS_CHARS:
        _fail("requirements payload is too large.")
    entrypoint_raw = _require_str(payload, "entrypoint", required=False)
    entrypoint: str | None = None
    if entrypoint_raw:
        if len(entrypoint_raw) > MAX_ENTRYPOINT_LENGTH:
            _fail("entrypoint is too long.")
        try:
            entrypoint = runtime.validate_entrypoint(entrypoint_raw)
        except LanguageError as exc:
            _fail(str(exc))
    tests_raw = payload.get("tests", [])
    if kind == "evaluate":
        if not isinstance(tests_raw, list) or not tests_raw:
            _fail("evaluate requests require a non-empty 'tests' list.")
        if len(tests_raw) > MAX_TESTS:
            _fail(f"too many tests (maximum {MAX_TESTS}).")
        tests = [_parse_test(t, i) for i, t in enumerate(tests_raw)]
    else:
        if tests_raw:
            _fail("prepare requests must not include 'tests'.")
        tests = []
    environment_image: str | None = None
    env_raw = _require_str(payload, "environment_image", required=False)
    if env_raw:
        env_image = env_raw.strip()
        if not _ENVIRONMENT_IMAGE.match(env_image):
            _fail("environment_image must be a valid image:tag reference.")
        environment_image = env_image
    return RunRequest(
        request_id=request_id,
        kind=kind,
        language=runtime.name,
        runtime_version=runtime_version,
        archive=archive,
        requirements=requirements,
        tests=tests,
        entrypoint=entrypoint,
        environment_image=environment_image,
    )


def parse_environment_request(body: bytes | dict[str, Any]) -> EnvironmentRequest:
    """Parse and validate a ``POST /v1/environments`` body (ADR 0044)."""
    if isinstance(body, (bytes, bytearray)):
        if len(body) > MAX_REQUEST_BYTES:
            raise ContractError("request body is too large.", status=413, code="too_large")
        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            _fail("request body is not valid JSON.")
    else:
        payload = body
    if not isinstance(payload, dict):
        _fail("request body must be a JSON object.")
    allowed = {"request_id", "language", "runtime_version", "requirements"}
    unknown = set(payload.keys()) - allowed
    if unknown:
        _fail(f"unknown fields {sorted(unknown)}.")
    request_id = _require_str(payload, "request_id")
    if not is_request_id(request_id):
        _fail("request_id must be an id-safe string.")
    runtime, runtime_version = _language_runtime(payload)
    requirements = _require_str(payload, "requirements", required=False) or ""
    if len(requirements) > MAX_REQUIREMENTS_CHARS:
        _fail("requirements payload is too large.")
    return EnvironmentRequest(
        request_id=request_id,
        language=runtime.name,
        runtime_version=runtime_version,
        requirements=requirements,
    )


def error_response(request_id: str, code: str, message: str) -> dict[str, Any]:
    return {
        "request_id": request_id,
        "status": "error",
        "error": {"code": code, "message": message},
        "resolved_requirements": None,
        "tests": [],
    }
