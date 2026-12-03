"""Go runtime for the code-project runner.

Everything Go-specific on the execution path lives here: ``.go`` source
detection, ``.go`` entrypoints that name a ``package main`` file,
``module/path@version`` dependency policy (delegated to
:mod:`cornmark_runner.gomoddeps`), ``go<version>`` sandbox/env image
naming, ``go build`` compilation of the generated module in
``/work/build``, module-cache binds (``/work/gomodcache`` per run,
``/opt/cornmark-go`` for prebuilt env images), and the
``cornmark_runner.go_harness`` in-sandbox entry point.

Submissions are materialized into a single generated module by
``cornmark_runner.goenv`` (student ``go.mod``/``go.sum`` files and
``_test.go`` files are stripped so ``replace`` directives, forged
checksums, and stray test files cannot bypass the pinned proxy or break
the build). The module path is fixed to ``cornmark.local/submission``.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import TYPE_CHECKING

from cornmark_runner import gomoddeps as _gomoddeps
from cornmark_runner.languages.base import LanguageError, LanguageRuntime
from cornmark_runner.requirements import RequirementsError

if TYPE_CHECKING:
    from cornmark_runner.service import RunnerConfig

_GO_VERSION = re.compile(r"^\d+\.\d+$")

_MODULE_PATH = "cornmark.local/submission"
_ENV_DIR = "/opt/cornmark-go"
_GOENV = "/opt/cornmark/cornmark_runner/goenv.py"

# The package/env-build stages replace PATH with a minimal toolchain
# list that excludes the Go locations, so every script exports the full
# toolchain PATH itself.
_TOOLCHAIN_PATH = "/usr/local/go/bin:/usr/local/bin:/usr/bin:/bin"

# Common Go environment for package/env-build/compile stages. The proxy
# env (HTTP_PROXY/HTTPS_PROXY) is injected by the service on the package
# network and honored by the Go HTTP transport; GOPROXY/GOSUMDB pin
# resolution to the approved module index. GOFLAGS=-mod=mod lets
# ``go mod download`` complete go.sum during package stages; compile and
# exec stages tighten it to -mod=readonly.
_GO_ENV = (
    "CGO_ENABLED=0 GOTOOLCHAIN=local GOWORK=off "
    'GOPROXY="https://proxy.golang.org" GOSUMDB="sum.golang.org" '
    'GOCACHE="/tmp/go-cache" GOTMPDIR="/tmp"'
)


def _prepare_cmd(src: str, build: str, *extra: str) -> str:
    args = " ".join(extra)
    return f"python3 {_GOENV} prepare --src {src} --build {build} {args}"


class GoRuntime(LanguageRuntime):
    name = "go"
    source_label = "Go (.go)"

    # -- contract validation -------------------------------------------

    def validate_runtime_version(self, version: str) -> str:
        if not _GO_VERSION.match(version):
            raise LanguageError("runtime_version must look like '1.25'.")
        return version

    def validate_entrypoint(self, entrypoint: str) -> str:
        ep = entrypoint.strip()
        if (
            ep.startswith(("/", "~"))
            or "\\" in ep
            or "\x00" in ep
            or any(part in {"", ".", ".."} for part in ep.split("/"))
            or not ep.endswith(".go")
            or ep.endswith("_test.go")
        ):
            raise LanguageError("entrypoint must be a safe relative .go path inside the archive.")
        return ep

    def is_source_member(self, filename: str) -> bool:
        return filename.lower().endswith(".go")

    # -- dependency policy ----------------------------------------------

    def validate_requirements(self, text: str | None) -> list[str]:
        try:
            return _gomoddeps.validate_dependencies(text)
        except RequirementsError as exc:
            raise LanguageError(str(exc)) from exc

    def requirements_text(self, lines: list[str]) -> str:
        return _gomoddeps.dependencies_to_text(lines)

    def requirements_filename(self) -> str:
        return "dependencies.txt"

    # -- images ----------------------------------------------------------

    def sandbox_image(self, config: RunnerConfig, runtime_version: str) -> str:
        return config.go_image_template.format(version=runtime_version)

    def sandbox_dockerfile(self) -> str:
        return "backend/sandbox.go.Dockerfile"

    def environment_image_tag(
        self,
        config: RunnerConfig,
        runtime_version: str,
        req_lines: list[str],
        base_image_id: str,
    ) -> str:
        canonical = "\n".join([*req_lines, f"base:{base_image_id}", f"module:{_MODULE_PATH}"])
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
        return f"{config.env_image_prefix}:go{runtime_version}-{digest}"

    def freeze_filename(self) -> str:
        return "freeze.txt"

    # -- per-run package stage -------------------------------------------

    def test_runner_requirement(self, config: RunnerConfig) -> str | None:
        # Go's testing package ships with the toolchain — nothing to
        # install per run.
        del config
        return None

    def _module_setup(self, gomodcache: str) -> str:
        """Shell prefix shared by package stages: toolchain env plus
        the file-proxy prefix when a prebuilt env image's module cache
        is present. ``GOPROXY``/``GOSUMDB`` are already exported by
        ``_GO_ENV``; the conditional re-export keeps that attribute."""
        return (
            f"export PATH={_TOOLCHAIN_PATH}; export {_GO_ENV}; "
            f"export GOFLAGS=-mod=mod GOMODCACHE={gomodcache}; "
            f"if [ -d {_ENV_DIR}/gomodcache/cache/download ]; then "
            f'export GOPROXY="file://{_ENV_DIR}/gomodcache/cache/download,'
            'https://proxy.golang.org"; fi; '
        )

    def package_install_script(
        self,
        config: RunnerConfig,
        *,
        system_site: bool,
        extra_requirements: list[str],
    ) -> str:
        del config
        # Instructor requirements come first: goenv dedupes module paths
        # keeping the first spec, so instructor pins win over student
        # extra-package requests for the same module.
        deps_args: list[str] = []
        if system_site:
            deps_args.append(f"--deps {_ENV_DIR}/instructor-deps.txt")
        deps_args.append("--deps /work/dependencies.txt")
        if system_site:
            deps_args.append(f"--sum-seed {_ENV_DIR}/go.sum")
        if extra_requirements:
            deps_args.append("--deps /work/extra-deps.txt")
        script = (
            self._module_setup("/work/gomodcache")
            + _prepare_cmd("/work/src", "/work/build", *deps_args)
            + "; cd /work/build && go mod download && go list -m all > /work/freeze.txt"
        )
        if extra_requirements:
            # Requirement lines are policy-validated (module@version
            # charset only) — safe to embed as single-quoted args.
            lines = " ".join(f"'{r}'" for r in extra_requirements)
            script = f"printf '%s\\n' {lines} > /work/extra-deps.txt; " + script
        return script

    def environment_build_script(self, config: RunnerConfig, req_lines: list[str]) -> str:
        del config, req_lines
        # Env-image module cache and checksums live outside /work so
        # ``docker commit`` captures them (bind-mounted /work content is
        # never committed). The instructor manifest is copied into the
        # image for per-run merges when students add their own modules.
        return (
            f"export PATH={_TOOLCHAIN_PATH}; export {_GO_ENV}; "
            f"export GOFLAGS=-mod=mod GOMODCACHE={_ENV_DIR}/gomodcache; "
            f"mkdir -p {_ENV_DIR}/gomodcache /tmp/empty-src; "
            + _prepare_cmd("/tmp/empty-src", f"{_ENV_DIR}/envmod", "--deps /work/dependencies.txt")
            + f"; cd {_ENV_DIR}/envmod && go mod download "
            "&& go list -m all > /work/freeze.txt; "
            f"cp /work/dependencies.txt {_ENV_DIR}/instructor-deps.txt; "
            # With zero requires `go mod download` may not create
            # go.sum — seed an empty file so per-run --sum-seed always
            # finds one.
            f"if [ -f {_ENV_DIR}/envmod/go.sum ]; then "
            f"cp {_ENV_DIR}/envmod/go.sum {_ENV_DIR}/go.sum; "
            f"else : > {_ENV_DIR}/go.sum; fi"
        )

    # -- compilation stage ------------------------------------------------

    def compile_argv(self, *, src_dir: str, build_dir: str) -> list[str] | None:
        del src_dir, build_dir
        # Materialize the module root (no-op when the package stage
        # already did) and type-check every package. Network is off and
        # GOPROXY=off: all modules must already sit in the read-only
        # module cache bind.
        return [
            "sh",
            "-c",
            f"export PATH={_TOOLCHAIN_PATH}; "
            "export CGO_ENABLED=0 GOTOOLCHAIN=local GOWORK=off GOPROXY=off GOSUMDB=off "
            "GOFLAGS=-mod=readonly GOCACHE=/tmp/go-cache GOTMPDIR=/tmp; "
            "if [ -d /work/gomodcache ]; then export GOMODCACHE=/work/gomodcache; fi; "
            "if [ ! -f /work/build/go.mod ]; then "
            + _prepare_cmd("/work/src", "/work/build", "--deps /work/dependencies.txt")
            + "; fi; cd /work/build && go build ./...",
        ]

    # -- execution stage --------------------------------------------------

    def exec_argv(self) -> list[str]:
        return [
            "python3",
            "/opt/cornmark/cornmark_runner/go_harness.py",
            "/work/spec.json",
        ]

    def exec_env(self) -> list[str]:
        return [
            f"PATH={_TOOLCHAIN_PATH}",
            "CGO_ENABLED=0",
            "GOTOOLCHAIN=local",
            "GOWORK=off",
            "GOFLAGS=-mod=readonly",
            "GOPROXY=off",
            "GOSUMDB=off",
            # GOCACHE holds data only (noexec /tmp is fine); GOTMPDIR
            # must be executable because `go test`/`go build` execute
            # work-dir binaries there.
            "GOCACHE=/tmp/go-cache",
            "GOTMPDIR=/work/jt/gotmp",
            "PYTHONDONTWRITEBYTECODE=1",
            "PYTHONUNBUFFERED=1",
            "PYTHONPATH=/opt/cornmark",
        ]

    def run_env_interpreter(self, workdir: Path) -> str | None:
        return None

    def run_env_bind(self, workdir: Path) -> tuple[str, str] | None:
        gomodcache = workdir / "gomodcache"
        if not gomodcache.is_dir():
            return None
        return (str(gomodcache), "/work/gomodcache:ro")
