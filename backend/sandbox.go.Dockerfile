# syntax=docker/dockerfile:1
# Student-code sandbox image for Go submissions.
#
# Same isolation contract as sandbox.python.Dockerfile: launched only
# with --runtime=runsc, --network none for execution / the internal
# package network for module resolution, an unprivileged user, a
# read-only root filesystem, and cgroup/tmpfs resource bounds — all
# enforced by the runner service.
#
# Contents: the official Go image pinned by GO_VERSION (go toolchain;
# ``testing`` is built in, so unit_test kinds need no per-run install),
# python3 solely to run the trusted cornmark_runner.go_harness control
# plane (student code only ever executes as ``go``/compiled-binary
# child processes), the baked goindex AST scanner used for function
# discovery and entrypoint resolution, the cornmarkfn reflection
# helper (copied into per-run test modules by the harness), and the
# cornmark_runner package under /opt/cornmark.
#
# Build (operator prerequisite, see docs/operations.md):
#   docker build -f backend/sandbox.go.Dockerfile \
#     -t cornmark-runner-sandbox:go1.25 .
# GO_VERSION must match CORNMARK_CODE_PROJECT_GO_VERSION. Env-image
# tags hash the base image ID, so a Go upgrade invalidates them.

ARG GO_VERSION=1.25
FROM golang:${GO_VERSION}-bookworm

# python3 for the harness control plane; go/gofmt come from the base
# image — no apt packages for them.
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/cornmark
COPY backend/cornmark_runner ./cornmark_runner
ENV PYTHONPATH=/opt/cornmark \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Bake the trusted AST indexer. Stdlib-only module — no network needed.
RUN cd /opt/cornmark/cornmark_runner/goharness \
    && GOTOOLCHAIN=local CGO_ENABLED=0 go build -o /opt/cornmark-goindex .

# Mount points used by the runner's bind/tmpfs layout; /work/jt must be
# world-writable (1777) because the tmpfs mount inherits this mode and
# the sandbox user is unprivileged.
RUN mkdir -p /work/jt && chmod 1777 /work/jt
