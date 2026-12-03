"""Cargo dependency policy for Rust code projects (ADR 0108).

Student- and instructor-supplied Rust dependencies are untrusted input.
Only crates.io dependency entries are accepted — anything that could
redirect resolution away from the operator-approved crates.io index or
smuggle a URL/path/git/shell syntax is rejected.

Each line is one Cargo dependency entry in TOML key/value form::

    serde = "1"
    tokio = { version = "1", features = ["full"], default-features = false }
    anyhow                                     # bare name → "*"

A bare crate name (no ``=``) is normalized to ``name = "*"``. Inside an
inline table only ``version`` (string), ``features`` (array of strings),
and ``default-features`` (bool) are permitted — ``git``, ``path``,
``registry``, ``workspace``, ``optional``, ``package`` renames, and
build-dependency tables are all rejected, so crates.io is the only
registry a submission can reach.

Normalized lines *are* TOML dependency entries: the runner embeds them
verbatim under ``[dependencies]`` in the generated ``Cargo.toml``, so
rendering is identity and the env-image tag, probe manifest, and
project manifest all agree byte-for-byte.
"""

import re
from typing import NoReturn

from cornmark_runner.requirements import RequirementsError

MAX_REQUIREMENT_LINE_LENGTH = 2000
MAX_REQUIREMENTS_BYTES = 256 * 1024
MAX_FEATURES = 64

# crates.io names: ASCII alnum plus ``-``/``_``, up to 64 chars.
_CRATE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
# Cargo semver requirement operators/charset. Deliberately excludes
# quotes, braces, brackets, ``#``, ``;``, ``|``, ``&``, ``$``, backtick,
# and backslash so a requirement can never carry TOML/shell syntax.
_VERSION_REQ = re.compile(r"^[0-9A-Za-z.*+\-~^<>=, ]{1,200}$")
_FEATURE_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.+-]{0,63}$")
_BANNED_SUBSTRINGS = ("$", "`", "\\", "'", ";", "|", "&", "/")

_TABLE_KEYS = {"version", "features", "default-features"}


def _fail(message: str, *, line: int | None = None) -> NoReturn:
    raise RequirementsError(message, line=line)


def _strip_comment(line: str) -> str:
    """Remove a trailing ``#`` comment outside string/array literals."""
    depth = 0
    in_str = False
    i = 0
    while i < len(line):
        ch = line[i]
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        elif ch == "#" and depth == 0:
            return line[:i]
        i += 1
    return line


def _check_name(name: str, *, line_no: int) -> str:
    if not _CRATE_NAME.match(name):
        _fail("crate name must be a crates.io package identifier.", line=line_no)
    return name


def _check_version(version: str, *, line_no: int) -> str:
    if not _VERSION_REQ.match(version):
        _fail("version must be a Cargo semver requirement token.", line=line_no)
    return version


def _parse_string(text: str, *, line_no: int, what: str) -> str:
    text = text.strip()
    if len(text) < 2 or not (text.startswith('"') and text.endswith('"')):
        _fail(f"{what} must be a quoted string.", line=line_no)
    inner = text[1:-1]
    if '"' in inner or "\\" in inner:
        _fail(f"{what} must not contain escapes or quotes.", line=line_no)
    return inner


def _split_top_commas(text: str) -> list[str]:
    """Split on commas at bracket depth 0, ignoring commas in strings."""
    parts: list[str] = []
    depth = 0
    in_str = False
    start = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(text[start:i])
            start = i + 1
        i += 1
    parts.append(text[start:])
    return parts


def _parse_features(text: str, *, line_no: int) -> list[str]:
    text = text.strip()
    if not (text.startswith("[") and text.endswith("]")):
        _fail("features must be an array of strings.", line=line_no)
    inner = text[1:-1].strip()
    if not inner:
        return []
    features: list[str] = []
    for raw in _split_top_commas(inner):
        item = _parse_string(raw, line_no=line_no, what="feature name")
        if not _FEATURE_NAME.match(item):
            _fail("feature names must be Cargo feature identifiers.", line=line_no)
        features.append(item)
    if len(features) > MAX_FEATURES:
        _fail("too many features on one dependency.", line=line_no)
    return sorted(set(features))


