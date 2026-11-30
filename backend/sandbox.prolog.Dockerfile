# syntax=docker/dockerfile:1
# Student-code sandbox image for SWI-Prolog submissions (ADR 0094).
#
# Same isolation contract as sandbox.python.Dockerfile: launched only
# with --runtime=runsc, --network none for execution, an unprivileged
# user, a read-only root filesystem, and cgroup/tmpfs resource bounds —
# all enforced by the runner service.
#
# Contents: Debian trixie's swi-prolog package (the 9.x series pinned
# by CORNMARK_CODE_PROJECT_PROLOG_VERSION; plunit ships inside it),
# python3 solely to run the trusted cornmark_runner.prolog_harness
# control plane (student code only ever executes inside swipl
# processes the harness spawns), and the cornmark_runner package
# under /opt/cornmark — including prolog_driver.pl, the swipl-side
# control script the harness invokes via `swipl -g cm_run`.
#
# Build (operator prerequisite, see docs/operations.md):
#   docker build -f backend/sandbox.prolog.Dockerfile \
#     -t cornmark-runner-sandbox:prolog9 .
# trixie's swi-prolog is the 9.x series, so the runtime_version "9" pin
# resolves here; a different CORNMARK_CODE_PROJECT_PROLOG_VERSION needs
# a base image shipping that SWI-Prolog major.

FROM debian:trixie-slim

# swi-prolog (includes plunit in library(plunit)) and python3 for the
# harness control plane. No other toolchain: Prolog projects cannot
# declare dependencies at all.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       swi-prolog python3 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/cornmark
COPY backend/cornmark_runner ./cornmark_runner
ENV PYTHONPATH=/opt/cornmark \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
# Mount points used by the runner's bind/tmpfs layout; /work/jt must be
# world-writable (1777) because the tmpfs mount inherits this mode and
# the sandbox user is unprivileged.
RUN mkdir -p /work/jt && chmod 1777 /work/jt
