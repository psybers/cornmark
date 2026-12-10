"""Haskell (GHC/cabal-install) runtime for the code-project runner (ADR 0092).

Mirrors the other compiled-language adapters: ``.hs`` source detection,
``.hs`` entrypoints containing ``main :: IO ()``, Hackage dependency
policy (delegated to :mod:`cornmark_runner.hdeps`), ``haskell{version}``
sandbox/env image naming, ``ghc``/``runghc`` package environments under
``/work/home`` for per-run installs and ``/opt/cornmark-haskell`` for
committed env images, and the ``cornmark_runner.haskell_harness``
in-sandbox entry point.

There is no service-level compile stage: the harness compiles a
generated ``Main`` wrapper per CLI case set, per function worker, and
per HUnit suite so student modules are only ever built inside the same
bounded execution container.
"""

from __future__ import annotations

import hashlib
import re
import shlex
from pathlib import Path
from typing import TYPE_CHECKING

from cornmark_runner import hdeps as _hdeps
from cornmark_runner.languages.base import LanguageError, LanguageRuntime
from cornmark_runner.requirements import RequirementsError

if TYPE_CHECKING:
    from cornmark_runner.service import RunnerConfig

_GHC_VERSION = re.compile(r"^\d+\.\d+\.\d+$")

# Toolchain PATH is stable because sandbox.haskell.Dockerfile symlinks
# the GHC/cabal binaries into /opt/cornmark-haskell/bin (env images can
# inherit the env-build container's stripped environment).
_TOOLCHAIN_PATH = "/opt/cornmark-haskell/bin:/usr/local/bin:/usr/bin:/bin"

# Framework pins are part of the env-image cache key and the per-run
# package stage for kinds that need them (HUnit for unit_test, aeson
# for the function worker's tagged-JSON protocol).
HUNIT_TARGET = "HUnit-1.6.2.0"
AESON_TARGET = "aeson-2.2.5.1"

_ENV_ROOT = "/opt/cornmark-haskell"
_ENV_FILE = f"{_ENV_ROOT}/cornmark.environment"
_ENV_STORE = f"{_ENV_ROOT}/store"
_ENV_CABAL = f"{_ENV_ROOT}/cabal"
_ENV_HOME = f"{_ENV_ROOT}/home"
_ENV_CACHE = f"{_ENV_ROOT}/cache"

_RUN_HOME = "/work/home"
_RUN_ENV_FILE = f"{_RUN_HOME}/cornmark.environment"
_RUN_STORE = f"{_RUN_HOME}/store"
_RUN_CABAL = f"{_RUN_HOME}/cabal"
_RUN_CACHE = f"{_RUN_HOME}/cache"


def _cabal_env_script(*, home: str, cabal_dir: str, store: str, cache: str, env_file: str) -> str:
    return (
        "set -e; "
        f"export PATH={_TOOLCHAIN_PATH} HOME={home} CABAL_DIR={cabal_dir} "
        f"XDG_CACHE_HOME={cache} TMPDIR=/tmp; "
        f"mkdir -p {home} {store} {cabal_dir} {cache}; "
        "cabal update; "
    )


def _install_targets(targets: list[str], *, env_file: str, store: str) -> str:
    quoted = " ".join(shlex.quote(t) for t in targets)
    return (
        # -j2 caps parallel GHC builds: the sandbox memory bound is far
        # below what $ncpus concurrent compiles need (observed SIGKILLs
        # at the default 512m during live verification).
        f"cabal --store-dir={store} install -j2 --lib --package-env={env_file} {quoted}; "
        f"(cabal list --installed --package-env={env_file} > /work/freeze.txt 2>/dev/null) "
        f"|| cat {env_file} > /work/freeze.txt"
    )


