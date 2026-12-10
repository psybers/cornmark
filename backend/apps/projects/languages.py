"""Programming-language abstraction for code projects (authoring/intake).

A :class:`ProjectLanguage` captures everything about a language that the
Django side needs: which uploaded filenames count as source, how a
single-file upload is wrapped, how wrapper-directory normalization
treats package roots, the dependency-manifest member name and policy,
package-name normalization for instructor-conflict checks, target
function-name rules, and the runtime version recorded into published
snapshots.

Execution-side concerns (sandbox images, install scripts, the in-sandbox
harness) live in ``cornmark_runner.languages`` — the runner service's own
registry — so each side owns its layer while sharing the low-level
primitives in ``cornmark_runner`` (``archive``, ``requirements``).

``python``, ``java``, ``kotlin``, ``c``, ``cpp``, ``javascript``,
``typescript``, ``haskell``, ``racket``, ``prolog``, ``go``, and
``swift``, and ``rust`` are registered;
adding a language means adding one adapter here plus one
``cornmark_runner.languages`` runtime and a ``CodeProject.language``
value — no schema or API-shape change beyond the language identifier
itself.
"""

import ast
import io
import re
import zipfile
from fnmatch import fnmatchcase
from pathlib import PurePosixPath
from typing import Any, Protocol, runtime_checkable

from django.conf import settings
from rest_framework import exceptions

from cornmark_runner import cdeps as runner_cdeps
from cornmark_runner import gomoddeps as runner_gomoddeps
from cornmark_runner import hdeps as runner_hdeps
from cornmark_runner import jsdeps as runner_jsdeps
from cornmark_runner import maven as runner_maven
from cornmark_runner import racketpkgs as runner_racketpkgs
from cornmark_runner import requirements as runner_requirements
from cornmark_runner import rustdeps as runner_rustdeps

DEFAULT_LANGUAGE = "python"

# Component-glob ignore rules for disposable upload noise. Rules are matched
# case-insensitively against every POSIX path component; matching a directory
# component drops that whole subtree. They are deliberately component-scoped
# rather than gitignore-path-scoped: generated cache/environment directories
# are unwanted at any depth, including inside a wrapper directory.
COMMON_ARCHIVE_IGNORE_COMPONENT_PATTERNS: tuple[str, ...] = (
    # macOS/Windows/Linux filesystem metadata and editor/OS noise.
    ".DS_Store",
    "._*",
    ".AppleDouble",
    "__MACOSX",
    ".LSOverride",
    ".Spotlight-V100",
    ".Trashes",
    ".fseventsd",
    ".TemporaryItems",
    ".VolumeIcon.icns",
    ".com.apple.timemachine.donotpresent",
    "Thumbs.db",
    "ehthumbs.db",
    "Desktop.ini",
    "$Recycle.Bin",
    # VCS and IDE metadata never needed to execute a submission.
    ".git",
    ".hg",
    ".svn",
    ".idea",
    ".vscode",
    # Editor backup/recovery files.
    "*.swp",
    "*.swo",
    "*~",
)

PYTHON_ARCHIVE_IGNORE_COMPONENT_PATTERNS: tuple[str, ...] = (
    *COMMON_ARCHIVE_IGNORE_COMPONENT_PATTERNS,
    "__pycache__",
    "*.py[cod]",
    ".venv",
    "venv",
    ".env",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".nox",
    ".hypothesis",
    ".ipynb_checkpoints",
    "*.egg-info",
    "build",
    "dist",
)

JVM_ARCHIVE_IGNORE_COMPONENT_PATTERNS: tuple[str, ...] = (
    *COMMON_ARCHIVE_IGNORE_COMPONENT_PATTERNS,
    ".gradle",
    "target",
    "build",
    "out",
    "*.class",
    ".settings",
    ".classpath",
    ".project",
)

C_ARCHIVE_IGNORE_COMPONENT_PATTERNS: tuple[str, ...] = (
    *COMMON_ARCHIVE_IGNORE_COMPONENT_PATTERNS,
    "*.o",
    "*.obj",
    "*.d",
    "*.gcno",
    "*.gcda",
    "cmake-build-*",
    "CMakeFiles",
    "CMakeCache.txt",
)

JS_ARCHIVE_IGNORE_COMPONENT_PATTERNS: tuple[str, ...] = (
    *COMMON_ARCHIVE_IGNORE_COMPONENT_PATTERNS,
    "node_modules",
    ".npm",
    ".pnpm-store",
    ".yarn",
    ".cache",
    ".parcel-cache",
    ".turbo",
    ".next",
    ".nuxt",
    "coverage",
    "build",
    "dist",
)

HASKELL_ARCHIVE_IGNORE_COMPONENT_PATTERNS: tuple[str, ...] = (
    *COMMON_ARCHIVE_IGNORE_COMPONENT_PATTERNS,
    "dist-newstyle",
    ".stack-work",
    "*.hi",
    "*.o",
)

RACKET_ARCHIVE_IGNORE_COMPONENT_PATTERNS: tuple[str, ...] = (
    *COMMON_ARCHIVE_IGNORE_COMPONENT_PATTERNS,
    "compiled",
)

PROLOG_ARCHIVE_IGNORE_COMPONENT_PATTERNS: tuple[str, ...] = (
    *COMMON_ARCHIVE_IGNORE_COMPONENT_PATTERNS,
    "*.qlf",
)

RUST_ARCHIVE_IGNORE_COMPONENT_PATTERNS: tuple[str, ...] = (
    *COMMON_ARCHIVE_IGNORE_COMPONENT_PATTERNS,
    "target",
)

GO_ARCHIVE_IGNORE_COMPONENT_PATTERNS: tuple[str, ...] = (
    *COMMON_ARCHIVE_IGNORE_COMPONENT_PATTERNS,
    "bin",
    "*.test",
)

SWIFT_ARCHIVE_IGNORE_COMPONENT_PATTERNS: tuple[str, ...] = (
    *COMMON_ARCHIVE_IGNORE_COMPONENT_PATTERNS,
    ".build",
    ".swiftpm",
    "DerivedData",
    "*.o",
)


