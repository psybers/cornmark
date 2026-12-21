# ADR 0135: Duplication target staff and instructor-only sources

- Status: Accepted.
- Source: User decision on 2026-12-20 — duplication should be available to any course staff member, but duplication sources must be limited to courses where that user is an instructor; users with no instructor role anywhere cannot duplicate.
- Affected phases: Phase 3 exam setup, Phases 14–18 code projects, Phases 20–24 direct-upload PDF assignments, Phases 25–29 quizzes, and the staff-permission authorization boundary.
- Supersedes: None.
- Superseded by: None.
- Partially supersedes: [ADR 0129](0129-ta-exam-scan-ingestion-and-matching.md) and [ADR 0132](0132-ta-exam-creation-settings-and-deletion.md), only insofar as they preserved exam duplication as instructor-only on the target side.

## Context and problem

The four assessment duplication features had inconsistent authorization rules. Exam and direct-upload PDF assignment duplication required instructor membership in both the target and source courses; quiz duplication allowed TA-only source membership; code-project duplication also accepted broad source membership. This produced three problems:

1. A TA who legitimately teaches another course could not copy their own instructor-owned assessment into the course they TA.
2. A TA-only member of a source course could copy instructor-owned assessment structure out of that course in domains with broad source membership.
3. The dialogs offered inconsistent source-course visibility even though all four features copy the same kinds of instructor-authored configuration.

The product policy needs to separate the two sides of the operation: the target receives a new inactive draft and is operational staff work, while the source exposes instructor-owned assessment configuration across course boundaries.

## Options considered

- **Require instructor membership on both sides for every domain** — rejected. It preserves a uniform rule but prevents the intended TA workflow in which a TA copies an assessment from a course they instruct elsewhere.
- **Allow any course-staff membership on both sides** — rejected. TA-only membership in a source course would expose instructor-authored structure for copying beyond the source instructor boundary.
- **Allow instructor or TA membership on the target side, require instructor membership on the source side, and disable duplication when the user has no instructor role in any course** — chosen. This matches the different risk profile of receiving a draft versus copying instructor-owned source material.

## Decision

For uploaded-scan exams, direct-upload PDF assignments, quizzes, and code projects:

- The requester must be course staff — an instructor or TA — in the target course identified by the duplication endpoint. Target non-membership remains hidden with the existing 404 behavior.
- The requester must be an instructor in the source assessment's course. Missing source membership remains hidden with the existing 404 behavior; TA-only source membership is forbidden with 403.
- The source and target may be the same course only when the requester is an instructor there. A TA-only member of a course cannot duplicate that course's own assessments, but may duplicate into it from another course where they are an instructor.
- Existing target eligibility and data-integrity validation is unchanged: targets must be existing unlinked/clean assignments, and domain-specific guards such as exam roster synchronization, fixed-template constraints, points/structure copying, and conflict responses still apply.
- Duplication never copies submissions, attempts, grades, scan batches, packet matches, review state, export state, or history. It creates inactive/draft configuration only.

The staff UI must show duplication to target-course staff but disable it with an explanation when the requester has no instructor role in any course. Dialog source-course choices are limited to instructor-role courses; target-course choices include instructor and TA courses. These client constraints are usability guidance only and do not replace server-side authorization.

## Rationale

Copying into a target course creates only a draft within a course where the requester already has staff responsibility. That is comparable to the configuration rights TAs already hold for PDF assignments, quizzes, projects, and parts of the exam operational lifecycle. Restricting the target side to instructors therefore blocks useful work without protecting a distinct structural boundary.

Copying from a source course is different: it reuses instructor-owned assessment design across course boundaries. Instructor-only source membership prevents a TA-only member from exporting that structure merely because they staff the source course. Requiring at least one instructor course for duplication follows inevitably from the source rule; exposing an enabled dialog with no lawful sources would be misleading.

## Consequences and tradeoffs

- TAs can copy their own instructor-authored material into courses they TA, but cannot copy source material from courses where they are only TAs.
- Error visibility is intentionally asymmetric: non-membership remains hidden as 404, while TA-only source membership returns 403 because the requester is authorized to know they belong to that course but not to use it as a duplication source.
- The frontend now loads the requester's course-role list before rendering the staff assessment pages. Server authorization remains authoritative if roles change or the client is bypassed.
- Authorization regression tests must cover the role matrix separately for each domain: target TA plus instructor source succeeds, TA-only source is rejected, missing target/source membership remains hidden, and existing target conflicts are unchanged.
- Help and staff-permission documentation must describe the source/target distinction. This decision does not broaden TA control over exam template structure, post-grading identity correction, review approval, LMS export, staff administration, extensions, or other instructor-only capabilities.
