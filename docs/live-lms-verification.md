# Live LMS verification procedure (Canvas read + passback)

Status: **procedure documented; not yet executed.** PLAN.md's Phase 9
gate requires live passback evidence "against an instructor-authorized
test assignment" before CornMark may claim live LMS compatibility.
Until this procedure has been run and its evidence recorded, live
Canvas deployment remains a **release blocker** — passing fake-adapter
tests do not establish live behavior.

## Prerequisites

- An instructor-owned Canvas test course (never a real course roster).
- A Canvas API access token scoped to that course with permission to
  read roster/submissions and post grades (`url:POST|/api/v1/courses/:id/assignments/:assignment_id/submissions/:user_id` style scopes, or the account-level equivalent the deployment uses).
- At least two enrolled test students with known SIS/login IDs.
- A Canvas assignment in the test course whose point total matches the
  CornMark assignment's `points_possible`.
- A CornMark deployment pointed at the test course's Canvas instance
  (`base_url` = the institution's Canvas host; host allow-listing in
  `apps/lms/canvas.py` must permit it).

## Procedure

1. **Connect.** Create an `LmsConnection` with provider `canvas`, the
   test instance base URL, and the API token (stored encrypted
   server-side; never in browser storage or logs). Verify the
   connection (`get_self`) reports the expected provider identity.
2. **Sync roster.** Run course roster sync; confirm the test students
   appear as `Student`/`Enrollment` records with their provider user
   IDs — learners are roster records, not login users.
3. **Bind the assignment.** Link the CornMark assignment to the Canvas
   assignment's external ID. For the uploaded-exam path, configure the
   exam template/identity regions and upload/confirm packets; for the
   import path, sync submissions. Confirmed identity is required —
   unconfirmed packets cannot be graded or exported.
4. **Grade and approve.** Grade leaf questions so every eligible active
   submission is fully graded, then approve the review. Confirm the
   export preview destination shows the test course/assignment.
5. **Export.** Trigger the explicit instructor export. Record the
   resulting `ExportBatch`/`ExportItem` outcomes.
6. **Read back in Canvas.** For each `accepted` item, verify in Canvas
   (UI gradebook or `GET /api/v1/courses/:id/assignments/:aid/submissions?student_ids=…`)
   that `posted_grade` equals the approved total — and that no comment
   was posted. Record any mismatch as a defect.
7. **Partial-failure check (optional but recommended).** Revoke or
   expire the token mid-export or point one item at an invalid target;
   confirm the item lands `failed`/`uncertain` (never silently retried)
   and that accepted items are preserved.
8. **Uncertain-write check.** If a write outcome is ambiguous (timeout
   after send), use the batch's **Reconcile uncertain** action and
   confirm it classifies via read-back — `accepted` on match,
   `failed` on definite mismatch — before any retry.
9. **Cleanup.** Remove the test grades from Canvas (or leave them —
   the course is disposable) and record what was posted.

## Evidence to record

- Date, Canvas instance/course/assignment IDs, CornMark assignment ID.
- Export batch ID and per-item outcomes (accepted/failed/uncertain).
- Canvas-side `posted_grade` values observed per student.
- Any deviations from expected behavior, with reproduction steps.

## Known limitations to verify live

- Canvas 5xx/transport classification as `uncertain` (fake adapter only
  simulates it).
- `list_submissions` pagination depth on a real course roster.
- Whether Canvas returns `score` for users with no submission object
  (affects reconcile's "absent → failed" classification).
- Grade-clear capability for `stale_target` repair is not yet
  implemented; live clear semantics remain open (ADR 0035).
