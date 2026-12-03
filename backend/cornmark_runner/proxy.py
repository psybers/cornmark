"""Allowlisting forward proxy for the package-install stage.

Package installation needs *some* network — but only to the
operator-approved package index. Install containers attach solely to an
internal Docker network with no external route; the only reachable peer
is this proxy, running inside the runner service. Even raw-socket
egress attempts from hostile ``setup.py``/build code fail because the
container has no route off the internal network — the proxy is the
single, audited choke point.

Supported flows:

- ``CONNECT host:443`` — HTTPS tunneling (pip's default to PyPI and
  mirrors). The proxy validates ``host`` against the allowlist, opens a
  TCP connection, and relays bytes bidirectionally. TLS stays end-to-end:
  the proxy cannot read or modify package payloads.
- Plain ``GET``/``HEAD`` with an absolute URI — forwarded for ``http://``
  indexes, again host-allowlisted.

Allowed hosts match exactly or as a subdomain of a configured entry
(e.g. ``files.pythonhosted.org`` alongside ``pypi.org``). Ports are
restricted to 80/443. All sockets carry idle/total timeouts so a stalled
upstream cannot pin a worker thread.
"""

import http.client
import os
import select
import socket
import socketserver
import threading
from contextlib import suppress
from http.server import BaseHTTPRequestHandler
from typing import Any, ClassVar
from urllib.parse import urlsplit

DEFAULT_PROXY_PORT = 8899
CONNECT_TIMEOUT = 15.0
IDLE_TIMEOUT = 120.0
MAX_HEADER_BYTES = 32 * 1024
_ALLOWED_PORTS = {80, 443}


class HostNotAllowedError(Exception):
    """The requested upstream host is outside the package-index allowlist."""


def host_allowed(host: str, allowed_hosts: list[str]) -> bool:
    """Exact or subdomain match against the configured allowlist."""
    host = host.strip().lower().rstrip(".")
    if not host:
        return False
    for allowed in allowed_hosts:
        allowed = allowed.strip().lower().rstrip(".")
        if host == allowed or host.endswith("." + allowed):
            return True
    return False


class _ThreadingTCPServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


class _ProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = IDLE_TIMEOUT
    allowed_hosts: ClassVar[list[str]] = []
    upstream_timeout = CONNECT_TIMEOUT

    def log_message(self, *args: Any) -> None:  # keep proxy quiet; no request logs
        pass

    def _deny(self, code: int, text: str) -> None:
        body = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        with suppress(OSError):
            self.wfile.write(body)

    def _check_target(self, host: str, port: int) -> None:
        if port not in _ALLOWED_PORTS:
            raise HostNotAllowedError(f"port {port} not allowed")
        if not host_allowed(host, self.allowed_hosts):
            raise HostNotAllowedError(f"host {host!r} not allowed")

    def do_CONNECT(self) -> None:
        authority = self.path.strip()
        host, _, port_s = authority.rpartition(":")
        if not host:
            host, port_s = authority, "443"
        try:
            port = int(port_s)
        except ValueError:
            self._deny(400, "bad CONNECT authority")
            return
        try:
            self._check_target(host, port)
        except HostNotAllowedError as exc:
            self._deny(403, str(exc))
            return
        try:
            upstream = socket.create_connection((host, port), timeout=self.upstream_timeout)
        except OSError as exc:
            self._deny(502, f"upstream connect failed: {exc}")
            return
        try:
            self.send_response(200, "Connection Established")
            self.end_headers()
            self._tunnel(self.connection, upstream)
        finally:
            upstream.close()

    def _tunnel(self, client: socket.socket, upstream: socket.socket) -> None:
        client.settimeout(IDLE_TIMEOUT)
        upstream.settimeout(IDLE_TIMEOUT)
        sockets = [client, upstream]
        open_sockets = {client, upstream}
        try:
            while open_sockets:
                readable, _, _ = select.select(sockets, [], [], IDLE_TIMEOUT)
                if not readable:
                    break
                for sock in readable:
                    try:
                        data = sock.recv(65536)
                    except OSError:
                        data = b""
                    if not data:
                        open_sockets.discard(sock)
                        continue
                    other = upstream if sock is client else client
                    try:
                        other.sendall(data)
                    except OSError:
                        open_sockets.discard(sock)
        finally:
            for sock in (client, upstream):
                with suppress(OSError):
                    sock.close()

    def do_GET(self) -> None:
        self._forward_plain()

    def do_HEAD(self) -> None:
        self._forward_plain()

    def _forward_plain(self) -> None:
        parsed = urlsplit(self.path)
        if not parsed.hostname:
            self._deny(400, "absolute URI required")
            return
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        try:
            self._check_target(parsed.hostname, port)
        except HostNotAllowedError as exc:
            self._deny(403, str(exc))
            return
        if parsed.scheme == "https":
            # HTTPS must use CONNECT; plain forwarding would expose TLS.
            self._deny(400, "use CONNECT for https")
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > 1024 * 1024:
            self._deny(413, "body too large")
            return
        body = self.rfile.read(length) if length else b""
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        try:
            conn = http.client.HTTPConnection(parsed.hostname, port, timeout=self.upstream_timeout)
            headers = {
                k: v
                for k, v in self.headers.items()
                if k.lower() not in {"proxy-connection", "connection", "content-length", "host"}
            }
            headers["Host"] = parsed.netloc
            conn.request(self.command, path, body=body or None, headers=headers)
            resp = conn.getresponse()
            # Stream the body: http.client de-chunks transparently, and
            # capping the read (e.g. at a fixed buffer size) silently
            # truncates large plain-HTTP artifacts — the Haskell
            # 01-index.tar.gz (~135 MB) over http://hackage.haskell.org
            # exceeded any small bound and failed hash verification.
            hop_by_hop = {
                "transfer-encoding",
                "connection",
                "content-length",
                "keep-alive",
                "proxy-authenticate",
                "proxy-authorization",
                "te",
                "trailer",
                "upgrade",
            }
            content_length = resp.getheader("Content-Length")
            self.send_response(resp.status)
            for key, value in resp.getheaders():
                if key.lower() in hop_by_hop:
                    continue
                self.send_header(key, value)
            try:
                declared = int(content_length) if content_length is not None else None
            except ValueError:
                declared = None
            if declared is not None:
                self.send_header("Content-Length", str(declared))
            else:
                # Length unknown (chunked or close-delimited upstream):
                # omit framing headers and close-delimit the body.
                self.close_connection = True
            self.end_headers()
            if self.command != "HEAD":
                try:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                except OSError:
                    pass
            conn.close()
        except OSError as exc:
            self._deny(502, f"upstream error: {exc}")


