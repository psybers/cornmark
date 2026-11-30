"""Structured ``ProjectTest.cases`` validation (P15-02, PLAN.md §3).

Defines and enforces the authoring-side schema for ``cli`` and
``function`` test cases. The stored form is deliberately small and
typed so Phase 16's sandboxed runner can consume it without re-parsing
author intent:

- **CLI cases** run the student's program with argv/stdin and compare
  literal expected stdout/stderr plus an exit code::

      {"name": "optional label",
       "args": ["--flag", "value"],        # argv strings, may be empty
       "stdin": "input text",               # optional, default ""
       "expected_stdout": "exact text",     # required
       "expected_stderr": "",               # optional, default ""
       "expected_exit_code": 0}             # optional, default 0

- **Function cases** call ``target_function`` with typed literal
  arguments and check either an exact literal result or a matcher
  expression, optionally plus exact expected stdout/stderr captured
  from the call::

      {"name": "optional label",
       "arguments": [<literal>, ...],       # required, may be empty
       "expected": {"literal": "<python literal source>"}
                | {"matcher": "<safe python expression>"},
       "expected_stdout": "exact text",     # optional stream assertions
       "expected_stderr": ""}               # optional, default ""

Literal values accept bare JSON values or ``{"literal": "<source>"}``
where ``<source>`` is a Python literal expression (``ast.literal_eval``
— never ``pickle``/``eval``). Everything is normalized to the canonical
``{"literal": "<repr source>"}`` form so tuples, bytes, sets, and
non-string dict keys survive the JSON round-trip; the runner
re-evaluates with ``ast.literal_eval`` inside the student sandbox.
Matcher expressions are parsed with ``ast`` and whitelisted: only the
bound result (``$result``), an approved builtin/function set, the
``re``/``math``/``json`` modules (attribute-restricted), literals,
arithmetic/boolean/comparison operators, subscripting, and conditionals
are allowed — no imports, comprehensions, lambdas, or dunder access.
"""

import ast
import json
import math
from typing import Any, NoReturn

from django.conf import settings
from rest_framework import exceptions

from apps.projects.models import ProjectTest
from cornmark_runner import matchers as _matchers
from cornmark_runner import prologterm

MAX_CASE_NAME_LENGTH = 200
MAX_CLI_STREAM_LENGTH = 65536
MAX_LITERAL_SOURCE_LENGTH = 2000
MAX_MATCHER_LENGTH = 2000
MAX_MATCHER_NODES = 300
MAX_CASE_ARGS = 100
MAX_LITERAL_DEPTH = 25
MAX_LITERAL_ITEMS = 1000


def _fail(message: str) -> NoReturn:
    raise exceptions.ValidationError({"cases": message})


def _check_finite(value: Any, where: str) -> None:
    """Reject NaN/Infinity anywhere in the payload.

    Python's ``json`` parser accepts the non-standard ``NaN``/``Infinity``
    literals and DRF's ``JSONField`` passes them through as floats, but
    PostgreSQL ``jsonb`` rejects them — so they must be stopped here
    before they reach the database.
    """
    if isinstance(value, float) and not math.isfinite(value):
        _fail(f"{where}: non-finite numbers (NaN/Infinity) are not allowed.")
    elif isinstance(value, dict):
        for key, item in value.items():
            _check_finite(key, where)
            _check_finite(item, where)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _check_finite(item, where)


def _literal_depth_and_size(value: Any) -> tuple[int, int]:
    """(max depth, total leaf count) for bounding literal payloads."""
    if isinstance(value, dict):
        children = list(value.values())
    elif isinstance(value, (list, tuple, set, frozenset)):
        children = list(value)
    else:
        return 1, 1
    depth, size = 1, 0
    for child in children:
        d, s = _literal_depth_and_size(child)
        depth = max(depth, d + 1)
        size += s
    return depth, size + 1


