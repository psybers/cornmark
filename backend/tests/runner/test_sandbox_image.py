"""Static guards for ``backend/sandbox.Dockerfile`` mount-point modes.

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

DOCKERFILE = Path(__file__).resolve().parents[2] / "sandbox.Dockerfile"


def test_jt_mountpoint_is_created() -> None:
    assert "/work/jt" in DOCKERFILE.read_text()


def test_jt_mountpoint_is_world_writable() -> None:
    """The /work/jt tmpfs inherits this mode — it must be 1777 like /tmp."""
    text = DOCKERFILE.read_text()
    assert re.search(r"chmod\s+1777\s+/work/jt", text), (
        "sandbox.Dockerfile must chmod 1777 /work/jt: the runner's tmpfs "
        "mount inherits the mountpoint mode and the sandbox user is "
        "unprivileged"
    )
