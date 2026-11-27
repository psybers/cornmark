"""HTTP server plumbing tests: real socket, stubbed service.

The service is replaced by a recording stub so this file verifies only
the transport contract — routing, body limits, auth-header forwarding —
not execution (that lives in test_service.py).
"""

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from typing import Any

import pytest

from cornmark_runner import server


class StubService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, bytes, str]] = []

    def handle(
        self, method: str, path: str, *, body: bytes = b"", authorization: str = ""
    ) -> tuple[int, dict[str, Any]]:
        self.calls.append((method, path, body, authorization))
        if path == "/healthz":
            return 200, {"status": "ok"}
        if path == "/v1/runs":
            return 200, {"status": "ok", "echo_len": len(body)}
        return 404, {"status": "error", "error": {"code": "not_found", "message": "?"}}


@pytest.fixture()
def http_server() -> Iterator[tuple[str, StubService]]:
    stub = StubService()
    srv = server.RunnerHTTPServer(("127.0.0.1", 0), stub)  # type: ignore[arg-type]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}", stub
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def _get(url: str) -> tuple[int, dict[str, Any]]:
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def _post(
    url: str, body: bytes, headers: dict[str, str] | None = None
) -> tuple[int, dict[str, Any]]:
    req = urllib.request.Request(url, data=body, method="POST", headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_healthz(http_server: tuple[str, StubService]) -> None:
    base, stub = http_server
    status, payload = _get(f"{base}/healthz")
    assert status == 200
    assert payload["status"] == "ok"
    assert stub.calls[0][0] == "GET"


def test_runs_post_forwards_body_and_auth(http_server: tuple[str, StubService]) -> None:
    base, stub = http_server
    body = json.dumps({"request_id": "r1"}).encode()
    status, payload = _post(
        f"{base}/v1/runs",
        body,
        headers={"Authorization": "Bearer tok", "Content-Type": "application/json"},
    )
    assert status == 200
    assert payload["echo_len"] == len(body)
    method, path, seen_body, auth = stub.calls[-1]
    assert (method, path) == ("POST", "/v1/runs")
    assert seen_body == body
    assert auth == "Bearer tok"


def test_unknown_path_404(http_server: tuple[str, StubService]) -> None:
    base, _ = http_server
    status, payload = _get(f"{base}/nope")
    assert status == 404
    assert payload["error"]["code"] == "not_found"


def test_query_string_stripped(http_server: tuple[str, StubService]) -> None:
    base, stub = http_server
    _get(f"{base}/healthz?verbose=1")
    assert stub.calls[-1][1] == "/healthz"


def test_oversize_content_length_rejected(http_server: tuple[str, StubService]) -> None:
    import http.client
    from urllib.parse import urlsplit

    base, stub = http_server
    parts = urlsplit(base)
    assert parts.hostname is not None and parts.port is not None
    conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=5)
    conn.putrequest("POST", "/v1/runs")
    conn.putheader("Content-Length", str(server.MAX_BODY_BYTES + 1))
    conn.endheaders(b"x")
    resp = conn.getresponse()
    assert resp.status == 413
    conn.close()
    assert not any(c[0] == "POST" for c in stub.calls)
