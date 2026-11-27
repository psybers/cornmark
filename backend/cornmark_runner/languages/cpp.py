"""C++ (G++ ) runtime for the code-project runner (ADR 0062).

Mirrors :mod:`cornmark_runner.languages.c`: ``.cpp``/``.cc``/``.cxx``/
``.c++``/``.C`` sources plus C++ header members, archive-relative
source entrypoints containing ``main``, the no-dependencies policy
(delegated to :mod:`cornmark_runner.cdeps`), ``cpp<version>`` sandbox/
env image naming, the ``g++ -c`` compile stage producing per-source
objects under ``/work/build`` with ``main`` renamed per file, and the
``cornmark_runner.cpp_harness`` in-sandbox entry point.

The sandbox image is shared with C (``sandbox.c.Dockerfile`` ships
``g++`` and the baked GoogleTest archive); ``cpp_image_template``
defaults to the same ``c{version}`` tag so ``CODE_PROJECT_CPP_VERSION``
and ``CODE_PROJECT_C_VERSION`` should name the same GCC major.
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

_CPP_VERSION = re.compile(r"^\d+$")

# g++ lives in the standard Debian locations; the package stage's
# minimal PATH already covers it, but exec_env asserts it explicitly
# for the same reason C does (env images inherit docker-commit env).
_TOOLCHAIN_PATH = "/usr/local/bin:/usr/bin:/bin"

# Compile every C++ source under /work/src into a matching .o under
# /work/build. Relative paths are preserved so the harness can map
# objects back to sources (entrypoint/main detection) and link them
# deterministically. Each file's ``main`` is renamed to a per-file
# unique symbol (``cornmark_program_main_<sha1(rel)[:16]>`` — the same
# mapping as ``cpp_harness._main_symbol``/``c_harness._main_symbol``)
# so student entrypoints, harness mains and multi-main projects link
# without any linker-specific flags (ADR 0061/0062). ``find -exec
# sh -c`` runs once per file: POSIX ``sh`` (dash) has no ``read -d``,
# and per-file ``-Dmain`` values differ anyway.
_COMPILE_EXTS = ("*.cpp", "*.cc", "*.cxx", "*.c++")
_FIND_PATTERN = "\\( " + " -o ".join(f"-iname '{e}'" for e in _COMPILE_EXTS) + " -o -name '*.C' \\)"
_COMPILE_SCRIPT = (
    "export PATH=" + _TOOLCHAIN_PATH + "; "
    "cd /work/src && find . -type f " + _FIND_PATTERN + " "
    "-exec sh -c '"
    'f="$1"; rel="${f#./}"; o="/work/build/${rel%.*}.${rel##*.}.o"; '
    # ${rel%.*}.${rel##*.} keeps the extension in the object name
    # (calc.cpp → calc.cpp.o) so foo.cpp and foo.C cannot collide;
    # matches _obj_for_source in c_harness.py. The -Dmain hash input
    # is $rel *with* extension, matching _main_symbol.
    'sym="cornmark_program_main_$(printf "%s" "$rel" | sha1sum | cut -c1-16)"; '
    'mkdir -p "$(dirname "$o")"; '
    'g++ -std=gnu++20 -O0 -g -Wall -Wextra -Dmain="$sym" -I/work/src '
    '-c "$f" -o "$o"'
    "' _ {} \\; || exit 1"
)

# Source members: C++ implementation extensions plus the usual header
# suffixes (``.h`` is common for C++ headers too). ``.C`` (uppercase)
# is the C++ convention on case-sensitive filesystems and is handled
# separately since ``lower()`` would collapse it onto ``.c``.
_SOURCE_EXTS = (".cpp", ".cc", ".cxx", ".c++", ".hpp", ".hh", ".hxx", ".h")
_IMPL_EXTS = (".cpp", ".cc", ".cxx", ".c++")


def _is_cpp_member(filename: str) -> bool:
    lower = filename.lower()
    return lower.endswith(_SOURCE_EXTS) or filename.endswith(".C")


def _is_impl(filename: str) -> bool:
    lower = filename.lower()
    return lower.endswith(_IMPL_EXTS) or filename.endswith(".C")


class CppRuntime(LanguageRuntime):
    name = "cpp"
    source_label = "C++ (.cpp/.cc/.cxx/.hpp/.hh)"

    # -- contract validation -------------------------------------------

    def validate_runtime_version(self, version: str) -> str:
        if not _CPP_VERSION.match(version):
            raise LanguageError("runtime_version must be a GCC major version like '14'.")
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
            or not _is_impl(ep)
        ):
            raise LanguageError(
                "entrypoint must be a safe relative path to a C++ source "
                "(.cpp/.cc/.cxx/.c++/.C) inside the archive."
            )
        return ep

    def is_source_member(self, filename: str) -> bool:
        return _is_cpp_member(filename)

    # -- dependency policy ----------------------------------------------

    def validate_requirements(self, text: str | None) -> list[str]:
        try:
            return _cdeps.validate_dependencies(text)
        except RequirementsError as exc:
            raise LanguageError(str(exc)) from exc

    def requirements_text(self, lines: list[str]) -> str:
        return _cdeps.dependencies_to_text(lines)

    def requirements_filename(self) -> str:
        return "dependencies.txt"

    # -- images ----------------------------------------------------------

    def sandbox_image(self, config: RunnerConfig, runtime_version: str) -> str:
        # C++ shares the C sandbox image (g++ + baked GoogleTest); the
        # template defaults to the same c{version} tag (ADR 0062).
        return config.cpp_image_template.format(version=runtime_version)

    def sandbox_dockerfile(self) -> str:
        # The image cpp resolves is built from the C Dockerfile.
        return "backend/sandbox.c.Dockerfile"

    def environment_image_tag(
        self,
        config: RunnerConfig,
        runtime_version: str,
        req_lines: list[str],
        base_image_id: str,
    ) -> str:
        # C++ has no resolvable dependencies; the tag still hashes the
        # base image ID so sandbox-image rebuilds invalidate cached env
        # images (ADR 0044).
        canonical = "\n".join([*req_lines, f"base:{base_image_id}"])
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
        return f"{config.env_image_prefix}:cpp{runtime_version}-{digest}"

    def environment_build_script(self, config: RunnerConfig, req_lines: list[str]) -> str:
        # No packages to install; the freeze file records the empty
        # resolved set for the env-build record.
        del config, req_lines
        return ": > /work/freeze.txt"

    def freeze_filename(self) -> str:
        return "freeze.txt"

    # -- per-run package stage -------------------------------------------

    def test_runner_requirement(self, config: RunnerConfig) -> str | None:
        # GoogleTest is baked into the shared sandbox image — no
        # per-run pin.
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
        # g++ compiles every C++ source under /work/src into a mirrored
        # .o tree under /work/build so the harness can link per-test
        # binaries. Paths are contract-fixed — parameters accepted for
        # symmetry.
        del src_dir, build_dir
        return ["sh", "-c", _COMPILE_SCRIPT]

    # -- execution stage --------------------------------------------------

    def exec_argv(self) -> list[str]:
        return [
            "python3",
            "/opt/cornmark/cornmark_runner/cpp_harness.py",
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
