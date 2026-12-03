"""P15-02 tests: structured case validation, matcher whitelist, reorder API."""

import json
from decimal import Decimal

import pytest
from django.test import Client
from rest_framework import exceptions

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment
from apps.projects import services
from apps.projects.models import CodeProject, ProjectTest

BASE = "/api/v1/courses/{course}/code-projects"


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-p2",
        name="Project 2",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def project(course: Course, assignment: Assignment) -> CodeProject:
    return services.create_project(course=course, assignment=assignment)


def _fn_case(**overrides: object) -> dict[str, object]:
    case: dict[str, object] = {
        "arguments": [{"literal": "1"}, "two", 3, [1, 2], {"k": "v"}, None, True],
        "expected": {"literal": "42"},
    }
    case.update(overrides)
    return case


def _cli_case(**overrides: object) -> dict[str, object]:
    case: dict[str, object] = {
        "args": ["--flag", "value"],
        "stdin": "input\n",
        "expected_stdout": "out\n",
        "expected_stderr": "",
        "expected_exit_code": 0,
    }
    case.update(overrides)
    return case


def _create(project: CodeProject, kind: str, cases: object, **kwargs: object) -> ProjectTest:
    defaults: dict[str, object] = {
        "name": "t",
        "kind": kind,
        "points": Decimal("1"),
        "cases": cases,
    }
    if kind == ProjectTest.Kind.FUNCTION:
        defaults["target_function"] = "add"
    defaults.update(kwargs)
    return services.create_test(project=project, **defaults)  # type: ignore[arg-type]


# --- CLI cases ---


def test_cli_case_normalizes_and_stores(project: CodeProject) -> None:
    test = _create(project, ProjectTest.Kind.CLI, [_cli_case(name="first")])
    stored = test.cases[0]
    assert stored["name"] == "first"
    assert stored["args"] == ["--flag", "value"]
    assert stored["stdin"] == "input\n"
    assert stored["expected_stdout"] == "out\n"
    assert stored["expected_stderr"] == ""
    assert stored["expected_exit_code"] == 0
    # Defaults are filled for omitted optional fields.
    minimal = _create(
        project,
        ProjectTest.Kind.CLI,
        [{"args": [], "expected_stdout": "ok"}],
    )
    assert minimal.cases[0]["stdin"] == ""
    assert minimal.cases[0]["expected_exit_code"] == 0


@pytest.mark.parametrize(
    "bad_case",
    [
        {"args": [], "expected_stdout": ""},  # empty expected stdout
        {"args": "not-a-list", "expected_stdout": "x"},
        {"args": [1, 2], "expected_stdout": "x"},  # non-string argv
        {"args": [], "expected_stdout": "x", "bogus": 1},
        {"args": [], "expected_stdout": "x", "expected_exit_code": "0"},
        {"args": [], "expected_stdout": "x", "expected_exit_code": 300},
        {"args": [], "expected_stdout": "x", "expected_stderr": 5},
    ],
)
def test_cli_case_rejects_bad_shapes(project: CodeProject, bad_case: dict[str, object]) -> None:
    with pytest.raises(exceptions.ValidationError):
        _create(project, ProjectTest.Kind.CLI, [bad_case])


# --- Function cases: literals ---


def test_function_case_normalizes_literals(project: CodeProject) -> None:
    test = _create(project, ProjectTest.Kind.FUNCTION, [_fn_case()])
    stored = test.cases[0]
    args = stored["arguments"]
    # {"literal": src} inputs and bare JSON values both canonicalize to
    # {"literal": <repr source>}.
    assert args[0] == {"literal": "1"}
    assert args[1] == {"literal": "'two'"}
    assert args[2] == {"literal": "3"}
    assert args[3] == {"literal": "[1, 2]"}
    assert args[4] == {"literal": "{'k': 'v'}"}
    assert args[5] == {"literal": "None"}
    assert args[6] == {"literal": "True"}
    assert stored["expected"] == {"literal": "42"}


def test_function_literal_source_supports_python_only_types(project: CodeProject) -> None:
    test = _create(
        project,
        ProjectTest.Kind.FUNCTION,
        [
            {
                "arguments": [
                    {"literal": "(1, 2)"},  # tuple survives as tuple
                    {"literal": "b'bytes'"},
                    {"literal": "{1, 2}"},
                    {"literal": "{1: 'a', (2, 3): 'b'}"},
                ],
                "expected": {"literal": "None"},
            }
        ],
    )
    stored = test.cases[0]["arguments"]
    assert stored[0] == {"literal": "(1, 2)"}
    assert stored[1] == {"literal": "b'bytes'"}
    assert stored[3] == {"literal": "{1: 'a', (2, 3): 'b'}"}


