"""Package-proxy allowlist and environment tests.

Deny paths are exercised against a real bound proxy socket (no upstream
contact); allow-path upstream contact is stubbed so the suite stays
hermetic.
"""

import socket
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
