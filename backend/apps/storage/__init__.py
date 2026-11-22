"""Private file storage (PLAN.md architecture: ``apps/storage/``).

PDFs and other private artifacts live outside the public web root under
``settings.PRIVATE_FILE_ROOT`` and are only reachable through
authorized same-origin endpoints. Object keys are opaque,
server-generated relative paths; callers never supply filesystem paths.
"""

from apps.storage.local import (
    BackupInProgressError,
    LocalPrivateFileStore,
    UnsafeObjectKeyError,
    default_store,
)

__all__ = [
    "BackupInProgressError",
    "LocalPrivateFileStore",
    "UnsafeObjectKeyError",
    "default_store",
]