@pytest.mark.parametrize(
    "bad_literal",
    [
        {"literal": "not python("},
        {"literal": "__import__('os')"},
        {"literal": "1e999"},  # literal_eval -> inf
        {"literal": "float('nan')"},  # not a literal -> literal_eval fails
        {"literal": ""},
        {"literal": 42},
    ],
)
def test_function_rejects_bad_literals(project: CodeProject, bad_literal: object) -> None:
    with pytest.raises(exceptions.ValidationError):
        _create(
            project,
            ProjectTest.Kind.FUNCTION,
            [{"arguments": [bad_literal], "expected": {"literal": "1"}}],
        )


def test_function_rejects_nan_and_infinity_in_json(project: CodeProject) -> None:
    nan = float("nan")
    inf = float("inf")
    for bad in (nan, inf, [nan], {"x": inf}, {"nested": [0, {"y": -inf}]}):
        with pytest.raises(exceptions.ValidationError):
            _create(
                project,
                ProjectTest.Kind.FUNCTION,
                [{"arguments": [bad], "expected": {"literal": "1"}}],
            )
    with pytest.raises(exceptions.ValidationError):
        _create(
            project,
            ProjectTest.Kind.FUNCTION,
            [{"arguments": [], "expected": nan}],
        )


def test_function_case_requires_expected_and_arguments(project: CodeProject) -> None:
    with pytest.raises(exceptions.ValidationError):
        _create(project, ProjectTest.Kind.FUNCTION, [{"arguments": []}])
    with pytest.raises(exceptions.ValidationError):
        _create(
            project,
            ProjectTest.Kind.FUNCTION,
            [{"expected": {"literal": "1"}}],
        )
    with pytest.raises(exceptions.ValidationError):
        _create(project, ProjectTest.Kind.FUNCTION, [{"arguments": "x", "expected": 1}])
    with pytest.raises(exceptions.ValidationError):
        _create(project, ProjectTest.Kind.FUNCTION, [{"arguments": [], "expected": 1, "x": 2}])


@pytest.mark.parametrize(
    "expected",
    [
        {"matcher": "$result == 1", "literal": "1"},
        {"matcher": "$result == 1", "note": "x"},
        {"literal": "1", "note": "x"},
    ],
)
def test_function_expected_rejects_mixed_discriminator_keys(
    project: CodeProject, expected: dict[str, object]
) -> None:
    # A dict mixing matcher/literal keys with anything else must not
    # silently degrade into a literal dict that never matches.
    with pytest.raises(exceptions.ValidationError):
        _create(
            project,
            ProjectTest.Kind.FUNCTION,
            [{"arguments": [], "expected": expected}],
        )


# --- Function cases: matcher expressions ---


@pytest.mark.parametrize(
    "matcher",
    [
        "re.match(r'[0-9]+', $result)",
        "re.fullmatch(r'\\d+', str($result))",
        "$result == 42",
        "len($result) > 2 and $result[0] == 'a'",
        "$result is None or isinstance($result, (int, float))",
        "math.isfinite($result)",
        "json.loads($result) == {'a': 1}",
        "$result.real > 0 if isinstance($result, complex) else True",
        "sorted($result) == [1, 2, 3]",
        "$result.bit_length() == 8",
        "type($result) is int and abs($result - 5) <= 1",
    ],
)
def test_function_accepts_safe_matchers(project: CodeProject, matcher: str) -> None:
    test = _create(
        project,
        ProjectTest.Kind.FUNCTION,
        [{"arguments": [], "expected": {"matcher": matcher}}],
    )
    assert test.cases[0]["expected"] == {"matcher": matcher}


