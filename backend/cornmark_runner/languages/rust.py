"""Rust (rustc/Cargo) runtime for the code-project runner (ADR 0104).

Mirrors the other compiled-language adapters: ``.rs`` source detection,
archive-relative ``.rs`` entrypoints containing a file-scope ``fn main``,
Cargo dependency policy (delegated to :mod:`cornmark_runner.rustdeps`),
``rust{version}`` sandbox/env image naming, Cargo home/target dirs
under ``/work/home`` for per-run fetches/builds and
``/opt/cornmark-rust`` for committed env images, and the
``cornmark_runner.rust_harness`` in-sandbox entry point.

There is no service-level compile stage: the harness generates the
Cargo project (``cornmark_student`` lib + per-test bins) inside the
execution container and drives ``cargo build``/``cargo test`` with
``--offline`` against the run-environment bind — every dependency was
already fetched by the package stage through the allowlisting proxy.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from cornmark_runner import rustdeps as _rustdeps
from cornmark_runner.languages.base import LanguageError, LanguageRuntime
from cornmark_runner.requirements import RequirementsError

if TYPE_CHECKING:
    from cornmark_runner.service import RunnerConfig

_RUST_VERSION = re.compile(r"^\d+\.\d+\.\d+$")

# Cargo/rustc live in the official image's /usr/local/cargo/bin (rustup
# proxies); the sandbox Dockerfile symlinks them into
# /opt/cornmark-rust/bin so env images inherit a stable PATH. Cargo home
# and target dir are per-run under /work/home (the rw run-environment
# bind); builds are capped at one job because the sandbox memory bound
# is far below what parallel rustc invocations need.
_TOOLCHAIN_PATH = "/opt/cornmark-rust/bin:/usr/local/cargo/bin:/usr/local/bin:/usr/bin:/bin"

_ENV_ROOT = "/opt/cornmark-rust"

_CARGO_TOML_HEADER = """\
[package]
name = "cornmark-probe"
version = "0.0.0"
edition = "2021"

[lib]
path = "src/lib.rs"