def archive_member_is_ignored(filename: str, patterns: tuple[str, ...]) -> bool:
    """Whether any component of a POSIX archive path matches an ignore glob."""
    parts = PurePosixPath(filename).parts
    return any(
        fnmatchcase(part.casefold(), pattern.casefold()) for part in parts for pattern in patterns
    )


class ArchiveIgnoreMixin:
    """Shared implementation for language-specific archive-ignore config."""

    archive_ignore_component_patterns: tuple[str, ...] = COMMON_ARCHIVE_IGNORE_COMPONENT_PATTERNS

    def is_ignored_archive_member(self, filename: str) -> bool:
        return archive_member_is_ignored(filename, self.archive_ignore_component_patterns)


@runtime_checkable
class ProjectLanguage(Protocol):
    """Authoring/intake capabilities of one programming language."""

    #: Registry key stored on ``CodeProject.language`` (e.g. ``"python"``).
    name: str
    #: Human-facing label for UI copy (e.g. ``"Python"``).
    label: str
    #: Archive error fragment naming acceptable source (e.g. ``"Python (.py)"``).
    source_label: str
    #: Example lines for the instructor ``required_packages`` field,
    #: sent to the frontend via ``project_language_options``.
    required_packages_placeholder: str
    #: Case-insensitive component globs for upload noise removed from ZIPs.
    archive_ignore_component_patterns: tuple[str, ...]

    def is_ignored_archive_member(self, filename: str) -> bool:
        """True when a ZIP member is disposable noise for this language."""
        ...

    def runtime_version(self) -> str:
        """Operator-pinned runtime version recorded into snapshots."""
        ...

    def is_source_filename(self, filename: str) -> bool:
        """True when a bare upload filename is a single source file."""
        ...

    def is_source_member(self, filename: str) -> bool:
        """True when a ZIP member counts as language source."""
        ...

    def upload_error(self) -> str:
        """Message for uploads that are neither source nor ZIP."""
        ...

    def requirements_member_name(self) -> str:
        """Top-level manifest member read from submitted ZIPs."""
        ...

    def normalize_archive(self, archive_bytes: bytes, files: list[zipfile.ZipInfo]) -> bytes:
        """Return canonical archive bytes (may strip wrapper dirs)."""
        ...

    def validate_dependencies(self, text: str | None) -> list[str]:
        """Policy-validate dependency text; return normalized lines.

        Raises ``runner_requirements.RequirementsError`` on violation.
        """
        ...

    def render_dependencies(self, lines: list[str]) -> str:
        """Render validated lines back to manifest text."""
        ...

    def dependency_key(self, line: str) -> str:
        """Normalized package identity for instructor-conflict checks."""
        ...

    def is_valid_target_function(self, name: str) -> bool:
        """True when ``name`` is a valid function-test target."""
        ...


class PythonProjectLanguage(ArchiveIgnoreMixin):
    """CPython: ``.py`` sources, ``requirements.txt`` (PEP 508/pip)."""

    name = "python"
    label = "Python"
    source_label = "Python (.py)"
    required_packages_placeholder = "numpy>=1.26\npandas"
    archive_ignore_component_patterns = PYTHON_ARCHIVE_IGNORE_COMPONENT_PATTERNS

    def runtime_version(self) -> str:
        return str(settings.CODE_PROJECT_PYTHON_VERSION)

    def is_source_filename(self, filename: str) -> bool:
        return filename.lower().endswith(".py")

    def is_source_member(self, filename: str) -> bool:
        return filename.lower().endswith(".py")

    def upload_error(self) -> str:
        return "Upload a Python (.py) file or ZIP."

    def requirements_member_name(self) -> str:
        return "requirements.txt"

    def validate_dependencies(self, text: str | None) -> list[str]:
        return runner_requirements.validate_requirements(text)

    def render_dependencies(self, lines: list[str]) -> str:
        return runner_requirements.requirements_to_text(lines)

    _REQUIREMENT_NAME = re.compile(r"^\s*([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)")
    _NORMALIZE_SEP = re.compile(r"[-_.]+")

    def dependency_key(self, line: str) -> str:
        """PEP 503-normalized project name from a requirement line."""
        match = self._REQUIREMENT_NAME.match(line)
        if match is None:
            return ""
        return self._NORMALIZE_SEP.sub("-", match.group(1)).lower()

    def is_valid_target_function(self, name: str) -> bool:
        return bool(name.strip()) and name.strip().isidentifier()

    # -- archive canonicalization (moved from submissions.py) ------------

    def _import_roots(self, source: bytes) -> set[str]:
        """Absolute top-level module names imported by a Python source."""
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError):
            return set()
        roots: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.partition(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                roots.add(node.module.partition(".")[0])
        return roots

    def normalize_archive(self, archive_bytes: bytes, files: list[zipfile.ZipInfo]) -> bytes:
        """Strip unnecessary wrapper directories from a validated ZIP.

        Archives made by "compress this folder" tools nest every member
        under a leading directory chain (``foo/bar/blah/...``). When all
        file members share that chain, the wrapper levels are noise and
        are dropped — except that the first component which may be a
        Python module the code relies on stays at the archive root: a
        directory containing ``__init__.py`` or a name bound by an
        absolute import in any submitted ``.py`` file. ``foo/bar/blah/``
        therefore becomes ``blah/...`` when ``blah`` is a package/imported
        module, or its contents move to the top level when it is not.
        Returns the original bytes whenever no stripping applies so
        already-canonical archives keep their checksum.
        """
        dir_parts = [PurePosixPath(info.filename).parts[:-1] for info in files]
        if not dir_parts:
            return archive_bytes
        common = dir_parts[0]
        for parts in dir_parts[1:]:
            depth = 0
            while depth < len(common) and depth < len(parts) and common[depth] == parts[depth]:
                depth += 1
            common = common[:depth]
            if not common:
                return archive_bytes
        if not common:
            return archive_bytes

        member_names = {info.filename for info in files}
        roots: set[str] = set()
        try:
            with zipfile.ZipFile(io.BytesIO(archive_bytes)) as zf:
                for info in files:
                    if info.filename.lower().endswith(".py"):
                        roots |= self._import_roots(zf.read(info))
        except (zipfile.BadZipFile, OSError, RuntimeError):
            return archive_bytes

        strip = len(common)
        for depth in range(1, len(common) + 1):
            init_member = "/".join((*common[:depth], "__init__.py"))
            if init_member in member_names or common[depth - 1] in roots:
                strip = depth - 1
                break
        if strip == 0:
            return archive_bytes

        buffer = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(archive_bytes)) as src,
            zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as dst,
        ):
            for info in files:
                rel = PurePosixPath(info.filename).parts[strip:]
                if not rel:
                    continue
                # Fixed timestamp keeps the canonical archive deterministic.
                new_info = zipfile.ZipInfo("/".join(rel), date_time=(1980, 1, 1, 0, 0, 0))
                new_info.compress_type = zipfile.ZIP_DEFLATED
                dst.writestr(new_info, src.read(info))
        return buffer.getvalue()


