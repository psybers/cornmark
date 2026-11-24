# ADR 0039: Code-runner isolation technology and operational trust model

- Status: Proposed — the concrete isolation technology selection is an
  open evaluation that must reach Accepted before Phase 16
  implementation begins (PLAN.md §6 Phase 16 dependency). The
  service-boundary direction below is confirmed; the sandbox mechanism
  is not yet selected.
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

## Decision (proposed)

Propose adopting the confirmed service boundary — a dedicated,
operator-provisioned execution service reached only through a defined
contract on a separate RabbitMQ queue with its own concurrency — with
the per-execution sandbox technology selected from the candidates
above based on an evaluation performed before Phase 16 implementation.
gVisor and nsjail-style sandboxing on a co-located service, and
host-level isolation as the fallback, are the leading candidates; the
evaluation must produce genuine boundary evidence (not mocks) per the
Phase 16 gate. Until an option is accepted here, Phase 16
implementation must not start.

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
