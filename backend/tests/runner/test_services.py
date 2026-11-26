"""Payload-builder tests for the app→runner translation layer."""

from typing import Any

import pytest

from apps.runner import services


def snapshot_with_tests() -> dict[str, Any]:
    return {
        "tests": [
            {
                "id": "t1",
                "kind": "function",
                "name": "adds",
                "target_function": "add",
                "cases": [
                    {
                        "arguments": [{"literal": "1"}, {"literal": "2"}],
                        "expected": {"literal": "3"},
                        "points": 5,
                        "visible": False,
                    }
                ],
                "timeout_seconds": 30,
                "points": 5,
                "position": 0,
            },
            {
                "id": "u1",
                "kind": "unit_test",
                "name": "unit",
                "source": "def test_x():\n    assert True\n",
                "timeout_seconds": 60,
            },
            {"id": "bad", "kind": "mystery"},
            "not-a-dict",
        ]
    }


def test_tests_payload_reduces_snapshot() -> None:
    tests = services.tests_payload_from_snapshot(snapshot_with_tests())
    assert len(tests) == 3
    fn = tests[0]
    assert fn["id"] == "t1"
    assert fn["kind"] == "function"
    assert fn["target_function"] == "add"
    # Expectation material is kept verbatim (the service evaluates it);
    # case payloads pass through whole and test-level staff metadata is
    # dropped — the runner strips expectations again pre-sandbox anyway.
    assert fn["cases"][0]["expected"] == {"literal": "3"}
    assert "points" not in fn
    assert "position" not in fn
    unit = tests[1]
    assert unit["kind"] == "unit_test"
    assert unit["source"].startswith("def test_x")
    assert "cases" not in unit


def test_tests_payload_empty_snapshot() -> None:
    assert services.tests_payload_from_snapshot({}) == []
    assert services.tests_payload_from_snapshot({"tests": None}) == []


def test_merge_requirements_instructor_first() -> None:
    merged = services.merge_requirements(["numpy==2.0", "pandas"], "requests\n# note\n\nflask")
    assert merged == "numpy==2.0\npandas\nrequests\nflask\n"


def test_merge_requirements_student_only() -> None:
    assert services.merge_requirements(None, "requests\n") == "requests\n"
    assert services.merge_requirements([], "") == ""
    assert services.merge_requirements(None, None) == ""


def test_build_run_request_evaluate() -> None:
    payload = services.build_run_request(
        request_id="r1",
        kind="evaluate",
        language="python",
        runtime_version="3.13",
        archive_b64="QUJD",
        requirements_text="requests\n",
        snapshot=snapshot_with_tests(),
        entrypoint="main.py",
    )
    assert payload["request_id"] == "r1"
    assert payload["kind"] == "evaluate"
    assert payload["entrypoint"] == "main.py"
    assert payload["tests"][0]["id"] == "t1"


def test_build_run_request_prepare_omits_tests() -> None:
    payload = services.build_run_request(
        request_id="r2",
        kind="prepare",
        language="python",
        runtime_version="3.13",
        archive_b64="QUJD",
        requirements_text="",
    )
    assert "tests" not in payload
    assert "entrypoint" not in payload


def test_build_run_request_evaluate_requires_snapshot() -> None:
    with pytest.raises(ValueError):
        services.build_run_request(
            request_id="r3",
            kind="evaluate",
            language="python",
            runtime_version="3.13",
            archive_b64="QUJD",
            requirements_text="",
        )