class JavaProjectLanguage(ArchiveIgnoreMixin):
    """OpenJDK: ``.java`` sources, ``dependencies.txt`` Maven coordinates."""

    name = "java"
    label = "Java"
    source_label = "Java (.java)"
    required_packages_placeholder = "com.google.guava:guava:33.3.1-jre"
    archive_ignore_component_patterns = JVM_ARCHIVE_IGNORE_COMPONENT_PATTERNS

    def runtime_version(self) -> str:
        return str(settings.CODE_PROJECT_JAVA_VERSION)

    def is_source_filename(self, filename: str) -> bool:
        return filename.lower().endswith(".java")

    def is_source_member(self, filename: str) -> bool:
        return filename.lower().endswith(".java")

    def upload_error(self) -> str:
        return "Upload a Java (.java) file or ZIP."

    def requirements_member_name(self) -> str:
        return "dependencies.txt"

    def validate_dependencies(self, text: str | None) -> list[str]:
        return runner_maven.validate_dependencies(text)

    def render_dependencies(self, lines: list[str]) -> str:
        return runner_maven.dependencies_to_text(lines)

    def dependency_key(self, line: str) -> str:
        return runner_maven.dependency_key(line)

    def is_valid_target_function(self, name: str) -> bool:
        return bool(re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", name.strip()))

    def normalize_archive(self, archive_bytes: bytes, files: list[zipfile.ZipInfo]) -> bytes:
        """Strip the common leading directory chain from every member.

        Unlike Python there are no import roots to preserve: Java
        packages are declared inside the sources, so wrapper directories
        are pure noise. Returns the original bytes when no stripping
        applies so canonical archives keep their checksum.
        """
        dir_parts = [PurePosixPath(info.filename).parts[:-1] for info in files]
        if not dir_parts:
            return archive_bytes
        common = dir_parts[0]
        for parts in dir_parts[1:]:
            depth = 0
            while depth < len(common) and depth < len(parts) and common[depth] == parts[depth]:
                depth += 1
            common = common[:depth]
            if not common:
                return archive_bytes
        if not common:
            return archive_bytes

        buffer = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(archive_bytes)) as src,
            zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as dst,
        ):
            for info in files:
                rel = PurePosixPath(info.filename).parts[len(common) :]
                if not rel:
                    continue
                new_info = zipfile.ZipInfo("/".join(rel), date_time=(1980, 1, 1, 0, 0, 0))
                new_info.compress_type = zipfile.ZIP_DEFLATED
                dst.writestr(new_info, src.read(info))
        return buffer.getvalue()


class KotlinProjectLanguage(JavaProjectLanguage):
    """Kotlin/JVM: ``.kt`` sources, ``dependencies.txt`` Maven coordinates (ADR 0104)."""

    name = "kotlin"
    label = "Kotlin"
    source_label = "Kotlin (.kt)"
    required_packages_placeholder = "org.jetbrains.kotlinx:kotlinx-coroutines-core:1.10.2"

    def runtime_version(self) -> str:
        return str(settings.CODE_PROJECT_KOTLIN_VERSION)

    def is_source_filename(self, filename: str) -> bool:
        return filename.lower().endswith(".kt")

    def is_source_member(self, filename: str) -> bool:
        return self.is_source_filename(filename)

    def upload_error(self) -> str:
        return "Upload a Kotlin (.kt) file or ZIP."


class CProjectLanguage(ArchiveIgnoreMixin):
    """C11/C17: ``.c``/``.h`` sources, no external packages (ADR 0061)."""

    name = "c"
    label = "C"
    source_label = "C (.c/.h)"
    required_packages_placeholder = "(C projects do not support external packages)"
    archive_ignore_component_patterns = C_ARCHIVE_IGNORE_COMPONENT_PATTERNS

    def runtime_version(self) -> str:
        return str(settings.CODE_PROJECT_C_VERSION)

    def is_source_filename(self, filename: str) -> bool:
        return filename.lower().endswith((".c", ".h"))

    def is_source_member(self, filename: str) -> bool:
        return filename.lower().endswith((".c", ".h"))

    def upload_error(self) -> str:
        return "Upload a C (.c or .h) file or ZIP."

    def requirements_member_name(self) -> str:
        # Kept so a stray manifest member is read and explicitly
        # rejected by validate_dependencies rather than silently ignored.
        return "dependencies.txt"

    def validate_dependencies(self, text: str | None) -> list[str]:
        return runner_cdeps.validate_dependencies(text)

    def render_dependencies(self, lines: list[str]) -> str:
        return runner_cdeps.dependencies_to_text(lines)

    def dependency_key(self, line: str) -> str:
        return runner_cdeps.dependency_key(line)

    def is_valid_target_function(self, name: str) -> bool:
        # ``main`` is the program entrypoint, not a testable function —
        # the compile stage renames it and the worker would recurse.
        stripped = name.strip()
        return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", stripped)) and stripped != "main"

    def normalize_archive(self, archive_bytes: bytes, files: list[zipfile.ZipInfo]) -> bytes:
        """Strip the common leading directory chain from every member.

        Same rule as Java: ``#include "x.h"`` resolves relative to the
        including file, so a shared wrapper prefix is pure noise once
        removed. Returns the original bytes when no stripping applies.
        """
        dir_parts = [PurePosixPath(info.filename).parts[:-1] for info in files]
        if not dir_parts:
            return archive_bytes
        common = dir_parts[0]
        for parts in dir_parts[1:]:
            depth = 0
            while depth < len(common) and depth < len(parts) and common[depth] == parts[depth]:
                depth += 1
            common = common[:depth]
            if not common:
                return archive_bytes
        if not common:
            return archive_bytes

        buffer = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(archive_bytes)) as src,
            zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as dst,
        ):
            for info in files:
                rel = PurePosixPath(info.filename).parts[len(common) :]
                if not rel:
                    continue
                new_info = zipfile.ZipInfo("/".join(rel), date_time=(1980, 1, 1, 0, 0, 0))
                new_info.compress_type = zipfile.ZIP_DEFLATED
                dst.writestr(new_info, src.read(info))
        return buffer.getvalue()