def _check_literal_bounds(value: Any, where: str) -> None:
    depth, size = _literal_depth_and_size(value)
    if depth > MAX_LITERAL_DEPTH or size > MAX_LITERAL_ITEMS:
        _fail(f"{where}: literal is too large or deeply nested.")


def _normalize_literal(value: Any, where: str) -> str:
    """Return canonical ``{"literal": <repr source>}`` payload.

    Accepts a bare JSON value or ``{"literal": "<python literal source>"}``.
    ``ast.literal_eval`` handles the source form; the result must consist
    only of literal-safe types with finite numbers, and is stored as its
    ``repr`` so the runner can ``literal_eval`` it back losslessly.
    """
    if isinstance(value, dict) and set(value.keys()) == {"literal"}:
        source = value["literal"]
        if not isinstance(source, str) or not source.strip():
            _fail(f"{where}: 'literal' must be a non-empty Python literal expression.")
        if len(source) > MAX_LITERAL_SOURCE_LENGTH:
            _fail(f"{where}: literal source is too long.")
        try:
            evaluated = ast.literal_eval(source)
        except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError) as exc:
            raise exceptions.ValidationError(
                {"cases": f"{where}: invalid Python literal: {exc}"}
            ) from None
        _check_literal_value(evaluated, where)
        canonical = repr(evaluated)
    else:
        _check_finite(value, where)
        _check_literal_bounds(value, where)
        # Round-trip the JSON value through its Python repr so tuples,
        # bytes, sets, and non-string dict keys keep their type. JSON
        # objects can only carry string keys; literal_eval sources cover
        # the rest.
        try:
            json.dumps(value, allow_nan=False)
        except (TypeError, ValueError) as exc:
            _fail(f"{where}: value must be JSON-serializable: {exc}")
        canonical = repr(_json_to_python(value))
    # repr() of a literal-safe value is itself literal-evaluable.
    if len(canonical) > MAX_LITERAL_SOURCE_LENGTH * 4:
        _fail(f"{where}: literal is too large.")
    return canonical


def _json_to_python(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_to_python(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_to_python(v) for v in value]
    return value


def _check_literal_value(value: Any, where: str) -> None:
    """Ensure an ``ast.literal_eval`` result is storable as a literal."""
    _check_literal_bounds(value, where)
    _check_finite(value, where)
    allowed = (str, bytes, int, float, complex, bool, type(None), list, tuple, dict, set)
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, (str, bytes, int, float, bool, type(None), tuple)):
                _fail(f"{where}: dict keys must be literal-safe types.")
            _check_literal_value(key, where)
            _check_literal_value(item, where)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            _check_literal_value(item, where)
    elif not isinstance(value, allowed):
        _fail(f"{where}: unsupported literal type {type(value).__name__}.")
    # Verify repr round-trips through literal_eval so the stored source
    # is guaranteed re-parseable in the runner.
    try:
        if ast.literal_eval(repr(value)) != value:
            _fail(f"{where}: literal cannot be represented safely.")
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        _fail(f"{where}: literal cannot be represented safely.")


def _validate_matcher(expression: str, where: str) -> str:
    """Validate a matcher expression against the safe-Python whitelist.

    ``$result`` is bound to the function's return value at run time; the
    expression passes when it evaluates truthy. The whitelist itself
    lives in ``cornmark_runner.matchers`` — the same module the isolated
    runner re-validates with before evaluation, so authoring and
    execution can never diverge. Returns the expression unchanged.
    """
    try:
        _matchers.parse_matcher(
            expression,
            where=where,
            max_length=MAX_MATCHER_LENGTH,
            max_nodes=MAX_MATCHER_NODES,
        )
    except _matchers.MatcherError as exc:
        _fail(str(exc))
    return expression


def _validate_case_name(case: dict[str, Any], where: str) -> str:
    name = case.get("name", "")
    if not isinstance(name, str):
        _fail(f"{where}: 'name' must be a string of at most {MAX_CASE_NAME_LENGTH} chars.")
    if len(name) > MAX_CASE_NAME_LENGTH:
        _fail(f"{where}: 'name' must be a string of at most {MAX_CASE_NAME_LENGTH} chars.")
    return name


