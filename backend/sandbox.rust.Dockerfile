# syntax=docker/dockerfile:1
# Student-code sandbox image for Rust submissions (ADR 0108).
#
# Same isolation contract as the other sandbox images: launched only
# with --runtime=runsc, --network none for execution / the internal
# package network for crates.io resolution, an unprivileged user, a
# read-only root filesystem, and cgroup/tmpfs resource bounds — all
# enforced by the runner service.
#
# Contents: rustc + cargo (+ rustup proxies) from the official rust
# image line, python3 solely to run the trusted
# cornmark_runner.rust_harness control plane (student code never
# executes under it), gcc/libc6-dev/pkg-config for crates with C
# dependencies, ca-certificates for crates.io fetches through the
# allowlisting proxy, stable /opt/cornmark-rust/bin symlinks for the
# toolchain, and the cornmark_runner package under /opt/cornmark.
# Cargo home/target are NOT baked in: the harness resolves them per run
# under /work/home (and publish-time env builds into /opt/cornmark-rust).
#
# Build (operator prerequisite, see docs/operations.md):
#   docker build -f backend/sandbox.rust.Dockerfile \
#     --build-arg RUST_VERSION=1.85.0 \
#     -t cornmark-runner-sandbox:rust1.85.0 .
# RUST_VERSION must match CORNMARK_CODE_PROJECT_RUST_VERSION and the
# rust:<ver>-slim-bookworm base must provide that toolchain (override
# RUST_IMAGE when pinning a different upstream tag).

ARG RUST_VERSION=1.85.0
ARG RUST_IMAGE=rust:${RUST_VERSION}-slim-bookworm
FROM ${RUST_IMAGE}

# python3 for the harness control plane; gcc/libc6-dev/pkg-config for
# crates whose build scripts compile C; ca-certificates for cargo's
# HTTPS index/crate fetches through the allowlisting proxy.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        python3 ca-certificates gcc libc6-dev pkg-config \
    && rm -rf /var/lib/apt/lists/*

# Stable toolchain entry points: the upstream image puts the rustup
# proxies under /usr/local/cargo/bin and toolchains under
# /usr/local/rustup, but env images inherit the env-build container's
# stripped environment via docker commit, so the runtime asserts
# PATH=/opt/cornmark-rust/bin and RUSTUP_HOME=/usr/local/rustup.
ARG RUST_VERSION
RUN mkdir -p /opt/cornmark-rust/bin \
    && ln -s /usr/local/cargo/bin/* /opt/cornmark-rust/bin/ \
    && test -x /opt/cornmark-rust/bin/cargo \
    && test -x /opt/cornmark-rust/bin/rustc \
    && chmod -R a+rX /opt/cornmark-rust
ENV PATH="/opt/cornmark-rust/bin:${PATH}" \
    RUSTUP_HOME=/usr/local/rustup

WORKDIR /opt/cornmark
COPY backend/cornmark_runner ./cornmark_runner
ENV PYTHONPATH=/opt/cornmark \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
# Mount points used by the runner's bind/tmpfs layout; /work/jt must be
# world-writable (1777) because the tmpfs mount inherits this mode and
# the sandbox user is unprivileged.
RUN mkdir -p /work/jt && chmod 1777 /work/jt
