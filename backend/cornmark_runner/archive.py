"""Submission archive validation and safe extraction.

Students submit a single source file or a ZIP project. The archive is
untrusted: it is validated *before* anything touches the filesystem —
member count, per-file and total uncompressed sizes, path safety,
symlinks, encryption, and a required source entry (which files count is
the language runtime's call — see ``cornmark_runner.languages``) — then
extracted with every resolved path re-checked to stay inside the
destination. Archive bombs are bounded by the declared uncompressed
sizes (checked up front) plus a counted streaming copy that aborts if a
member exceeds its recorded size.
"""

import io
import stat
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath

MAX_ARCHIVE_MEMBERS = 500
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_TOTAL_BYTES = 16 * 1024 * 1024
_CHUNK = 64 * 1024


class ArchiveError(ValueError):
    """The submitted archive failed validation."""


def _fail(message: str) -> None:
    raise ArchiveError(message)


def _validate_member_name(name: str) -> PurePosixPath:
    if not name or len(name) > 512:
        _fail("archive member name is empty or too long.")
    if "\\" in name or "\x00" in name:
        _fail("archive member name contains forbidden characters.")
    if any(ord(ch) < 32 for ch in name):
        _fail("archive member name contains control characters.")
    path = PurePosixPath(name)
    if path.is_absolute() or (len(name) > 1 and name[1] == ":"):
        _fail("archive member name must be a relative path.")
    if any(part in {"", ".", ".."} for part in path.parts):
        _fail("archive member name contains an unsafe path segment.")
    return path


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0o170000
    return mode == stat.S_IFLNK


def _default_source_member(name: str) -> bool:
    """Legacy default: Python source files (``.py``).

    Callers that know the submission's language should pass that
    language's ``is_source_member`` predicate explicitly; the default
    exists only so direct/test callers keep working.
    """
    return name.lower().endswith(".py")


def validate_archive(
    data: bytes,
    *,
    is_source_member: Callable[[str], bool] | None = None,
    language_label: str = "Python (.py)",
) -> list[zipfile.ZipInfo]:
    """Validate archive bytes; return the accepted file members.

    ``is_source_member`` decides which members count as language source;
    the archive must contain at least one. Raises :class:`ArchiveError`
    on any violation. Directory entries are tolerated (they carry no
    payload); every other member must be a regular file with a safe
    relative name.
    """
    source_match = is_source_member or _default_source_member
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        _fail("submission is not a valid ZIP archive.")
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ARCHIVE_MEMBERS:
            _fail("archive has too many members.")
        files: list[zipfile.ZipInfo] = []
        # POSIX path comparison: case variants and Windows trailing-dot
        # names are not normalized (the sandbox filesystem is Linux).
        seen_targets: set[PurePosixPath] = set()
        total = 0
        has_source = False
        for info in infos:
            name = info.filename
            is_dir = name.endswith("/")
            if is_dir:
                _validate_member_name(name.rstrip("/"))
                continue
            rel = _validate_member_name(name)
            if rel in seen_targets:
                _fail(f"archive has duplicate member {name!r}.")
            seen_targets.add(rel)
            if info.flag_bits & 0x1:
                _fail(f"archive member {name!r} is encrypted.")
            if _is_symlink(info):
                _fail(f"archive member {name!r} is a symbolic link.")
            mode = (info.external_attr >> 16) & 0o170000
            if mode not in (0, stat.S_IFREG):
                _fail(f"archive member {name!r} is not a regular file.")
            if info.file_size > MAX_FILE_BYTES:
                _fail(f"archive member {name!r} exceeds the per-file size limit.")
            total += info.file_size
            if total > MAX_TOTAL_BYTES:
                _fail("archive exceeds the total uncompressed size limit.")
            if source_match(name):
                has_source = True
            files.append(info)
        if not files:
            _fail("archive contains no files.")
        if not has_source:
            _fail(f"archive must contain at least one {language_label} file.")
        return files


def _safe_target(dest: Path, name: str) -> Path:
    rel = _validate_member_name(name)
    target = (dest / Path(*rel.parts)).resolve()
    if not target.is_relative_to(dest.resolve()):
        _fail(f"archive member {name!r} escapes the destination.")
    return target


def extract_archive(
    data: bytes,
    dest: Path,
    *,
    is_source_member: Callable[[str], bool] | None = None,
    language_label: str = "Python (.py)",
) -> list[str]:
    """Validate then extract ``data`` into ``dest``; return member names.

    Writes are capped per member and in total as a second line of defence
    against forged central-directory sizes.
    """
    files = validate_archive(data, is_source_member=is_source_member, language_label=language_label)
    dest.mkdir(parents=True, exist_ok=True)
    names: list[str] = []
    total = 0
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        _fail("submission is not a valid ZIP archive.")
    with archive:
        for info in files:
            target = _safe_target(dest, info.filename)
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                written = 0
                with archive.open(info) as src, open(target, "wb") as out:
                    while chunk := src.read(_CHUNK):
                        written += len(chunk)
                        total += len(chunk)
                        if written > info.file_size or written > MAX_FILE_BYTES:
                            _fail(f"archive member {info.filename!r} size mismatch.")
                        if total > MAX_TOTAL_BYTES:
                            _fail("archive exceeds the total uncompressed size limit.")
                        out.write(chunk)
                    # Read-only for the unprivileged sandbox user; the
                    # runner host user keeps ownership for cleanup.
                    target.chmod(0o644)
            except ArchiveError:
                raise
            except OSError as exc:
                # Conflicting member paths (e.g. ``a`` as file then
                # ``a/b.py``) or unwritable destinations must surface as
                # contract errors, not evaluator crashes.
                _fail(f"archive member {info.filename!r} cannot be extracted: {exc}")
            names.append(info.filename)
    return names