def _validate_cli_case(case: Any, index: int) -> dict[str, Any]:
    where = f"cases[{index}]"
    if not isinstance(case, dict):
        _fail(f"{where}: must be an object.")
    allowed = {
        "name",
        "args",
        "stdin",
        "expected_stdout",
        "expected_stderr",
        "expected_exit_code",
    }
    unknown = set(case.keys()) - allowed
    if unknown:
        _fail(f"{where}: unknown fields {sorted(unknown)}.")
    name = _validate_case_name(case, where)
    args = case.get("args", [])
    if not isinstance(args, list) or len(args) > MAX_CASE_ARGS:
        _fail(f"{where}: 'args' must be a list of at most {MAX_CASE_ARGS} strings.")
    clean_args: list[str] = []
    for i, arg in enumerate(args):
        if not isinstance(arg, str) or len(arg) > 2000:
            _fail(f"{where}.args[{i}]: each argument must be a string of at most 2000 chars.")
        clean_args.append(arg)

    def _stream(field: str, required: bool) -> str:
        value = case.get(field, "")
        if value is None:
            value = ""
        if not isinstance(value, str):
            _fail(f"{where}: '{field}' must be a string of at most {MAX_CLI_STREAM_LENGTH} chars.")
        if len(value) > MAX_CLI_STREAM_LENGTH:
            _fail(f"{where}: '{field}' must be a string of at most {MAX_CLI_STREAM_LENGTH} chars.")
        if required and not value:
            _fail(f"{where}: '{field}' is required.")
        return value

    stdin = _stream("stdin", required=False)
    expected_stdout = _stream("expected_stdout", required=True)
    expected_stderr = _stream("expected_stderr", required=False)
    exit_code = case.get("expected_exit_code", 0)
    if (
        isinstance(exit_code, bool)
        or not isinstance(exit_code, int)
        or not -255 <= exit_code <= 255
    ):
        _fail(f"{where}: 'expected_exit_code' must be an integer between -255 and 255.")
    _check_finite(case, where)
    normalized: dict[str, Any] = {
        "args": clean_args,
        "stdin": stdin,
        "expected_stdout": expected_stdout,
        "expected_stderr": expected_stderr,
        "expected_exit_code": exit_code,
    }
    if name:
        normalized["name"] = name
    return normalized


def _normalize_prolog_term(value: Any, where: str) -> dict[str, str]:
    """Return ``{"literal": <term source>}`` payload for Prolog.

    Prolog case arguments and ``expected.literal`` are raw Prolog term
    *source* (ADR 0094), not Python literals: a bare JSON string or
    ``{"literal": "<source>}"`` both carry the term text. Validation is
    deliberately shallow — ``prologterm.check_source`` tokenizes for
    malformed quoting/escapes but full parsing happens inside the
    sandbox via ``swipl`` ``term_string/3``, so exotic-but-valid terms
    are never rejected at authoring time.
    """
    if isinstance(value, dict) and set(value.keys()) == {"literal"}:
        source = value["literal"]
    elif isinstance(value, str):
        source = value
    else:
        _fail(
            f"{where}: Prolog arguments and expected literals must be "
            'term source strings (or {"literal": "<term>"}).'
        )
    if not isinstance(source, str) or not source.strip():
        _fail(f"{where}: term source must be a non-empty string.")
    if len(source) > MAX_LITERAL_SOURCE_LENGTH:
        _fail(f"{where}: term source is too long.")
    try:
        prologterm.check_source(source)
    except prologterm.PrologTermError as exc:
        _fail(f"{where}: invalid Prolog term source: {exc}")
    return {"literal": source.strip()}