class PackageProxy:
    """Lifecycle wrapper around the allowlisting proxy server."""

    def __init__(self, allowed_hosts: list[str], *, port: int = DEFAULT_PROXY_PORT) -> None:
        self.allowed_hosts = allowed_hosts
        self.port = port
        self._server: _ThreadingTCPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> int:
        """Bind and serve in a daemon thread; return the bound port."""
        handler = type(
            "_BoundProxyHandler",
            (_ProxyHandler,),
            {"allowed_hosts": self.allowed_hosts},
        )
        self._server = _ThreadingTCPServer(("0.0.0.0", self.port), handler)
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True
        )
        self._thread.start()
        return self.port

    def wait(self) -> None:
        """Block until the proxy is stopped (serve-forever entry points)."""
        if self._thread is not None:
            self._thread.join()

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None


def proxy_env(proxy_port: int, index_url: str, *, proxy_host: str = "runner") -> dict[str, str]:
    """Environment for the package-install container.

    All HTTP(S) egress is forced through the allowlisting proxy; pip's
    index is pinned to the operator-approved URL and version/self-check
    noise is disabled. ``NO_PROXY`` is explicitly emptied so a stray
    environment value cannot bypass the proxy. ``proxy_host`` is the
    proxy endpoint on the internal package network — a service name
    where Docker DNS works, or the resolved IPv4 address for runtimes
    such as gVisor that cannot reach Docker's embedded DNS.
    """
    proxy_url = f"http://{proxy_host}:{proxy_port}"
    return {
        "HTTP_PROXY": proxy_url,
        "HTTPS_PROXY": proxy_url,
        "http_proxy": proxy_url,
        "https_proxy": proxy_url,
        "NO_PROXY": "",
        "no_proxy": "",
        "PIP_INDEX_URL": index_url,
        "PIP_EXTRA_INDEX_URL": "",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PIP_NO_CACHE_DIR": "1",
        "PIP_CONFIG_FILE": "/work/pip.conf",
        "TMPDIR": "/tmp",
    }


def main() -> None:
    """Standalone proxy service entry point (``python -m cornmark_runner.proxy``).

    The proxy runs as its own container attached to the internal package
    network AND the default egress network. Keeping it out of the runner
    control-plane container means hostile package-build code on the
    package network can reach *only* this allowlisting proxy — never the
    runner's ``/v1/runs`` API on port 8080.
    """
    allowed = tuple(
        h.strip()
        for h in os.environ.get(
            "RUNNER_PACKAGE_ALLOWED_HOSTS",
            "pypi.org,files.pythonhosted.org,repo.maven.apache.org,repo1.maven.org,"
            "registry.npmjs.org,hackage.haskell.org,"
            "pkgs.racket-lang.org,download.racket-lang.org,mirror.racket-lang.org,github.com,"
            "proxy.golang.org,sum.golang.org,"
            "index.crates.io,static.crates.io",
        ).split(",")
        if h.strip()
    )
    try:
        port = int(os.environ.get("RUNNER_PROXY_PORT", str(DEFAULT_PROXY_PORT)))
    except ValueError:
        port = DEFAULT_PROXY_PORT
    proxy = PackageProxy(list(allowed), port=port)
    bound = proxy.start()  # OSError on bind failure aborts startup
    try:
        print(f"package proxy listening on :{bound} (allowed hosts: {sorted(allowed)})")
        proxy.wait()
    except KeyboardInterrupt:
        pass
    finally:
        proxy.stop()


if __name__ == "__main__":
    main()
