"""Java (OpenJDK) runtime for the code-project runner.

Everything Java-specific on the execution path lives here: ``.java``
source detection, dotted-class-name entrypoints, Maven-coordinate
dependency policy (delegated to :mod:`gradely_runner.maven`),
``java<version>`` sandbox/env image naming, ``javac`` compilation into
``/work/build`` (the language's first consumer of the compile stage),
Maven-based jar resolution into ``/work/libs`` (per-run) and
``/opt/gradely-libs`` (prebuilt env images), and the
``gradely_runner.java_harness`` in-sandbox entry point.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import TYPE_CHECKING

from gradely_runner import maven as _maven
from gradely_runner.languages.base import LanguageError, LanguageRuntime
from gradely_runner.requirements import RequirementsError

if TYPE_CHECKING:
    from gradely_runner.service import RunnerConfig

_JAVA_VERSION = re.compile(r"^\d+$")
# Maven coordinates for the test framework. JUnit ships inside the
# sandbox image's baked /opt/gradely-java directory (fetched at image
# build), so — unlike pytest for Python — no per-run install is needed
# and ``test_runner_requirement`` stays None.
_JAVA_DEPS_DIR = "/work/libs"
_ENV_DEPS_DIR = "/opt/gradely-libs"

# Shared classpath fragment used by compile/exec stages and the harness:
# compiled student classes, per-run dep jars, env-image dep jars, and the
# baked JUnit console-standalone jar (unit tests).
CLASSPATH = (
    f"/work/build:{_JAVA_DEPS_DIR}/*:{_ENV_DEPS_DIR}/*:/opt/gradely-java/junit-standalone.jar"
)

# The package/env-build stages replace PATH with a minimal toolchain
# list that excludes the JDK/Maven locations, so every script exports
# the full toolchain PATH itself.
_TOOLCHAIN_PATH = "/opt/java/openjdk/bin:/opt/maven/bin:/usr/local/bin:/usr/bin:/bin"

# javac argfile-free invocation: ``find -exec … {} +`` batches ALL
# sources into a single javac call (cross-file references resolve) while
# staying safe for filenames containing whitespace.
_COMPILE_SCRIPT = (
    f"export PATH={_TOOLCHAIN_PATH}; "
    "find /work/src -type f -iname '*.java' -exec "
    f"javac -encoding UTF-8 -nowarn -cp '{CLASSPATH}' -d /work/build {{}} +"
)

# Maven opts derived from the proxy env the service injects: the JVM
# does not honor HTTP_PROXY/HTTPS_PROXY itself, so translate them into
# the standard proxy system properties for Maven's HTTP transport.
_PROXY_OPTS = (
    "export PATH=" + _TOOLCHAIN_PATH + "; "
    'P="${HTTPS_PROXY:-${HTTP_PROXY:-}}"; '
    'H="${P#http://}"; H="${H#https://}"; '
    # -Dmaven.repo.local keeps the local repo inside writable /work —
    # the sandbox user has no usable $HOME, and env-build bind mounts
    # mean /work/m2 content is never committed into the image.
    'MAVEN_OPTS="-Dmaven.repo.local=/work/m2 -Dhttp.proxyHost=${H%%:*} '
    "-Dhttp.proxyPort=${H##*:} -Dhttps.proxyHost=${H%%:*} "
    '-Dhttps.proxyPort=${H##*:}"; export MAVEN_OPTS'
)

_MAVEN_DEP_PLUGIN = "3.8.1"

_POM_PREFIX = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<project xmlns="http://maven.apache.org/POM/4.0.0">'
    "<modelVersion>4.0.0</modelVersion>"
    "<groupId>gradely</groupId><artifactId>deps</artifactId>"
    "<version>1</version><packaging>jar</packaging><dependencies>"
)
_POM_SUFFIX = "</dependencies></project>"


class JavaRuntime(LanguageRuntime):
    name = "java"
    source_label = "Java (.java)"

    # -- contract validation -------------------------------------------

    def validate_runtime_version(self, version: str) -> str:
        if not _JAVA_VERSION.match(version):
            raise LanguageError("runtime_version must be a JDK feature release like '25'.")
        return version

    def validate_entrypoint(self, entrypoint: str) -> str:
        ep = entrypoint.strip()
        if (
            ep.endswith(".class")
            or ep.startswith(("/", "~"))
            or "\\" in ep
            or "\x00" in ep
            or any(part in {"", ".", ".."} for part in ep.split("."))
            or not re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*(\.[A-Za-z_$][A-Za-z0-9_$]*)*", ep)
        ):
            raise LanguageError(
                "entrypoint must be a safe dotted Java class name inside the archive."
            )
        return ep

    def is_source_member(self, filename: str) -> bool:
        return filename.lower().endswith(".java")

    # -- dependency policy ----------------------------------------------

    def validate_requirements(self, text: str | None) -> list[str]:
        try:
            return _maven.validate_dependencies(text)
        except RequirementsError as exc:
            raise LanguageError(str(exc)) from exc

    def requirements_text(self, lines: list[str]) -> str:
        return _maven.dependencies_to_text(lines)

    def requirements_filename(self) -> str:
        return "dependencies.txt"

    # -- images ----------------------------------------------------------

    def sandbox_image(self, config: RunnerConfig, runtime_version: str) -> str:
        return config.java_image_template.format(version=runtime_version)

    def sandbox_dockerfile(self) -> str:
        return "backend/sandbox.java.Dockerfile"

    def environment_image_tag(
        self,
        config: RunnerConfig,
        runtime_version: str,
        req_lines: list[str],
        base_image_id: str,
    ) -> str:
        canonical = "\n".join(
            [*req_lines, f"base:{base_image_id}", f"resolver:{_MAVEN_DEP_PLUGIN}"]
        )
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
        return f"{config.env_image_prefix}:java{runtime_version}-{digest}"

    def _maven_resolve_script(self, output_dir: str) -> str:
        """Shell that turns ``/work/dependencies.txt`` coords into jars.

        Maven is driven through a generated minimal pom so transitive
        dependencies resolve normally; ``dependency:copy-dependencies``
        drops every resolved jar flat into ``output_dir``.
        """
        return (
            "set -e; "
            f"{_PROXY_OPTS}; export MAVEN_OPTS; "
            "{ printf '%s' '" + _POM_PREFIX + "'; "
            "while IFS= read -r line; do "
            "  g=${line%%:*}; r1=${line#*:}; a=${r1%%:*}; r2=${r1#*:}; "
            "  v=${r2%%:*}; cl=${r2#*:}; "
            '  if [ "$cl" = "$r2" ]; then cl=; fi; '
            '  dep="<dependency><groupId>$g</groupId><artifactId>$a</artifactId>"; '
            '  dep="$dep<version>$v</version>"; '
            '  if [ -n "$cl" ]; then dep="$dep<classifier>$cl</classifier>"; fi; '
            "  printf '%s' \"$dep<scope>runtime</scope></dependency>\"; "
            "done < /work/dependencies.txt; "
            "printf '%s' '" + _POM_SUFFIX + "'; } > /work/pom.xml; "
            f"mkdir -p {output_dir}; "
            "mvn -q -B -Dmaven.repo.local=/work/m2 -f /work/pom.xml "
            f"org.apache.maven.plugins:maven-dependency-plugin:{_MAVEN_DEP_PLUGIN}:"
            "copy-dependencies "
            f"-DoutputDirectory={output_dir} -Dmdep.includeScope=runtime; "
            # Freeze the resolved jar set for the env-build record (and
            # harmlessly for the per-run package stage).
            f"(ls {output_dir}/*.jar 2>/dev/null | xargs -n1 basename | sort "
            "> /work/freeze.txt) || :"
        )

    def environment_build_script(self, config: RunnerConfig, req_lines: list[str]) -> str:
        # Env image deps live outside /work so ``docker commit`` captures
        # them (bind-mounted /work content is never committed).
        return self._maven_resolve_script(_ENV_DEPS_DIR)

    def freeze_filename(self) -> str:
        return "freeze.txt"

    # -- per-run package stage -------------------------------------------

    def test_runner_requirement(self, config: RunnerConfig) -> str | None:
        # JUnit is baked into the sandbox image — no per-run pin needed.
        return None

    def package_install_script(
        self,
        config: RunnerConfig,
        *,
        system_site: bool,
        extra_requirements: list[str],
    ) -> str:
        # ``system_site`` has no JVM analog: env-image deps sit in
        # /opt/gradely-libs and per-run deps always land in /work/libs;
        # the classpath wildcard covers both either way.
        del system_site, extra_requirements, config
        return self._maven_resolve_script(_JAVA_DEPS_DIR)

    # -- compilation stage ------------------------------------------------

    def compile_argv(self, *, src_dir: str, build_dir: str) -> list[str] | None:
        # javac compiles every .java under /work/src into /work/build in
        # one invocation so cross-file references resolve. Paths are
        # contract-fixed (/work/src, /work/build) — the parameters are
        # accepted for interface symmetry.
        del src_dir, build_dir
        return ["sh", "-c", _COMPILE_SCRIPT]

    # -- execution stage --------------------------------------------------

    def exec_argv(self) -> list[str]:
        return [
            "python3",
            "/opt/gradely/gradely_runner/java_harness.py",
            "/work/spec.json",
        ]

    def exec_env(self) -> list[str]:
        return [
            "PYTHONDONTWRITEBYTECODE=1",
            "PYTHONUNBUFFERED=1",
            "PYTHONPATH=/opt/gradely",
        ]

    def run_env_interpreter(self, workdir: Path) -> str | None:
        return None

    def run_env_bind(self, workdir: Path) -> tuple[str, str] | None:
        libs = workdir / "libs"
        if not libs.is_dir():
            return None
        return (str(libs), "/work/libs:ro")
