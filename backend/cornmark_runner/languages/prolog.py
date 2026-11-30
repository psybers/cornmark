"""SWI-Prolog runtime for the code-project runner (ADR 0094).

Everything Prolog-specific on the execution path lives here: ``.pl`` /
``.plt`` / ``.pro`` source detection, archive-relative
``.pl``/``.plt``/``.pro`` entrypoints containing an ``initialization``
directive that mentions ``main``, the no-dependencies policy (delegated to
:mod:`cornmark_runner.cdeps`), ``prolog<version>`` sandbox/env image
naming, and the :mod:`cornmark_runner.prolog_harness` in-sandbox entry
point. SWI-Prolog compiles to VM bytecode at load time, so there is no
compilation stage — ``compile_argv`` returns ``None``.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from cornmark_runner import cdeps as _cdeps
from cornmark_runner.languages.base import LanguageError, LanguageRuntime
from cornmark_runner.requirements import RequirementsError

if TYPE_CHECKING:
    from cornmark_runner.service import RunnerConfig

_PROLOG_VERSION = re.compile(r"^\d+$")

# swipl lives in the standard Debian location (apt install
# swi-prolog); the package stage's minimal PATH already covers it, but
# exec_env asserts it explicitly for the same reason C/Java do.
_TOOLCHAIN_PATH = "/usr/local/bin:/usr/bin:/bin"

_SOURCE_SUFFIXES = (".pl", ".plt", ".pro")


class PrologRuntime(LanguageRuntime):
    name = "prolog"
    source_label = "Prolog (.pl/.plt/.pro)"

    # -- contract validation -------------------------------------------

    def validate_runtime_version(self, version: str) -> str:
        if not _PROLOG_VERSION.match(version):
            raise LanguageError("runtime_version must be a SWI-Prolog major version like '9'.")
        return version

    def validate_entrypoint(self, entrypoint: str) -> str:
        ep = entrypoint.strip()
        path = PurePosixPath(ep)
        if (
            ep.endswith("/")
            or path.is_absolute()
            or "\\" in ep
            or "\x00" in ep
            or any(part in {"", ".", ".."} for part in path.parts)
            or not ep.lower().endswith(_SOURCE_SUFFIXES)
        ):
            raise LanguageError(
                "entrypoint must be a safe relative path to a .pl, .plt, "
                "or .pro file inside the archive."
            )
        return ep

    def is_source_member(self, filename: str) -> bool:
        return filename.lower().endswith(_SOURCE_SUFFIXES)

    # -- dependency policy ----------------------------------------------

    def validate_requirements(self, text: str | None) -> list[str]:
        try:
            return _cdeps.validate_dependencies(text, label="Prolog")
        except RequirementsError as exc:
            raise LanguageError(str(exc)) from exc

    def requirements_text(self, lines: list[str]) -> str:
        return _cdeps.dependencies_to_text(lines)

    def requirements_filename(self) -> str:
        return "dependencies.txt"

    # -- images ----------------------------------------------------------

    def sandbox_image(self, config: RunnerConfig, runtime_version: str) -> str:
        return config.prolog_image_template.format(version=runtime_version)

    def sandbox_dockerfile(self) -> str:
        return "backend/sandbox.prolog.Dockerfile"

    def environment_image_tag(
        self,
        config: RunnerConfig,
        runtime_version: str,
        req_lines: list[str],
        base_image_id: str,
    ) -> str:
        # Prolog has no resolvable dependencies; the tag still hashes the
        # base image ID so sandbox-image rebuilds (SWI-Prolog/harness
        # changes) invalidate cached env images (ADR 0044).
        canonical = "\n".join([*req_lines, f"base:{base_image_id}"])
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
        return f"{config.env_image_prefix}:prolog{runtime_version}-{digest}"

    def environment_build_script(self, config: RunnerConfig, req_lines: list[str]) -> str:
        # No packages to install; the freeze file records the empty
        # resolved set for the env-build record.
        del config, req_lines
        return ": > /work/freeze.txt"

    def freeze_filename(self) -> str:
        return "freeze.txt"

    # -- per-run package stage -------------------------------------------

    def test_runner_requirement(self, config: RunnerConfig) -> str | None:
        # plunit ships inside SWI-Prolog — no per-run pin.
        return None

    def package_install_script(
        self,
        config: RunnerConfig,
        *,
        system_site: bool,
        extra_requirements: list[str],
    ) -> str:
        # Unreachable in practice: validate_requirements rejects every
        # dependency, so the service never schedules a package stage.
        # Kept total for interface completeness.
        del config, system_site, extra_requirements
        return ": > /work/freeze.txt"

    # -- compilation stage ------------------------------------------------

    def compile_argv(self, *, src_dir: str, build_dir: str) -> list[str] | None:
        # SWI-Prolog compiles clauses to VM bytecode at load time; there
        # is no separate compilation stage (ADR 0094).
        del src_dir, build_dir
        return None

    # -- execution stage --------------------------------------------------

    def exec_argv(self) -> list[str]:
        return [
            "python3",
            "/opt/cornmark/cornmark_runner/prolog_harness.py",
            "/work/spec.json",
        ]

    def exec_env(self) -> list[str]:
        return [
            f"PATH={_TOOLCHAIN_PATH}",
            "PYTHONDONTWRITEBYTECODE=1",
            "PYTHONUNBUFFERED=1",
            "PYTHONPATH=/opt/cornmark",
        ]

    def run_env_interpreter(self, workdir: Path) -> str | None:
        return None

    def run_env_bind(self, workdir: Path) -> tuple[str, str] | None:
        return None