class CppProjectLanguage(ArchiveIgnoreMixin):
    """C++20: ``.cpp``/``.cc`` sources, no external packages (ADR 0062)."""

    name = "cpp"
    label = "C++"
    source_label = "C++ (.cpp/.cc/.hpp)"
    required_packages_placeholder = "(C++ projects do not support external packages)"
    archive_ignore_component_patterns = C_ARCHIVE_IGNORE_COMPONENT_PATTERNS

    _SOURCE_EXTS = (".cpp", ".cc", ".cxx", ".c++", ".hpp", ".hh", ".hxx", ".h")

    def runtime_version(self) -> str:
        return str(settings.CODE_PROJECT_CPP_VERSION)

    def _is_source_name(self, filename: str, exts: tuple[str, ...]) -> bool:
        lower = filename.lower()
        return lower.endswith(exts) or filename.endswith(".C")

    def is_source_filename(self, filename: str) -> bool:
        return self._is_source_name(filename, self._SOURCE_EXTS)

    def is_source_member(self, filename: str) -> bool:
        return self.is_source_filename(filename)

    def upload_error(self) -> str:
        return "Upload a C++ (.cpp or .hpp) file or ZIP."

    def requirements_member_name(self) -> str:
        # Kept so a stray manifest member is read and explicitly
        # rejected by validate_dependencies rather than silently ignored.
        return "dependencies.txt"

    def validate_dependencies(self, text: str | None) -> list[str]:
        return runner_cdeps.validate_dependencies(text)

    def render_dependencies(self, lines: list[str]) -> str:
        return runner_cdeps.dependencies_to_text(lines)

    def dependency_key(self, line: str) -> str:
        return runner_cdeps.dependency_key(line)

    def is_valid_target_function(self, name: str) -> bool:
        # Qualified names (``ns::f``), ``main``, and anything outside a
        # plain C identifier are rejected here; the harness additionally
        # rejects signatures outside the supported subset.
        stripped = name.strip()
        return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", stripped)) and stripped != "main"

    def normalize_archive(self, archive_bytes: bytes, files: list[zipfile.ZipInfo]) -> bytes:
        """Strip the common leading directory chain from every member.

        Same rule as C/Java: ``#include "x.hpp"`` resolves relative to
        the including file, so a shared wrapper prefix is pure noise
        once removed. Returns the original bytes when no stripping
        applies.
        """
        dir_parts = [PurePosixPath(info.filename).parts[:-1] for info in files]
        if not dir_parts:
            return archive_bytes
        common = dir_parts[0]
        for parts in dir_parts[1:]:
            depth = 0
            while depth < len(common) and depth < len(parts) and common[depth] == parts[depth]:
                depth += 1
            common = common[:depth]
            if not common:
                return archive_bytes
        if not common:
            return archive_bytes

        buffer = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(archive_bytes)) as src,
            zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as dst,
        ):
            for info in files:
                rel = PurePosixPath(info.filename).parts[len(common) :]
                if not rel:
                    continue
                new_info = zipfile.ZipInfo("/".join(rel), date_time=(1980, 1, 1, 0, 0, 0))
                new_info.compress_type = zipfile.ZIP_DEFLATED
                dst.writestr(new_info, src.read(info))
        return buffer.getvalue()


class RacketProjectLanguage(ArchiveIgnoreMixin):
    """Racket: ``.rkt`` modules, ``dependencies.txt`` catalog names (ADR 0093)."""

    name = "racket"
    label = "Racket"
    source_label = "Racket (.rkt)"
    archive_ignore_component_patterns = RACKET_ARCHIVE_IGNORE_COMPONENT_PATTERNS
    required_packages_placeholder = "data\nmath-lib:<40-or-64-hex-checksum>"

    # Racket symbols may use the reader's special constituent characters;
    # the harness performs the real binding lookup — this only rejects
    # obviously invalid names early.
    _TARGET_FN = re.compile(r"^[A-Za-z!$%&*+\-./:<=>?@^_~][A-Za-z0-9!$%&*+\-./:<=>?@^_~]*$")

    def runtime_version(self) -> str:
        return str(settings.CODE_PROJECT_RACKET_VERSION)

    def is_source_filename(self, filename: str) -> bool:
        return filename.lower().endswith(".rkt")

    def is_source_member(self, filename: str) -> bool:
        return self.is_source_filename(filename)

    def upload_error(self) -> str:
        return "Upload a Racket (.rkt) file or ZIP."

    def requirements_member_name(self) -> str:
        return "dependencies.txt"

    def validate_dependencies(self, text: str | None) -> list[str]:
        return runner_racketpkgs.validate_dependencies(text)

    def render_dependencies(self, lines: list[str]) -> str:
        return runner_racketpkgs.dependencies_to_text(lines)

    def dependency_key(self, line: str) -> str:
        return runner_racketpkgs.dependency_key(line)

    def is_valid_target_function(self, name: str) -> bool:
        return bool(self._TARGET_FN.fullmatch(name.strip()))

    def normalize_archive(self, archive_bytes: bytes, files: list[zipfile.ZipInfo]) -> bytes:
        """Strip the common leading directory chain from every member.

        Same rule as Java/C/C++: relative ``require`` paths resolve
        against the requiring file, so a shared wrapper prefix is pure
        noise once removed and relative structure is preserved. Returns
        the original bytes when no stripping applies.
        """
        dir_parts = [PurePosixPath(info.filename).parts[:-1] for info in files]
        if not dir_parts:
            return archive_bytes
        common = dir_parts[0]
        for parts in dir_parts[1:]:
            depth = 0
            while depth < len(common) and depth < len(parts) and common[depth] == parts[depth]:
                depth += 1
            common = common[:depth]
            if not common:
                return archive_bytes
        if not common:
            return archive_bytes

        buffer = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(archive_bytes)) as src,
            zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as dst,
        ):
            for info in files:
                rel = PurePosixPath(info.filename).parts[len(common) :]
                if not rel:
                    continue
                new_info = zipfile.ZipInfo("/".join(rel), date_time=(1980, 1, 1, 0, 0, 0))
                new_info.compress_type = zipfile.ZIP_DEFLATED
                dst.writestr(new_info, src.read(info))
        return buffer.getvalue()


