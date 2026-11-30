"""TypeScript (Node.js + tsc) runtime for the code-project runner (ADR 0090).

TypeScript shares the entire JavaScript execution surface — the same
``dependencies.txt`` ``name[@range]`` npm policy (:mod:`cornmark_runner.jsdeps`),
``/work/node_modules`` + ``/opt/cornmark-node`` dependency layout,
``node:test`` unit tests, and the ``jsharness`` worker/tools — so this
runtime subclasses :class:`JavaScriptRuntime` and overrides only what
TypeScript changes:

- ``.ts``/``.mts``/``.cts`` source detection (``.d.ts`` declaration
  files are not runnable source);
- entrypoints may name TS *or* plain-JS files (mixed submissions are
  legal — ``.js`` helpers are copied through the compile stage);
- the ``ts{version}`` sandbox image, which additionally bakes the
  pinned ``typescript`` compiler under ``/opt/cornmark-ts``;
- a real compile stage: ``tsharness/compile.mjs`` transpiles every TS
  source into ``/work/build`` (``.ts``→``.js``, ``.mts``→``.mjs``,
  ``.cts``→``.cjs``; ``.ts`` module kind follows the nearest
  ``package.json`` ``"type"`` exactly like Node) and copies
  non-TS/non-``node_modules`` files verbatim, so the harness executes
  plain JavaScript under ``/work/build``;
- ``exec_argv`` runs ``cornmark_runner.typescript_harness``, which
  discovers exports/entrypoints in the *sources* (CommonJS emit would
  lose ``export default <ident>`` names) and maps them onto the
  compiled tree.
"""

from __future__ import annotations

import hashlib
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from cornmark_runner.languages.base import LanguageError
from cornmark_runner.languages.javascript import JavaScriptRuntime

if TYPE_CHECKING:
    from cornmark_runner.service import RunnerConfig

_TS_SOURCE_EXTS = (".ts", ".mts", ".cts")
# Entrypoints may also name plain-JS files: mixed .ts+.js submissions
# are legal and .js members are copied verbatim into /work/build.
_ENTRYPOINT_EXTS = (".ts", ".mts", ".cts", ".js", ".mjs", ".cjs")
_DECLARATION_SUFFIXES = (".d.ts", ".d.mts", ".d.cts")

_COMPILE_MJS = "/opt/cornmark/cornmark_runner/tsharness/compile.mjs"


class TypeScriptRuntime(JavaScriptRuntime):
    name = "typescript"
    source_label = "TypeScript (.ts/.mts/.cts)"

    # -- contract validation -------------------------------------------

    def validate_entrypoint(self, entrypoint: str) -> str:
        ep = entrypoint.strip()
        path = PurePosixPath(ep)
        if (
            ep.endswith("/")
            or path.is_absolute()
            or "\\" in ep
            or "\x00" in ep
            or any(part in {"", ".", ".."} for part in path.parts)
            or not ep.lower().endswith(_ENTRYPOINT_EXTS)
            # Declaration files are skipped by the compile stage — an
            # entrypoint naming one can never resolve.
            or ep.lower().endswith(_DECLARATION_SUFFIXES)
        ):
            raise LanguageError(
                "entrypoint must be a safe relative path to a "
                ".ts/.mts/.cts/.js/.mjs/.cjs file inside the archive "
                "(declaration .d.ts files are not runnable)."
            )
        return ep

    def is_source_member(self, filename: str) -> bool:
        lower = filename.lower()
        return lower.endswith(_TS_SOURCE_EXTS) and not lower.endswith(_DECLARATION_SUFFIXES)

    # -- images ----------------------------------------------------------

    def sandbox_image(self, config: RunnerConfig, runtime_version: str) -> str:
        return config.typescript_image_template.format(version=runtime_version)

    def sandbox_dockerfile(self) -> str:
        return "backend/sandbox.typescript.Dockerfile"

    def environment_image_tag(
        self,
        config: RunnerConfig,
        runtime_version: str,
        req_lines: list[str],
        base_image_id: str,
    ) -> str:
        # Same inputs as JavaScript (the toolchain is pinned by the base
        # image, whose content ID is hashed in) but a distinct ``ts``
        # tag prefix so env images never collide across languages.
        canonical = "\n".join([*req_lines, f"base:{base_image_id}"])
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
        return f"{config.env_image_prefix}:ts{runtime_version}-{digest}"

    # -- compilation stage ------------------------------------------------

    def compile_argv(self, *, src_dir: str, build_dir: str) -> list[str] | None:
        # Transpile-only tsc via the trusted helper baked into the image:
        # /work/src is read-only, /work/build is the writable artifact
        # dir mounted read-only into the execution stage.
        return ["node", _COMPILE_MJS, "src", src_dir, build_dir]

    # -- execution stage --------------------------------------------------

    def exec_argv(self) -> list[str]:
        return [
            "python3",
            "/opt/cornmark/cornmark_runner/typescript_harness.py",
            "/work/spec.json",
        ]

    def run_env_interpreter(self, workdir: Path) -> str | None:
        return None


# Re-exported for tests/consumers that need the extension tables.
SOURCE_EXTS = _TS_SOURCE_EXTS
ENTRYPOINT_EXTS = _ENTRYPOINT_EXTS
