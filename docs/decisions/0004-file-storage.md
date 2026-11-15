# ADR 0004: Private persistent PDF storage

- Status: Accepted for implementation planning; implementation not yet verified.
- Source: [PLAN.md](../../PLAN.md), sections 2–4 and 6–8; established user decisions reflected there.
- Affected phases: 2–3, 10.
- Supersedes: None.
- Superseded by: None.

## Context and problem

LMS URLs expire, exam batches need splitting/provenance, and student PDFs and identity crops must remain private and recoverable.

## Options considered

The plan establishes a local persistent private volume initially and leaves object storage behind an interface for a different hosting target. No object-storage provider was selected.

## Decision

Use private persistent storage on the Docker Compose server through a storage interface. Preserve templates, original batches, derived submission versions, crops, checksums, and page provenance. Serve files through authorized same-origin backend endpoints.

## Rationale

This follows the confirmed self-managed deployment and prevents grading from depending on expiring source URLs.

## Consequences and tradeoffs

Files must not be public frontend assets. Database and files require coordinated backup/restore; cleanup must respect history and active jobs. Retention periods, operational limits, and recovery targets remain open.
