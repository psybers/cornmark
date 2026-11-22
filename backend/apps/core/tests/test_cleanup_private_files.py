"""Orphan private-file cleanup command (apps/core)."""

import os
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import call_command
from django.test import override_settings

from apps.lms.models import SubmissionFile
from apps.storage import default_store


@pytest.fixture
def private_root(tmp_path: Path) -> Iterator[Path]:
    """Seeded demo files under an isolated PRIVATE_FILE_ROOT."""
    root = tmp_path / "private"
    with override_settings(DEMO_MODE=True, DEBUG=True, PRIVATE_FILE_ROOT=root):
        call_command("seed_demo")
        yield root


def _put(key: str, data: bytes = b"x") -> None:
    default_store.put(key, data)


def _age(key: str, seconds: float) -> None:
    path = Path(settings.PRIVATE_FILE_ROOT) / key
    os.utime(path, (time.time() - seconds, time.time() - seconds))


@pytest.mark.django_db
def test_cleanup_deletes_only_old_unreferenced_files(private_root: Path) -> None:
    row = SubmissionFile.objects.exclude(object_key__isnull=True).exclude(object_key="").first()
    assert row is not None and row.object_key
    referenced_key = row.object_key
    assert default_store.exists(referenced_key)

    _put("oldorphans/old.pdf")
    _put("orphans/recent.pdf")
    _age("oldorphans/old.pdf", 2 * 3600)
    # A stale in-flight temp file is never a valid object key.
    (private_root / "imports" / ".stale.abc123.tmp").parent.mkdir(parents=True, exist_ok=True)
    (private_root / "imports" / ".stale.abc123.tmp").write_bytes(b"tmp")

    # Dry run: nothing deleted.
    call_command("cleanup_private_files", min_age_hours=1)
    assert default_store.exists("oldorphans/old.pdf")

    call_command("cleanup_private_files", min_age_hours=1, commit=True)

    assert not default_store.exists("oldorphans/old.pdf")
    # Recent unreferenced file kept — may belong to an in-flight job.
    assert default_store.exists("orphans/recent.pdf")
    # Referenced file kept regardless of age.
    _age(referenced_key, 30 * 24 * 3600)
    call_command("cleanup_private_files", min_age_hours=1, commit=True)
    assert default_store.exists(referenced_key)
    # Temp write file untouched (never iterated).
    assert (private_root / "imports" / ".stale.abc123.tmp").exists()
    # Emptied orphan directory pruned; the dir holding the surviving
    # recent file correctly remains.
    assert not (private_root / "oldorphans").exists()
    assert (private_root / "orphans").exists()


@pytest.mark.django_db
def test_cleanup_refuses_while_backup_in_progress(private_root: Path) -> None:
    _put("oldorphans/old.pdf")
    _age("oldorphans/old.pdf", 2 * 3600)
    _put(".backup-in-progress", b"")

    call_command("cleanup_private_files", min_age_hours=1, commit=True)

    # Sentinel present → nothing deleted, even with --commit.
    assert default_store.exists("oldorphans/old.pdf")

    default_store.delete(".backup-in-progress")
    call_command("cleanup_private_files", min_age_hours=1, commit=True)
    assert not default_store.exists("oldorphans/old.pdf")
