"""Shared fixtures for project tests."""

from typing import Any

import pytest


@pytest.fixture(autouse=True)
def _stub_env_images(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """ADR 0044: attempts always reference a prebuilt env image.

    Stubbing ``envbuild.environment_image`` to a fixed tag makes every
    published version look built — attempts get ``environment_image``
    in their payload and no ``projects.env_build`` jobs are created —
    without needing a live runner. The real functions are returned so
    env-build tests can restore them via ``monkeypatch.setattr``.
    """
    from apps.projects import envbuild

    originals = {
        "environment_image": envbuild.environment_image,
        "run_environment": envbuild.run_environment,
    }
    monkeypatch.setattr(
        envbuild,
        "environment_image",
        lambda version: "cornmark-runner-env:py3.13-test",
    )
    return originals
