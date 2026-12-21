#!/usr/bin/env bash
# Canonical software version stamp (ADR 0134): `git describe` with the
# commit hash dropped — on the linear main branch the commits-since-tag
# count already pins the commit, so `v0.4.0-16` is as precise as
# `v0.4.0-16-g91075176` for deployment purposes. `-dirty` is preserved.
# Deployments stamp images with: CORNMARK_VERSION=$(./scripts/version.sh)
set -euo pipefail
git describe --tags --always --dirty | sed -E 's/-g[0-9a-f]+(-dirty)?$/\1/'