@pytest.mark.parametrize(
    "matcher",
    [
        "__import__('os').system('id')",
        "open('/etc/passwd').read()",
        "eval('$result')",
        "exec('x=1')",
        "$result.__class__.__mro__",
        "$result._secret",
        "[x for x in $result]",
        "lambda x: x",
        "x := 1",
        "f'{ $result }'",
        "os.system('id')",
        "re._compiler",
        "math.__dict__",
        "getattr($result, 'x')",
        "$other",
        "",
        "re.match(",
        "unknown_name + 1",
        # str.format/format_map field syntax reaches dunders the AST
        # whitelist rejects (__class__, __subclasses__, __globals__).
        '"{0.__class__.__base__.__subclasses__()}".format($result)',
        '"{0.__class__}".format_map({"0": $result})',
        '$result.format("x")',
        '["".format][0]("{0.__class__}", $result)',
        # "$result" inside a string literal would be silently rewritten
        # to the internal result name before parsing.
        '"$result" == "x"',
        're.search(r"\\$result", $result)',
    ],
)
def test_function_rejects_unsafe_matchers(project: CodeProject, matcher: str) -> None:
    with pytest.raises(exceptions.ValidationError):
        _create(
            project,
            ProjectTest.Kind.FUNCTION,
            [{"arguments": [], "expected": {"matcher": matcher}}],
        )


def test_matcher_node_limit(project: CodeProject) -> None:
    big = " or ".join(["$result"] * 400)
    with pytest.raises(exceptions.ValidationError):
        _create(
            project,
            ProjectTest.Kind.FUNCTION,
            [{"arguments": [], "expected": {"matcher": big}}],
        )


# --- kind/shape mismatches already covered; points/timeout totals ---


def test_timeout_and_points_bounds(project: CodeProject) -> None:
    from django.conf import settings

    max_timeout = settings.CODE_PROJECT_MAX_TEST_TIMEOUT_SECONDS
    with pytest.raises(exceptions.ValidationError):
        _create(project, ProjectTest.Kind.CLI, [_cli_case()], timeout_seconds=max_timeout + 1)
    with pytest.raises(exceptions.ValidationError):
        _create(project, ProjectTest.Kind.CLI, [_cli_case()], timeout_seconds=0)
    with pytest.raises(exceptions.ValidationError):
        _create(project, ProjectTest.Kind.CLI, [_cli_case()], points=Decimal("-1"))
    with pytest.raises(exceptions.ValidationError):
        _create(project, ProjectTest.Kind.CLI, [_cli_case()], points=Decimal("1.005"))


def test_too_many_cases_rejected(project: CodeProject) -> None:
    from django.conf import settings

    cases = [_cli_case() for _ in range(settings.CODE_PROJECT_MAX_TEST_CASES + 1)]
    with pytest.raises(exceptions.ValidationError):
        _create(project, ProjectTest.Kind.CLI, cases)


def test_cases_cannot_be_attached_to_unit_tests(project: CodeProject) -> None:
    with pytest.raises(exceptions.ValidationError):
        services.create_test(
            project=project,
            name="u",
            kind=ProjectTest.Kind.UNIT_TEST,
            points=Decimal("1"),
            source="def test_x(): pass",
            cases=[_cli_case()],
        )


# --- reorder ---


def _two_tests(project: CodeProject) -> list[ProjectTest]:
    a = services.create_test(
        project=project,
        name="a",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("1"),
        source="x",
    )
    b = services.create_test(
        project=project,
        name="b",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("1"),
        source="x",
    )
    c = services.create_test(
        project=project,
        name="c",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("1"),
        source="x",
    )
    return [a, b, c]


def test_reorder_tests_rewrites_positions(project: CodeProject) -> None:
    a, b, c = _two_tests(project)
    services.reorder_tests(project=project, ordered_ids=[c.id, a.id, b.id])
    order = list(project.tests.order_by("position", "id").values_list("name", flat=True))
    assert order == ["c", "a", "b"]
    positions = list(project.tests.order_by("position").values_list("position", flat=True))
    assert positions == [0, 1, 2]


def test_reorder_rejects_non_permutation(project: CodeProject) -> None:
    a, b, _c = _two_tests(project)
    for bad in ([a.id], [a.id, a.id, b.id], [a.id, b.id, 999999], []):
        with pytest.raises(exceptions.ValidationError):
            services.reorder_tests(project=project, ordered_ids=bad)


def test_reorder_criteria_preserves_stable_keys(project: CodeProject) -> None:
    c1 = services.create_criterion(project=project, name="one", max_points=Decimal("1"))
    c2 = services.create_criterion(project=project, name="two", max_points=Decimal("1"))
    key1, key2 = c1.stable_key, c2.stable_key
    services.reorder_criteria(project=project, ordered_ids=[c2.id, c1.id])
    order = list(project.manual_criteria.order_by("position").values_list("name", flat=True))
    assert order == ["two", "one"]
    c1.refresh_from_db()
    c2.refresh_from_db()
    assert c1.stable_key == key1
    assert c2.stable_key == key2


