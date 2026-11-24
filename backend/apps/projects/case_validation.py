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
  expression::

      {"name": "optional label",
       "arguments": [<literal>, ...],       # required, may be empty
       "expected": {"literal": "<python literal source>"}
                | {"matcher": "<safe python expression>"}}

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
import re
from typing import Any, NoReturn

from django.conf import settings
from rest_framework import exceptions

from apps.projects.models import ProjectTest

MAX_CASE_NAME_LENGTH = 200
MAX_CLI_STREAM_LENGTH = 65536
MAX_LITERAL_SOURCE_LENGTH = 2000
MAX_MATCHER_LENGTH = 2000
MAX_MATCHER_NODES = 300
MAX_CASE_ARGS = 100
MAX_LITERAL_DEPTH = 25
MAX_LITERAL_ITEMS = 1000

# Names a matcher expression may reference: the bound return value plus
# an approved callable set. $result is rewritten to __RESULT_NAME__
# before parsing because "$" is not valid Python syntax.
__RESULT_NAME__ = "__gradely_result__"
_RESULT_TOKEN = re.compile(r"\$result\b")

ALLOWED_BUILTINS = frozenset(
    {
        "abs",
        "all",
        "any",
        "bool",
        "complex",
        "dict",
        "divmod",
        "enumerate",
        "float",
        "int",
        "isinstance",
        "len",
        "list",
        "max",
        "min",
        "pow",
        "range",
        "repr",
        "round",
        "set",
        "sorted",
        "str",
        "sum",
        "tuple",
        "type",
        "zip",
    }
)
ALLOWED_MODULES = frozenset({"re", "math", "json"})
MODULE_ATTRIBUTES = {
    "re": frozenset(
        {
            "match",
            "fullmatch",
            "search",
            "findall",
            "finditer",
            "split",
            "sub",
            "escape",
        }
    ),
    "math": frozenset(
        {
            "floor",
            "ceil",
            "sqrt",
            "trunc",
            "fabs",
            "isclose",
            "isfinite",
            "isinf",
            "isnan",
            "prod",
        }
    ),
    "json": frozenset({"loads", "dumps"}),
}

# AST node types permitted inside a matcher expression. Notably absent:
# comprehensions, lambdas, named expressions, f-strings, imports,
# attribute assignment targets, and anything statement-shaped.
_ALLOWED_NODE_TYPES: frozenset[type] = frozenset(
    (
        ast.Expression,
        ast.BoolOp,
        ast.BinOp,
        ast.UnaryOp,
        ast.Compare,
        ast.Call,
        ast.Name,
        ast.Constant,
        ast.Attribute,
        ast.Subscript,
        ast.Slice,
        ast.List,
        ast.Tuple,
        ast.Set,
        ast.Dict,
        ast.IfExp,
        ast.Starred,
        ast.keyword,
    )
)

