"""In-sandbox Go module materialization helper.

The runner's language runtimes cannot safely synthesize ``go.mod`` /
``go.sum`` inside shell one-liners: dependency lines are already
policy-validated (``module/path@version``) but still need deduplication
by module path and deterministic rendering. This module runs inside the
sandbox image (``python3`` is present for the Python harness control
plane) and performs the mechanical steps:

- ``prepare`` — copy the submission tree into the module root (stripping
  any student-supplied ``go.mod``/``go.sum`` so ``replace`` directives
  and forged sums cannot bypass the pinned proxy), write a generated
  ``go.mod`` with the exact pinned ``require`` lines, and seed ``go.sum``
  from an optional env-image checksum file.

The Go toolchain itself does resolution/download/verification; this
helper only lays down trusted inputs.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

MODULE_PATH = "cornmark.local/submission"
_SKIP_NAMES = {"go.mod", "go.sum", "go.work", "go.work.sum"}
_SKIP_DIRS = {".git", ".hg", ".svn", "vendor"}


def _copy_sources(src: Path, dst: Path) -> None:
    """Copy ``src`` into ``dst`` without any ``go.mod``/``go.sum`` files."""

    # ``dst`` may itself be a bind mount (the compile stage mounts
    # ``/work/build`` read-write under a read-only ``/work``), so it must
    # never be removed — only its contents.
    dst.mkdir(parents=True, exist_ok=True)
    for child in list(dst.iterdir()):
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()

    # Copy contents without copying metadata. shutil.copytree() applies
    # copystat() to every output directory, including ``dst`` itself;
    # the compile stage pre-creates/chmods that bind-mounted directory,
    # so the unprivileged sandbox user does not own it and metadata
    # preservation fails with EPERM even though writes are allowed.
    def copy_contents(source_dir: Path, target_dir: Path) -> None:
        for child in source_dir.iterdir():
            # Student _test.go files are never part of grading (author tests
            # are injected separately); excluding them also keeps test-only
            # directories from breaking `go build ./...`.
            if (
                child.name in _SKIP_NAMES
                or child.name in _SKIP_DIRS
                or child.name.endswith("_test.go")
            ):
                continue
            target = target_dir / child.name
            if child.is_dir():
                target.mkdir(exist_ok=True)
                copy_contents(child, target)
            elif child.is_file():
                shutil.copyfile(child, target)

    copy_contents(src, dst)


def _require_lines(dep_files: list[Path]) -> list[str]:
    """Collect ``module version`` require lines, deduped by module path."""
    seen: dict[str, str] = {}
    for dep_file in dep_files:
        if not dep_file.is_file():
            continue
        for raw in dep_file.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            module, sep, version = line.rpartition("@")
            if not sep:
                continue
            key = module.lower()
            seen.setdefault(key, f"\t{module} {version}")
    return [seen[k] for k in sorted(seen)]


def _write_go_mod(build: Path, go_version: str, requires: list[str]) -> None:
    lines = [f"module {MODULE_PATH}", "", f"go {go_version}", ""]
    if requires:
        lines.append("require (")
        lines.extend(requires)
        lines.append(")")
        lines.append("")
    (build / "go.mod").write_text("\n".join(lines), encoding="utf-8")


def _toolchain_go_version() -> str:
    """``major.minor`` of the sandbox Go toolchain (``go env GOVERSION``)."""
    try:
        out = subprocess.run(
            ["go", "env", "GOVERSION"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"goenv: cannot determine Go toolchain version: {exc}") from exc
    match = re.fullmatch(r"go(\d+\.\d+)(?:\.\d+)?", out)
    if not match:
        raise SystemExit(f"goenv: unexpected GOVERSION {out!r}")
    return match.group(1)


def prepare(args: argparse.Namespace) -> int:
    src = Path(args.src)
    build = Path(args.build)
    dep_files = [Path(p) for p in args.deps]
    go_version = args.go_version or _toolchain_go_version()
    _copy_sources(src, build)
    requires = _require_lines(dep_files)
    _write_go_mod(build, go_version, requires)
    seed = Path(args.sum_seed) if args.sum_seed else None
    if seed is not None and seed.is_file():
        shutil.copyfile(seed, build / "go.sum")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="goenv")
    sub = parser.add_subparsers(dest="command", required=True)
    prep = sub.add_parser("prepare")
    prep.add_argument("--src", required=True)
    prep.add_argument("--build", required=True)
    prep.add_argument("--go-version", default="")
    prep.add_argument("--deps", action="append", default=[])
    prep.add_argument("--sum-seed", default="")
    prep.set_defaults(func=prepare)
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except OSError as exc:
        print(f"goenv: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
