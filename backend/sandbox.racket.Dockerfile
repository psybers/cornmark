# syntax=docker/dockerfile:1
# Student-code sandbox image for Racket submissions (ADR 0088).
#
# Same isolation contract as sandbox.python.Dockerfile: launched only
# with --runtime=runsc, --network none for execution / the internal
# package network for `raco pkg` catalog resolution, an unprivileged
# user, a read-only root filesystem, and cgroup/tmpfs resource bounds —
# all enforced by the runner service.
#
# Contents: the official racket/racket:<version>-full image (the
# ``-full`` variant is required — the plain tag is a minimal install
# without ``raco make``/``raco pkg``/``raco setup``), rackunit and the
# rest of the base distribution for unit_test kinds, python3 solely to
# run the trusted cornmark_runner.racket_harness control plane
# (student code never executes under it), and the cornmark_runner
# package — including cornmark_runner/racketharness/worker.rkt, the
# Racket-side probe/call/unit worker — under /opt/cornmark.
#
# Build (operator prerequisite, see docs/operations.md):
#   docker build -f backend/sandbox.racket.Dockerfile \
#     -t cornmark-runner-sandbox:racket9.3 .
# RACKET_VERSION must match CORNMARK_CODE_PROJECT_RACKET_VERSION.

ARG RACKET_VERSION=9.3
FROM racket/racket:${RACKET_VERSION}-full

# python3 for the harness control plane only — student code never
# executes under it (same pattern as the Java/C/C++ images).
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 \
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