class JavaScriptProjectLanguage(ArchiveIgnoreMixin):
    """Node.js: ``.js``/``.mjs``/``.cjs`` sources, ``dependencies.txt`` npm specs (ADR 0088)."""

    name = "javascript"
    label = "JavaScript"
    source_label = "JavaScript (.js/.mjs/.cjs)"
    required_packages_placeholder = "lodash@4.17.21"
    archive_ignore_component_patterns = JS_ARCHIVE_IGNORE_COMPONENT_PATTERNS

    _SOURCE_EXTS = (".js", ".mjs", ".cjs")

    def runtime_version(self) -> str:
        return str(settings.CODE_PROJECT_JAVASCRIPT_VERSION)

    def is_source_filename(self, filename: str) -> bool:
        return filename.lower().endswith(self._SOURCE_EXTS)

    def is_source_member(self, filename: str) -> bool:
        return filename.lower().endswith(self._SOURCE_EXTS)

    def upload_error(self) -> str:
        return "Upload a JavaScript (.js, .mjs, or .cjs) file or ZIP."

    def requirements_member_name(self) -> str:
        return "dependencies.txt"

    def validate_dependencies(self, text: str | None) -> list[str]:
        return runner_jsdeps.validate_dependencies(text)

    def render_dependencies(self, lines: list[str]) -> str:
        return runner_jsdeps.dependencies_to_text(lines)

    def dependency_key(self, line: str) -> str:
        return runner_jsdeps.dependency_key(line)

    def is_valid_target_function(self, name: str) -> bool:
        return bool(re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", name.strip()))

    def normalize_archive(self, archive_bytes: bytes, files: list[zipfile.ZipInfo]) -> bytes:
        """Strip the common leading directory chain from every member.

        Same rule as Java/C: JS module resolution is relative to the
        importing file (``./``/``../``) or walks up ``node_modules``
        directories, so a shared wrapper prefix is pure noise once
        removed. A student-shipped ``package.json`` keeps working —
        Node resolves the nearest one upward from each source file.
        Returns the original bytes when no stripping applies.
        """
        dir_parts = [PurePosixPath(info.filename).parts[:-1] for info in files]
        if not dir_parts:
            return archive_bytes
        common = dir_parts[0]
        for parts in dir_parts[1:]:
            depth = 0
            while depth < len(common) and depth < len(parts) and common[depth] == parts[depth]:
                depth += 1
            common = common[:depth]
            if not common:
                return archive_bytes
        if not common:
            return archive_bytes

        buffer = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(archive_bytes)) as src,
            zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as dst,
        ):
            for info in files:
                rel = PurePosixPath(info.filename).parts[len(common) :]
                if not rel:
                    continue
                new_info = zipfile.ZipInfo("/".join(rel), date_time=(1980, 1, 1, 0, 0, 0))
                new_info.compress_type = zipfile.ZIP_DEFLATED
                dst.writestr(new_info, src.read(info))
        return buffer.getvalue()


class TypeScriptProjectLanguage(JavaScriptProjectLanguage):
    """Node.js + tsc: ``.ts``/``.mts``/``.cts`` sources, npm specs (ADR 0090).

    Every intake rule is identical to JavaScript — the same
    ``dependencies.txt`` manifest/policy, JS-identifier targets, and
    common-prefix archive normalization — except the source extensions
    (``.d.ts`` declaration files are not runnable source) and the
    ``.ts``→``.js``/``.mts``→``.mjs``/``.cts``→``.cjs`` compile mapping
    the runner applies before execution.
    """

    name = "typescript"
    label = "TypeScript"
    source_label = "TypeScript (.ts/.mts/.cts)"
    required_packages_placeholder = "lodash@4.17.21"

    _SOURCE_EXTS = (".ts", ".mts", ".cts")
    _DECLARATION_SUFFIXES = (".d.ts", ".d.mts", ".d.cts")

    def runtime_version(self) -> str:
        return str(settings.CODE_PROJECT_TYPESCRIPT_VERSION)

    def _is_source_name(self, filename: str) -> bool:
        lower = filename.lower()
        return lower.endswith(self._SOURCE_EXTS) and not lower.endswith(self._DECLARATION_SUFFIXES)

    def is_source_filename(self, filename: str) -> bool:
        return self._is_source_name(filename)

    def is_source_member(self, filename: str) -> bool:
        return self._is_source_name(filename)

    def upload_error(self) -> str:
        return "Upload a TypeScript (.ts, .mts, or .cts) file or ZIP."


