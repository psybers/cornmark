"""Application-side runner client tests (httpx MockTransport)."""

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from apps.runner import client as runner_client


def make_client(
    handler: Callable[[httpx.Request], httpx.Response], *, token: str = "tok"
) -> runner_client.RunnerClient:
    transport = httpx.MockTransport(handler)
    # An injected client is used as-is; mirror the headers RunnerClient
    # would set on its own client.
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    http = httpx.Client(transport=transport, base_url="http://runner:8080", headers=headers)
    return runner_client.RunnerClient(
        base_url="http://runner:8080", token=token, timeout=5.0, client=http
    )


def test_health_ok() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/healthz"
        assert request.headers["Authorization"] == "Bearer tok"
        return httpx.Response(200, json={"status": "ok", "runtime_available": True})

    assert make_client(handler).health()["status"] == "ok"


def test_health_unhealthy_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"status": "degraded"})

    with pytest.raises(runner_client.RunnerUnavailable):
        make_client(handler).health()


def test_run_returns_contract_response() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "request_id": "r1",
                "status": "ok",
                "tests": [{"id": "t", "status": "passed"}],
            },
        )

    payload = {"request_id": "r1", "kind": "evaluate"}
    result = make_client(handler).run(payload)
    assert result["status"] == "ok"
    assert seen["path"] == "/v1/runs"
    assert seen["body"] == payload


def test_run_error_response_is_data_not_exception() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "request_id": "r1",
                "status": "error",
                "error": {"code": "invalid_source", "message": "bad zip"},
            },
        )

    result = make_client(handler).run({"request_id": "r1"})
    assert result["status"] == "error"
    assert result["error"]["code"] == "invalid_source"


def test_run_503_raises_unavailable_retryable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            503,
            json={
                "request_id": "r1",
                "status": "error",
                "error": {"code": "busy", "message": "at capacity"},
            },
        )

    with pytest.raises(runner_client.RunnerUnavailable) as excinfo:
        make_client(handler).run({"request_id": "r1"})
    assert excinfo.value.retryable is True
    assert excinfo.value.code == "busy"


def test_run_400_raises_runner_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "request_id": "",
                "status": "error",
                "error": {"code": "invalid_request", "message": "bad"},
            },
        )

    with pytest.raises(runner_client.RunnerError) as excinfo:
        make_client(handler).run({"request_id": "r1"})
    assert not isinstance(excinfo.value, runner_client.RunnerUnavailable)
    assert excinfo.value.code == "invalid_request"


def test_transport_failure_raises_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(runner_client.RunnerUnavailable):
        make_client(handler).run({"request_id": "r1"})


def test_invalid_json_raises_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"not json")

    with pytest.raises(runner_client.RunnerUnavailable):
        make_client(handler).run({"request_id": "r1"})


def test_no_token_sends_no_auth_header() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "Authorization" not in request.headers
        return httpx.Response(200, json={"status": "ok"})

    transport = httpx.MockTransport(handler)
    http = httpx.Client(transport=transport, base_url="http://runner:8080")
    client = runner_client.RunnerClient(
        base_url="http://runner:8080", token="", timeout=5.0, client=http
    )
    assert client.health()["status"] == "ok"
