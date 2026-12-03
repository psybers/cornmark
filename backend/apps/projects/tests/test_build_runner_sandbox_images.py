"""Sandbox-image build command (apps/projects)."""

import io
from unittest import mock

import pytest
from django.core.management import call_command
from django.test import override_settings

MODULE = "apps.projects.management.commands.build_runner_sandbox_images"


@pytest.fixture(autouse=True)
def _sandbox_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SANDBOX_TAG_SUFFIX", "-amd64")
    monkeypatch.setenv("SANDBOX_PLATFORM", "linux/amd64")
    monkeypatch.delenv("RUNNER_IMAGE_TEMPLATE", raising=False)


@override_settings(CODE_PROJECT_PYTHON_VERSION="3.11.18")
def test_build_invokes_docker_with_resolved_tag() -> None:
    with mock.patch(f"{MODULE}.subprocess.run") as run:
        call_command(
            "build_runner_sandbox_images",
            language=["python"],
            dry_run=False,
        )
    run.assert_called_once()
    cmd = run.call_args.args[0]
    assert cmd[:2] == ["docker", "build"]
    assert "--platform" in cmd
    assert cmd[cmd.index("--platform") + 1] == "linux/amd64"
    assert "--build-arg" in cmd
    assert "PYTHON_VERSION=3.11.18" in cmd
    assert any(arg.startswith("PYTEST_VERSION=") for arg in cmd)
    assert "-t" in cmd
    assert cmd[cmd.index("-t") + 1] == "cornmark-runner-sandbox:py3.11.18-amd64"
    assert cmd[cmd.index("-f") + 1].endswith("backend/sandbox.python.Dockerfile")


@override_settings(CODE_PROJECT_PYTHON_VERSION="3.11.18")
def test_dry_run_prints_commands_without_docker() -> None:
    out = io.StringIO()
    with mock.patch(f"{MODULE}.subprocess.run") as run:
        call_command(
            "build_runner_sandbox_images",
            language=["python", "cpp"],
            dry_run=True,
            stdout=out,
        )
    run.assert_not_called()
    text = out.getvalue()
    assert "cornmark-runner-sandbox:py3.11.18-amd64" in text
    assert "cornmark-runner-sandbox:c14-amd64" in text
    assert "docker build" in text


def test_cpp_shares_c_image_build() -> None:
    out = io.StringIO()
    call_command("build_runner_sandbox_images", dry_run=True, stdout=out)
    text = out.getvalue()
    # 13 languages, but c/cpp resolve to the same image → 12 builds.
    assert text.count("docker build") == 12
    assert "Skipping cpp" in text
    assert text.count("-t cornmark-runner-sandbox:c14-amd64") == 1
