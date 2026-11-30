"""Package-proxy allowlist and environment tests.

Deny paths are exercised against a real bound proxy socket (no upstream
contact); allow-path upstream contact is stubbed so the suite stays
hermetic.
"""

import hashlib
import http.server
import socket
import threading
from collections.abc import Iterator
from typing import Any

import pytest

from cornmark_runner import proxy


@pytest.mark.parametrize(
    "host,allowed,expected",
    [
        ("pypi.org", ["pypi.org"], True),
        ("pypi.org.", ["pypi.org"], True),
        ("files.pythonhosted.org", ["pypi.org", "files.pythonhosted.org"], True),
        ("evil-pypi.org", ["pypi.org"], False),
        ("pypi.org.evil.com", ["pypi.org"], False),
        ("sub.pypi.org", ["pypi.org"], True),
        ("", ["pypi.org"], False),
        ("PYPI.ORG", ["pypi.org"], True),
    ],
)
def test_host_allowed(host: str, allowed: list[str], expected: bool) -> None:
    assert proxy.host_allowed(host, allowed) is expected


def test_proxy_env_pins_index_and_forces_proxy() -> None:
    env = proxy.proxy_env(8899, "https://pypi.org/simple", proxy_host="runner")
    assert env["PIP_INDEX_URL"] == "https://pypi.org/simple"
    assert env["PIP_EXTRA_INDEX_URL"] == ""
    assert env["HTTP_PROXY"] == "http://runner:8899"
    assert env["HTTPS_PROXY"] == "http://runner:8899"
    assert env["NO_PROXY"] == ""
    assert env["no_proxy"] == ""
    assert env["PIP_DISABLE_PIP_VERSION_CHECK"] == "1"


def _raw_request(port: int, payload: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(payload)
        sock.settimeout(5)
        chunks = []
        try:
            while True:
                data = sock.recv(4096)
                if not data:
                    break
                chunks.append(data)
                if len(b"".join(chunks)) > 8192:
                    break
        except (TimeoutError, ConnectionResetError):
            pass
    return b"".join(chunks)


@pytest.fixture()
def running_proxy() -> Iterator[proxy.PackageProxy]:
    p = proxy.PackageProxy(["pypi.org", "files.pythonhosted.org"], port=0)
    p.start()
    try:
        yield p
    finally:
        p.stop()


def _req(head: str) -> bytes:
    return (head + "\r\nHost: x\r\nConnection: close\r\n\r\n").encode()


def test_connect_disallowed_host_denied(running_proxy: proxy.PackageProxy) -> None:
    resp = _raw_request(running_proxy.port, _req("CONNECT evil.example.com:443 HTTP/1.1"))
    assert resp.startswith(b"HTTP/1.1 403")


def test_connect_disallowed_port_denied(running_proxy: proxy.PackageProxy) -> None:
    resp = _raw_request(running_proxy.port, _req("CONNECT pypi.org:22 HTTP/1.1"))
    assert resp.startswith(b"HTTP/1.1 403")


def test_connect_allowed_host_reaches_upstream_stage(
    running_proxy: proxy.PackageProxy, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Stub only non-local upstream dials: reaching the stub proves the
    # allowlist accepted the target (the 502 reports the stubbed failure).
    real_connect = socket.create_connection

    def selective(address: Any, *args: Any, **kwargs: Any) -> Any:
        host = address[0] if isinstance(address, tuple) else address
        if host in {"127.0.0.1", "localhost", "::1"}:
            return real_connect(address, *args, **kwargs)
        raise OSError("no upstream in tests")

    # proxy.py calls socket.create_connection — patching the shared
    # module attribute covers it (monkeypatch restores afterwards).
    monkeypatch.setattr(socket, "create_connection", selective)
    resp = _raw_request(running_proxy.port, _req("CONNECT pypi.org:443 HTTP/1.1"))
    assert resp.startswith(b"HTTP/1.1 502")


def test_plain_get_requires_absolute_uri(running_proxy: proxy.PackageProxy) -> None:
    resp = _raw_request(running_proxy.port, _req("GET /relative/path HTTP/1.1"))
    assert resp.startswith(b"HTTP/1.1 400")


def test_plain_get_disallowed_host_denied(running_proxy: proxy.PackageProxy) -> None:
    resp = _raw_request(running_proxy.port, _req("GET http://evil.example.com/pkg HTTP/1.1"))
    assert resp.startswith(b"HTTP/1.1 403")


def test_plain_https_requires_connect(running_proxy: proxy.PackageProxy) -> None:
    resp = _raw_request(running_proxy.port, _req("GET https://pypi.org/simple/ HTTP/1.1"))
    assert resp.startswith(b"HTTP/1.1 400")


def test_plain_get_streams_body_larger_than_old_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Regression: _forward_plain used to read() at most 8 MiB and
    # re-frame Content-Length to the truncated size, silently cutting
    # large plain-HTTP artifacts (e.g. the ~135 MB Hackage index that
    # cabal fetches over http://). The proxy must relay the full body.
    body = (b"cornmark-proxy-stream-" * 400_000)[: 8 * 1024 * 1024 + 12345]
    expected_sha = hashlib.sha256(body).hexdigest()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:
            pass

    upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    upstream_thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    upstream_thread.start()
    upstream_port = upstream.server_address[1]
    try:
        monkeypatch.setattr(proxy, "_ALLOWED_PORTS", proxy._ALLOWED_PORTS | {upstream_port})
        p = proxy.PackageProxy(["127.0.0.1"], port=0)
        p.start()
        try:
            request = (
                f"GET http://127.0.0.1:{upstream_port}/big HTTP/1.1\r\n"
                "Host: x\r\nConnection: close\r\n\r\n"
            ).encode()
            with socket.create_connection(("127.0.0.1", p.port), timeout=30) as sock:
                sock.sendall(request)
                sock.settimeout(30)
                chunks = []
                while True:
                    data = sock.recv(1 << 20)
                    if not data:
                        break
                    chunks.append(data)
        finally:
            p.stop()
    finally:
        upstream.shutdown()
        upstream.server_close()
        upstream_thread.join(timeout=5)

    raw = b"".join(chunks)
    head, _, received = raw.partition(b"\r\n\r\n")
    assert b"200" in head.split(b"\r\n", 1)[0]
    assert f"Content-Length: {len(body)}".encode() in head
    assert hashlib.sha256(received).hexdigest() == expected_sha
    assert len(received) == len(body)
