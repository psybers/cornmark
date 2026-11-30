# syntax=docker/dockerfile:1
# Student-code sandbox image for Haskell submissions (ADR 0092).
#
# Same isolation contract as the other sandbox images: launched only
# with --runtime=runsc, --network none for execution / the internal
# package network for Hackage resolution, an unprivileged user, a
# read-only root filesystem, and cgroup/tmpfs resource bounds — all
# enforced by the runner service.
#
# Contents: GHC + cabal-install from the official haskell image line,
# python3 solely to run the trusted cornmark_runner.haskell_harness
# control plane (student code never executes under it), stable
# /opt/cornmark-haskell/bin symlinks for ghc/cabal/ghc-pkg/runghc, and
# the cornmark_runner package under /opt/cornmark. HUnit/aeson are NOT
# baked into the global package db: the harness resolves the merged
# dependency set into a per-run Cabal package environment under
# /work/home (and publish-time env builds into /opt/cornmark-haskell).
#
# Build (operator prerequisite, see docs/operations.md):
#   docker build -f backend/sandbox.haskell.Dockerfile \
#     --build-arg GHC_VERSION=9.12.4 \
#     -t cornmark-runner-sandbox:haskell9.12.4 .
# GHC_VERSION must match CORNMARK_CODE_PROJECT_HASKELL_VERSION and the
# haskell:<tag> base image must provide that GHC (override HASKELL_IMAGE
# when pinning a different upstream tag).

ARG GHC_VERSION=9.12.4
ARG HASKELL_IMAGE=haskell:9.12-bookworm
FROM ${HASKELL_IMAGE}

# python3 for the harness control plane; ca-certificates for cabal's
# HTTPS index/tarball fetches through the allowlisting proxy.
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Stable toolchain entry points: the upstream image puts GHC under
# /opt/ghc/<version>/bin and the cabal-install binary under
# /usr/local/bin (older tags used /root/.cabal/bin), but env images
# inherit the env-build container's stripped environment via docker
# commit, so the runtime asserts PATH=/opt/cornmark-haskell/bin.
ARG GHC_VERSION
RUN mkdir -p /opt/cornmark-haskell/bin \
    && ln -s /opt/ghc/${GHC_VERSION}/bin/* /opt/cornmark-haskell/bin/ \
    && if [ -d /root/.cabal/bin ]; then ln -s /root/.cabal/bin/* /opt/cornmark-haskell/bin/; fi \
    && if [ -e /usr/local/bin/cabal ]; then ln -sf /usr/local/bin/cabal /opt/cornmark-haskell/bin/cabal; fi \
    && test -x /opt/cornmark-haskell/bin/cabal \
    && test -x /opt/cornmark-haskell/bin/ghc-pkg \
    && chmod -R a+rX /opt/cornmark-haskell
ENV PATH="/opt/cornmark-haskell/bin:${PATH}"

WORKDIR /opt/cornmark
COPY backend/cornmark_runner ./cornmark_runner
ENV PYTHONPATH=/opt/cornmark \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
# Mount points used by the runner's bind/tmpfs layout; /work/jt must be
# world-writable (1777) because the tmpfs mount inherits this mode and
# the sandbox user is unprivileged.
RUN mkdir -p /work/jt && chmod 1777 /work/jt