def test_reorder_via_api_and_revision_guard(
    client: Client, course: Course, assignment: Assignment
) -> None:
    instructor = User.objects.create_user(email="i@example.com", password="pw")
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    project = services.create_project(course=course, assignment=assignment)
    a = services.create_test(
        project=project,
        name="a",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("1"),
        source="x",
    )
    b = services.create_test(
        project=project,
        name="b",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("1"),
        source="x",
    )
    client.force_login(instructor)
    base = f"{BASE.format(course=course.pk)}/{project.pk}"
    resp = client.post(
        f"{base}/tests/reorder/",
        data=json.dumps({"ids": [b.id, a.id], "expected_revision": 0}),
        content_type="application/json",
    )
    # Two child creations bumped revision to 2; stale guard -> 409.
    assert resp.status_code == 409
    project.refresh_from_db()
    resp = client.post(
        f"{base}/tests/reorder/",
        data=json.dumps({"ids": [b.id, a.id], "expected_revision": project.revision}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert [t["name"] for t in resp.json()["tests"]] == ["b", "a"]
    # Bad permutation -> 400.
    resp = client.post(
        f"{base}/tests/reorder/",
        data=json.dumps({"ids": [a.id]}),
        content_type="application/json",
    )
    assert resp.status_code == 400
    # Learner/nonmember -> 404.
    outsider = User.objects.create_user(email="o@example.com", password="pw")
    client.force_login(outsider)
    assert (
        client.post(
            f"{base}/tests/reorder/",
            data=json.dumps({"ids": [a.id, b.id]}),
            content_type="application/json",
        ).status_code
        == 404
    )


def test_reorder_criteria_via_api_ta_allowed(
    client: Client, course: Course, assignment: Assignment
) -> None:
    ta = User.objects.create_user(email="ta@example.com", password="pw")
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    project = services.create_project(course=course, assignment=assignment)
    c1 = services.create_criterion(project=project, name="one", max_points=Decimal("1"))
    c2 = services.create_criterion(project=project, name="two", max_points=Decimal("1"))
    client.force_login(ta)
    base = f"{BASE.format(course=course.pk)}/{project.pk}"
    resp = client.post(
        f"{base}/criteria/reorder/",
        data=json.dumps({"ids": [c2.id, c1.id]}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert [c["name"] for c in resp.json()["manual_criteria"]] == ["two", "one"]


# --- Prolog cases (ADR 0094) ---


@pytest.fixture
def prolog_project(course: Course, assignment: Assignment) -> CodeProject:
    return services.create_project(course=course, assignment=assignment, language="prolog")


def _prolog_test(
    project: CodeProject, cases: object, target_function: str = "add/2"
) -> ProjectTest:
    return services.create_test(
        project=project,
        name="t",
        kind=ProjectTest.Kind.FUNCTION,
        points=Decimal("1"),
        cases=cases,
        target_function=target_function,
    )


def test_prolog_function_case_normalizes_term_source(prolog_project: CodeProject) -> None:
    test = _prolog_test(
        prolog_project,
        [
            {
                "arguments": ["1", {"literal": "f(a, [1, 2])"}],
                "expected": {"literal": "f(1, [1, 2])"},
            },
            # Bare string expected is term source too.
            {"arguments": [], "expected": "true"},
        ],
    )
    stored = test.cases[0]
    assert stored["arguments"][0] == {"literal": "1"}
    assert stored["arguments"][1] == {"literal": "f(a, [1, 2])"}
    assert stored["expected"] == {"literal": "f(1, [1, 2])"}
    assert test.cases[1]["expected"] == {"literal": "true"}


@pytest.mark.parametrize(
    "bad_case",
    [
        {"arguments": [3], "expected": {"literal": "1"}},  # non-string arg
        {"arguments": [True], "expected": {"literal": "1"}},
        {"arguments": [None], "expected": {"literal": "1"}},
        {"arguments": [""], "expected": {"literal": "1"}},  # empty term
        {"arguments": ["  "], "expected": {"literal": "1"}},
        {"arguments": ["1"], "expected": 3},  # non-string expected
        {"arguments": ["1"], "expected": True},
        # check_source is tokenizer-level only: unterminated string /
        # quoted atom are rejected; deeper syntax errors surface
        # sandbox-side (ADR 0094).
        {"arguments": ['"unterminated'], "expected": {"literal": "1"}},
        {"arguments": ["'unterm"], "expected": {"literal": "1"}},
        {"arguments": ["x" * 3000], "expected": {"literal": "1"}},
    ],
)
def test_prolog_function_case_rejects_bad_terms(
    prolog_project: CodeProject, bad_case: dict[str, object]
) -> None:
    with pytest.raises(exceptions.ValidationError):
        _prolog_test(prolog_project, [bad_case])


def test_prolog_function_case_matcher_still_allowed(prolog_project: CodeProject) -> None:
    test = _prolog_test(
        prolog_project,
        [{"arguments": ["a"], "expected": {"matcher": "$result == 'true'"}}],
    )
    assert test.cases[0]["expected"] == {"matcher": "$result == 'true'"}


def test_prolog_target_function_requires_name_arity(prolog_project: CodeProject) -> None:
    with pytest.raises(exceptions.ValidationError):
        _prolog_test(prolog_project, [{"arguments": [], "expected": "true"}], "add")
    with pytest.raises(exceptions.ValidationError):
        _prolog_test(prolog_project, [{"arguments": [], "expected": "true"}], "/2")
    # Malformed shapes the driver would reject anyway are caught here:
    # ``a/b/2`` and ``a//2`` are not ``name/arity``.
    for bad in ("a/b/2", "a//2", "add/x"):
        with pytest.raises(exceptions.ValidationError):
            _prolog_test(prolog_project, [{"arguments": [], "expected": "true"}], bad)
    # name/arity accepted, including quoted names (which may contain /).
    test = _prolog_test(
        prolog_project,
        [{"arguments": [], "expected": "true"}],
        "'my pred'/3",
    )
    assert test.target_function == "'my pred'/3"
    test = _prolog_test(
        prolog_project,
        [{"arguments": [], "expected": "true"}],
        "'a/b'/2",
    )
    assert test.target_function == "'a/b'/2"


def test_prolog_dependencies_rejected(project: CodeProject) -> None:
    # Python project still accepts requirements; a prolog project does not.
    with pytest.raises(exceptions.ValidationError, match="Prolog"):
        services.create_project(
            course=project.course,
            assignment=project.assignment,
            language="prolog",
            required_packages=["foo"],
        )


# --- Rust cases (ADR 0107) ---


@pytest.fixture
def rust_project(course: Course, assignment: Assignment) -> CodeProject:
    return services.create_project(course=course, assignment=assignment, language="rust")


def _rust_test(project: CodeProject, cases: object, target_function: str = "add") -> ProjectTest:
    return services.create_test(
        project=project,
        name="t",
        kind=ProjectTest.Kind.FUNCTION,
        points=Decimal("1"),
        cases=cases,
        target_function=target_function,
    )


def test_rust_function_case_literal_path(rust_project: CodeProject) -> None:
    test = _rust_test(
        rust_project,
        [{"arguments": ["1", "2"], "expected": {"literal": "3"}}],
    )
    # Bare string arguments normalize to quoted literal sources, same as
    # the other literal-based languages.
    assert test.cases[0]["arguments"] == [{"literal": "'1'"}, {"literal": "'2'"}]
    assert test.cases[0]["expected"] == {"literal": "3"}


def test_rust_target_function_accepts_module_path(rust_project: CodeProject) -> None:
    test = _rust_test(
        rust_project,
        [{"arguments": [], "expected": {"literal": "None"}}],
        "utils::add",
    )
    assert test.target_function == "utils::add"


@pytest.mark.parametrize(
    "bad",
    ["", "add/2", "add::", "::add", "a::b::c", "9add", "add-sum"],
)
def test_rust_target_function_rejects_bad(rust_project: CodeProject, bad: str) -> None:
    with pytest.raises(exceptions.ValidationError):
        _rust_test(rust_project, [{"arguments": [], "expected": {"literal": "1"}}], bad)


def test_rust_dependencies_cargo_manifest(course: Course, assignment: Assignment) -> None:
    project = services.create_project(
        course=course,
        assignment=assignment,
        language="rust",
        required_packages=['serde = "1"', 'tokio = { version = "1", features = ["full"] }'],
    )
    assert project.required_packages == [
        'serde = "1"',
        'tokio = { version = "1", features = ["full"] }',
    ]
    with pytest.raises(exceptions.ValidationError):
        services.create_project(
            course=course,
            assignment=assignment,
            language="rust",
            required_packages=['serde = { git = "https://example.com/x" }'],
        )
