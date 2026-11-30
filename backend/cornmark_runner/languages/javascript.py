"""JavaScript (Node.js) runtime for the code-project runner (ADR 0088).

Everything JavaScript-specific on the execution path lives here:
``.js``/``.mjs``/``.cjs`` source detection, archive-relative entrypoints,
npm ``name[@range]`` dependency policy (delegated to
:mod:`cornmark_runner.jsdeps`), ``js<version>`` sandbox/env image
naming, npm-based dependency installation, and the
``cornmark_runner.javascript_harness`` in-sandbox entry point.

Dependency layout: ``npm install`` always targets a generated
``package.json`` — ``/work/package.json`` → ``/work/node_modules`` for
per-run installs (bind-mounted read-only into the execution stage), and
``/opt/cornmark-node`` → ``/opt/cornmark-node/node_modules`` for
prebuilt env images, exposed to submissions through a committed
``/node_modules`` symlink. Node's upward ``node_modules`` walk from
``/work/src`` checks ``/work/node_modules`` before ``/node_modules``, so
student-added packages shadow env-image packages exactly like a venv
layers over system site-packages.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from cornmark_runner import jsdeps as _jsdeps
from cornmark_runner.languages.base import LanguageError, LanguageRuntime
from cornmark_runner.requirements import RequirementsError

if TYPE_CHECKING:
    from cornmark_runner.service import RunnerConfig

_NODE_VERSION = re.compile(r"^\d+$")
_SOURCE_EXTS = (".js", ".mjs", ".cjs")

# npm lives in the official image's /usr/local/bin; the package/env-build
# stages replace PATH with a minimal toolchain list, so every script
# exports the full toolchain PATH itself (same rule as Java).
_TOOLCHAIN_PATH = "/usr/local/bin:/usr/bin:/bin"

_TOOLS = "/opt/cornmark/cornmark_runner/jsharness/tools.mjs"

# npm ignores HTTP_PROXY/HTTPS_PROXY; it only honors proxy settings from
# .npmrc / npm_config_* env. Both install stages write a project .npmrc
# derived from the proxy env the service injects (the file lives under
# the stage's working directory — /work or /opt/cornmark-node — never in
# committed student-visible state beyond the env image's own dir).
_NPMRC = (
    'P="${HTTPS_PROXY:-${HTTP_PROXY:-}}"; '
    'if [ -n "$P" ]; then printf \'proxy=%s\\nhttps-proxy=%s\\n\' "$P" "$P" > .npmrc; fi; '
)

# npm's cache must live on writable scratch: the package stage runs with
# a read-only rootfs, so a baked /opt path would fail there.
_NPM_CACHE = "npm_config_cache=/tmp/npm-cache"

_NPM_INSTALL = "npm install --omit=dev --no-audit --no-fund --loglevel=error --package-lock=false"


class JavaScriptRuntime(LanguageRuntime):
    name = "javascript"
    source_label = "JavaScript (.js/.mjs/.cjs)"

    # -- contract validation -------------------------------------------

    def validate_runtime_version(self, version: str) -> str:
        if not _NODE_VERSION.match(version):
            raise LanguageError("runtime_version must be a Node.js major version like '22'.")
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
            or not ep.lower().endswith(_SOURCE_EXTS)
        ):
            raise LanguageError(
                "entrypoint must be a safe relative path to a "
                ".js/.mjs/.cjs file inside the archive."
            )
        return ep

    def is_source_member(self, filename: str) -> bool:
        return filename.lower().endswith(_SOURCE_EXTS)

    # -- dependency policy ----------------------------------------------

    def validate_requirements(self, text: str | None) -> list[str]:
        try:
            return _jsdeps.validate_dependencies(text)
        except RequirementsError as exc:
            raise LanguageError(str(exc)) from exc

    def requirements_text(self, lines: list[str]) -> str:
        return _jsdeps.dependencies_to_text(lines)

    def requirements_filename(self) -> str:
        return "dependencies.txt"

    # -- images ----------------------------------------------------------

    def sandbox_image(self, config: RunnerConfig, runtime_version: str) -> str:
        return config.javascript_image_template.format(version=runtime_version)

    def sandbox_dockerfile(self) -> str:
        return "backend/sandbox.javascript.Dockerfile"

    def environment_image_tag(
        self,
        config: RunnerConfig,
        runtime_version: str,
        req_lines: list[str],
        base_image_id: str,
    ) -> str:
        # The Node/npm toolchain is pinned by the base image, whose
        # content ID is already hashed in — no extra resolver pin.
        canonical = "\n".join([*req_lines, f"base:{base_image_id}"])
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
        return f"{config.env_image_prefix}:js{runtime_version}-{digest}"

    def environment_build_script(self, config: RunnerConfig, req_lines: list[str]) -> str:
        del config, req_lines
        # Env-image deps live outside /work so ``docker commit`` captures
        # them (bind-mounted /work content is never committed). They are
        # exposed to submissions through the committed /node_modules
        # symlink — see the module docstring for resolution order.
        return (
            "set -e; "
            f"export PATH={_TOOLCHAIN_PATH}; "
            "mkdir -p /opt/cornmark-node; "
            f"node {_TOOLS} manifest /opt/cornmark-node/package.json /work/dependencies.txt; "
            "cd /opt/cornmark-node; "
            f"{_NPMRC}"
            f"{_NPM_CACHE} {_NPM_INSTALL}; "
            # The generated .npmrc embeds the internal proxy URL; drop it
            # so it is not committed into the env image layers.
            "rm -f .npmrc; "
            "ln -sfn /opt/cornmark-node/node_modules /node_modules; "
            f"node {_TOOLS} freeze /opt/cornmark-node/node_modules > /work/freeze.txt"
        )

    def freeze_filename(self) -> str:
        return "freeze.txt"

    # -- per-run package stage -------------------------------------------

    def test_runner_requirement(self, config: RunnerConfig) -> str | None:
        # node:test is built into the Node runtime — no per-run pin.
        return None

    def package_install_script(
        self,
        config: RunnerConfig,
        *,
        system_site: bool,
        extra_requirements: list[str],
    ) -> str:
        del config
        # ``system_site`` needs no special handling: env-image project
        # deps resolve through the committed /node_modules symlink and
        # always lose to /work/node_modules in Node's upward walk, so
        # student-added requirements simply install on top.
        del system_site
        extra = ""
        if extra_requirements:
            # Spec lines cannot contain quotes (jsdeps policy), so
            # single-quoting each is safe.
            args = " ".join(f"'{line}'" for line in extra_requirements)
            extra = f"printf '%s\\n' {args} > /work/extra-deps.txt && EXTRA=/work/extra-deps.txt; "
        return (
            "set -e; "
            f"export PATH={_TOOLCHAIN_PATH}; EXTRA=; "
            f"{extra}"
            f"node {_TOOLS} manifest /work/package.json /work/dependencies.txt $EXTRA; "
            "cd /work; "
            f"{_NPMRC}"
            f"{_NPM_CACHE} {_NPM_INSTALL}; "
            f"node {_TOOLS} freeze /work/node_modules > /work/freeze.txt"
        )

    # -- compilation stage ------------------------------------------------

    def compile_argv(self, *, src_dir: str, build_dir: str) -> list[str] | None:
        # Node.js submissions run interpreted — there is no compilation
        # step, so the service skips the stage entirely.
        return None

    # -- execution stage --------------------------------------------------

    def exec_argv(self) -> list[str]:
        return [
            "python3",
            "/opt/cornmark/cornmark_runner/javascript_harness.py",
            "/work/spec.json",
        ]

    def exec_env(self) -> list[str]:
        return [
            # Env images are ``docker commit`` snapshots of the
            # env-build container, whose env carries the package
            # stage's minimal PATH — set PATH explicitly so exec
            # containers never depend on the baked image env (the Java
            # PATH bug is the cautionary example).
            f"PATH={_TOOLCHAIN_PATH}",
            "PYTHONDONTWRITEBYTECODE=1",
            "PYTHONUNBUFFERED=1",
            "PYTHONPATH=/opt/cornmark",
        ]

    def run_env_interpreter(self, workdir: Path) -> str | None:
        # Node itself is the interpreter; per-run deps never replace it.
        return None

    def run_env_bind(self, workdir: Path) -> tuple[str, str] | None:
        node_modules = workdir / "node_modules"
        if not node_modules.is_dir():
            return None
        return (str(node_modules), "/work/node_modules:ro")
