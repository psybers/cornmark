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
    from gradely_runner.service import RunnerConfig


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

    # -- execution stage --------------------------------------------------

    @abstractmethod
    def exec_argv(self) -> list[str]:
        """Container argv for the no-network execution stage."""

    @abstractmethod
    def exec_env(self) -> list[str]:
        """Extra ``KEY=VALUE`` environment for the execution stage."""

    @abstractmethod
    def run_env_interpreter(self, workdir: Path) -> str | None:
        """Container path of the run environment's interpreter when the
        package stage produced one, else ``None``."""

    @abstractmethod
    def run_env_bind(self, workdir: Path) -> tuple[str, str] | None:
        """``(host_path, container_mount)`` bind for the run environment,
        or ``None`` when absent."""
