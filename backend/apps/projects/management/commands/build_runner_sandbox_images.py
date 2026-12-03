"""Build the runner's per-language sandbox images on the Docker host.

The isolated runner (ADR 0039) launches one sandbox image per language,
resolved through the ``RUNNER_*_IMAGE_TEMPLATE`` naming scheme. Those
images are operator prerequisites — nothing builds them automatically.
This command iterates the registered runner languages, resolves each
image tag exactly the way the runner service does (including the
Compose-level ``SANDBOX_TAG_SUFFIX`` convention), and runs
``docker build`` for each language's ``sandbox_dockerfile()``.

Run on the Docker host where the ``docker`` CLI is available, e.g.::

    cd backend && uv run python manage.py build_runner_sandbox_images

Environment: repo-root ``.env`` is read for ``SANDBOX_PLATFORM``,
``SANDBOX_TAG_SUFFIX``, and ``RUNNER_*_IMAGE_TEMPLATE`` overrides when
the variables are not already set in the process environment — the same
inputs the Compose ``sandbox-image`` target and the runner service see.
Runtime versions come from the ``CORNMARK_CODE_PROJECT_*_VERSION``
settings, matching what published ``ProjectVersion`` snapshots record.

This builds only the base sandbox images. Per-version environment
images (dependency installs, ADR 0044) are built separately by the
runner when projects are published.
"""

from __future__ import annotations

import dataclasses
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.projects import languages as project_languages
from cornmark_runner import languages as runner_languages
from cornmark_runner.service import RunnerConfig

REPO_ROOT = Path(settings.BASE_DIR).parent

# RunnerConfig fields holding ``{version}`` image tag templates; the
# matching env var is RUNNER_<FIELD> (e.g. java_image_template ->
# RUNNER_JAVA_IMAGE_TEMPLATE), mirroring docker-compose.yml.
_TEMPLATE_FIELDS = tuple(
    name for name in RunnerConfig.__dataclass_fields__ if name.endswith("image_template")
)


def _dotenv(path: Path) -> dict[str, str]:
    """Parse a ``.env`` file into a dict; missing file → empty."""
    env: dict[str, str] = {}
    if not path.is_file():
        return env
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        env[key.strip()] = value
    return env


def _image_config(env: dict[str, str]) -> RunnerConfig:
    """RunnerConfig whose image templates match Compose resolution.

    Compose injects ``SANDBOX_TAG_SUFFIX`` into each template *default*
    (``py{version}${SANDBOX_TAG_SUFFIX}``) while an explicit
    ``RUNNER_*_IMAGE_TEMPLATE`` variable is used verbatim. Reproduce
    that here so the built tags are the ones the runner resolves.
    """
    suffix = env.get("SANDBOX_TAG_SUFFIX", "").strip()
    base = RunnerConfig()
    overrides: dict[str, Any] = {}
    for name in _TEMPLATE_FIELDS:
        explicit = env.get(f"RUNNER_{name.upper()}", "").strip()
        if explicit:
            overrides[name] = explicit
        elif suffix:
            overrides[name] = getattr(base, name).replace("{version}", "{version}" + suffix)
    return dataclasses.replace(base, **overrides) if overrides else base


class Command(BaseCommand):
    help = (
        "Build the per-language runner sandbox images with docker build "
        "(operator prerequisite; see docs/operations.md §11)."
    )

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--language",
            action="append",
            choices=sorted(runner_languages.language_names()),
            help="Build only this language (repeatable; default: all).",
        )
        parser.add_argument(
            "--platform",
            default=None,
            help=(
                "Target platform for docker build (e.g. linux/amd64 on "
                "Apple Silicon). Defaults to SANDBOX_PLATFORM from the "
                "environment/.env; unset builds for the native arch."
            ),
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Print the docker build commands without running them.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        env = {**_dotenv(REPO_ROOT / ".env"), **os.environ}
        config = _image_config(env)
        platform = (options["platform"] or env.get("SANDBOX_PLATFORM", "")).strip()

        if shutil.which("docker") is None and not options["dry_run"]:
            raise CommandError("docker CLI not found on PATH; run this on the Docker host.")

        names = options["language"] or sorted(runner_languages.language_names())
        builds: dict[str, tuple[str, str]] = {}  # image -> (dockerfile, label)
        for name in names:
            runtime = runner_languages.get_language(name)
            version = project_languages.get_language(name).runtime_version()
            version = runtime.validate_runtime_version(version)
            image = runtime.sandbox_image(config, version)
            dockerfile = runtime.sandbox_dockerfile()
            existing = builds.get(image)
            if existing is not None:
                if existing[0] != dockerfile:
                    raise CommandError(
                        f"Languages {existing[1]!r} and {name!r} resolve to image "
                        f"{image} from different Dockerfiles ({existing[0]}, "
                        f"{dockerfile}); fix the image templates before building."
                    )
                self.stdout.write(f"Skipping {name}: shares image {image} with {existing[1]}.")
                continue
            builds[image] = (dockerfile, name)

        for image, (dockerfile, name) in builds.items():
            dockerfile_path = REPO_ROOT / dockerfile
            if not dockerfile_path.is_file():
                raise CommandError(f"{name}: Dockerfile {dockerfile} not found.")
            cmd = ["docker", "build"]
            if platform:
                cmd += ["--platform", platform]
            cmd += ["-f", str(dockerfile_path), "-t", image, str(REPO_ROOT)]
            self.stdout.write(f"[{name}] {image} <- {dockerfile}")
            if options["dry_run"]:
                self.stdout.write("  " + " ".join(cmd))
                continue
            self.stdout.write("  " + " ".join(cmd))
            try:
                subprocess.run(cmd, check=True)
            except subprocess.CalledProcessError as exc:
                raise CommandError(
                    f"docker build failed for {name} image {image} (exit {exc.returncode})."
                ) from exc

        self.stdout.write(
            self.style.SUCCESS(f"Sandbox image builds complete ({len(builds)} image(s)).")
        )
