"""Application-side client for the isolated runner service (P16-01).

The runner is a separate operator-provisioned service reached only over
its narrow HTTP contract (ADR 0039): the app sends a bounded JSON
request — submission archive, merged requirements, and the published
test snapshot reduced to execution fields — and receives bounded,
per-test outcomes plus frozen resolved package versions. This client
holds no database, broker, or filesystem relationship with the runner;
messages carry the submission payload itself (bounded), never secrets.

``RunnerUnavailable`` maps transport failures and runner-side
``sandbox_unavailable``/``busy``/``image_unavailable`` responses so
callers (the Phase 16 job layer) can classify them as infrastructure
failures that must not consume student attempts.
"""

from contextlib import suppress
from typing import Any, cast

import httpx
from django.conf import settings


class RunnerError(Exception):
    """The runner returned a contract-level error response."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class RunnerUnavailable(RunnerError):
    """The runner service could not be reached or is not ready."""


_RETRYABLE_CODES = {"busy", "sandbox_unavailable", "image_unavailable", "infrastructure"}


class RunnerClient:
    """Synchronous client; intended for use inside Celery workers."""

    def __init__(
        self,
        base_url: str | None = None,
        *,
        token: str | None = None,
        timeout: float | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = (base_url or settings.CODE_RUNNER_URL).rstrip("/")
        self.token = token if token is not None else settings.CODE_RUNNER_TOKEN
        self.timeout = (
            timeout if timeout is not None else float(settings.CODE_RUNNER_TIMEOUT_SECONDS) + 30.0
        )
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        self._client = client or httpx.Client(
            base_url=self.base_url, timeout=self.timeout, headers=headers
        )

    def close(self) -> None:
        self._client.close()

    def health(self) -> dict[str, Any]:
        try:
            response = self._client.get("/healthz")
        except httpx.HTTPError as exc:
            raise RunnerUnavailable("unreachable", f"runner unreachable: {exc}") from exc
        if response.status_code != 200:
            raise RunnerUnavailable("unhealthy", f"runner health -> {response.status_code}")
        return cast(dict[str, Any], response.json())

    def run(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Submit one execution request; return the parsed response.

        Contract/semantic failures come back as ``{"status": "error",
        "error": {...}}`` with HTTP 200 — callers inspect ``status``.
        Transport failures and 5xx runner errors raise
        :class:`RunnerUnavailable`; other HTTP errors raise
        :class:`RunnerError`.
        """
        try:
            response = self._client.post("/v1/runs", json=payload)
        except httpx.HTTPError as exc:
            raise RunnerUnavailable("unreachable", f"runner unreachable: {exc}") from exc
        if response.status_code == 503:
            code = "unavailable"
            with suppress(Exception):
                code = str(response.json().get("error", {}).get("code", "unavailable"))
            raise RunnerUnavailable(code, f"runner unavailable ({code})", retryable=True)
        if response.status_code >= 400:
            try:
                err = response.json().get("error", {})
                code = str(err.get("code", "http_error"))
                message = str(err.get("message", response.text[:300]))
            except Exception:
                code, message = "http_error", response.text[:300]
            raise RunnerError(code, message)
        try:
            return cast(dict[str, Any], response.json())
        except ValueError as exc:
            raise RunnerUnavailable("bad_response", "runner returned invalid JSON") from exc

    def build_environment(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Build (or reuse) a prebuilt environment image (ADR 0044).

        Same response conventions as :meth:`run`: contract/semantic
        failures return ``{"status": "error", ...}`` with HTTP 200;
        transport failures and 5xx raise :class:`RunnerUnavailable`.
        """
        try:
            response = self._client.post("/v1/environments", json=payload)
        except httpx.HTTPError as exc:
            raise RunnerUnavailable("unreachable", f"runner unreachable: {exc}") from exc
        if response.status_code == 503:
            code = "unavailable"
            with suppress(Exception):
                code = str(response.json().get("error", {}).get("code", "unavailable"))
            raise RunnerUnavailable(code, f"runner unavailable ({code})", retryable=True)
        if response.status_code >= 400:
            try:
                err = response.json().get("error", {})
                code = str(err.get("code", "http_error"))
                message = str(err.get("message", response.text[:300]))
            except Exception:
                code, message = "http_error", response.text[:300]
            raise RunnerError(code, message)
        try:
            return cast(dict[str, Any], response.json())
        except ValueError as exc:
            raise RunnerUnavailable("bad_response", "runner returned invalid JSON") from exc

    def prune_environments(self, keep: list[str]) -> dict[str, Any]:
        """Ask the runner to delete env images not in ``keep`` (ADR 0044)."""
        try:
            response = self._client.post("/v1/environments/prune", json={"keep": keep})
        except httpx.HTTPError as exc:
            raise RunnerUnavailable("unreachable", f"runner unreachable: {exc}") from exc
        if response.status_code == 503:
            # Semaphore-busy or docker error: retryable like builds.
            code = "unavailable"
            with suppress(Exception):
                code = str(response.json().get("error", {}).get("code", "unavailable"))
            raise RunnerUnavailable(code, f"runner unavailable ({code})", retryable=True)
        if response.status_code >= 400:
            try:
                err = response.json().get("error", {})
                code = str(err.get("code", "http_error"))
                message = str(err.get("message", response.text[:300]))
            except Exception:
                code, message = "http_error", response.text[:300]
            raise RunnerError(code, message)
        try:
            return cast(dict[str, Any], response.json())
        except ValueError as exc:
            raise RunnerUnavailable("bad_response", "runner returned invalid JSON") from exc

    def get_run_debug(self, request_id: str) -> dict[str, Any] | None:
        """Fetch the staff-only sandbox debug record for one run.

        Returns ``None`` when the runner has no record (unknown id,
        expired, or predates debug capture). Transport failures raise
        :class:`RunnerUnavailable`; other HTTP errors raise
        :class:`RunnerError`.
        """
        try:
            response = self._client.get(f"/v1/runs/{request_id}/debug")
        except httpx.HTTPError as exc:
            raise RunnerUnavailable("unreachable", f"runner unreachable: {exc}") from exc
        if response.status_code == 404:
            return None
        if response.status_code >= 400:
            try:
                err = response.json().get("error", {})
                code = str(err.get("code", "http_error"))
                message = str(err.get("message", response.text[:300]))
            except Exception:
                code, message = "http_error", response.text[:300]
            raise RunnerError(code, message)
        try:
            return cast(dict[str, Any], response.json())
        except ValueError as exc:
            raise RunnerUnavailable("bad_response", "runner returned invalid JSON") from exc


def default_client() -> RunnerClient:
    return RunnerClient()
