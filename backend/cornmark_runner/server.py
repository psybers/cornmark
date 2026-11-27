"""Runner service HTTP entry point.

A deliberately tiny stdlib HTTP server — the contract is two endpoints
(``GET /healthz``, ``POST /v1/runs``), the payload is already validated
JSON, and the service does the heavy lifting in worker threads bounded
by ``RUNNER_MAX_CONCURRENT``. No framework, no cookies, no browser
surface: this service is only reachable on the internal Compose network
(or a configured bind address for a remote-host deployment) and speaks
JSON in/out.
"""

import json
import os
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from cornmark_runner.proxy import PackageProxy
from cornmark_runner.service import RunnerConfig, RunnerService

MAX_BODY_BYTES = 32 * 1024 * 1024


def _json_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload).encode("utf-8")


class RunnerHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr: tuple[str, int], service: RunnerService) -> None:
        self.service = service
        super().__init__(addr, _Handler)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: RunnerHTTPServer

    def log_message(self, fmt: str, *args: Any) -> None:
        # No request logging: paths/payloads can carry student work.
        pass

    def _respond(self, status: int, payload: dict[str, Any]) -> None:
        body = _json_bytes(payload)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        with suppress(BrokenPipeError, ConnectionResetError):
            self.wfile.write(body)

    def do_GET(self) -> None:
        status, payload = self.server.service.handle(
            "GET", self.path.split("?", 1)[0], authorization=self.headers.get("Authorization", "")
        )
        self._respond(status, payload)

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY_BYTES:
            self._respond(
                413,
                {"status": "error", "error": {"code": "too_large", "message": "bad body size"}},
            )
            return
        body = self.rfile.read(length)
        status, payload = self.server.service.handle(
            "POST",
            path,
            body=body,
            authorization=self.headers.get("Authorization", ""),
        )
        self._respond(status, payload)


def main() -> None:
    config = RunnerConfig.from_env()
    service = RunnerService(config)
    proxy: PackageProxy | None = None
    if config.package_allowed_hosts:
        proxy = PackageProxy(list(config.package_allowed_hosts), port=config.proxy_port)
        proxy.start()  # OSError on bind failure aborts startup (fail closed)
    host = os.environ.get("RUNNER_HOST", "0.0.0.0").strip() or "0.0.0.0"
    port = int(os.environ.get("RUNNER_PORT", "8080"))
    server = RunnerHTTPServer((host, port), service)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        if proxy is not None:
            proxy.stop()
        service.close()


if __name__ == "__main__":
    main()