def _parse_inline_table(body: str, *, line_no: int) -> str:
    """Validate a ``{ ... }`` dependency table; return canonical TOML."""
    inner = body.strip()
    if not (inner.startswith("{") and inner.endswith("}")):
        _fail("dependency value must be a version string or inline table.", line=line_no)
    inner = inner[1:-1].strip()
    if not inner:
        return '"*"'
    version: str | None = None
    features: list[str] = []
    default_features: bool | None = None
    seen: set[str] = set()
    for raw in _split_top_commas(inner):
        piece = raw.strip()
        if not piece:
            continue
        key, sep, value = piece.partition("=")
        key = key.strip()
        if not sep or key not in _TABLE_KEYS:
            _fail(
                "inline dependency tables allow only version, features, and default-features.",
                line=line_no,
            )
        if key in seen:
            _fail(f"duplicate '{key}' key in dependency table.", line=line_no)
        seen.add(key)
        value = value.strip()
        if key == "version":
            version = _check_version(
                _parse_string(value, line_no=line_no, what="version"), line_no=line_no
            )
        elif key == "features":
            features = _parse_features(value, line_no=line_no)
        else:  # default-features
            if value not in ("true", "false"):
                _fail("default-features must be true or false.", line=line_no)
            default_features = value == "false"
    parts: list[str] = []
    if version is not None:
        parts.append(f'version = "{version}"')
    if features:
        feats = ", ".join(f'"{f}"' for f in features)
        parts.append(f"features = [{feats}]")
    if default_features is not None:
        parts.append(f"default-features = {'false' if default_features else 'true'}")
    return "{ " + ", ".join(parts) + " }" if parts else '"*"'


def _check_spec(spec: str, *, line_no: int) -> str:
    if len(spec) > MAX_REQUIREMENT_LINE_LENGTH:
        _fail("dependency line is too long.", line=line_no)
    for bad in _BANNED_SUBSTRINGS:
        if bad in spec:
            _fail(f"character {bad!r} is not allowed in dependencies.", line=line_no)
    if "=" not in spec:
        # Bare crate name → any compatible version.
        name = spec.strip()
        return f'{_check_name(name, line_no=line_no)} = "*"'
    key, _, value = spec.partition("=")
    name = key.strip()
    _check_name(name, line_no=line_no)
    value = value.strip()
    if not value:
        _fail("dependency value must not be empty.", line=line_no)
    if value.startswith('"'):
        version = _parse_string(value, line_no=line_no, what="version")
        return f'{name} = "{_check_version(version, line_no=line_no)}"'
    if value.startswith("{"):
        return f"{name} = {_parse_inline_table(value, line_no=line_no)}"
    _fail("dependency value must be a version string or inline table.", line=line_no)


def validate_dependencies(text: str | None) -> list[str]:
    """Validate dependency text; return normalized TOML entry lines."""
    if text is None:
        return []
    if not isinstance(text, str):
        _fail("dependencies must be text.")
    if len(text.encode("utf-8")) > MAX_REQUIREMENTS_BYTES:
        _fail("dependencies payload is too large.")
    lines: list[str] = []
    for line_no, raw in enumerate(text.splitlines(), start=1):
        if raw.rstrip().endswith("\\"):
            _fail("line continuations are not supported.", line=line_no)
        cleaned = _strip_comment(raw).strip()
        if not cleaned:
            continue
        if cleaned.startswith("[") or cleaned.startswith("-"):
            _fail("table headers and options are not allowed in dependencies.", line=line_no)
        lines.append(_check_spec(cleaned, line_no=line_no))
    return lines


def dependencies_to_text(lines: list[str]) -> str:
    """Render validated lines back to manifest content."""
    return "\n".join(lines) + ("\n" if lines else "")


def dependency_key(line: str) -> str:
    """crates.io package identity for instructor-conflict checks.

    crates.io names are case-insensitive and treat ``-``/``_`` as
    equivalent, so the key is the lowercased name with ``_`` folded to
    ``-`` (version/features are intentionally ignored — the same crate
    at a different pin is still the same dependency).
    """
    name = line.split("=", 1)[0].strip()
    return name.lower().replace("_", "-") if name else ""
