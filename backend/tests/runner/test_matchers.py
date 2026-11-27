"""Tests for the shared matcher whitelist (cornmark_runner.matchers).

The same module now backs authoring-side validation
(``apps.projects.case_validation``); these tests pin the whitelist and
the evaluation semantics the runner relies on.
"""

import pytest

from cornmark_runner import matchers


def test_valid_matcher_evaluates() -> None:
    assert matchers.eval_matcher("$result == 3", 3) is True
    assert matchers.eval_matcher("$result == 3", 4) is False
    assert matchers.eval_matcher(r"re.match(r'[0-9]+', $result)", "123abc") is True
    assert matchers.eval_matcher("len($result) > 2", [1, 2, 3]) is True
    assert matchers.eval_matcher("$result > 0 and $result < 10", 5) is True
    assert matchers.eval_matcher("type($result) is int", 3) is True


def test_matcher_modules() -> None:
    assert matchers.eval_matcher("math.floor($result) == 2", 2.7) is True
    assert matchers.eval_matcher("json.loads($result)['a'] == 1", '{"a": 1}') is True


@pytest.mark.parametrize(
    "expression",
    [
        "__import__('os')",
        "$result.__class__",
        "$result.__subclasses__()",
        "open('/etc/passwd')",
        "[x for x in $result]",
        "lambda x: x",
        "exec('pass')",
        "eval('1')",
        "$result.format()",
        "$result.format_map({})",
        "unknown_name + 1",
        "re.system('id')",
        "math.__dict__",
        "f'{$result}'",
        "$result if True else exit()",
    ],
)
def test_matcher_whitelist_rejects(expression: str) -> None:
    with pytest.raises(matchers.MatcherError):
        matchers.parse_matcher(expression)


def test_matcher_rejects_result_in_string_literal() -> None:
    with pytest.raises(matchers.MatcherError):
        matchers.parse_matcher('"$result" == "x"')


def test_matcher_empty_and_long() -> None:
    with pytest.raises(matchers.MatcherError):
        matchers.parse_matcher("   ")
    with pytest.raises(matchers.MatcherError):
        matchers.parse_matcher("1 " + "+ 1 " * 2000)


def test_eval_matcher_error_propagates() -> None:
    # TypeError inside a *valid* expression is an evaluation error, not a
    # whitelist violation — the service reports it as a test error.
    with pytest.raises(TypeError):
        matchers.eval_matcher("$result + 1", "not a number")


def test_parse_matcher_returns_ast() -> None:
    import ast

    tree = matchers.parse_matcher("$result > 0")
    assert isinstance(tree, ast.Expression)
