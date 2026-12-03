# syntax=docker/dockerfile:1
# Student-code sandbox image for TypeScript submissions (ADR 0090).
#
# Same isolation contract as sandbox.javascript.Dockerfile: launched only
# with --runtime=runsc, --network none for compile/exec (the compile
# stage runs tsc transpilation only — no package resolution), an
# unprivileged user, a read-only root filesystem, and cgroup/tmpfs
# resource bounds — all enforced by the runner service.
#
# Contents: the official Node.js image pinned by NODE_VERSION (node +
# npm; ``node:test`` is built in, so unit_test kinds need no per-run
# install), the pinned TypeScript compiler installed under
# /opt/cornmark-ts (resolved by cornmark_runner/tsharness/compile.mjs
# via CORNMARK_TS_ROOT for the compile stage and per-test transpiles),
# python3 solely to run the trusted cornmark_runner.typescript_harness
# control plane (student code only ever executes as ``node`` child
# processes), the shared jsharness helpers (worker.mjs + tools.mjs)
# shipped inside cornmark_runner/jsharness, and the cornmark_runner
# package under /opt/cornmark.
#
# Build (operator prerequisite, see docs/operations.md):
#   docker build -f backend/sandbox.typescript.Dockerfile \
#     -t cornmark-runner-sandbox:ts22 .
# NODE_VERSION must match CORNMARK_CODE_PROJECT_TYPESCRIPT_VERSION
# (a bare major resolves to the image's current LTS line).
# TYPESCRIPT_VERSION is the tsc pin used by the compile stage — bump it
# deliberately and rebuild; env-image tags hash the base image ID, so a
# rebuild invalidates them correctly.

ARG NODE_VERSION=22
ARG TYPESCRIPT_VERSION=5.9.3
FROM node:${NODE_VERSION}-bookworm-slim

# Re-declare so the pin reaches the RUN below — a pre-FROM ARG is not
# visible inside the build stage without this (an empty expansion would
# silently install typescript@latest).
ARG TYPESCRIPT_VERSION

# python3 for the harness control plane. Node/npm come from the base
# image — no apt packages for them.
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 \
    && rm -rf /var/lib/apt/lists/*

# Pinned tsc for the compile stage (transpile-only via the compiler
# API — no tsconfig, no type-checking, no @types needed). Installed
# under /opt/cornmark-ts so compile.mjs can resolve it independent of
# the submission's own node_modules.
RUN npm install --prefix /opt/cornmark-ts "typescript@${TYPESCRIPT_VERSION}"

WORKDIR /opt/cornmark
COPY backend/cornmark_runner ./cornmark_runner
ENV PYTHONPATH=/opt/cornmark \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CORNMARK_TS_ROOT=/opt/cornmark-ts
# Mount points used by the runner's bind/tmpfs layout; /work/jt must be
# world-writable (1777) because the tmpfs mount inherits this mode and
# the sandbox user is unprivileged.
RUN mkdir -p /work/jt && chmod 1777 /work/jt