class HaskellProjectLanguage(ArchiveIgnoreMixin):
    """GHC/cabal-install: ``.hs`` sources, ``dependencies.txt`` Hackage specs (ADR 0092)."""

    name = "haskell"
    label = "Haskell"
    source_label = "Haskell (.hs)"
    required_packages_placeholder = "aeson==2.2.5.1\ntext"
    archive_ignore_component_patterns = HASKELL_ARCHIVE_IGNORE_COMPONENT_PATTERNS
    # Cabal package environments cannot be layered safely across the
    # committed env image and the read-only /work bind, so run payloads
    # for this language carry the merged instructor+student requirement
    # set and the runner resolves all of it into the per-run environment.
    environment_uses_merged_requirements = True

    def runtime_version(self) -> str:
        return str(settings.CODE_PROJECT_HASKELL_VERSION)

    def is_source_filename(self, filename: str) -> bool:
        return filename.lower().endswith(".hs")

    def is_source_member(self, filename: str) -> bool:
        return filename.lower().endswith(".hs")

    def upload_error(self) -> str:
        return "Upload a Haskell (.hs) file or ZIP."

    def requirements_member_name(self) -> str:
        return "dependencies.txt"

    def validate_dependencies(self, text: str | None) -> list[str]:
        return runner_hdeps.validate_dependencies(text)

    def render_dependencies(self, lines: list[str]) -> str:
        return runner_hdeps.dependencies_to_text(lines)

    def dependency_key(self, line: str) -> str:
        return runner_hdeps.dependency_key(line)

    def is_valid_target_function(self, name: str) -> bool:
        stripped = name.strip()
        return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_']*", stripped)) and stripped != "main"

    def normalize_archive(self, archive_bytes: bytes, files: list[zipfile.ZipInfo]) -> bytes:
        """Strip the common leading directory chain from every member.

        Haskell hierarchical module names must line up with the archive
        layout GHC searches, so a shared wrapper prefix is noise once
        removed. Returns the original bytes when no stripping applies.
        """
        dir_parts = [PurePosixPath(info.filename).parts[:-1] for info in files]
        if not dir_parts:
            return archive_bytes
        common = dir_parts[0]
        for parts in dir_parts[1:]:
            depth = 0
            while depth < len(common) and depth < len(parts) and common[depth] == parts[depth]:
                depth += 1
            common = common[:depth]
            if not common:
                return archive_bytes
        if not common:
            return archive_bytes

        buffer = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(archive_bytes)) as src,
            zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as dst,
        ):
            for info in files:
                rel = PurePosixPath(info.filename).parts[len(common) :]
                if not rel:
                    continue
                new_info = zipfile.ZipInfo("/".join(rel), date_time=(1980, 1, 1, 0, 0, 0))
                new_info.compress_type = zipfile.ZIP_DEFLATED
                dst.writestr(new_info, src.read(info))
        return buffer.getvalue()


class PrologProjectLanguage(ArchiveIgnoreMixin):
    """SWI-Prolog: ``.pl``/``.plt``/``.pro`` sources, no external packages (ADR 0094)."""

    name = "prolog"
    label = "Prolog"
    source_label = "Prolog (.pl/.plt/.pro)"
    required_packages_placeholder = "(Prolog projects do not support external packages)"
    archive_ignore_component_patterns = PROLOG_ARCHIVE_IGNORE_COMPONENT_PATTERNS

    _SOURCE_EXTS = (".pl", ".plt", ".pro")

    def runtime_version(self) -> str:
        return str(settings.CODE_PROJECT_PROLOG_VERSION)

    def is_source_filename(self, filename: str) -> bool:
        # A bare ".pl"/".plt"/".pro" name is a hidden file, not a source
        # suffix — the runner's Path.suffix check agrees it is not source.
        lower = filename.lower()
        return any(lower.endswith(ext) and len(lower) > len(ext) for ext in self._SOURCE_EXTS)

    def is_source_member(self, filename: str) -> bool:
        return self.is_source_filename(filename)

    def upload_error(self) -> str:
        return "Upload a Prolog (.pl/.pro) file or ZIP."

    def requirements_member_name(self) -> str:
        # Kept so a stray manifest member is read and explicitly
        # rejected by validate_dependencies rather than silently ignored.
        return "dependencies.txt"

    def validate_dependencies(self, text: str | None) -> list[str]:
        return runner_cdeps.validate_dependencies(text, label="Prolog")

    def render_dependencies(self, lines: list[str]) -> str:
        return runner_cdeps.dependencies_to_text(lines)

    def dependency_key(self, line: str) -> str:
        return runner_cdeps.dependency_key(line)

    def is_valid_target_function(self, name: str) -> bool:
        # ``name/arity`` — explicit arity is part of Prolog predicate
        # identity; the harness/driver re-validate strictly. A quoted
        # atom name may itself contain ``/`` (``'a/b'/2``); an unquoted
        # name may not, which also rejects ``a/b/2``/``a//2`` shapes.
        stripped = name.strip()
        name_part, sep, arity = stripped.rpartition("/")
        if not sep or not arity.isdigit():
            return False
        name_part = name_part.strip()
        if name_part.startswith("'"):
            i = 1
            while i < len(name_part):
                if name_part[i] == "'":
                    if i + 1 < len(name_part) and name_part[i + 1] == "'":
                        i += 2
                        continue
                    return i == len(name_part) - 1
                i += 1
            return False
        return bool(name_part) and "/" not in name_part

    def normalize_archive(self, archive_bytes: bytes, files: list[zipfile.ZipInfo]) -> bytes:
        """Strip the common leading directory chain from every member.

        Same rule as C/Java: ``use_module`` references are library
        atoms, not filesystem paths, so a shared wrapper prefix is pure
        noise once removed. Returns the original bytes when no stripping
        applies.
        """
        dir_parts = [PurePosixPath(info.filename).parts[:-1] for info in files]
        if not dir_parts:
            return archive_bytes
        common = dir_parts[0]
        for parts in dir_parts[1:]:
            depth = 0
            while depth < len(common) and depth < len(parts) and common[depth] == parts[depth]:
                depth += 1
            common = common[:depth]
            if not common:
                return archive_bytes
        if not common:
            return archive_bytes

        buffer = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(archive_bytes)) as src,
            zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as dst,
        ):
            for info in files:
                rel = PurePosixPath(info.filename).parts[len(common) :]
                if not rel:
                    continue
                new_info = zipfile.ZipInfo("/".join(rel), date_time=(1980, 1, 1, 0, 0, 0))
                new_info.compress_type = zipfile.ZIP_DEFLATED
                dst.writestr(new_info, src.read(info))
        return buffer.getvalue()


