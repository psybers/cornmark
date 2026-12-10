"""Language-runtime interface for the runner execution pipeline.

A :class:`LanguageRuntime` is the single place where language-specific
knowledge lives on the runner side: what counts as a source file in the
submission archive, what a valid entrypoint looks like, how dependency
requirements are validated and rendered, how sandbox/env images are named
and built, and how the in-sandbox harness is invoked.

Implementations raise :class:`LanguageError` (a ``ValueError``) for
invalid request data; the contract layer converts it into a
``ContractError``. Runner ``config`` is passed structurally — adapters
read only the operator knobs they need, so ``RunnerConfig`` needs no
language fields.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cornmark_runner.service import RunnerConfig


class LanguageError(ValueError):
    """A request value is invalid for the named language."""


class LanguageRuntime(ABC):
    """Execution capabilities of one programming language."""

    #: Registry key and contract ``language`` value (e.g. ``"python"``).
    name: str
    #: Human-facing source description for archive errors
    #: (e.g. ``"Python (.py)"``).
    source_label: str

    # -- contract validation -------------------------------------------

    @abstractmethod
    def validate_runtime_version(self, version: str) -> str:
        """Validate/normalize ``runtime_version``; raise LanguageError."""

    @abstractmethod
    def validate_entrypoint(self, entrypoint: str) -> str:
        """Validate a CLI entrypoint override; return the clean path."""

    @abstractmethod
    def is_source_member(self, filename: str) -> bool:
        """True when an archive member counts as language source."""

    # -- dependency policy ----------------------------------------------

    @abstractmethod
    def validate_requirements(self, text: str | None) -> list[str]:
        """Validate dependency text; return normalized requirement lines."""

    @abstractmethod
    def requirements_text(self, lines: list[str]) -> str:
        """Render validated lines back to manifest-file content."""

    @abstractmethod
    def requirements_filename(self) -> str:
        """Manifest filename written into the workspace (e.g. ``requirements.txt``)."""

    # -- images ----------------------------------------------------------

    @abstractmethod
    def sandbox_image(self, config: RunnerConfig, runtime_version: str) -> str:
        """Base sandbox image reference for ``runtime_version``."""

    @abstractmethod
    def sandbox_dockerfile(self) -> str:
        """Repo-relative path of this language's sandbox image
        Dockerfile (e.g. ``backend/sandbox.python.Dockerfile``).

        Operators build the image named by :meth:`sandbox_image` from
        this file — via the Compose ``sandbox-image`` target
        (``SANDBOX_DOCKERFILE``) or ``docker build -f`` directly. Each
        language owns its own Dockerfile because base images, toolchain,
        and baked tooling differ per runtime.
        """

    @abstractmethod
    def environment_image_tag(
        self,
        config: RunnerConfig,
        runtime_version: str,
        req_lines: list[str],
        base_image_id: str,
    ) -> str:
        """Content-hash tag for a prebuilt environment image (ADR 0044)."""

    @abstractmethod
    def environment_build_script(self, config: RunnerConfig, req_lines: list[str]) -> str:
        """``sh -c`` payload that installs deps and freezes them to
        ``freeze_filename()`` inside ``/work``."""

    @abstractmethod
    def freeze_filename(self) -> str:
        """File the build script writes resolved pins into."""

    # -- per-run package stage -------------------------------------------

    @abstractmethod
    def test_runner_requirement(self, config: RunnerConfig) -> str | None:
        """Extra pinned requirement a test-runner kind needs (e.g. the
        pytest pin), or ``None`` when the language needs none."""

    def test_runner_requirements(self, config: RunnerConfig, kinds: set[str]) -> list[str]:
        """Extra pinned requirements for the test kinds present.

        The default preserves the historical ``unit_test``-only pin;
        languages whose framework needs differ per kind (Haskell's HUnit
        vs aeson worker protocol — ADR 0092) override this.
        """
        if "unit_test" not in kinds:
            return []
        req = self.test_runner_requirement(config)
        return [req] if req is not None else []

    def test_runner_in_environment_image(self, config: RunnerConfig) -> bool:
        """Whether prebuilt env images already contain the test runner.

        When true the service drops per-run test-runner pins on
        ``environment_image`` runs (pip/venv and Maven classpath can
        layer them); languages that resolve one merged package
        environment per run override this to keep installing the pins.
        """
        del config
        return True

    def requires_package_stage(self, config: RunnerConfig) -> bool:
        """Whether the package stage runs even with no requirements.

        Most languages skip package installation entirely when neither
        the manifest nor test-runner pins produce requirements. Rust
        overrides this: Cargo always needs a writable ``CARGO_HOME`` /
        target directory on the run-environment bind, so the stage runs
        unconditionally to create and seed ``/work/home`` (ADR 0108).
        """
        del config
        return False

    def sandbox_memory(self, config: RunnerConfig) -> str | None:
        """Per-language memory bound for sandbox containers, or ``None``.

        Heavy toolchains (rustc/linking) can exceed the global
        ``RUNNER_MEMORY`` default; returning a Docker size string here
        overrides it for this language's package/compile/exec/env-build
        stages only (ADR 0108).
        """
        del config
        return None

    def package_timeout_seconds(self, config: RunnerConfig) -> int:
        """Per-language package-stage wall-clock bound.

        Most languages share ``RUNNER_PACKAGE_TIMEOUT_SECONDS``; toolchains
        that compile large framework dependency closures in the sandbox
        (Haskell/GHC) may need a longer bounded stage even when ordinary
        execution remains tightly capped.
        """
        return config.package_timeout_seconds

    @abstractmethod
    def package_install_script(
        self,
        config: RunnerConfig,
        *,
        system_site: bool,
        extra_requirements: list[str],
    ) -> str:
        """``sh -c`` payload creating the run environment under ``/work``
        and installing the workspace manifest plus ``extra_requirements``."""

    # -- compilation stage ------------------------------------------------

    @abstractmethod
    def compile_argv(self, *, src_dir: str, build_dir: str) -> list[str] | None:
        """Container argv for the compilation stage, or ``None``.

        Languages whose submissions must be compiled to a runnable
        artifact before tests execute (e.g. ``javac``, ``g++``) return
        the argv; languages evaluated directly from source (CPython)
        return ``None`` and no compile stage runs — the run pipeline,
        result shape, and UI are then identical to a language without
        compilation.

        The service runs the argv once per ``evaluate`` request in the
        sandbox image after package install and before the test
        execution stage, with ``src_dir`` mounted read-only, ``build_dir``
        a fresh writable directory (mounted read-only into the
        execution stage so harness/tests can reach the artifacts), and
        the run-environment bind present when one was built. Exit 0
        means the submission compiles; any other exit or a timeout
        fails the run with the ``compile_error`` code and returns the
        bounded compiler output for display. The step never runs for
        ``prepare`` requests or languages returning ``None``.
        """

    # -- execution stage --------------------------------------------------

    @abstractmethod
    def exec_argv(self) -> list[str]:
        """Container argv for the no-network execution stage."""

    @abstractmethod
    def exec_env(self) -> list[str]:
        """Extra ``KEY=VALUE`` environment for the sandbox execution
        stages (compilation when present, then the test run)."""

    @abstractmethod
    def run_env_interpreter(self, workdir: Path) -> str | None:
        """Container path of the run environment's interpreter when the
        package stage produced one, else ``None``."""

    @abstractmethod
    def run_env_bind(self, workdir: Path) -> tuple[str, str] | None:
        """``(host_path, container_mount)`` bind for the run environment,
        or ``None`` when absent."""
