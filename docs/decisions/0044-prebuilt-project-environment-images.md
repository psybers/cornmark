# ADR 0044: Prebuilt per-version project environment images

- Status: Accepted (product decision; implemented on `devin/env-images`).
- Source: PLAN.md §3 code-project package pipeline ("Packages come only
  from an operator-approved index … installation/builds run isolated"),
  ADR 0039 (runner isolation), user directive 2026-11-25.
- Affected phases: Phase 16 package pipeline (performance), Phase 17
  regrade reproducibility, M5 evidence.
- Supersedes: None.
- Superseded by: None.

## Context and problem

Every code-project attempt today merges the published version's
instructor `required_packages` with the student's `requirements.txt`
and installs the whole set into a fresh venv inside the sandboxed
package stage. Instructor-mandated packages are identical for every
attempt of a version, so large dependency trees (e.g. `fuzzingbook`)
are rebuilt from scratch per student submission — minutes of pip work
per attempt, and a `dependency_resolution` refund whenever the index
or a native build flakes.

## Options considered

1. **Per-attempt pip caching / venv reuse.** Cache wheels or built
   venvs on the runner host keyed by requirements hash. Cheapest to
   implement, keeps all installs inside the existing sandbox, but does
   not remove per-attempt pip resolution and leaves correctness
   dependent on cache invalidation.
2. **`docker build` derived images.** Standard Dockerfile
   `FROM sandbox + RUN pip install`. Rejected: `RUN` steps execute on
   the daemon outside gVisor with unrestricted egress — violates
   PLAN.md's "installation/builds run isolated" requirement.
3. **Sandboxed install container + `docker commit` (selected).** Run
   the same isolated package-install container used for attempts
   (gVisor runtime, internal package network, allowlisting proxy,
   resource bounds) with a writable rootfs, then commit its layer into
   a derived image tagged by content hash. Builds on publish and
   lazily on first attempt.

## Decision

- The runner gains `POST /v1/environments`: validates requirements
  with the existing policy module, installs them into the base
  sandbox image's system site-packages inside the isolated package
  network, captures `pip freeze`, and commits the container to
  `cornmark-runner-env:py<ver>-<hash>` where the hash covers the
  Python version, the validated requirement lines, the pytest pin,
  and the base image's content ID (so a sandbox-image rebuild forces
  env rebuilds rather than keeping a stale harness). Idempotent on
  tag.
- `POST /v1/runs` accepts an optional `environment_image`; when
  present the exec stage uses that image and the package stage only
  installs *student-added* requirements into a
  `--system-site-packages` venv (skipped entirely when the student
  adds nothing). Without it, behavior is unchanged.
- The app records the environment on `ProjectVersion.environment`
  (image tag, resolved freeze, status, timestamps). Publish
  enqueues a durable `projects.env_build` job on the `runner` queue;
  attempts lazily trigger the same build when the field is unset.
- A missing/failed environment fails the attempt as
  `dependency_resolution` (refunded, staff-retryable) — product
  decision, no silent per-attempt fallback. Build outcomes split by
  determinism: contract rejections (`invalid_requirements`,
  `dependency_resolution`) record `failed` until republish, while
  transient failures (runner 503 `busy`/`build_timeout`/unreachable)
  leave the version unbuilt and are recovered by the
  `projects.sweep_env_builds` beat sweep; regrade enqueues deferred
  on an unbuilt environment are funneled through build completion.
- `projects.env_prune` removes `cornmark-runner-env:*` images not
  referenced by an active version or a version with in-flight
  attempts.

## Rationale

Keeps every byte of package code execution inside the ADR 0039
isolation boundary (gVisor + internal network + proxy allowlist +
resource bounds); only the *persistence* of the resulting layer is
new. Content-hash tagging makes builds idempotent and regrades
reproducible — a version's environment is immutable like its
snapshot. Splitting student vs instructor requirements preserves the
existing "student may only add" rule and pip's resolver still sees
project deps as installed, so incompatible additions still fail
`dependency_resolution`.

## Consequences and tradeoffs

- **Security:** the env-build container runs as root with a writable
  rootfs (required for `docker commit` to capture the layer) inside
  the same gVisor/network/resource isolation. This is a deliberate,
  bounded change: package setup code can now persist into a shared
  per-version image (e.g. a `sitecustomize.py` shipped by a package
  would affect every attempt of that version). Mitigations: build
  inputs are instructor-supplied, policy-validated, PyPI-index-only
  requirements; execution containers remain nobody + read-only
  rootfs + `--network none`; per-attempt student installs remain
  ephemeral. Documented for operators in `docs/operations.md`.
- **Cost:** one build per published version (plus lazy rebuilds after
  runner-host image loss); disk grows with distinct
  `(python_version, requirements)` sets — bounded by the prune job.
- **Failure modes:** env build failure marks the version's
  environment `failed`; attempts fail `dependency_resolution`
  (refunded). Runner loss mid-build leaves `environment` unset →
  lazy rebuild on next attempt; job dedup keys prevent duplicate
  concurrent builds.
- **Compatibility:** contract change is additive (`environment_image`
  optional); older runners ignore nothing (they'd reject the unknown
  field — app/runner deploy together per operations docs).
- **Verification:** fake-Docker unit tests cover the endpoints and
  payload split; live gVisor/commit evidence is a deploy-time
  checklist item (macOS dev cannot run runsc).
