# syntax=docker/dockerfile:1
# Student-code sandbox image for JavaScript (Node.js) submissions
# (ADR 0088).
#
# Same isolation contract as sandbox.python.Dockerfile: launched only
# with --runtime=runsc, --network none for execution / the internal
# package network for npm resolution, an unprivileged user, a
# read-only root filesystem, and cgroup/tmpfs resource bounds — all
# enforced by the runner service.
#
# Contents: the official Node.js image pinned by NODE_VERSION
# (node + npm; ``node:test`` is built in, so unit_test kinds need no
# per-run install), python3 solely to run the trusted
# cornmark_runner.javascript_harness control plane (student code only
# ever executes as ``node`` child processes), the harness .mjs helpers
# (worker.mjs + tools.mjs) shipped inside cornmark_runner/jsharness,
# and the cornmark_runner package under /opt/cornmark.
#
# Build (operator prerequisite, see docs/operations.md):
#   docker build -f backend/sandbox.javascript.Dockerfile \
#     -t cornmark-runner-sandbox:js22 .
# NODE_VERSION must match CORNMARK_CODE_PROJECT_JAVASCRIPT_VERSION
# (a bare major resolves to the image's current LTS line). Env-image
# tags hash the base image ID, so a Node upgrade invalidates them.

ARG NODE_VERSION=22
FROM node:${NODE_VERSION}-bookworm-slim

# python3 for the harness control plane. Node/npm come from the base
# image — no apt packages for them.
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
