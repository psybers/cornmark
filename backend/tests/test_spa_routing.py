"""Same-origin routing tests: SPA fallback, API 404 envelope, smoke task."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from django.test import Client, override_settings

from apps.core.tasks import smoke


@pytest.fixture
def spa_client(tmp_path: Path) -> Iterator[Client]:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text(
        '<!doctype html><html><body><div id="root"></div></body></html>'
    )
    with override_settings(FRONTEND_DIST_DIR=dist):
        yield Client()


def test_spa_fallback_serves_index_for_deep_link(spa_client: Client) -> None:
    response = spa_client.get("/courses/42/exams")
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/html")
    assert b'id="root"' in response.content


def test_spa_fallback_does_not_cache_index(spa_client: Client) -> None:
    response = spa_client.get("/")
    assert response["Cache-Control"] == "no-cache"


def test_api_miss_returns_json_error_envelope(spa_client: Client) -> None:
    response = spa_client.get("/api/v1/does-not-exist/")
    assert response.status_code == 404
    assert response["Content-Type"].startswith("application/json")
    body = response.json()
    assert body["code"] == "not_found"
    assert body["request_id"] == response["X-Request-ID"]


def test_api_prefix_is_not_intercepted_by_spa(spa_client: Client) -> None:
    response = spa_client.get("/api/v1/health/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_spa_fallback_rejects_non_get(spa_client: Client) -> None:
    response = spa_client.post("/courses/42")
    assert response.status_code == 405


def test_smoke_task_returns_fixed_payload() -> None:
    assert smoke.run() == {"status": "ok", "task": "core.smoke"}
