"""Java (OpenJDK) runtime for the code-project runner.

Everything Java-specific on the execution path lives here: ``.java``
source detection, dotted-class-name entrypoints, Maven-coordinate
dependency policy (delegated to :mod:`cornmark_runner.maven`),
``java<version>`` sandbox/env image naming, ``javac`` compilation into
``/work/build`` (the language's first consumer of the compile stage),
Maven-based jar resolution into ``/work/libs`` (per-run) and
``/opt/cornmark-libs`` (prebuilt env images), and the
``cornmark_runner.java_harness`` in-sandbox entry point.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import TYPE_CHECKING

from cornmark_runner import maven as _maven
from cornmark_runner.languages.base import LanguageError, LanguageRuntime
from cornmark_runner.requirements import RequirementsError

if TYPE_CHECKING:
    from cornmark_runner.service import RunnerConfig

_JAVA_VERSION = re.compile(r"^\d+$")
# Maven coordinates for the test framework. JUnit ships inside the
# sandbox image's baked /opt/cornmark-java directory (fetched at image
# build), so — unlike pytest for Python — no per-run install is needed
# and ``test_runner_requirement`` stays None.
_JAVA_DEPS_DIR = "/work/libs"
_ENV_DEPS_DIR = "/opt/cornmark-libs"

# Shared classpath fragment used by compile/exec stages and the harness:
# compiled student classes, per-run dep jars, env-image dep jars, and the
# baked JUnit console-standalone jar (unit tests).
CLASSPATH = (
    f"/work/build:{_JAVA_DEPS_DIR}/*:{_ENV_DEPS_DIR}/*:/opt/cornmark-java/junit-standalone.jar"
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
    f"javac -verbose -encoding UTF-8 -nowarn -cp '{CLASSPATH}' -d /work/build {{}} +"
)

# Maven proxy config derived from the proxy env the service injects.
# The JVM ignores HTTP_PROXY/HTTPS_PROXY and Maven's resolver transport
# does not map the http(s).proxyHost system properties either, so the
# only reliable channel is a generated settings.xml passed with
# ``mvn -s``. The file lives under /work, which is a bind mount in both
# the package and env-build stages, so it never lands in committed env
# images. Emitted only when the proxy env carries a host:port pair.
_SETTINGS_A = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<settings xmlns="http://maven.apache.org/SETTINGS/1.0.0"><proxies>'
    "<proxy><id>cornmark-http</id><active>true</active><protocol>http</protocol><host>"
)
_SETTINGS_B = "</host><port>"
_SETTINGS_C1 = "</port></proxy>"
_SETTINGS_C2 = "<proxy><id>cornmark-https</id><active>true</active><protocol>https</protocol><host>"
_SETTINGS_C = _SETTINGS_C1 + _SETTINGS_C2
_SETTINGS_D = "</host><port>"
_SETTINGS_E = "</port></proxy></proxies></settings>"

_PROXY_SETTINGS = (
    "export PATH=" + _TOOLCHAIN_PATH + "; "
    'P="${HTTPS_PROXY:-${HTTP_PROXY:-}}"; H="${P#http://}"; H="${H#https://}"; '
    "hp=${H%%:*}; pp=${H##*:}; "
    # No port in the proxy URL → hp == pp; skip settings generation.
    'if [ -n "$hp" ] && [ -n "$pp" ] && [ "$pp" != "$hp" ]; then '
    "{ printf '%s' '" + _SETTINGS_A + "'; printf '%s' \"$hp\"; "
    "printf '%s' '" + _SETTINGS_B + "'; printf '%s' \"$pp\"; "
    "printf '%s' '" + _SETTINGS_C + "'; printf '%s' \"$hp\"; "
    "printf '%s' '" + _SETTINGS_D + "'; printf '%s' \"$pp\"; "
    "printf '%s' '" + _SETTINGS_E + "'; } > /work/maven-settings.xml; "
    'S="-s /work/maven-settings.xml"; else S=; fi; '
)

_MAVEN_DEP_PLUGIN = "3.8.1"

_POM_PREFIX = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<project xmlns="http://maven.apache.org/POM/4.0.0">'
    "<modelVersion>4.0.0</modelVersion>"
    "<groupId>cornmark</groupId><artifactId>deps</artifactId>"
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
            f"{_PROXY_SETTINGS}"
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
            # $S is intentionally unquoted: it expands to
            # "-s /work/maven-settings.xml" or nothing.
            "mvn -q -B $S -Dmaven.repo.local=/work/m2 -f /work/pom.xml "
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
        # /opt/cornmark-libs and per-run deps always land in /work/libs;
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
            "/opt/cornmark/cornmark_runner/java_harness.py",
            "/work/spec.json",
        ]

    def exec_env(self) -> list[str]:
        return [
            # Env images are ``docker commit`` snapshots of the
            # env-build container, whose env carries the package
            # stage's minimal PATH — without the JDK entries every
            # ``java``/``javac`` spawn in the harness fails. Set PATH
            # explicitly so exec/compile containers never depend on
            # the baked image env.
            f"PATH={_TOOLCHAIN_PATH}",
            "PYTHONDONTWRITEBYTECODE=1",
            "PYTHONUNBUFFERED=1",
            "PYTHONPATH=/opt/cornmark",
        ]

    def run_env_interpreter(self, workdir: Path) -> str | None:
        return None

    def run_env_bind(self, workdir: Path) -> tuple[str, str] | None:
        libs = workdir / "libs"
        if not libs.is_dir():
            return None
        return (str(libs), "/work/libs:ro")
