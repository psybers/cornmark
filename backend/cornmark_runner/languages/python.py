"""CPython runtime for the code-project runner.

Everything Python-specific on the execution path lives here: ``.py``
source detection, ``.py`` entrypoints, PEP 508 ``requirements.txt``
policy (delegated to :mod:`cornmark_runner.requirements`), pip/venv
install and freeze commands, pytest pinning for ``unit_test`` kinds,
``py<version>`` sandbox/env image naming, and the
``cornmark_runner.harness`` in-sandbox entry point.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import TYPE_CHECKING

from cornmark_runner import requirements as _requirements
from cornmark_runner.languages.base import LanguageError, LanguageRuntime

if TYPE_CHECKING:
    from cornmark_runner.service import RunnerConfig

_PYTHON_VERSION = re.compile(r"^\d+\.\d+(?:\.\d+)?$")


class PythonRuntime(LanguageRuntime):
    name = "python"
    source_label = "Python (.py)"

    # -- contract validation -------------------------------------------

    def validate_runtime_version(self, version: str) -> str:
        if not _PYTHON_VERSION.match(version):
            raise LanguageError("runtime_version must look like '3.13'.")
        return version

    def validate_entrypoint(self, entrypoint: str) -> str:
        ep = entrypoint.strip()
        if (
            ep.startswith(("/", "~"))
            or "\\" in ep
            or "\x00" in ep
            or any(part == ".." for part in ep.split("/"))
            or not ep.endswith(".py")
        ):
            raise LanguageError("entrypoint must be a safe relative .py path inside the archive.")
        return ep

    def is_source_member(self, filename: str) -> bool:
        return filename.lower().endswith(".py")

    # -- dependency policy ----------------------------------------------

    def validate_requirements(self, text: str | None) -> list[str]:
        try:
            return _requirements.validate_requirements(text)
        except _requirements.RequirementsError as exc:
            raise LanguageError(str(exc)) from exc

    def requirements_text(self, lines: list[str]) -> str:
        return _requirements.requirements_to_text(lines)

    def requirements_filename(self) -> str:
        return "requirements.txt"

    # -- images ----------------------------------------------------------

    def sandbox_image(self, config: RunnerConfig, runtime_version: str) -> str:
        return config.image_template.format(version=runtime_version)

    def sandbox_dockerfile(self) -> str:
        return "backend/sandbox.python.Dockerfile"

    def environment_image_tag(
        self,
        config: RunnerConfig,
        runtime_version: str,
        req_lines: list[str],
        base_image_id: str,
    ) -> str:
        canonical = "\n".join(
            [
                *req_lines,
                # pytest ships in every env image; the pin is part of the
                # cache key so RUNNER_PYTEST_VERSION bumps force rebuilds.
                f"pytest=={config.pytest_version}",
                f"base:{base_image_id}",
            ]
        )
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
        return f"{config.env_image_prefix}:py{runtime_version}-{digest}"

    def environment_build_script(self, config: RunnerConfig, req_lines: list[str]) -> str:
        return (
            "pip install --no-cache-dir -r /work/requirements.txt"
            f' && pip install --no-cache-dir "pytest=={config.pytest_version}"'
            f" && pip freeze > /work/{self.freeze_filename()}"
        )

    def freeze_filename(self) -> str:
        return "freeze.txt"

    # -- per-run package stage -------------------------------------------

    def test_runner_requirement(self, config: RunnerConfig) -> str | None:
        return f"pytest=={config.pytest_version}"

    def package_install_script(
        self,
        config: RunnerConfig,
        *,
        system_site: bool,
        extra_requirements: list[str],
    ) -> str:
        venv_flag = " --system-site-packages" if system_site else ""
        script = (
            f"python -m venv{venv_flag} /work/venv && "
            f"/work/venv/bin/pip install --no-cache-dir -r /work/{self.requirements_filename()}"
        )
        for req in extra_requirements:
            script += f' && /work/venv/bin/pip install --no-cache-dir "{req}"'
        return script

    # -- compilation stage ------------------------------------------------

    def compile_argv(self, *, src_dir: str, build_dir: str) -> list[str] | None:
        # CPython submissions run interpreted — there is no compilation
        # step, so the service skips the stage entirely.
        return None

    # -- execution stage --------------------------------------------------

    def exec_argv(self) -> list[str]:
        return ["python", "-m", "cornmark_runner.harness", "/work/spec.json"]

    def exec_env(self) -> list[str]:
        return [
            "PYTHONDONTWRITEBYTECODE=1",
            "PYTHONUNBUFFERED=1",
            "PYTHONPATH=/opt/cornmark",
        ]

    def run_env_interpreter(self, workdir: Path) -> str | None:
        if (workdir / "venv" / "bin" / "python").exists():
            return "/work/venv/bin/python"
        return None

    def run_env_bind(self, workdir: Path) -> tuple[str, str] | None:
        venv = workdir / "venv"
        if self.run_env_interpreter(workdir) is None:
            return None
        return (str(venv), "/work/venv:ro")
