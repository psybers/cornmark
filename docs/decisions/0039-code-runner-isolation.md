# ADR 0039: Code-runner isolation technology and operational trust model

- Status: Accepted — gVisor (`runsc`) selected as the per-execution
  sandbox technology (user decision, 2026-11-24). The execution
  service may run as a container on the application host or on a
  separate operator-provisioned host; the application contract is
  identical either way, with same-host container as the default.
- Source: [PLAN.md](../../PLAN.md) §1 (M5), §3 "Code projects —
  isolated execution", §4 security requirements, §6 Phases 14/16/18,
  §8 decision rows; [ADR 0008](0008-deployment.md) (user-managed Docker
  Compose); [ADR 0009](0009-celery-rabbitmq.md) (Celery/RabbitMQ job
  infrastructure); [ARCHITECTURE.md](../../ARCHITECTURE.md) job/storage
  lifecycle.
- Affected phases: 14 (contract recording), 16 (implementation — gated
  on this ADR reaching Accepted), 17–18 (consumers and final
  verification).
- Supersedes: None.
- Superseded by: None.

## Context and problem

Phase 16 must execute untrusted student Python submissions and treat
package installation and any native builds as hostile code. The
confirmed deployment is a user-managed Docker Compose stack
(ADR 0008), so the isolation mechanism must be operable by a
non-specialist operator without cloud-only primitives. PLAN.md
requires: a dedicated operator-provisioned execution service/host (it
may co-locate with the application host) that the application reaches
only over a defined contract; a separate queue and concurrency from
existing workers; fail-closed behavior when protections are
unavailable; and no network, unprivileged identity, read-only base,
ephemeral filesystem, OS-level CPU/memory/PID/disk/output limits, and
enforced wall-clock kill including descendants for student processes.
Ordinary subprocesses and assumed-secure containers are explicitly
insufficient by themselves.

## Options considered

- **Dedicated execution service boundary with sandboxed per-execution
  environments** — the confirmed direction (PLAN.md §3/§8): a separate
  service on its own queue exposes a narrow contract; the sandbox
  technology inside it is the open selection.
  - **gVisor (`runsc`)** — user-space kernel intercepting syscalls;
    runs as a container runtime on an ordinary Linux host, compatible
    with Docker; stronger isolation than runc with moderate performance
    overhead. Viable candidate for a Compose deployment but adds a
    runtime dependency the operator must install and keep updated.
  - **nsjail / similar process-sandbox wrappers** — lightweight
    namespace/cgroup/seccomp sandboxing around each execution; simpler
    operational footprint than gVisor but a weaker boundary (shared
    kernel, smaller audit surface for the configuration). Candidate,
    especially combined with strict cgroup limits.
  - **Kata Containers / Firecracker microVMs** — VM-level isolation;
    strongest boundary but heavyweight for a user-managed Compose
    deployment and typically requires KVM-capable hosts and extra
    orchestration. Probably disproportionate unless the threat model
    demands it.
  - **Plain hardened containers (runc + seccomp + dropped caps +
    cgroup limits, no network)** — insufficient alone per PLAN.md:
    a shared-kernel container escape is a realistic hostile-code
    outcome; recorded here as the baseline the sandbox must improve
    on, not a standalone option.
  - **Separate physical host / dedicated VM for execution** — maximum
    isolation and simplest trust story, at the cost of a second
    machine the operator must provision and maintain. Viable fallback
    if in-host sandboxing cannot meet the requirements.

This list records the options identified for evaluation; it is not a
completed benchmark. No performance or escape-resistance measurements
exist yet — inventing them would violate ADR conventions.

## Decision

Adopt the confirmed service boundary — a dedicated,
operator-provisioned execution service reached only through a defined
contract on a separate RabbitMQ queue with its own concurrency —
with **gVisor (`runsc`)** as the per-execution sandbox technology.
Each student execution and each package install/build runs inside a
gVisor-sandboxed container: user-space kernel intercepting syscalls,
no network, unprivileged identity, read-only base, ephemeral
filesystem, cgroup/OCI CPU/memory/PID/disk/output limits, and an
enforced wall-clock kill including descendants. The runner fails
closed when the gVisor runtime is unavailable — it never falls back
to plain runc.

The execution service supports two deployment topologies behind the
same contract: a container on the application host (default,
simplest operations) or a separate operator-provisioned host/VM
(maximum isolation). Host selection is an operator/deployment
decision recorded per deployment, not a code fork. nsjail-style
sandboxing remains the documented fallback if gVisor proves
inoperable on a target host; Kata/Firecracker were rejected as
disproportionate for the user-managed Compose deployment, and plain
hardened containers remain insufficient per PLAN.md.