class HaskellRuntime(LanguageRuntime):
    name = "haskell"
    source_label = "Haskell (.hs)"

    # -- contract validation -------------------------------------------

    def validate_runtime_version(self, version: str) -> str:
        if not _GHC_VERSION.match(version):
            raise LanguageError("runtime_version must be a GHC version like '9.12.4'.")
        return version

    def validate_entrypoint(self, entrypoint: str) -> str:
        ep = entrypoint.strip()
        parts = ep.split("/")
        if (
            ep.endswith("/")
            or ep.startswith("/")
            or "\\" in ep
            or "\x00" in ep
            or any(part in {"", ".", ".."} for part in parts)
            or not ep.lower().endswith(".hs")
        ):
            raise LanguageError(
                "entrypoint must be a safe relative path to a Haskell source "
                "(.hs) inside the archive."
            )
        return ep

    def is_source_member(self, filename: str) -> bool:
        return filename.lower().endswith(".hs")

    # -- dependency policy ----------------------------------------------

    def validate_requirements(self, text: str | None) -> list[str]:
        try:
            return _hdeps.validate_dependencies(text)
        except RequirementsError as exc:
            raise LanguageError(str(exc)) from exc

    def requirements_text(self, lines: list[str]) -> str:
        return _hdeps.dependencies_to_text(lines)

    def requirements_filename(self) -> str:
        return "dependencies.txt"

    # -- images ----------------------------------------------------------

    def sandbox_image(self, config: RunnerConfig, runtime_version: str) -> str:
        return config.haskell_image_template.format(version=runtime_version)

    def sandbox_dockerfile(self) -> str:
        return "backend/sandbox.haskell.Dockerfile"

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
                f"hunit:{HUNIT_TARGET}",
                f"aeson:{AESON_TARGET}",
                f"base:{base_image_id}",
            ]
        )
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
        return f"{config.env_image_prefix}:haskell{runtime_version}-{digest}"

    def environment_build_script(self, config: RunnerConfig, req_lines: list[str]) -> str:
        del config
        targets = [_hdeps.cabal_target(line) for line in req_lines]
        targets += [HUNIT_TARGET, AESON_TARGET]
        return _cabal_env_script(
            home=_ENV_HOME,
            cabal_dir=_ENV_CABAL,
            store=_ENV_STORE,
            cache=_ENV_CACHE,
            env_file=_ENV_FILE,
        ) + _install_targets(targets, env_file=_ENV_FILE, store=_ENV_STORE)

    def freeze_filename(self) -> str:
        return "freeze.txt"

    # -- per-run package stage -------------------------------------------

    def test_runner_requirement(self, config: RunnerConfig) -> str | None:
        # Pins are kind-dependent; see test_runner_requirements.
        del config
        return None

    def test_runner_requirements(self, config: RunnerConfig, kinds: set[str]) -> list[str]:
        del config
        reqs: list[str] = []
        if "unit_test" in kinds:
            reqs.append(HUNIT_TARGET)
        if "function" in kinds:
            reqs.append(AESON_TARGET)
        return reqs

    def test_runner_in_environment_image(self, config: RunnerConfig) -> bool:
        # Env images carry the instructor set for publish-time
        # validation, but runs resolve one merged Cabal environment per
        # attempt — the framework pins must be installed there too.
        del config
        return False

    def package_install_script(
        self,
        config: RunnerConfig,
        *,
        system_site: bool,
        extra_requirements: list[str],
    ) -> str:
        del config
        # ``system_site`` marks a run on a prebuilt env image: seed the
        # per-run Cabal store, package index, and download cache from
        # /opt/cornmark-haskell so ``cabal install`` reuses the image's
        # compiled units instead of rebuilding the instructor+framework
        # closure from source on every attempt (ADR 0092). Each seed is
        # copied to a sibling path and renamed so a partial copy never
        # replaces a good store; failures fall back to a cold install.
        seed = ""
        if system_site:
            seed = f"mkdir -p {_RUN_HOME}; " + "".join(
                f"if [ -d {src} ]; then "
                f"(cp -a {src} {dst}.partial && mv {dst}.partial {dst}) || true; fi; "
                for src, dst in (
                    (f"{_ENV_STORE}", _RUN_STORE),
                    (f"{_ENV_CABAL}", _RUN_CABAL),
                    (f"{_ENV_CACHE}", _RUN_CACHE),
                )
            )
        # req_lines are not passed separately; the normalized manifest on
        # disk is the source of truth, converted in shell to the
        # ``name-version`` form ``cabal install --lib`` expects.
        target_expr = (
            "T=$(while IFS= read -r line; do "
            '[ -z "$line" ] && continue; '
            "n=${line%%==*}; v=${line#*==}; "
            'if [ "$v" = "$line" ]; then printf "%s " "$n"; '
            'else printf "%s-%s " "$n" "$v"; fi; done < /work/dependencies.txt); '
        )
        extras = " ".join(shlex.quote(req) for req in extra_requirements)
        if extras:
            target_expr += f'T="$T {extras}"; '
        return (
            "set -e; "
            + seed
            + f"export PATH={_TOOLCHAIN_PATH} HOME={_RUN_HOME} CABAL_DIR={_RUN_CABAL} "
            f"XDG_CACHE_HOME={_RUN_CACHE} TMPDIR=/tmp; "
            f"mkdir -p {_RUN_HOME} {_RUN_STORE} {_RUN_CABAL} {_RUN_CACHE}; "
            # A seeded package index is trusted (built into the env
            # image); skip the per-attempt index refresh when present.
            "[ -e /work/home/cabal/packages/hackage.haskell.org/01-index.tar ] "
            "|| cabal update; " + target_expr + f"cabal --store-dir={_RUN_STORE} install -j2 "
            f"--lib --package-env={_RUN_ENV_FILE} $T; "
            f"(cabal list --installed --package-env={_RUN_ENV_FILE} "
            f"> /work/freeze.txt 2>/dev/null) "
            f"|| cat {_RUN_ENV_FILE} > /work/freeze.txt"
        )

    def sandbox_memory(self, config: RunnerConfig) -> str | None:
        return config.haskell_memory

    def package_timeout_seconds(self, config: RunnerConfig) -> int:
        return config.haskell_package_timeout_seconds

    # -- compilation stage ------------------------------------------------

    def compile_argv(self, *, src_dir: str, build_dir: str) -> list[str] | None:
        # The harness compiles generated Main/worker wrappers per test;
        # there is no whole-submission compile stage (ADR 0092).
        del src_dir, build_dir
        return None

    # -- execution stage --------------------------------------------------

    def exec_argv(self) -> list[str]:
        return [
            "python3",
            "/opt/cornmark/cornmark_runner/haskell_harness.py",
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
        home = workdir / "home"
        if not (home / "cornmark.environment").is_file():
            return None
        return (str(home), "/work/home:ro")
