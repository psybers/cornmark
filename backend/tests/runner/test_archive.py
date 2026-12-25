"""Tests for submission archive validation/extraction (cornmark_runner.archive)."""

import io
import stat
import zipfile
from pathlib import Path, PurePosixPath

import pytest

from cornmark_runner import archive


def make_zip(members: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_valid_archive(tmp_path: Path) -> None:
    data = make_zip({"main.py": "print('hi')\n", "lib/helper.py": "x = 1\n", "data.txt": "hi"})
    names = archive.extract_archive(data, tmp_path / "src")
    assert sorted(names) == ["data.txt", "lib/helper.py", "main.py"]
    assert (tmp_path / "src" / "main.py").read_text() == "print('hi')\n"


def test_directory_entries_tolerated(tmp_path: Path) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("pkg/", "")
        zf.writestr("pkg/mod.py", "x=1")
    archive.extract_archive(buf.getvalue(), tmp_path / "src")
    assert (tmp_path / "src" / "pkg" / "mod.py").exists()


@pytest.mark.parametrize(
    "name",
    ["../evil.py", "a/../../evil.py", "/abs.py", "C:/win.py", "a\\b.py", ".."],
)
def test_unsafe_names_rejected(name: str) -> None:
    data = make_zip({name: "x=1", "ok.py": "x=1"})
    with pytest.raises(archive.ArchiveError):
        archive.validate_archive(data)


def test_odd_but_safe_names_normalize(tmp_path: Path) -> None:
    # "./x.py" and "a//b.py" collapse to safe relative paths.
    data = make_zip({"./x.py": "x=1", "a//b.py": "y=2"})
    archive.extract_archive(data, tmp_path / "src")
    assert (tmp_path / "src" / "x.py").exists()
    assert (tmp_path / "src" / "a" / "b.py").exists()


def test_symlink_rejected() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo("link.py")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "target")
        zf.writestr("ok.py", "x=1")
    with pytest.raises(archive.ArchiveError):
        archive.validate_archive(buf.getvalue())


def test_no_python_rejected() -> None:
    data = make_zip({"readme.txt": "hello"})
    with pytest.raises(archive.ArchiveError):
        archive.validate_archive(data)


def test_empty_archive_rejected() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w"):
        pass
    with pytest.raises(archive.ArchiveError):
        archive.validate_archive(buf.getvalue())


def test_not_a_zip_rejected() -> None:
    with pytest.raises(archive.ArchiveError):
        archive.validate_archive(b"this is not a zip")


def test_oversize_file_rejected() -> None:
    data = make_zip({"big.py": "x" * (archive.MAX_FILE_BYTES + 1)})
    with pytest.raises(archive.ArchiveError):
        archive.validate_archive(data)


def test_too_many_members_rejected() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        for i in range(60):
            zf.writestr(f"f{i}.py", "x=1")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(archive, "MAX_ARCHIVE_MEMBERS", 50)
        with pytest.raises(archive.ArchiveError, match="maximum 50, including folders"):
            archive.validate_archive(buf.getvalue())


def test_extraction_cannot_escape(tmp_path: Path) -> None:
    # Even if validation were bypassed, _safe_target re-checks.
    with pytest.raises(archive.ArchiveError):
        archive._safe_target(tmp_path, "../escape.py")


def test_conflicting_member_paths_rejected(tmp_path: Path) -> None:
    """``a`` as a file followed by ``a/b.py`` must be an ArchiveError,
    not an uncaught OSError crashing the request."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("a", "x")
        zf.writestr("a/b.py", "y=1")
    with pytest.raises(archive.ArchiveError):
        archive.extract_archive(buf.getvalue(), tmp_path / "out")


def test_duplicate_member_names_rejected() -> None:
    """Two entries with the same name would silently overwrite each
    other on extraction — the archive is ambiguous and must be refused."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("main.py", "x = 1\n")
        zf.writestr("main.py", "x = 2\n")
        zf.writestr("ok.py", "y = 1\n")
    with pytest.raises(archive.ArchiveError, match="duplicate"):
        archive.validate_archive(buf.getvalue())


def _noise_dir(name: str) -> bool:
    return "noise" in PurePosixPath(name).parts


def test_validate_and_filter_archive_removes_ignored_files() -> None:
    data = make_zip(
        {
            "main.py": "x=1\n",
            "noise/junk.txt": "junk",
            "pkg/noise/cache.bin": "cache",
            "pkg/util.py": "y=2\n",
        }
    )
    filtered, files = archive.validate_and_filter_archive(
        data,
        is_ignored_member=_noise_dir,
    )
    assert filtered != data
    assert [info.filename for info in files] == ["main.py", "pkg/util.py"]
    with zipfile.ZipFile(io.BytesIO(filtered)) as zf:
        assert zf.namelist() == ["main.py", "pkg/util.py"]
        assert zf.read("pkg/util.py") == b"y=2\n"


def test_validate_and_filter_archive_preserves_bytes_without_ignored_files() -> None:
    data = make_zip({"main.py": "x=1\n", "pkg/util.py": "y=2\n"})
    filtered, files = archive.validate_and_filter_archive(
        data,
        is_ignored_member=_noise_dir,
    )
    assert filtered == data
    assert [info.filename for info in files] == ["main.py", "pkg/util.py"]


def test_validate_and_filter_archive_excludes_ignored_payloads_from_limits() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("main.py", "x=1")
        zf.writestr("noise/big.bin", "x" * 20)
        info = zipfile.ZipInfo("noise/link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "target")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(archive, "MAX_FILE_BYTES", 10)
        filtered, files = archive.validate_and_filter_archive(
            buf.getvalue(),
            is_ignored_member=_noise_dir,
        )
    assert [info.filename for info in files] == ["main.py"]
    with zipfile.ZipFile(io.BytesIO(filtered)) as zf:
        assert zf.namelist() == ["main.py"]


def test_validate_and_filter_archive_removes_ignored_empty_directories() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("main.py", "x=1")
        zf.writestr("noise/", "")
    filtered, files = archive.validate_and_filter_archive(
        buf.getvalue(),
        is_ignored_member=_noise_dir,
    )
    assert [info.filename for info in files] == ["main.py"]
    with zipfile.ZipFile(io.BytesIO(filtered)) as zf:
        assert zf.namelist() == ["main.py"]


def test_validate_and_filter_archive_counts_raw_members_before_ignoring() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("main.py", "x=1")
        for index in range(6):
            zf.writestr(f"noise/{index}.bin", "x")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(archive, "MAX_ARCHIVE_MEMBERS", 5)
        with pytest.raises(archive.ArchiveError, match="maximum 5, including folders"):
            archive.validate_and_filter_archive(
                buf.getvalue(),
                is_ignored_member=_noise_dir,
            )


def test_normalized_duplicate_member_names_rejected() -> None:
    """``./x.py`` and ``x.py`` normalize to the same target path."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("./x.py", "x = 1\n")
        zf.writestr("x.py", "x = 2\n")
    with pytest.raises(archive.ArchiveError, match="duplicate"):
        archive.validate_archive(buf.getvalue())
