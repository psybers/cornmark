"""Safe matcher-expression whitelist shared by authoring and the runner.

Function-test expected outputs may be a matcher expression evaluated with
``$result`` bound to the student's return value (PLAN.md §3). The same
AST whitelist is enforced at authoring time (``apps.projects.
case_validation``) and again inside the runner before evaluation, so a
single implementation governs both sides.

Only the bound result, an approved builtin/callable set, the ``re`` /
``math`` / ``json`` modules (attribute-restricted), literals, arithmetic
/boolean/comparison operators, subscripting, and conditionals are
allowed — no imports, comprehensions, lambdas, f-strings, named
expressions, or dunder access. ``str.format``/``format_map`` are blocked
explicitly because their field syntax reaches dunder attributes at run
time.

Evaluation happens in the *runner control plane*, never inside the
student sandbox: the sandbox returns the result via the typed encoding in
``cornmark_runner.literals`` and the evaluator binds the decoded value.
"""

import ast
import math
import re
from typing import Any

__RESULT_NAME__ = "__cornmark_result__"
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
# ``{0.attr}``/``{0[i]}`` field syntax at run time, which reaches dunder
# attributes the AST whitelist rejects — a sandbox escape.
_BLOCKED_ATTRIBUTES = frozenset({"format", "format_map"})

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

DEFAULT_MAX_MATCHER_LENGTH = 2000
DEFAULT_MAX_MATCHER_NODES = 300


class MatcherError(ValueError):
    """A matcher expression failed whitelist validation."""


def _check_matcher_node(tree: ast.AST, where: str) -> None:
    for node in ast.walk(tree):
        if type(node) not in _ALLOWED_NODE_TYPES and not isinstance(
            node, (ast.expr_context, ast.operator, ast.unaryop, ast.cmpop, ast.boolop)
        ):
            raise MatcherError(f"{where}: matcher uses disallowed syntax ({type(node).__name__}).")
        if isinstance(node, ast.Name) and node.id not in (
            ALLOWED_BUILTINS | ALLOWED_MODULES | {__RESULT_NAME__}
        ):
            raise MatcherError(f"{where}: matcher references disallowed name '{node.id}'.")
        if isinstance(node, ast.Attribute):
            if node.attr in _BLOCKED_ATTRIBUTES:
                raise MatcherError(f"{where}: matcher attribute '{node.attr}' is not allowed.")
            if not _IDENTIFIER.match(node.attr) or node.attr.startswith("_"):
                raise MatcherError(f"{where}: matcher attribute '{node.attr}' is not allowed.")
            if (
                isinstance(node.value, ast.Name)
                and node.value.id in ALLOWED_MODULES
                and node.attr not in MODULE_ATTRIBUTES[node.value.id]
            ):
                raise MatcherError(
                    f"{where}: matcher attribute '{node.value.id}.{node.attr}' is not allowed."
                )
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id not in ALLOWED_BUILTINS
        ):
            raise MatcherError(f"{where}: matcher cannot call '{node.func.id}'.")
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in ALLOWED_MODULES
            and node.func.attr not in MODULE_ATTRIBUTES[node.func.value.id]
        ):
            raise MatcherError(
                f"{where}: matcher cannot call '{node.func.value.id}.{node.func.attr}'."
            )
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, float)
            and not math.isfinite(node.value)
        ):
            raise MatcherError(f"{where}: matcher contains a non-finite number.")
        # ``$result`` is rewritten textually before parsing, so it also
        # rewrites occurrences inside string/bytes literals — silently
        # changing the literal's meaning. Reject rather than corrupt.
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, (str, bytes))
            and __RESULT_NAME__.encode()
            in (node.value.encode() if isinstance(node.value, str) else node.value)
        ):
            raise MatcherError(f"{where}: string literals may not contain '$result'.")


def parse_matcher(
    expression: str,
    *,
    where: str = "matcher",
    max_length: int = DEFAULT_MAX_MATCHER_LENGTH,
    max_nodes: int = DEFAULT_MAX_MATCHER_NODES,
) -> ast.Expression:
    """Validate ``expression`` against the whitelist; return its AST.

    ``$result`` is rewritten to the bound-result name before parsing.
    Raises :class:`MatcherError` on any violation.
    """
    if not isinstance(expression, str) or not expression.strip():
        raise MatcherError(f"{where}: matcher must be a non-empty expression.")
    if len(expression) > max_length:
        raise MatcherError(f"{where}: matcher expression is too long.")
    rewritten = _RESULT_TOKEN.sub(__RESULT_NAME__, expression)
    try:
        tree = ast.parse(rewritten, mode="eval")
    except (SyntaxError, ValueError, MemoryError, RecursionError) as exc:
        raise MatcherError(f"{where}: invalid matcher expression: {exc}") from None
    if sum(1 for _ in ast.walk(tree)) > max_nodes:
        raise MatcherError(f"{where}: matcher expression is too complex.")
    _check_matcher_node(tree, where)
    return tree


def _eval_globals() -> dict[str, Any]:
    import builtins as _builtins
    import json as _json
    import math as _math
    import re as _re

    env: dict[str, Any] = {name: getattr(_builtins, name) for name in ALLOWED_BUILTINS}
    env["re"] = _re
    env["math"] = _math
    env["json"] = _json
    return env


def eval_matcher(expression: str, result: Any) -> bool:
    """Evaluate a whitelisted matcher with ``$result`` bound to ``result``.

    The expression passes when it evaluates truthy. Raises
    :class:`MatcherError` for invalid expressions and propagates
    ordinary evaluation errors (e.g. ``TypeError``) to the caller, which
    reports them as test errors without leaking internals.
    """
    tree = parse_matcher(expression)
    env = _eval_globals()
    env[__RESULT_NAME__] = result
    value = eval(
        compile(tree, "<matcher>", "eval"),
        {"__builtins__": {}},
        env,
    )
    return bool(value)
