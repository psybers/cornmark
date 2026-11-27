"""Docker Engine API client tests (injected httpx transport, no socket)."""

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from cornmark_runner import dockerapi


def client_for(
    handler: Callable[[httpx.Request], httpx.Response],
) -> dockerapi.DockerClient:
    transport = httpx.MockTransport(handler)
    return dockerapi.DockerClient(
        client=httpx.Client(transport=transport, base_url="http://docker")
    )


def test_info() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1.43/info"
        return httpx.Response(200, json={"Runtimes": {"runsc": {}, "runc": {}}})

    docker = client_for(handler)
    assert docker.info()["Runtimes"]["runsc"] == {}


def test_image_exists_and_missing() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/images/good/json"):
            return httpx.Response(200, json={"Id": "sha256:x"})
        return httpx.Response(404, json={"message": "no such image"})

    docker = client_for(handler)
    assert docker.image_exists("good") is True
    assert docker.image_exists("missing") is False


def test_image_exists_other_error_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    docker = client_for(handler)
    with pytest.raises(dockerapi.DockerError):
        docker.image_exists("x")


def test_inspect_image() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1.43/images/img/json"
        return httpx.Response(200, json={"Id": "sha256:x"})

    docker = client_for(handler)
    assert docker.inspect_image("img")["Id"] == "sha256:x"


def test_inspect_network() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1.43/networks/cornmark-runner-pkg"
        return httpx.Response(200, json={"Name": "cornmark-runner-pkg", "Containers": {}})

    docker = client_for(handler)
    assert docker.inspect_network("cornmark-runner-pkg")["Name"] == "cornmark-runner-pkg"


def test_create_container_returns_id_and_sends_config() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["name"] = request.url.params.get("name")
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={"Id": "abc123", "Warnings": None})

    docker = client_for(handler)
    cid = docker.create_container({"Image": "img", "HostConfig": {"Runtime": "runsc"}}, name="n1")
    assert cid == "abc123"
    assert seen["path"] == "/v1.43/containers/create"
    assert seen["name"] == "n1"
    assert seen["body"]["HostConfig"]["Runtime"] == "runsc"


def test_wait_container_returns_status_code() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/containers/c1/wait")
        return httpx.Response(200, json={"StatusCode": 0})

    docker = client_for(handler)
    assert docker.wait_container("c1", timeout=5) == 0


def test_wait_container_timeout_propagates() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("too slow")

    docker = client_for(handler)
    with pytest.raises(httpx.TimeoutException):
        docker.wait_container("c1", timeout=0.01)


def test_kill_and_remove_swallow_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="already gone")

    docker = client_for(handler)
    docker.kill_container("c1")  # must not raise
    docker.remove_container("c1")


def test_container_logs_demux() -> None:
    out_frame = bytes([1, 0, 0, 0]) + (5).to_bytes(4, "big") + b"hello"
    err_frame = bytes([2, 0, 0, 0]) + (5).to_bytes(4, "big") + b"world"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=out_frame + err_frame)

    docker = client_for(handler)
    out, err = docker.container_logs("c1")
    assert out == b"hello"
    assert err == b"world"


def test_demux_truncated_frame_ignored() -> None:
    raw = bytes([1, 0, 0, 0]) + (100).to_bytes(4, "big") + b"short"
    out, err = dockerapi._demux_logs(raw)
    assert out == b""
    assert err == b""


def test_request_error_raises_docker_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="no such container")

    docker = client_for(handler)
    with pytest.raises(dockerapi.DockerError) as excinfo:
        docker.start_container("missing")
    assert excinfo.value.status == 404


def test_transport_error_raises_docker_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("socket gone")

    docker = client_for(handler)
    with pytest.raises(dockerapi.DockerError):
        docker.info()
