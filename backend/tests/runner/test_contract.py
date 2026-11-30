"""Tests for runner contract request validation."""

import base64
import io
import json
import zipfile
from typing import Any

import pytest

from cornmark_runner import contract


def make_archive(files: dict[str, str] | None = None) -> str:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in (files or {"main.py": "x=1"}).items():
            zf.writestr(name, content)
    return base64.b64encode(buf.getvalue()).decode()


def base_payload(**overrides: Any) -> dict[str, Any]:
    payload = {
        "request_id": "req-1",
        "kind": "evaluate",
        "language": "python",
        "runtime_version": "3.13",
        "archive_b64": make_archive(),
        "requirements": "",
        "tests": [
            {
                "id": "t1",
                "kind": "function",
                "target_function": "add",
                "cases": [
                    {
                        "arguments": [{"literal": "1"}, {"literal": "2"}],
                        "expected": {"literal": "3"},
                    }
                ],
                "timeout_seconds": 30,
            }
        ],
    }
    payload.update(overrides)
    return payload


def parse(payload: dict[str, Any]) -> contract.RunRequest:
    return contract.parse_request(json.dumps(payload).encode(), max_archive_bytes=8 * 1024 * 1024)


def test_valid_evaluate_request() -> None:
    req = parse(base_payload())
    assert req.kind == "evaluate"
    assert req.language == "python"
    assert req.runtime_version == "3.13"
    assert req.tests[0].kind == "function"
    assert req.tests[0].target_function == "add"


def test_valid_prepare_request() -> None:
    req = parse(base_payload(kind="prepare", tests=[]))
    assert req.kind == "prepare"
    assert req.tests == []


@pytest.mark.parametrize(
    "override",
    [
        {"kind": "bogus"},
        {"runtime_version": "three"},
        {"language": "cobol"},
        {"request_id": "bad id!"},
        {"archive_b64": "!!!not-b64!!!"},
        {"unknown_field": 1},
        {"entrypoint": "../escape.py"},
        {"entrypoint": "/abs.py"},
        {"entrypoint": "noext.txt"},
        {"requirements": 123},
    ],
)
def test_invalid_requests_rejected(override: dict[str, Any]) -> None:
    with pytest.raises(contract.ContractError):
        parse(base_payload(**override))


def test_evaluate_requires_tests() -> None:
    with pytest.raises(contract.ContractError):
        parse(base_payload(tests=[]))


def test_prepare_rejects_tests() -> None:
    with pytest.raises(contract.ContractError):
        parse(base_payload(kind="prepare"))


def test_oversize_archive_rejected() -> None:
    big = base64.b64encode(b"x" * (9 * 1024 * 1024)).decode()
    with pytest.raises(contract.ContractError) as excinfo:
        contract.parse_request(
            json.dumps(base_payload(archive_b64=big)).encode(), max_archive_bytes=8 * 1024 * 1024
        )
    assert excinfo.value.status == 413


def test_test_kind_validation() -> None:
    bad = base_payload()
    bad["tests"] = [{"id": "t", "kind": "unit_test", "source": ""}]
    with pytest.raises(contract.ContractError):
        parse(bad)
    bad2 = base_payload()
    bad2["tests"] = [{"id": "t", "kind": "function", "cases": []}]
    with pytest.raises(contract.ContractError):
        parse(bad2)


def test_cli_case_passthrough() -> None:
    payload = base_payload()
    payload["tests"] = [
        {
            "id": "c1",
            "kind": "cli",
            "cases": [
                {
                    "args": ["--flag"],
                    "stdin": "in",
                    "expected_stdout": "out",
                    "expected_stderr": "",
                    "expected_exit_code": 0,
                }
            ],
            "timeout_seconds": 10,
        }
    ]
    req = parse(payload)
    assert req.tests[0].cases[0]["expected_stdout"] == "out"


def test_timeout_bounds() -> None:
    bad = base_payload()
    bad["tests"] = [{"id": "t", "kind": "unit_test", "source": "x", "timeout_seconds": 0}]
    with pytest.raises(contract.ContractError):
        parse(bad)


def test_body_too_large() -> None:
    with pytest.raises(contract.ContractError) as excinfo:
        contract.parse_request(b"x" * (contract.MAX_REQUEST_BYTES + 1), max_archive_bytes=100)
    assert excinfo.value.status == 413


def test_error_response_shape() -> None:
    resp = contract.error_response("r1", "invalid_source", "bad zip")
    assert resp["status"] == "error"
    assert resp["error"]["code"] == "invalid_source"


def test_too_many_tests_rejected() -> None:
    bad = base_payload()
    bad["tests"] = [
        {"id": f"t{i}", "kind": "unit_test", "source": "x = 1"}
        for i in range(contract.MAX_TESTS + 1)
    ]
    with pytest.raises(contract.ContractError, match="too many tests"):
        parse(bad)


def test_too_many_cases_per_test_rejected() -> None:
    bad = base_payload()
    bad["tests"] = [
        {
            "id": "c1",
            "kind": "cli",
            "cases": [{"args": [], "stdin": ""}] * (contract.MAX_CASES_PER_TEST + 1),
            "timeout_seconds": 10,
        }
    ]
    with pytest.raises(contract.ContractError, match="cases"):
        parse(bad)
