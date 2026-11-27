"""Minimal Docker Engine API client over a unix socket (httpx UDS).

The runner service needs only a handful of engine calls: inspect info
(runtime check), inspect images, create/start/wait/kill/logs/remove
containers. Speaking the Engine API directly over ``httpx``'s unix
transport avoids a heavyweight SDK dependency in the runner image and
keeps every call explicit and testable with an injected transport.
"""

from contextlib import suppress
from typing import Any, cast
from urllib.parse import quote

import httpx

API_VERSION = "v1.43"


class DockerError(Exception):
    """An Engine API call failed."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class DockerClient:
    """Synchronous client for the subset of the Engine API we use."""

    def __init__(
        self,
        socket_path: str = "/var/run/docker.sock",
        *,
        timeout: float = 30.0,
        client: httpx.Client | None = None,
    ) -> None:
        if client is not None:
            self._client = client
            return
        transport = httpx.HTTPTransport(uds=socket_path)
        self._client = httpx.Client(
            transport=transport,
            base_url="http://docker",
            timeout=timeout,
        )

    def close(self) -> None:
        self._client.close()

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = self._client.request(method, f"{API_VERSION}{path}", **kwargs)
        except httpx.HTTPError as exc:
            raise DockerError(f"docker socket request failed: {exc}") from exc
        if response.status_code >= 400:
            raise DockerError(
                f"docker API {method} {path} -> {response.status_code}: {response.text[:500]}",
                status=response.status_code,
            )
        return response

    def info(self) -> dict[str, Any]:
        return cast(dict[str, Any], self._request("GET", "/info").json())

    def image_exists(self, name: str) -> bool:
        try:
            self._request("GET", f"/images/{name}/json")
        except DockerError as exc:
            if exc.status == 404:
                return False
            raise
        return True

    def inspect_image(self, name: str) -> dict[str, Any]:
        """Return the Engine inspect document for one image (Id etc.)."""
        return cast(dict[str, Any], self._request("GET", f"/images/{name}/json").json())

    def inspect_network(self, name: str) -> dict[str, Any]:
        """Return the Engine inspect document for one network."""
        return cast(
            dict[str, Any], self._request("GET", f"/networks/{quote(name, safe='')}").json()
        )

    def create_container(self, config: dict[str, Any], *, name: str) -> str:
        response = self._request("POST", "/containers/create", params={"name": name}, json=config)
        return str(response.json()["Id"])

    def start_container(self, container_id: str) -> None:
        self._request("POST", f"/containers/{container_id}/start")

    def wait_container(self, container_id: str, *, timeout: float) -> int:
        """Block until the container exits; return its exit code.

        Raises :class:`httpx.TimeoutException` when ``timeout`` elapses —
        the caller decides whether to kill (wall-clock enforcement).
        """
        try:
            response = self._client.post(
                f"{API_VERSION}/containers/{container_id}/wait", timeout=timeout
            )
        except httpx.TimeoutException:
            raise
        except httpx.HTTPError as exc:
            raise DockerError(f"docker wait failed: {exc}") from exc
        if response.status_code >= 400:
            raise DockerError(
                f"docker wait -> {response.status_code}: {response.text[:500]}",
                status=response.status_code,
            )
        return int(response.json().get("StatusCode", -1))

    def kill_container(self, container_id: str) -> None:
        # Already gone — cleanup must not mask the real error.
        with suppress(DockerError):
            self._request("POST", f"/containers/{container_id}/kill")

    def remove_container(self, container_id: str) -> None:
        with suppress(DockerError):
            self._request(
                "DELETE",
                f"/containers/{container_id}",
                params={"v": "true", "force": "true"},
            )

    def commit_container(self, container_id: str, repo: str, tag: str) -> None:
        """Commit a stopped container's layer as ``repo:tag``."""
        self._request(
            "POST",
            f"/commit?container={container_id}&repo={repo}&tag={tag}",
        )

    def list_images(self) -> list[dict[str, Any]]:
        """Return ``GET /images/json`` documents (RepoTags etc.)."""
        data = self._request("GET", "/images/json").json()
        return cast(list[dict[str, Any]], data)

    def remove_image(self, name: str, *, force: bool = False) -> None:
        self._request("DELETE", f"/images/{name}", params={"force": "1" if force else "0"})

    def inspect_container(self, container_id: str) -> dict[str, Any]:
        """Return the Engine inspect document for one container."""
        return cast(dict[str, Any], self._request("GET", f"/containers/{container_id}/json").json())

    def container_logs(self, container_id: str, *, tail: int = 2000) -> tuple[bytes, bytes]:
        """Return (stdout, stderr) demultiplexed from the log stream."""
        response = self._request(
            "GET",
            f"/containers/{container_id}/logs",
            params={"stdout": "1", "stderr": "1", "tail": str(tail)},
        )
        return _demux_logs(response.content)


def _demux_logs(raw: bytes) -> tuple[bytes, bytes]:
    """Demultiplex the Docker log stream (8-byte frame headers).

    Non-TTY containers emit ``[stream,0,0,0,size(4)]`` frames; stream 1 is
    stdout, 2 is stderr. Malformed trailing data is ignored.
    """
    out = bytearray()
    err = bytearray()
    offset = 0
    while offset + 8 <= len(raw):
        stream = raw[offset]
        size = int.from_bytes(raw[offset + 4 : offset + 8], "big")
        offset += 8
        if offset + size > len(raw):
            break
        chunk = raw[offset : offset + size]
        offset += size
        if stream == 1:
            out.extend(chunk)
        elif stream == 2:
            err.extend(chunk)
    return bytes(out), bytes(err)
