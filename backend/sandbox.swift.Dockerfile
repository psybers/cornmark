# syntax=docker/dockerfile:1
# Student-code sandbox image for Swift submissions (ADR 0107).
#
# Same isolation contract as sandbox.python.Dockerfile: launched only
# with --runtime=runsc, --network none for execution, an unprivileged
# user, a read-only root filesystem, and cgroup/tmpfs resource bounds —
# all enforced by the runner service.
#
# Contents: the official swift:<ver>-noble toolchain image (swiftc +
# XCTest — no SwiftPM package resolution; projects cannot declare
# dependencies), python3 solely to run the trusted
# cornmark_runner.swift_harness control plane (student code only ever
# executes as binaries the harness compiles), and the cornmark_runner
# package under /opt/cornmark — including swift_support.swift, the
# trusted JSON/literal-codec file compiled into every generated worker.
#
# Build (operator prerequisite, see docs/operations.md):
#   docker build -f backend/sandbox.swift.Dockerfile \
#     -t cornmark-runner-sandbox:swift6.4 .
# The swift:<ver>-noble tag must match CORNMARK_CODE_PROJECT_SWIFT_VERSION
# (a "6.4" pin resolves to swift:6.4-noble; pin the full "6.4.3" for an
# exact toolchain).

ARG SWIFT_BASE=swift:6.4-noble
FROM ${SWIFT_BASE}

# python3 for the harness control plane only — student code never runs
# under it. No other packages: Swift projects cannot declare dependencies.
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
