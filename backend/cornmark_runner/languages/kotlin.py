"""Kotlin (JVM) runtime for the code-project runner (ADR 0104).

Kotlin shares the Java/Maven dependency and JUnit execution surface but
compiles with ``kotlinc`` instead of ``javac``: ``.kt`` source detection,
dotted JVM class-name entrypoints, Maven coordinates in
``dependencies.txt``, ``kotlinc`` compilation into ``/work/build``, and
the shared ``cornmark.harness.CornMark`` index/worker helper driven by
:meth:`cornmark_runner.kotlin_harness`.

``kotlinc`` does not expand ``dir/*`` classpath wildcards (KT-9756), so
the compile stage builds an explicit classpath from the baked Kotlin
stdlib jars plus the resolved dependency jars, while the execution
stage keeps the wildcard classpath for ``java -cp``.
"""

from __future__ import annotations

import hashlib
import re
from typing import TYPE_CHECKING

from cornmark_runner.languages.base import LanguageError
from cornmark_runner.languages.java import _MAVEN_DEP_PLUGIN, JavaRuntime

if TYPE_CHECKING:
    from cornmark_runner.service import RunnerConfig

# Baked Kotlin/JDK toolchain locations inside sandbox.kotlin.Dockerfile.
# The stdlib jars live in the compiler distribution; kotlin-reflect is
# intentionally absent — submissions must declare it as a Maven
# dependency like any other library.
KOTLIN_STDLIB_JARS = (
    "/opt/kotlinc/lib/kotlin-stdlib.jar",
    "/opt/kotlinc/lib/kotlin-stdlib-jdk7.jar",
    "/opt/kotlinc/lib/kotlin-stdlib-jdk8.jar",
    "/opt/kotlinc/lib/annotations-13.0.jar",
)
JAVA_DEPS_DIR = "/work/libs"
ENV_DEPS_DIR = "/opt/cornmark-libs"
BUILD_DIR = "/work/build"
JUNIT_JAR = "/opt/cornmark-kotlin/junit-standalone.jar"

CLASSPATH = ":".join(
    [
        BUILD_DIR,
        *KOTLIN_STDLIB_JARS,
        f"{JAVA_DEPS_DIR}/*",
        f"{ENV_DEPS_DIR}/*",
        JUNIT_JAR,
    ]
)

# Package/env-build stages replace PATH with a minimal toolchain list;
# Kotlin needs the JDK (java/javac for the JVM helper), kotlinc, and
# Maven (dependency resolution) on top of the standard dirs.
_TOOLCHAIN_PATH = (
    "/opt/java/openjdk/bin:/opt/kotlinc/bin:/opt/maven/bin:/usr/local/bin:/usr/bin:/bin"
)

# kotlinc has no classpath wildcard support, so the script enumerates
# the stdlib/JUnit jars explicitly and appends every resolved dependency
# jar found under /work/libs and /opt/cornmark-libs. /work/build is the
# compile output dir and also lets cross-file references resolve.
_COMPILE_CP_SETUP = (
    f'CP="{BUILD_DIR}"; '
    f"for j in {' '.join(KOTLIN_STDLIB_JARS)} {JUNIT_JAR}; do "
    '[ -e "$j" ] && CP="$CP:$j"; done; '
    f"for j in {JAVA_DEPS_DIR}/*.jar {ENV_DEPS_DIR}/*.jar; do "
    '[ -e "$j" ] && CP="$CP:$j"; done; '
)

_COMPILE_SCRIPT = (
    f"export PATH={_TOOLCHAIN_PATH}; "
    + _COMPILE_CP_SETUP
    + "find /work/src -type f -iname '*.kt' -exec "
    'kotlinc -nowarn -no-stdlib -no-reflect -classpath "$CP" '
    "-d /work/build {} +"
)

_KOTLIN_VERSION = re.compile(r"^\d+\.\d+\.\d+$")
_JVM_CLASS_NAME = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*(\.[A-Za-z_$][A-Za-z0-9_$]*)*")


class KotlinRuntime(JavaRuntime):
    name = "kotlin"
    source_label = "Kotlin (.kt)"

    # -- contract validation -------------------------------------------

    def validate_runtime_version(self, version: str) -> str:
        if not _KOTLIN_VERSION.match(version):
            raise LanguageError("runtime_version must be a Kotlin release like '2.4.21'.")
        return version

    def validate_entrypoint(self, entrypoint: str) -> str:
        ep = entrypoint.strip()
        if (
            ep.endswith(".class")
            or ep.startswith(("/", "~"))
            or "\\" in ep
            or "\x00" in ep
            or any(part in {"", ".", ".."} for part in ep.split("."))
            or not _JVM_CLASS_NAME.fullmatch(ep)
        ):
            raise LanguageError(
                "entrypoint must be a safe dotted JVM class name inside the archive."
            )
        return ep

    def is_source_member(self, filename: str) -> bool:
        return filename.lower().endswith(".kt")

    # -- images ----------------------------------------------------------

    def sandbox_image(self, config: RunnerConfig, runtime_version: str) -> str:
        return config.kotlin_image_template.format(version=runtime_version)

    def sandbox_dockerfile(self) -> str:
        return "backend/sandbox.kotlin.Dockerfile"

    def environment_image_tag(
        self,
        config: RunnerConfig,
        runtime_version: str,
        req_lines: list[str],
        base_image_id: str,
    ) -> str:
        # Same Maven resolver inputs as Java but a distinct ``kotlin``
        # tag prefix so env images never collide across languages.
        canonical = "\n".join(
            [*req_lines, f"base:{base_image_id}", f"resolver:{_MAVEN_DEP_PLUGIN}"]
        )
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
        return f"{config.env_image_prefix}:kotlin{runtime_version}-{digest}"

    # -- compilation stage ------------------------------------------------

    def compile_argv(self, *, src_dir: str, build_dir: str) -> list[str] | None:
        # kotlinc compiles every .kt under /work/src into /work/build in
        # one invocation so cross-file references resolve. Paths are
        # contract-fixed (/work/src, /work/build).
        del src_dir, build_dir
        return ["sh", "-c", _COMPILE_SCRIPT]

    # -- execution stage --------------------------------------------------

    def exec_argv(self) -> list[str]:
        return [
            "python3",
            "/opt/cornmark/cornmark_runner/kotlin_harness.py",
            "/work/spec.json",
        ]

    def exec_env(self) -> list[str]:
        return [
            f"PATH={_TOOLCHAIN_PATH}",
            "PYTHONDONTWRITEBYTECODE=1",
            "PYTHONUNBUFFERED=1",
            "PYTHONPATH=/opt/cornmark",
        ]
