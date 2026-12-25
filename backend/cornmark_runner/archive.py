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


def human_size(value: int) -> str:
    """Render an archive byte limit compactly for validation messages."""
    amount = float(value)
    for unit in ("bytes", "KiB", "MiB", "GiB"):
        if amount < 1024 or unit == "GiB":
            rendered = f"{amount:g}" if amount.is_integer() else f"{amount:.1f}"
            return f"{rendered} {unit}"
        amount /= 1024
    return f"{value} bytes"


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


def _validate_archive(
    data: bytes,
    *,
    is_source_member: Callable[[str], bool] | None = None,
    language_label: str = "Python (.py)",
    is_ignored_member: Callable[[str], bool] | None = None,
) -> tuple[list[zipfile.ZipInfo], bool]:
    """Validate archive bytes; return accepted files and whether members were ignored."""
    source_match = is_source_member or _default_source_member
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        _fail("submission is not a valid ZIP archive.")
    with archive:
        infos = archive.infolist()
        # The raw central-directory count is bounded even when every entry
        # would be ignored; otherwise a tiny archive could still impose an
        # unbounded member-processing cost.
        if len(infos) > MAX_ARCHIVE_MEMBERS:
            _fail(
                f"archive has too many entries (maximum {MAX_ARCHIVE_MEMBERS}, "
                "including folders). Remove files/folders or split the project."
            )
        files: list[zipfile.ZipInfo] = []
        ignored_member = False
        # POSIX path comparison: case variants and Windows trailing-dot
        # names are not normalized (the sandbox filesystem is Linux).
        seen_targets: set[PurePosixPath] = set()
        total = 0
        has_source = False
        for info in infos:
            name = info.filename
            ignored = is_ignored_member is not None and is_ignored_member(name)
            is_dir = name.endswith("/")
            if is_dir:
                # Ignored directory metadata carries no payload but is still
                # omitted from the canonical archive.
                if ignored:
                    ignored_member = True
                else:
                    _validate_member_name(name.rstrip("/"))
                continue
            if ignored:
                # Ignored members are removed before storage/execution, so their
                # payloads and metadata never need to be trusted. They still count
                # toward the raw central-directory bound above.
                ignored_member = True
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
                _fail(
                    f"archive member {name!r} exceeds the per-file limit of "
                    f"{human_size(MAX_FILE_BYTES)}."
                )
            total += info.file_size
            if total > MAX_TOTAL_BYTES:
                _fail(
                    "archive exceeds the total uncompressed size limit of "
                    f"{human_size(MAX_TOTAL_BYTES)}."
                )
            if source_match(name):
                has_source = True
            files.append(info)
        if not files:
            _fail("archive contains no files.")
        if not has_source:
            _fail(f"archive must contain at least one {language_label} file.")
        return files, ignored_member


def validate_archive(
    data: bytes,
    *,
    is_source_member: Callable[[str], bool] | None = None,
    language_label: str = "Python (.py)",
    is_ignored_member: Callable[[str], bool] | None = None,
) -> list[zipfile.ZipInfo]:
    """Validate archive bytes; return the accepted file members.

    ``is_source_member`` decides which members count as language source;
    the archive must contain at least one. ``is_ignored_member`` marks
    disposable files the caller will remove before storage/execution;
    ignored members are exempt from payload validation but still count
    toward the archive-member bound. Raises :class:`ArchiveError` on any
    violation. Directory entries are tolerated (they carry no payload);
    every other accepted member must be a regular file with a safe
    relative name.
    """
    files, _ignored = _validate_archive(
        data,
        is_source_member=is_source_member,
        language_label=language_label,
        is_ignored_member=is_ignored_member,
    )
    return files


def validate_and_filter_archive(
    data: bytes,
    *,
    is_source_member: Callable[[str], bool] | None = None,
    language_label: str = "Python (.py)",
    is_ignored_member: Callable[[str], bool] | None = None,
) -> tuple[bytes, list[zipfile.ZipInfo]]:
    """Validate ``data`` and return bytes with ignored file members removed.

    When nothing is ignored the original bytes are returned unchanged so
    already-canonical submissions keep their checksum. Rewrites are
    deterministic (fixed timestamps) and contain only validated regular
    file members; directory metadata is not preserved because extraction
    recreates parent directories as needed.
    """
    files, ignored_member = _validate_archive(
        data,
        is_source_member=is_source_member,
        language_label=language_label,
        is_ignored_member=is_ignored_member,
    )
    if not ignored_member:
        return data, files

    buffer = io.BytesIO()
    try:
        source = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        _fail("submission is not a valid ZIP archive.")
    with (
        source,
        zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        total = 0
        for info in files:
            # Fixed timestamp keeps the canonical archive deterministic.
            new_info = zipfile.ZipInfo(info.filename, date_time=(1980, 1, 1, 0, 0, 0))
            new_info.compress_type = zipfile.ZIP_DEFLATED
            written = 0
            try:
                with source.open(info) as src, dst.open(new_info, "w") as out:
                    while chunk := src.read(_CHUNK):
                        written += len(chunk)
                        total += len(chunk)
                        # Metadata is validated up front, but do not trust a
                        # forged central-directory size while decompressing:
                        # bound the actual stream just like extraction does.
                        if written > info.file_size or written > MAX_FILE_BYTES:
                            _fail(f"archive member {info.filename!r} size mismatch.")
                        if total > MAX_TOTAL_BYTES:
                            _fail(
                                "archive exceeds the total uncompressed size limit of "
                                f"{human_size(MAX_TOTAL_BYTES)}."
                            )
                        out.write(chunk)
            except ArchiveError:
                raise
            except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError) as exc:
                raise ArchiveError(f"archive member {info.filename!r} cannot be read.") from exc
            if written != info.file_size:
                _fail(f"archive member {info.filename!r} size mismatch.")
    filtered = buffer.getvalue()
    # Revalidate the rewritten bytes and return ZipInfo objects belonging to
    # that archive, since callers use them for subsequent canonicalization.
    return filtered, validate_archive(
        filtered,
        is_source_member=is_source_member,
        language_label=language_label,
    )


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
                            _fail(
                                "archive exceeds the total uncompressed size limit of "
                                f"{human_size(MAX_TOTAL_BYTES)}."
                            )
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