Python version, package-index mirroring topology, artifact retention,
and concrete resource-limit values remain operator selections to be
recorded per deployment before go-live (Phase 18).

## Rationale

Separating the runner from the application host/process pool limits
blast radius even before sandboxing: submissions never share a
filesystem, credentials, broker/database sockets, or a privileged
container socket with the control plane, and a compromised runner
cannot reach application data beyond its narrow contract. Evaluating
concrete mechanisms against the actual user-managed Compose deployment
— rather than assuming a cloud sandbox — keeps the selection honest
about operational cost.

## Consequences and tradeoffs

- **Security:** the contract boundary, dedicated queue, no-network
  posture, resource limits, descendant-inclusive wall-clock kill, and
  evaluator separation (test evaluator and secret test material
  inaccessible across filesystem/process/network boundaries; student
  code never imported into the evaluator) are required regardless of
  sandbox choice. Fail-closed behavior means execution refuses to run
  when protections are unavailable rather than degrading silently.
- **Data integrity:** package fetches pass through a controlled stage
  restricted to the operator-approved index; resolved exact versions
  are frozen for reproducible regrading; submission/result records are
  immutable private-storage objects with PostgreSQL `Job`/`JobItem`
  state authoritative.
- **Verification:** Phase 16 gate requires adversarial submissions and
  genuine sandbox-boundary tests proving network denial, resource
  limits, descendant kill, and evaluator isolation; Phase 18 extends
  this to the full pipeline including package reproducibility.
- **Operations:** whichever technology is selected adds operator
  burden (runtime installation, kernel/module requirements, image
  maintenance, artifact retention/cleanup, backup coverage for
  submissions/results) that must be documented before go-live per
  Phase 18.
- **Deferred questions:** supported Python version, package mirroring
  topology, artifact retention period, and concrete resource-limit
  values are operator/ADR selections to be recorded when this ADR is
  accepted.

## Amendment — dev-only `RUNNER_ALLOW_RUNC` escape hatch (2026-11-24)

**Date:** 2026-11-24 (user-approved dev-only exception; production
fail-closed posture unchanged).

A narrowly scoped, explicitly opt-in exception to the "never falls back
to plain runc" rule was added for **local development only**: the
`RUNNER_ALLOW_RUNC` environment variable on the runner service. When
set truthy (`1`/`true`/`yes`/`on`) and the configured runtime
(`RUNNER_RUNTIME`, default `runsc`) is not registered with Docker, the
runner launches sandbox containers with plain `runc` instead of
refusing with `sandbox_unavailable`. When `runsc` is present it is
always preferred — the flag is a fallback, never a downgrade — and
when neither runtime exists the runner still fails closed.

- **Scope:** only the container `Runtime` host-config field changes;
  network isolation, read-only rootfs, dropped capabilities,
  `no-new-privileges`, unprivileged user, resource limits, tmpfs
  scratch, and the package-proxy topology are identical.
- **Guardrails:** the Compose file defaults it to `0` and passes it
  through from `.env` only; `.env.example`, `docs/operations.md` §11,
  and `DEVELOPMENT.md` mark it dev-only and forbid setting it outside
  local development (`DJANGO_DEBUG=1` context). `healthz` reports the
  effective runtime honestly via `sandbox_runtime`.
- **Production posture unchanged:** with the flag unset (the default),
  behavior is byte-for-byte the original fail-closed decision; the
  live gVisor boundary suite remains runsc-only. Plain runc remains
  the rejected weaker boundary for any real deployment.

**Addendum (2026-11-25):** the same dev-only exception covers building
the sandbox image for a non-native architecture on Apple Silicon —
`SANDBOX_PLATFORM=linux/amd64` + `SANDBOX_TAG_SUFFIX` produce an
x86_64 sandbox image that Docker Desktop runs under Rosetta emulation,
so packages with only `manylinux_x86_64` wheels resolve locally. The
tag's Python version derives from `CORNMARK_CODE_PROJECT_PYTHON_VERSION`
— the same setting stamped into `ProjectVersion` snapshots — and the
Compose `RUNNER_IMAGE_TEMPLATE` default folds in the same suffix, so a
single version knob and a single arch suffix drive both the image build
and runner resolution; `SANDBOX_IMAGE`/`RUNNER_IMAGE_TEMPLATE` remain
full-override escape hatches. gVisor cannot run the emulated arch, so
this path additionally requires `RUNNER_ALLOW_RUNC=1`; all other
isolation posture is unchanged. It remains dev-only and is documented in
DEVELOPMENT.md "Code runner on macOS" and docs/operations.md §11.
