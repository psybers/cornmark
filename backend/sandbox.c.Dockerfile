# syntax=docker/dockerfile:1
# Student-code sandbox image for C and C++ submissions (ADR 0061, 0062).
#
# Same isolation contract as sandbox.python.Dockerfile: launched only
# with --runtime=runsc, --network none for execution, an unprivileged
# user, a read-only root filesystem, and cgroup/tmpfs resource bounds —
# all enforced by the runner service.
#
# Contents: Debian trixie GCC/G++ (the C toolchain; trixie's default
# gcc is the 14.x series pinned by CORNMARK_CODE_PROJECT_C_VERSION),
# python3 solely to run the trusted cornmark_runner.c_harness control
# plane (student code only ever executes as compiled gcc/g++ binaries),
# a vendored GoogleTest static library at
# /opt/cornmark-c/lib/libgtest.a with headers at
# /opt/cornmark-c/gtest/include for unit_test kinds (baked so tests
# need no per-run install — C has no package manager and dependencies
# are disallowed entirely), and the cornmark_runner package under
# /opt/cornmark.
#
# Build (operator prerequisite, see docs/operations.md):
#   docker build -f backend/sandbox.c.Dockerfile \
#     -t cornmark-runner-sandbox:c14 .
# trixie's gcc/g++ are the 14.x series, so the runtime_version "14" pin
# resolves here; a different CORNMARK_CODE_PROJECT_C_VERSION needs a
# base image shipping that GCC major. GTEST_VERSION is the baked
# test-framework pin; bumping it requires a sandbox image rebuild
# since env-image tags hash the base image ID.

FROM debian:trixie-slim

# gcc/g++ metapackages (trixie's default is the GCC 14 series pinned by
# CORNMARK_CODE_PROJECT_C_VERSION; the unversioned names are what the
# compile script and harness invoke), python3 for the harness control
# plane, curl+ca-certificates for the gtest fetch.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       gcc g++ binutils python3 curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# GoogleTest, vendored from the upstream release tarball and built as a
# static archive with g++ directly (no cmake needed): student .cc test
# sources link -lgtest against /opt/cornmark-c/lib and include
# <gtest/gtest.h> from /opt/cornmark-c/gtest/include. gtest is a C++
# framework; C unit_test sources are C++ (.cc) while project sources
# stay C (.c) — see ADR 0061. C++ projects share this image and use it
# for both project and test sources — see ADR 0062.
ARG GTEST_VERSION=1.17.0
# SHA-256 of the v${GTEST_VERSION} release tarball; bump both together.
ARG GTEST_SHA256=65fab701d9829d38cb77c14acdc431d2108bfdbf8979e40eb8ae567edf10b27c
RUN mkdir -p /opt/cornmark-c/gtest /opt/cornmark-c/lib /tmp/gtest \
    && curl -fsSL "https://github.com/google/googletest/archive/refs/tags/v${GTEST_VERSION}.tar.gz" -o /tmp/gtest.tgz \
    && echo "${GTEST_SHA256}  /tmp/gtest.tgz" | sha256sum -c - \
    && tar -xzf /tmp/gtest.tgz -C /tmp/gtest --strip-components=1 \
    && cp -r /tmp/gtest/googletest/include /opt/cornmark-c/gtest/include \
    && g++ -std=c++17 -O2 \
       -I /tmp/gtest/googletest/include -I /tmp/gtest/googletest \
       -c /tmp/gtest/googletest/src/gtest-all.cc -o /tmp/gtest/gtest-all.o \
    && ar rcs /opt/cornmark-c/lib/libgtest.a /tmp/gtest/gtest-all.o \
    && rm -rf /tmp/gtest /tmp/gtest.tgz

WORKDIR /opt/cornmark
COPY backend/cornmark_runner ./cornmark_runner
ENV PYTHONPATH=/opt/cornmark \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
# Mount points used by the runner's bind/tmpfs layout; /work/jt must be
# world-writable (1777) because the tmpfs mount inherits this mode and
# the sandbox user is unprivileged.
RUN mkdir -p /work/jt && chmod 1777 /work/jt