# Attributes that must never appear in a matcher, even though they are
# not dunder names. ``str.format``/``str.format_map`` evaluate
# ``{0.attr}``/``{0[i]}`` field syntax at run time, which reaches
# dunder attributes (``__class__``, ``__subclasses__``,
# ``__globals__``) that the AST whitelist below rejects — a sandbox
# escape. Blocking the attribute name itself also covers indirect
# calls (e.g. ``[s.format][0](...)``).
_BLOCKED_ATTRIBUTES = frozenset({"format", "format_map"})

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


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
    expression passes when it evaluates truthy. Returns the expression
    unchanged for storage.
    """
    if not isinstance(expression, str) or not expression.strip():
        _fail(f"{where}: matcher must be a non-empty expression.")
    if len(expression) > MAX_MATCHER_LENGTH:
        _fail(f"{where}: matcher expression is too long.")
    rewritten = _RESULT_TOKEN.sub(__RESULT_NAME__, expression)
    try:
        tree = ast.parse(rewritten, mode="eval")
    except (SyntaxError, ValueError, MemoryError, RecursionError) as exc:
        raise exceptions.ValidationError(
            {"cases": f"{where}: invalid matcher expression: {exc}"}
        ) from None
    if sum(1 for _ in ast.walk(tree)) > MAX_MATCHER_NODES:
        _fail(f"{where}: matcher expression is too complex.")
    _check_matcher_node(tree, where)
    return expression


def _check_matcher_node(tree: ast.AST, where: str) -> None:
    for node in ast.walk(tree):
        if type(node) not in _ALLOWED_NODE_TYPES and not isinstance(
            node, (ast.expr_context, ast.operator, ast.unaryop, ast.cmpop, ast.boolop)
        ):
            _fail(f"{where}: matcher uses disallowed syntax ({type(node).__name__}).")
        if isinstance(node, ast.Name) and node.id not in (
            ALLOWED_BUILTINS | ALLOWED_MODULES | {__RESULT_NAME__}
        ):
            _fail(f"{where}: matcher references disallowed name '{node.id}'.")
        if isinstance(node, ast.Attribute):
            if node.attr in _BLOCKED_ATTRIBUTES:
                _fail(f"{where}: matcher attribute '{node.attr}' is not allowed.")
            if not _IDENTIFIER.match(node.attr) or node.attr.startswith("_"):
                _fail(f"{where}: matcher attribute '{node.attr}' is not allowed.")
            if (
                isinstance(node.value, ast.Name)
                and node.value.id in ALLOWED_MODULES
                and node.attr not in MODULE_ATTRIBUTES[node.value.id]
            ):
                _fail(f"{where}: matcher attribute '{node.value.id}.{node.attr}' is not allowed.")
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id not in ALLOWED_BUILTINS
        ):
            _fail(f"{where}: matcher cannot call '{node.func.id}'.")
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in ALLOWED_MODULES
            and node.func.attr not in MODULE_ATTRIBUTES[node.func.value.id]
        ):
            _fail(f"{where}: matcher cannot call '{node.func.value.id}.{node.func.attr}'.")
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, float)
            and not math.isfinite(node.value)
        ):
            _fail(f"{where}: matcher contains a non-finite number.")
        # ``$result`` is rewritten textually before parsing, so it also
        # rewrites occurrences inside string/bytes literals — silently
        # changing the literal's meaning (e.g. ``"$result" == "x"`` or a
        # regex mentioning ``$result``). Reject rather than corrupt.
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, (str, bytes))
            and __RESULT_NAME__.encode()
            in (node.value.encode() if isinstance(node.value, str) else node.value)
        ):
            _fail(f"{where}: string literals may not contain '$result'.")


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


def _validate_function_case(case: Any, index: int) -> dict[str, Any]:
    where = f"cases[{index}]"
    if not isinstance(case, dict):
        _fail(f"{where}: must be an object.")
    allowed = {"name", "arguments", "expected"}
    unknown = set(case.keys()) - allowed
    if unknown:
        _fail(f"{where}: unknown fields {sorted(unknown)}.")
    name = _validate_case_name(case, where)
    arguments = case.get("arguments")
    if not isinstance(arguments, list) or len(arguments) > MAX_CASE_ARGS:
        _fail(f"{where}: 'arguments' must be a list of at most {MAX_CASE_ARGS} literals.")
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
    elif isinstance(expected, dict) and set(expected.keys()) == {"literal"}:
        clean_expected = {"literal": _normalize_literal(expected, f"{where}.expected")}
    else:
        clean_expected = {"literal": _normalize_literal(expected, f"{where}.expected")}
    _check_finite(case, where)
    normalized: dict[str, Any] = {"arguments": clean_args, "expected": clean_expected}
    if name:
        normalized["name"] = name
    return normalized


def validate_cases(kind: str, cases: Any) -> list[dict[str, Any]]:
    """Validate and normalize ``cases`` for cli/function test kinds.

    Returns the canonical stored form; raises ``ValidationError`` with a
    ``cases`` field error on the first problem found.
    """
    if not isinstance(cases, list):
        _fail("Must be a list of case objects.")
    max_cases = settings.CODE_PROJECT_MAX_TEST_CASES
    if len(cases) > max_cases:
        _fail(f"Too many cases (maximum {max_cases}).")
    validator = _validate_cli_case if kind == ProjectTest.Kind.CLI else _validate_function_case
    return [validator(case, i) for i, case in enumerate(cases)]
