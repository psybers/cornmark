"""Swift runtime for the code-project runner (ADR 0107).

Everything Swift-specific on the execution path lives here: ``.swift``
source detection, archive-relative ``.swift`` entrypoints (a
``main.swift`` basename carrying top-level code, or a type marked
``@main``), the no-dependencies policy (stdlib + XCTest only —
delegated to :mod:`cornmark_runner.cdeps`), ``swift<version>``
sandbox/env image naming, and the
:mod:`cornmark_runner.swift_harness` in-sandbox entry point.

The service runs a ``swiftc -typecheck`` compile stage for early
``compile_error`` reporting; the harness compiles the real per-test
binaries (function workers, XCTest bundles, CLI executables) inside
the bounded execution container — the same split as Haskell (ADR 0092).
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

# swiftc/swift live in the official toolchain image's standard location;
# exec_env asserts it explicitly for the same reason C/Java do.
_TOOLCHAIN_PATH = "/usr/bin:/bin:/usr/local/bin"

_SWIFT_VERSION = re.compile(r"^\d+(\.\d+)*$")

_SOURCE_SUFFIXES = (".swift",)

# ``swiftc -typecheck`` over every submitted source: catches syntax and
# type errors once per run (the ``compile_error`` contract code refunds
# the attempt and shows the diagnostic) instead of once per test inside
# the execution stage. find -print0 | xargs -0 keeps filenames with
# spaces safe; -maxdepth is unnecessary (rglob-equivalent recursion is
# what the harness uses too).
_COMPILE_SCRIPT = (
    "export PATH=" + _TOOLCHAIN_PATH + "; "
    "export HOME=/tmp/cmhome TMPDIR=/tmp; "
    "mkdir -p /tmp/cmhome /tmp/cm-mc; "
    "cd /work/src && find . -type f -iname '*.swift' -print0 "
    "| xargs -0 swiftc -swift-version 5 -typecheck "
    "-module-cache-path /tmp/cm-mc -module-name Submission"
)


class SwiftRuntime(LanguageRuntime):
    name = "swift"
    source_label = "Swift (.swift)"

    # -- contract validation -------------------------------------------

    def validate_runtime_version(self, version: str) -> str:
        if not _SWIFT_VERSION.match(version):
            raise LanguageError("runtime_version must be a Swift version like '6.4' or '6.4.3'.")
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
                "entrypoint must be a safe relative path to a Swift "
                "source (.swift) file inside the archive."
            )
        return ep

    def is_source_member(self, filename: str) -> bool:
        # A bare ".swift" name is a hidden file, not a source suffix.
        lower = filename.lower()
        return lower.endswith(".swift") and len(lower) > len(".swift")

    # -- dependency policy ----------------------------------------------

    def validate_requirements(self, text: str | None) -> list[str]:
        try:
            return _cdeps.validate_dependencies(text, label="Swift")
        except RequirementsError as exc:
            raise LanguageError(str(exc)) from exc

    def requirements_text(self, lines: list[str]) -> str:
        return _cdeps.dependencies_to_text(lines)

    def requirements_filename(self) -> str:
        return "dependencies.txt"

    # -- images ----------------------------------------------------------

    def sandbox_image(self, config: RunnerConfig, runtime_version: str) -> str:
        return config.swift_image_template.format(version=runtime_version)

    def sandbox_dockerfile(self) -> str:
        return "backend/sandbox.swift.Dockerfile"

    def environment_image_tag(
        self,
        config: RunnerConfig,
        runtime_version: str,
        req_lines: list[str],
        base_image_id: str,
    ) -> str:
        # Swift has no resolvable dependencies; the tag still hashes the
        # base image ID so sandbox-image rebuilds (toolchain/harness
        # changes) invalidate cached env images (ADR 0044).
        canonical = "\n".join([*req_lines, f"base:{base_image_id}"])
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
        return f"{config.env_image_prefix}:swift{runtime_version}-{digest}"

    def environment_build_script(self, config: RunnerConfig, req_lines: list[str]) -> str:
        # No packages to install; the freeze file records the empty
        # resolved set for the env-build record.
        del config, req_lines
        return ": > /work/freeze.txt"

    def freeze_filename(self) -> str:
        return "freeze.txt"

    # -- per-run package stage -------------------------------------------

    def test_runner_requirement(self, config: RunnerConfig) -> str | None:
        # XCTest ships inside the Swift toolchain — no per-run pin.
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
        # Whole-module typecheck only: per-test binaries are compiled by
        # the harness inside the execution stage (function workers,
        # XCTest bundles, and CLI executables have different entry
        # points, so no single artifact covers them all).
        del src_dir, build_dir
        return ["sh", "-c", _COMPILE_SCRIPT]

    # -- execution stage --------------------------------------------------

    def exec_argv(self) -> list[str]:
        return [
            "python3",
            "/opt/cornmark/cornmark_runner/swift_harness.py",
            "/work/spec.json",
        ]

    def exec_env(self) -> list[str]:
        return [
            f"PATH={_TOOLCHAIN_PATH}",
            "PYTHONDONTWRITEBYTECODE=1",
            "PYTHONUNBUFFERED=1",
            "PYTHONPATH=/opt/cornmark",
            "HOME=/tmp/cmhome",
            "TMPDIR=/tmp",
            "XDG_CACHE_HOME=/tmp/cmhome/.cache",
        ]

    def run_env_interpreter(self, workdir: Path) -> str | None:
        return None

    def run_env_bind(self, workdir: Path) -> tuple[str, str] | None:
        return None
