"""Racket runtime for the code-project runner (ADR 0088).

Everything Racket-specific on the execution path lives here: ``.rkt``
source detection, ``.rkt`` entrypoints, catalog-package dependency
policy (delegated to :mod:`cornmark_runner.racketpkgs`),
``racket<version>`` sandbox/env image naming, the ``raco make``
compile stage over a writable copy of the sources, ``raco pkg install``
package resolution into a per-run user scope (``PLTADDONDIR`` under
``/work``) or the env image's installation scope, and the
``cornmark_runner.racket_harness`` in-sandbox entry point.

Package installs reach the pkgs.racket-lang.org catalog (and the
git/github sources most catalog entries resolve to) through the
allowlisting proxy — ``raco pkg``/``net/url`` honors the injected
``HTTP_PROXY``/``HTTPS_PROXY`` variables natively.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import TYPE_CHECKING

from cornmark_runner import racketpkgs as _racketpkgs
from cornmark_runner.languages.base import LanguageError, LanguageRuntime
from cornmark_runner.requirements import RequirementsError

if TYPE_CHECKING:
    from cornmark_runner.service import RunnerConfig

_RACKET_VERSION = re.compile(r"^\d+\.\d+(?:\.\d+){0,3}$")

# The package/env-build stages replace PATH with a minimal toolchain
# list; the official racket/racket image installs racket/raco under
# /usr/local/bin, which the minimal PATH already covers — asserted
# explicitly for the same reason Java does (env images inherit
# docker-commit env).
_TOOLCHAIN_PATH = "/usr/local/bin:/usr/bin:/bin"

# Per-run dependency scope: ``raco pkg install`` (user scope) lands
# under PLTADDONDIR/<installation-name>/pkgs. The directory lives in
# the per-request workdir so the package stage can write it and the
# exec stage mounts it read-only; a missing directory is simply an
# empty scope (env-image installation-scope packages are found
# independently of PLTADDONDIR).
_PKG_SCOPE_DIR = "/work/racketpkgs"

_PKG_HOME = (
    "set -e; "
    "export PATH=" + _TOOLCHAIN_PATH + "; "
    f"export HOME=/work/pkg-home PLTADDONDIR={_PKG_SCOPE_DIR}; "
    "mkdir -p /work/pkg-home " + _PKG_SCOPE_DIR + "; "
)

# One ``raco pkg install`` per manifest line so ``--checksum`` pins
# (single-source option) apply per package. ``--auto`` resolves
# dependencies without prompting; ``--no-docs`` skips Scribble doc
# builds. Policy validation upstream guarantees lines are bare
# ``name[:checksum]`` — no flags, URLs, or paths can reach the shell.
_INSTALL_LOOP = (
    'while IFS= read -r line || [ -n "$line" ]; do '
    'case "$line" in ""|\\#*) continue;; esac; '
    "name=${line%%:*}; "
    'if [ "$name" != "$line" ]; then cs=${line#"$name":}; '
    'raco pkg install --auto --no-docs --scope {scope} --checksum "$cs" "$name" || exit 1; '
    "else "
    'raco pkg install --auto --no-docs --scope {scope} "$name" || exit 1; '
    "fi; "
    "done"
)


def _install_loop(scope: str) -> str:
    return _INSTALL_LOOP.replace("{scope}", scope)


class RacketRuntime(LanguageRuntime):
    name = "racket"
    source_label = "Racket (.rkt)"

    # -- contract validation -------------------------------------------

    def validate_runtime_version(self, version: str) -> str:
        if not _RACKET_VERSION.match(version):
            raise LanguageError("runtime_version must be a Racket release like '9.3'.")
        return version

    def validate_entrypoint(self, entrypoint: str) -> str:
        ep = entrypoint.strip()
        if (
            ep.startswith(("/", "~"))
            or "\\" in ep
            or "\x00" in ep
            or any(c.isspace() for c in ep)
            or any(part in {"", ".", ".."} for part in ep.split("/"))
            or not ep.lower().endswith(".rkt")
        ):
            raise LanguageError(
                "entrypoint must be a safe relative path to a Racket module (.rkt) "
                "inside the archive."
            )
        return ep

    def is_source_member(self, filename: str) -> bool:
        return filename.lower().endswith(".rkt")

    # -- dependency policy ----------------------------------------------

    def validate_requirements(self, text: str | None) -> list[str]:
        try:
            return _racketpkgs.validate_dependencies(text)
        except RequirementsError as exc:
            raise LanguageError(str(exc)) from exc

    def requirements_text(self, lines: list[str]) -> str:
        return _racketpkgs.dependencies_to_text(lines)

    def requirements_filename(self) -> str:
        return "dependencies.txt"

    # -- images ----------------------------------------------------------

    def sandbox_image(self, config: RunnerConfig, runtime_version: str) -> str:
        return config.racket_image_template.format(version=runtime_version)

    def sandbox_dockerfile(self) -> str:
        return "backend/sandbox.racket.Dockerfile"

    def environment_image_tag(
        self,
        config: RunnerConfig,
        runtime_version: str,
        req_lines: list[str],
        base_image_id: str,
    ) -> str:
        canonical = "\n".join([*req_lines, f"base:{base_image_id}"])
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
        return f"{config.env_image_prefix}:racket{runtime_version}-{digest}"

    def environment_build_script(self, config: RunnerConfig, req_lines: list[str]) -> str:
        del config, req_lines
        # Env images run as root with a writable rootfs: install into the
        # installation scope so the packages land on the image's default
        # search path and ``docker commit`` captures them (outside
        # /work). ``raco pkg show`` records the resolved set for audit.
        return (
            _PKG_HOME + _install_loop("installation") + " < /work/dependencies.txt; "
            "raco pkg show --all --long > /work/freeze.txt 2>/dev/null || :"
        )

    def freeze_filename(self) -> str:
        return "freeze.txt"

    # -- per-run package stage -------------------------------------------

    def test_runner_requirement(self, config: RunnerConfig) -> str | None:
        # rackunit ships in the base distribution (``-full`` image) — no
        # per-run pin.
        return None

    def package_install_script(
        self,
        config: RunnerConfig,
        *,
        system_site: bool,
        extra_requirements: list[str],
    ) -> str:
        # ``system_site`` has no Racket analog needed here: env-image
        # packages live in the installation scope (always searched) and
        # per-run packages always land in the user scope under
        # PLTADDONDIR — the scopes layer automatically.
        del config, system_site
        script = _PKG_HOME + _install_loop("user") + " < /work/dependencies.txt"
        for req in extra_requirements:
            name, sep, checksum = req.partition(":")
            if sep:
                script += (
                    f" && raco pkg install --auto --no-docs --scope user "
                    f'--checksum "{checksum}" "{name}"'
                )
            else:
                script += f' && raco pkg install --auto --no-docs --scope user "{name}"'
        return script + "; raco pkg show --all --long > /work/freeze.txt 2>/dev/null || :"

    # -- compilation stage ------------------------------------------------

    def compile_argv(self, *, src_dir: str, build_dir: str) -> list[str] | None:
        # ``raco make`` writes compiled/ output next to each source, and
        # /work/src is read-only during compile — so the stage first
        # mirrors the tree into the writable /work/build and compiles
        # there. The exec stage then loads modules (and their .zo
        # bytecode) from /work/build. Paths are contract-fixed —
        # parameters accepted for symmetry.
        del src_dir, build_dir
        return [
            "sh",
            "-c",
            "export PATH=" + _TOOLCHAIN_PATH + "; "
            f"export PLTADDONDIR={_PKG_SCOPE_DIR}; "
            "cp -a /work/src/. /work/build/ && "
            # Student-shipped bytecode is never trusted: ``compiled/``
            # dirs and stray ``*.zo``/``*.dep`` files are removed before
            # ``raco make`` so only harness-produced bytecode can be
            # loaded (a forged ``.dep`` could otherwise make the loader
            # run code that diverges from the reviewed ``.rkt`` source).
            "find /work/build -type d -name compiled -prune -exec rm -rf {} + && "
            "find /work/build -type f \\( -name '*.zo' -o -name '*.dep' \\) -delete && "
            "find /work/build -type f -iname '*.rkt' -print0 "
            "| xargs -0 -r raco make",
        ]

    # -- execution stage --------------------------------------------------

    def exec_argv(self) -> list[str]:
        return [
            "python3",
            "/opt/cornmark/cornmark_runner/racket_harness.py",
            "/work/spec.json",
        ]

    def exec_env(self) -> list[str]:
        return [
            f"PATH={_TOOLCHAIN_PATH}",
            # The sandbox user is unprivileged and the image's HOME
            # points at root's; racket/raco tolerate an unwritable HOME
            # but /tmp (tmpfs) is the safe scratch either way.
            "HOME=/tmp",
            f"PLTADDONDIR={_PKG_SCOPE_DIR}",
            "PYTHONDONTWRITEBYTECODE=1",
            "PYTHONUNBUFFERED=1",
            "PYTHONPATH=/opt/cornmark",
        ]

    def run_env_interpreter(self, workdir: Path) -> str | None:
        return None

    def run_env_bind(self, workdir: Path) -> tuple[str, str] | None:
        pkgs = workdir / "racketpkgs"
        if not pkgs.is_dir():
            return None
        return (str(pkgs), f"{_PKG_SCOPE_DIR}:ro")