class RustProjectLanguage(ArchiveIgnoreMixin):
    """rustc/Cargo: ``.rs`` sources, ``dependencies.txt`` Cargo entries (ADR 0108)."""

    name = "rust"
    label = "Rust"
    source_label = "Rust (.rs)"
    archive_ignore_component_patterns = RUST_ARCHIVE_IGNORE_COMPONENT_PATTERNS
    required_packages_placeholder = 'serde = "1"\ntokio = { version = "1", features = ["full"] }'
    # Cargo dependencies must be declared in the run's Cargo.toml, so
    # run payloads carry the merged instructor+student set and the
    # runner resolves all of it into the per-run Cargo.lock (ADR 0108).
    environment_uses_merged_requirements = True

    # ``func`` or ``module::func`` — module is the sanitized file-stem
    # module name (dashes become underscores); the harness performs the
    # real binding lookup.
    _TARGET_FN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(::[A-Za-z_][A-Za-z0-9_]*)?$")

    def runtime_version(self) -> str:
        return str(settings.CODE_PROJECT_RUST_VERSION)

    def is_source_filename(self, filename: str) -> bool:
        return filename.lower().endswith(".rs")

    def is_source_member(self, filename: str) -> bool:
        return self.is_source_filename(filename)

    def upload_error(self) -> str:
        return "Upload a Rust (.rs) file or ZIP."

    def requirements_member_name(self) -> str:
        return "dependencies.txt"

    def validate_dependencies(self, text: str | None) -> list[str]:
        return runner_rustdeps.validate_dependencies(text)

    def render_dependencies(self, lines: list[str]) -> str:
        return runner_rustdeps.dependencies_to_text(lines)

    def dependency_key(self, line: str) -> str:
        return runner_rustdeps.dependency_key(line)

    def is_valid_target_function(self, name: str) -> bool:
        return bool(self._TARGET_FN.fullmatch(name.strip()))

    def normalize_archive(self, archive_bytes: bytes, files: list[zipfile.ZipInfo]) -> bytes:
        """Strip the common leading directory chain from every member.

        Same rule as Java/C: the generated ``cornmark_lib.rs`` declares
        each member as a crate module by archive-relative path, so a
        shared wrapper prefix is pure noise once removed. Returns the
        original bytes when no stripping applies.
        """
        dir_parts = [PurePosixPath(info.filename).parts[:-1] for info in files]
        if not dir_parts:
            return archive_bytes
        common = dir_parts[0]
        for parts in dir_parts[1:]:
            depth = 0
            while depth < len(common) and depth < len(parts) and common[depth] == parts[depth]:
                depth += 1
            common = common[:depth]
            if not common:
                return archive_bytes
        if not common:
            return archive_bytes

        buffer = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(archive_bytes)) as src,
            zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as dst,
        ):
            for info in files:
                rel = PurePosixPath(info.filename).parts[len(common) :]
                if not rel:
                    continue
                new_info = zipfile.ZipInfo("/".join(rel), date_time=(1980, 1, 1, 0, 0, 0))
                new_info.compress_type = zipfile.ZIP_DEFLATED
                dst.writestr(new_info, src.read(info))
        return buffer.getvalue()


class GoProjectLanguage(ArchiveIgnoreMixin):
    """Go modules: ``.go`` sources, ``dependencies.txt`` module pins."""

    name = "go"
    label = "Go"
    source_label = "Go (.go)"
    required_packages_placeholder = "github.com/stretchr/testify@v1.10.0"
    archive_ignore_component_patterns = GO_ARCHIVE_IGNORE_COMPONENT_PATTERNS

    def runtime_version(self) -> str:
        return str(settings.CODE_PROJECT_GO_VERSION)

    def is_source_filename(self, filename: str) -> bool:
        return filename.lower().endswith(".go")

    def is_source_member(self, filename: str) -> bool:
        return filename.lower().endswith(".go")

    def upload_error(self) -> str:
        return "Upload a Go (.go) file or ZIP."

    def requirements_member_name(self) -> str:
        return "dependencies.txt"

    def validate_dependencies(self, text: str | None) -> list[str]:
        return runner_gomoddeps.validate_dependencies(text)

    def render_dependencies(self, lines: list[str]) -> str:
        return runner_gomoddeps.dependencies_to_text(lines)

    def dependency_key(self, line: str) -> str:
        return runner_gomoddeps.dependency_key(line)

    def is_valid_target_function(self, name: str) -> bool:
        # ``main`` is the program entrypoint and ``init`` cannot be
        # referenced as a function value — neither is testable.
        stripped = name.strip()
        return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", stripped)) and stripped not in {
            "main",
            "init",
        }

    def normalize_archive(self, archive_bytes: bytes, files: list[zipfile.ZipInfo]) -> bytes:
        """Strip the common leading directory chain from every member.

        Same rule as Java/C: Go package paths are derived from the
        generated module root, so a shared wrapper prefix is pure noise
        once removed. Returns the original bytes when no stripping
        applies so canonical archives keep their checksum.
        """
        dir_parts = [PurePosixPath(info.filename).parts[:-1] for info in files]
        if not dir_parts:
            return archive_bytes
        common = dir_parts[0]
        for parts in dir_parts[1:]:
            depth = 0
            while depth < len(common) and depth < len(parts) and common[depth] == parts[depth]:
                depth += 1
            common = common[:depth]
            if not common:
                return archive_bytes
        if not common:
            return archive_bytes

        buffer = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(archive_bytes)) as src,
            zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as dst,
        ):
            for info in files:
                rel = PurePosixPath(info.filename).parts[len(common) :]
                if not rel:
                    continue
                new_info = zipfile.ZipInfo("/".join(rel), date_time=(1980, 1, 1, 0, 0, 0))
                new_info.compress_type = zipfile.ZIP_DEFLATED
                dst.writestr(new_info, src.read(info))
        return buffer.getvalue()


