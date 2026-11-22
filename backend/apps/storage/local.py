"""Local-volume private file storage (ADR 0004).

Implements the private-storage boundary behind ``settings.PRIVATE_FILE_ROOT``:
object keys are validated relative POSIX paths, writes are atomic
(temp file + rename in the same directory), and every resolved path is
re-checked to stay inside the root so a malformed key can never escape it.
A future object-store backend can implement the same ``put``/``open``
surface without touching callers.
"""

import os
import uuid
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from django.conf import settings


class UnsafeObjectKeyError(ValueError):
    """Object key is absolute, escaping, or otherwise not a safe relative path."""


def _validate_object_key(object_key: str) -> PurePosixPath:
    """Return the normalized relative path for ``object_key`` or raise.

    Keys are server-generated (``imports/<ids>.pdf``), but they are still
    treated as untrusted at the storage boundary: no absolute paths, no
    ``..`` segments, no backslashes or control characters.
    """
    if not object_key or len(object_key) > 512:
        raise UnsafeObjectKeyError("Invalid object key.")
    if "\\" in object_key or object_key.startswith("/"):
        raise UnsafeObjectKeyError("Invalid object key.")
    path = PurePosixPath(object_key)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise UnsafeObjectKeyError("Invalid object key.")
    if any(ord(ch) < 32 for ch in object_key):
        raise UnsafeObjectKeyError("Invalid object key.")
    return path


class LocalPrivateFileStore:
    """Private file store backed by a local persistent volume."""

    @property
    def _root(self) -> Path:
        # Resolved lazily so tests/deployments can override
        # PRIVATE_FILE_ROOT per-process via settings.
        return Path(settings.PRIVATE_FILE_ROOT).resolve()

    def _resolve(self, object_key: str) -> Path:
        rel = _validate_object_key(object_key)
        target = (self._root / Path(*rel.parts)).resolve()
        if not target.is_relative_to(self._root):
            raise UnsafeObjectKeyError("Object key escapes the private file root.")
        return target

    def put(self, object_key: str, data: bytes) -> None:
        """Atomically store ``data`` at ``object_key`` (temp + rename)."""
        target = self._resolve(object_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        try:
            tmp.write_bytes(data)
            os.replace(tmp, target)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    def open(self, object_key: str) -> BinaryIO:
        """Open the stored object for reading; FileNotFoundError if absent."""
        return open(self._resolve(object_key), "rb")

    def exists(self, object_key: str) -> bool:
        try:
            return self._resolve(object_key).is_file()
        except UnsafeObjectKeyError:
            return False

    def iter_files(self) -> Iterator[tuple[str, float]]:
        """Yield ``(object_key, mtime)`` for every stored file.

        Dotfiles and in-flight ``.name.<uuid>.tmp`` write temporaries are
        skipped — they are never valid object keys.
        """
        root = self._root
        if not root.is_dir():
            return
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.name.startswith("."):
                continue
            yield path.relative_to(root).as_posix(), path.stat().st_mtime

    def delete(self, object_key: str) -> None:
        """Remove a stored object and prune emptied parent directories."""
        target = self._resolve(object_key)
        target.unlink(missing_ok=True)
        root = self._root
        parent = target.parent
        while parent != root:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent


default_store = LocalPrivateFileStore()
