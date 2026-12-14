# ADR 0007: Template-based exam ingestion and verified identity

- Status: Accepted for implementation planning; implementation not yet verified.
- Source: [PLAN.md](../../PLAN.md), sections 2–4 and 6–8; established user decisions reflected there.
- Affected phases: 2–3, 6–10.
- Supersedes: None.
- Superseded by: None.
- Amended by: [ADR 0129](0129-ta-exam-scan-ingestion-and-matching.md) — scan ingestion and packet verification/matching are shared by course instructors and TAs; template management and post-grading identity correction remain instructor-only.

## Context and problem

Instructor-uploaded exam batches must become student submissions without trusting uncertain identity recognition.

## Options considered

The user clarified fixed template page counts rather than variable-length packets, a verification page for all matches rather than unattended acceptance, and selection of an existing Canvas assignment rather than assignment creation.

## Decision

Sync the course roster, split complete batches by template page count preserving blanks/provenance, run local OCR through an adapter on instructor-marked identity regions, and require instructor verification/override. Unmatched candidates remain separate from submissions. Unresolved/unverified/conflicting candidates block assignment-wide review approval/export until confirmed or explicitly excluded.

## Rationale

This implements the confirmed scanning workflow while retaining manual matching when OCR is unavailable or inaccurate.

## Consequences and tradeoffs

Confirmed packets remain gradable while other matches await review. Multiple batches reopen verification without silently replacing work. OCR engine/alignment/confidence details remain open; external OCR requires a separate approved decision. Reliable handwriting recognition is not promised.
