# ADR 0126: TA gradebook-import CSV downloads

- Status: Accepted.
- Source: User decision on 2026-12-13 — TAs should be able to download gradebook-import CSV files because they can already view all grades and downloading the file does not grant Canvas import/write permission.
- Affected phases: Phase 9 review/statistics/export authorization; no dependent phase gate is widened.
- Supersedes: None.
- Superseded by: None.
- Amended by: [ADR 0136](0136-course-staff-action-policies.md) — LMS export mutations now follow the course grade-export policy. This decision still distinguishes those mutations from member-readable CSV downloads.

## Context and problem

The review page offers two files backed by the same authoritative review dataset: the formula-escaped review CSV and the Canvas gradebook-import CSV. The gradebook-import file includes real student names and synced LMS identifiers because Canvas's importer uses them to match rows. It was initially exposed only to instructors as a privacy-conservative choice, while the review CSV and all review totals were already available to course TAs.

This created a practical restriction without a corresponding authorization boundary: course TAs could already see grade totals in the review UI and download the review CSV, and staff roster surfaces expose synced identity identifiers. Separate LMS permissions still control whether someone can actually import the file into Canvas.

## Options considered

- **Keep the gradebook-import CSV instructor-only** — rejected for this product policy because it inconvenienced TA workflows without protecting grade data that TAs were already authorized to read.
- **Allow every course member, including TAs, to download the gradebook-import CSV** — chosen. This is a read-only file download and does not widen any LMS export/write authority.

No third implementation was evaluated; the user decision directly selected the permission boundary above.

## Decision

`GET /api/v1/courses/{course_id}/assignments/{assignment_id}/grading/review/gradebook-export/` is member-readable. Instructors and TAs may download the Canvas gradebook-import CSV for courses where they are members; unrelated users remain unauthorized. The review page shows the download link to both staff roles.

Only instructors may approve review, start/retry/reconcile LMS grade exports, or otherwise write grades to the LMS. This decision covers only downloading the CSV artifact. It does not make Canvas enrollment permissions, CornMark membership management, review approval, export preview mutation, or remote passback available to TAs.

## Rationale

The file's grade totals are already visible to TAs through the authorized review surfaces, and its identity columns are staff roster data rather than LMS credentials. Possession of the CSV does not authenticate its holder to Canvas or grant the Canvas permission required to import it. Keeping one CSV instructor-only therefore created friction without a meaningful security boundary, while retaining server-side course membership checks preserves the actual data-access boundary.

## Consequences and tradeoffs

- TAs gain access to real student names and synced LMS identifiers in a convenient import-shaped file. That is consistent with their existing staff/review authorization, but deployments should continue to treat the file as sensitive student data outside the application.
- Anonymous grading is not strengthened or weakened in aggregate by this decision: the member-readable review CSV already uses real record names, and roster identity columns remain visible to staff. Grading surfaces themselves remain anonymized under ADR 0065/0066.
- Unauthorized non-members must still receive the same hidden-course response as before; regression tests cover instructor and TA success plus outsider rejection.
- LMS export remains instructor-only. Tests must continue distinguishing permission to download local CSV artifacts from permission to mutate or write grades in the LMS.
- PLAN.md, ARCHITECTURE.md, TESTING.md, staff help, and the OpenAPI description must use “LMS export/write” terminology where that narrower instructor-only boundary is intended.
