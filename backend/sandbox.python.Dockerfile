# syntax=docker/dockerfile:1
# Student-code sandbox image (P16-01, ADR 0039).
#
# The ONLY image student submissions and package installs ever run in.
# It is launched exclusively with `--runtime=runsc` (gVisor),
# `--network none` for execution / an internal-only network for package
# installs, an unprivileged user, a read-only root filesystem, and
# cgroup/tmpfs resource bounds — all enforced by the runner service,
# which refuses to run if the gVisor runtime is unavailable.
#
# Contents: CPython (matching CORNMARK_CODE_PROJECT_PYTHON_VERSION),
# pip + venv for the package stage, pytest for unit_test kinds, a C
# toolchain for source builds (treated as hostile code inside the same
# isolation), and the harness package under /opt/cornmark.
#
# Build (operator prerequisite, see docs/operations.md):
#   docker build -f backend/sandbox.python.Dockerfile -t cornmark-runner-sandbox:py3.13 .
# PYTHON_VERSION must match CORNMARK_CODE_PROJECT_PYTHON_VERSION and
# PYTEST_VERSION must match RUNNER_PYTEST_VERSION (the Compose
# sandbox-image target passes both automatically; direct `docker build`
# callers must pass --build-arg to override either).

ARG PYTHON_VERSION=3.13
FROM python:${PYTHON_VERSION}-slim

# C toolchain for packages with native extensions; builds execute as
# hostile code inside gVisor with the same resource/network limits.
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc g++ make libc6-dev \
    && rm -rf /var/lib/apt/lists/*

# pytest pinned to RUNNER_PYTEST_VERSION for unit_test kinds. The
# runner installs the same pin per-run/per-env-image; this baked copy
# is the fallback for executions on the image's own interpreter.
ARG PYTEST_VERSION=9.2.0
RUN pip install --no-cache-dir "pytest==${PYTEST_VERSION}"

WORKDIR /opt/cornmark
COPY backend/cornmark_runner ./cornmark_runner
ENV PYTHONPATH=/opt/cornmark \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
# Mount points used by the runner's bind/tmpfs layout. The tmpfs mount
# inherits this directory's mode, so it must be world-writable scratch
# (1777, like /tmp) — the sandbox user is unprivileged.
RUN mkdir -p /work/jt && chmod 1777 /work/jt
