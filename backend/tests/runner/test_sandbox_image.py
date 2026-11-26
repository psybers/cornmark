"""Static guards for the language sandbox Dockerfiles' mount-point modes.

The runner mounts tmpfs filesystems at ``/tmp`` and ``/work/jt`` inside
the sandbox container, and a Docker tmpfs mount inherits the mode of
the image directory it covers. ``/work/jt`` holds the generated pytest
files for ``unit_test`` kinds and must be writable by the unprivileged
sandbox user (65534); if the image ships it ``0755 root:root`` every
unit test fails with ``harness_error:PermissionError`` before pytest
runs. These checks run everywhere (unlike ``test_live.py``, which needs
a Linux runsc host) so the image contract cannot silently regress.
"""

import re
from pathlib import Path

from gradely_runner import languages

REPO_ROOT = Path(__file__).resolve().parents[3]
DOCKERFILE = REPO_ROOT / languages.get_language("python").sandbox_dockerfile()


def test_jt_mountpoint_is_created() -> None:
    assert "/work/jt" in DOCKERFILE.read_text()


def test_jt_mountpoint_is_world_writable() -> None:
    """The /work/jt tmpfs inherits this mode — it must be 1777 like /tmp."""
    text = DOCKERFILE.read_text()
    assert re.search(r"chmod\s+1777\s+/work/jt", text), (
        "sandbox Dockerfile must chmod 1777 /work/jt: the runner's tmpfs "
        "mount inherits the mountpoint mode and the sandbox user is "
        "unprivileged"
    )


def test_every_registered_language_declares_an_existing_dockerfile() -> None:
    """Each language runtime's ``sandbox_dockerfile`` must resolve to a
    real file in the repo so a per-language image can actually be built."""
    for name in languages.language_names():
        path = REPO_ROOT / languages.get_language(name).sandbox_dockerfile()
        assert path.is_file(), (
            f"language {name!r} declares sandbox dockerfile "
            f"{path} which does not exist"
        )