def _validate_function_case(case: Any, index: int, language: str = "python") -> dict[str, Any]:
    where = f"cases[{index}]"
    if not isinstance(case, dict):
        _fail(f"{where}: must be an object.")
    allowed = {"name", "arguments", "expected", "expected_stdout", "expected_stderr"}
    unknown = set(case.keys()) - allowed
    if unknown:
        _fail(f"{where}: unknown fields {sorted(unknown)}.")
    name = _validate_case_name(case, where)
    arguments = case.get("arguments")
    if not isinstance(arguments, list) or len(arguments) > MAX_CASE_ARGS:
        _fail(f"{where}: 'arguments' must be a list of at most {MAX_CASE_ARGS} literals.")
    if language == "prolog":
        clean_args = [
            _normalize_prolog_term(arg, f"{where}.arguments[{i}]")
            for i, arg in enumerate(arguments)
        ]
    else:
        clean_args = [
            {"literal": _normalize_literal(arg, f"{where}.arguments[{i}]")}
            for i, arg in enumerate(arguments)
        ]
    if "expected" not in case:
        _fail(f"{where}: 'expected' is required.")
    expected = case["expected"]
    # ``expected`` discriminates on exact key sets: {"matcher": ...} is a
    # matcher, {"literal": ...} is literal source, anything else is a
    # bare literal value. A dict that mixes matcher/literal keys with
    # anything else is almost certainly an authoring mistake — reject
    # it instead of silently storing a literal dict that never matches.
    if (
        isinstance(expected, dict)
        and {"matcher", "literal"} & set(expected.keys())
        and set(expected.keys()) not in ({"matcher"}, {"literal"})
    ):
        _fail(f"{where}.expected: use exactly 'matcher' or 'literal', not both/extra keys.")
    if isinstance(expected, dict) and set(expected.keys()) == {"matcher"}:
        clean_expected = {
            "matcher": _validate_matcher(expected["matcher"], f"{where}.expected.matcher")
        }
    elif language == "prolog":
        # Prolog expected literals are raw term source; a bare JSON
        # string is the term text (non-string bare values are rejected —
        # there is no JSON→term coercion to guess at).
        clean_expected = _normalize_prolog_term(expected, f"{where}.expected")
    elif isinstance(expected, dict) and set(expected.keys()) == {"literal"}:
        clean_expected = {"literal": _normalize_literal(expected, f"{where}.expected")}
    else:
        clean_expected = {"literal": _normalize_literal(expected, f"{where}.expected")}

    def _stream(field: str) -> str:
        value = case.get(field, "")
        if value is None:
            value = ""
        if not isinstance(value, str) or len(value) > MAX_CLI_STREAM_LENGTH:
            _fail(f"{where}: '{field}' must be a string of at most {MAX_CLI_STREAM_LENGTH} chars.")
        return value

    # Stream assertions are opt-in: the keys exist only when the author
    # supplies them, so "" never silently means "expect empty output".
    normalized: dict[str, Any] = {"arguments": clean_args, "expected": clean_expected}
    for field in ("expected_stdout", "expected_stderr"):
        if field in case:
            normalized[field] = _stream(field)
    _check_finite(case, where)
    if name:
        normalized["name"] = name
    return normalized


def validate_cases(kind: str, cases: Any, *, language: str = "python") -> list[dict[str, Any]]:
    """Validate and normalize ``cases`` for cli/function test kinds.

    ``language`` selects the literal mode: ``"prolog"`` treats function
    arguments and ``expected.literal`` as raw Prolog term source
    (ADR 0094); every other language keeps the Python-literal path.
    Returns the canonical stored form; raises ``ValidationError`` with a
    ``cases`` field error on the first problem found.
    """
    if not isinstance(cases, list):
        _fail("Must be a list of case objects.")
    max_cases = settings.CODE_PROJECT_MAX_TEST_CASES
    if len(cases) > max_cases:
        _fail(f"Too many cases (maximum {max_cases}).")
    if kind == ProjectTest.Kind.CLI:
        return [_validate_cli_case(case, i) for i, case in enumerate(cases)]
    return [_validate_function_case(case, i, language) for i, case in enumerate(cases)]