[dependencies]
"""


def _cargo_env_exports(*, home: str) -> str:
    return (
        f"export PATH={_TOOLCHAIN_PATH} "
        f"CARGO_HOME={home}/cargo CARGO_TARGET_DIR={home}/target "
        "CARGO_BUILD_JOBS=1 TMPDIR=/tmp RUSTUP_HOME=/usr/local/rustup; "
        f"mkdir -p {home}/cargo {home}/target; "
    )


class RustRuntime(LanguageRuntime):
    name = "rust"
    source_label = "Rust (.rs)"

    # -- contract validation -------------------------------------------

    def validate_runtime_version(self, version: str) -> str:
        if not _RUST_VERSION.match(version):
            raise LanguageError("runtime_version must be a Rust release like '1.85.0'.")
        return version

    def validate_entrypoint(self, entrypoint: str) -> str:
        ep = entrypoint.strip()
        path = PurePosixPath(ep)
        if (
            ep.endswith("/")
            or path.is_absolute()
            or "\\" in ep
            or "\x00" in ep
            or any(part in {"", ".", ".."} for part in path.parts)
            or not ep.lower().endswith(".rs")
        ):
            raise LanguageError(
                "entrypoint must be a safe relative path to a Rust source (.rs) inside the archive."
            )
        return ep

    def is_source_member(self, filename: str) -> bool:
        return filename.lower().endswith(".rs")

    # -- dependency policy ----------------------------------------------

    def validate_requirements(self, text: str | None) -> list[str]:
        try:
            return _rustdeps.validate_dependencies(text)
        except RequirementsError as exc:
            raise LanguageError(str(exc)) from exc

    def requirements_text(self, lines: list[str]) -> str:
        return _rustdeps.dependencies_to_text(lines)

    def requirements_filename(self) -> str:
        return "dependencies.txt"

    # -- images ----------------------------------------------------------

    def sandbox_image(self, config: RunnerConfig, runtime_version: str) -> str:
        return config.rust_image_template.format(version=runtime_version)

    def sandbox_dockerfile(self) -> str:
        return "backend/sandbox.rust.Dockerfile"

    def environment_image_tag(
        self,
        config: RunnerConfig,
        runtime_version: str,
        req_lines: list[str],
        base_image_id: str,
    ) -> str:
        canonical = "\n".join([*req_lines, f"base:{base_image_id}"])
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
        return f"{config.env_image_prefix}:rust{runtime_version}-{digest}"

    def environment_build_script(self, config: RunnerConfig, req_lines: list[str]) -> str:
        del config
        deps = "\n".join(req_lines)
        # Dummy crate carrying exactly the instructor dependency set:
        # ``cargo build`` resolves, fetches, and compiles the whole dep
        # closure into /opt/cornmark-rust/{cargo,target}, which per-run
        # installs seed into /work/home. Cargo.lock is the freeze record.
        return (
            "set -e; "
            + _cargo_env_exports(home=_ENV_ROOT)
            + "mkdir -p /opt/cornmark-rust/proj/src; "
            "cat > /opt/cornmark-rust/proj/Cargo.toml <<'CARGO_EOF'\n"
            + _CARGO_TOML_HEADER
            + deps
            + "\nCARGO_EOF\n"
            "echo '' > /opt/cornmark-rust/proj/src/lib.rs; "
            "cd /opt/cornmark-rust/proj && cargo fetch && cargo build; "
            "cp Cargo.lock /work/freeze.txt"
        )

    def freeze_filename(self) -> str:
        return "freeze.txt"

    # -- per-run package stage -------------------------------------------

    def requires_package_stage(self, config: RunnerConfig) -> bool:
        # Cargo always needs writable CARGO_HOME/target dirs on the
        # run-environment bind, even for dependency-free submissions.
        del config
        return True

    def test_runner_requirement(self, config: RunnerConfig) -> str | None:
        # cargo test is part of the toolchain — no per-run pin.
        return None

    def test_runner_in_environment_image(self, config: RunnerConfig) -> bool:
        # Each run re-resolves the merged instructor+student set into
        # its own Cargo.lock; the env image only seeds caches/artifacts.
        del config
        return False

    def package_install_script(
        self,
        config: RunnerConfig,
        *,
        system_site: bool,
        extra_requirements: list[str],
    ) -> str:
        del config, extra_requirements
        seed = ""
        if system_site:
            # Seed cargo registry + prebuilt dep artifacts from the env
            # image so ``cargo build`` reuses compiled units instead of
            # rebuilding the instructor closure per attempt (ADR 0104).
            # Each seed copies to a sibling .partial path and renames so
            # a partial copy never replaces a good tree; failures fall
            # back to a cold fetch/build. /work/home must exist before
            # the copies, but the cargo/target leaf dirs must NOT — the
            # rename targets have to be absent (same shape as the
            # Haskell store seeds).
            seed = "mkdir -p /work/home; " + "".join(
                f"if [ -d {_ENV_ROOT}/{name} ]; then "
                f"(cp -a {_ENV_ROOT}/{name} /work/home/{name}.partial "
                f"&& mv /work/home/{name}.partial /work/home/{name}) || true; fi; "
                for name in ("cargo", "target")
            )
        # Probe manifest carries the normalized dependencies.txt verbatim
        # (validated TOML entries) so ``cargo fetch`` resolves exactly
        # the run's dependency set and Cargo.lock becomes the freeze.
        # The cargo env exports run after the seed: they mkdir
        # /work/home/{cargo,target} only once the seeded trees are in
        # place (and create /work/home for the no-seed path).
        return (
            "set -e; "
            + seed
            + _cargo_env_exports(home="/work/home")
            + "mkdir -p /work/home/probe/src; "
            "cat > /work/home/probe/Cargo.toml <<'CARGO_EOF'\n" + _CARGO_TOML_HEADER + "CARGO_EOF\n"
            "cat /work/dependencies.txt >> /work/home/probe/Cargo.toml; "
            "echo '' > /work/home/probe/src/lib.rs; "
            "cd /work/home/probe && cargo fetch; "
            "cp Cargo.lock /work/freeze.txt; "
            # The exec stage only binds /work/{src,spec.json,home,jt} —
            # the manifest and resolved lock must live under /work/home
            # for the harness to see them.
            "cp Cargo.lock /work/home/cornmark.lock; "
            "cp /work/dependencies.txt /work/home/dependencies.txt"
        )

    # -- compilation stage ------------------------------------------------

    def compile_argv(self, *, src_dir: str, build_dir: str) -> list[str] | None:
        # The harness generates the Cargo project and builds per test;
        # there is no whole-submission compile stage (ADR 0104).
        del src_dir, build_dir
        return None

    # -- execution stage --------------------------------------------------

    def exec_argv(self) -> list[str]:
        return [
            "python3",
            "/opt/cornmark/cornmark_runner/rust_harness.py",
            "/work/spec.json",
        ]

    def exec_env(self) -> list[str]:
        return [
            f"PATH={_TOOLCHAIN_PATH}",
            "PYTHONDONTWRITEBYTECODE=1",
            "PYTHONUNBUFFERED=1",
            "PYTHONPATH=/opt/cornmark",
            "CARGO_HOME=/work/home/cargo",
            "CARGO_TARGET_DIR=/work/home/target",
            "CARGO_BUILD_JOBS=1",
            "CARGO_NET_OFFLINE=true",
            "RUSTUP_HOME=/usr/local/rustup",
        ]

    def run_env_interpreter(self, workdir: Path) -> str | None:
        return None

    def run_env_bind(self, workdir: Path) -> tuple[str, str] | None:
        # Cargo needs a *writable* home: registry locks, Cargo.lock, and
        # target artifacts are all written during exec-stage builds.
        # The bind is per-request workdir state inside the sandbox, so
        # rw grants no capability beyond what the build itself needs.
        home = workdir / "home"
        if not (home / "cargo").is_dir():
            return None
        return (str(home), "/work/home:rw")

    def sandbox_memory(self, config: RunnerConfig) -> str | None:
        return config.rust_memory