class SwiftProjectLanguage(ArchiveIgnoreMixin):
    """Swift: ``.swift`` sources, stdlib + XCTest only (ADR 0107)."""

    name = "swift"
    label = "Swift"
    source_label = "Swift (.swift)"
    required_packages_placeholder = "(Swift projects do not support external packages)"
    archive_ignore_component_patterns = SWIFT_ARCHIVE_IGNORE_COMPONENT_PATTERNS

    def runtime_version(self) -> str:
        return str(settings.CODE_PROJECT_SWIFT_VERSION)

    def is_source_filename(self, filename: str) -> bool:
        # A bare ".swift" name is a hidden file, not a source suffix —
        # the runner's Path.suffix check agrees it is not source.
        lower = filename.lower()
        return lower.endswith(".swift") and len(lower) > len(".swift")

    def is_source_member(self, filename: str) -> bool:
        return self.is_source_filename(filename)

    def upload_error(self) -> str:
        return "Upload a Swift (.swift) file or ZIP."

    def requirements_member_name(self) -> str:
        # Kept so a stray manifest member is read and explicitly
        # rejected by validate_dependencies rather than silently ignored.
        return "dependencies.txt"

    def validate_dependencies(self, text: str | None) -> list[str]:
        return runner_cdeps.validate_dependencies(text, label="Swift")

    def render_dependencies(self, lines: list[str]) -> str:
        return runner_cdeps.dependencies_to_text(lines)

    def dependency_key(self, line: str) -> str:
        return runner_cdeps.dependency_key(line)

    def is_valid_target_function(self, name: str) -> bool:
        # Top-level ``func`` declarations only — the harness's scanner
        # cannot see methods inside types, and ``main`` is not special
        # (Swift entry points are ``main.swift``/``@main``, not a func).
        return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name.strip()))

    def normalize_archive(self, archive_bytes: bytes, files: list[zipfile.ZipInfo]) -> bytes:
        """Strip the common leading directory chain from every member.

        Same rule as Java/C: Swift files in one module see each other
        regardless of directory layout, so a shared wrapper prefix is
        pure noise once removed. Returns the original bytes when no
        stripping applies.
        """
        dir_parts = [PurePosixPath(info.filename).parts[:-1] for info in files]
        if not dir_parts:
            return archive_bytes
        common = dir_parts[0]
        for parts in dir_parts[1:]:
            depth = 0
            while depth < len(common) and depth < len(parts) and common[depth] == parts[depth]:
                depth += 1
            common = common[:depth]
            if not common:
                return archive_bytes
        if not common:
            return archive_bytes

        buffer = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(archive_bytes)) as src,
            zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as dst,
        ):
            for info in files:
                rel = PurePosixPath(info.filename).parts[len(common) :]
                if not rel:
                    continue
                new_info = zipfile.ZipInfo("/".join(rel), date_time=(1980, 1, 1, 0, 0, 0))
                new_info.compress_type = zipfile.ZIP_DEFLATED
                dst.writestr(new_info, src.read(info))
        return buffer.getvalue()


_REGISTRY: dict[str, ProjectLanguage] = {
    PythonProjectLanguage.name: PythonProjectLanguage(),
    JavaProjectLanguage.name: JavaProjectLanguage(),
    KotlinProjectLanguage.name: KotlinProjectLanguage(),
    CProjectLanguage.name: CProjectLanguage(),
    CppProjectLanguage.name: CppProjectLanguage(),
    JavaScriptProjectLanguage.name: JavaScriptProjectLanguage(),
    TypeScriptProjectLanguage.name: TypeScriptProjectLanguage(),
    HaskellProjectLanguage.name: HaskellProjectLanguage(),
    RacketProjectLanguage.name: RacketProjectLanguage(),
    PrologProjectLanguage.name: PrologProjectLanguage(),
    GoProjectLanguage.name: GoProjectLanguage(),
    SwiftProjectLanguage.name: SwiftProjectLanguage(),
    RustProjectLanguage.name: RustProjectLanguage(),
}


def snapshot_language_runtime(
    snapshot: dict[str, Any], *, project_language: str | None = None
) -> tuple[str, str]:
    """Resolve ``(language, runtime_version)`` pinned by a version snapshot.

    Snapshots published after the language field existed carry top-level
    ``language`` and ``environment.runtime_version``; older ones fall
    back to the project's current language, the legacy
    ``environment.python_version`` key, then the adapter's operator
    default. Single source of truth for run payloads and env builds.
    """
    environment = snapshot.get("environment")
    environment = environment if isinstance(environment, dict) else {}
    language = str(
        snapshot.get("language")
        or project_language
        or environment.get("language")
        or DEFAULT_LANGUAGE
    )
    lang = get_language(language)
    runtime_version = str(
        environment.get("runtime_version")
        or environment.get("python_version")  # pre-language snapshots
        or lang.runtime_version()
    )
    return language, runtime_version


def get_language(name: str | None) -> ProjectLanguage:
    """Return the registered language for ``name`` (``None`` → default).

    Raises ``ValidationError`` for unregistered names so API callers get
    a validation error rather than a 500.
    """
    key = name or DEFAULT_LANGUAGE
    try:
        return _REGISTRY[key]
    except KeyError:
        raise exceptions.ValidationError({"language": f"Unsupported language {key!r}."}) from None


def language_names() -> list[str]:
    return sorted(_REGISTRY)


def _language_configs() -> dict[str, Any]:
    """``{name: ProjectLanguageConfig}`` rows (empty when unmigrated)."""
    from apps.projects.models import ProjectLanguageConfig

    return {c.name: c for c in ProjectLanguageConfig.objects.all()}


def enabled_language_names() -> set[str]:
    """Registry languages a superuser has enabled for NEW projects.

    A language is offered when it is registered here and either has no
    ``ProjectLanguageConfig`` row (default: enabled) or its row has
    ``enabled=True`` — the admin manages availability without code
    changes (ADR 0055). The gate also applies to language *changes* on
    existing projects (ADR 0105); projects already on a disabled
    language keep it because their ``language`` resolves through
    :func:`get_language` directly, never through this gate.
    """
    configs = _language_configs()
    return {name for name in _REGISTRY if _config_enables(name, configs)}


def _config_enables(name: str, configs: dict[str, Any]) -> bool:
    """Missing row ⇒ enabled (default-on until an admin disables it)."""
    config = configs.get(name)
    return config is None or config.enabled


def project_language_options() -> list[dict[str, str]]:
    """``[{name, label, required_packages_placeholder}]`` for enabled
    languages, sorted by name."""
    configs = _language_configs()
    options = []
    for name in sorted(_REGISTRY):
        if not _config_enables(name, configs):
            continue
        lang = _REGISTRY[name]
        config = configs.get(name)
        label = (config.label if config else "") or lang.label
        options.append(
            {
                "name": name,
                "label": label,
                "required_packages_placeholder": lang.required_packages_placeholder,
            }
        )
    return options
