# ADR 0125: Matched-work learner exam visibility

- Status: Accepted.
- Source: User direction — learner coursework should distinguish three exam states: unmatched learners see nothing, matched learners see a pending exam before release, and released matched exams link to feedback.
- Affected phases: Learner surfaces (post-gate; learner exam visibility).
- Supersedes: [ADR 0124](0124-release-gated-learner-exam-list.md).
- Superseded by: None.
- Amends: [ADR 0038](0038-student-identity-and-learner-access.md) and [ADR 0070](0070-learner-exam-grade-view.md) — learner exam list/detail visibility scope; course-wide release semantics and staff workflows are unchanged.

## Context and problem

ADR 0124 made course-wide grade release the sole learner exam-list boundary. That prevented premature visibility, but it also hid a matched learner's exam while grading was pending and, after release, showed the exam to every approved learner in the course — including learners with no exam work attributed to them. Exam visibility is inherently learner-specific: a scan packet is confirmed to one enrollment, and unconfirming or correcting identity changes which learner that work belongs to.

## Options considered

1. **Keep release-only visibility** — rejected: it both overexposes released exams to unmatched learners and omits the useful matched-but-pending state.
2. **Filter directly on confirmed `ExamPacket` rows** — rejected: uploaded-scan packets are the primary case, but CornMark also supports LMS-submission exams with no scan packet. Packet confirmation already creates the same authoritative active submission-version state used by those exams; duplicating a packet-only rule would split visibility semantics by ingestion path.
3. **Filter on the caller's active matched exam work** — selected: require a non-superseded `SubmissionVersion` on the caller's submitted enrollment/assignment pair.

## Decision

`GET /api/v1/learner/courses/{course}/exams/` returns an exam-mapped assignment only when the caller's approved enrollment has active matched work: a non-superseded, ingestion-path-appropriate `SubmissionVersion` belonging to a `Submission` in state `submitted` for that assignment. For scanned exams this is an `uploaded_exam` version: `confirm_packet` creates it transactionally, and unconfirming a packet or moving it through identity correction supersedes the old version and therefore removes visibility from the prior learner. LMS-submission exams use non-superseded `lms` versions and follow the same learner-specific visibility rule. The source-type split prevents stale LMS import history from before an uploaded-scan conversion from being treated as a packet match. Missing and staff-excluded submissions do not count.

The list is no longer release-gated. A matched but unreleased exam appears with `grade_released=false` and is grouped as grades pending with no learner exam action. Once the course-wide `ExamGradeRelease` exists, the same entry has `grade_released=true` and the client links to the feedback view. Release remains explicit, permanent, course-wide, and independent of LMS export.

The learner exam detail, file, and regrade-request scopes use the same matched-work visibility rule in addition to the existing course-wide release gate. Unmatched learners receive 404 even after release; before release every learner receives 404. Files and results remain scoped to the caller's own active acknowledged submission version. The prior behavior that showed an ungraded released-exam shell to a learner with no submitted work is removed.

The existing exclusion of code-project-, PDF-assignment-, and quiz-mapped assignments, and all staff ingestion/matching/grading/review/export surfaces, are unchanged.

## Rationale

Active submission versions are the common learner-specific representation of matched exam work across scanned and LMS-imported exams. They already change transactionally with packet confirmation, unconfirmation, and audited identity correction, so the learner surface cannot drift from the grading system's ownership decision. Matching the version source to the assignment ingestion mode keeps historical rows from a different ingestion path out of that ownership decision. Using release only for feedback disclosure preserves the pending state without introducing another publication lifecycle.

## Consequences and tradeoffs

- Learners no longer see released exams for which they have no active matched work, even if they are approved members of the course.
- A learner can see exam metadata before grades are released once their work is matched; this is intentional and limited to their own pending state.
- If staff exclude the submission, the exam disappears because there is no active gradable work to view. Re-inclusion restores the active state.
- The payload shape is unchanged; `grade_released` is meaningful in the list again rather than always true.
- Verification: learner list tests must prove the unmatched → matched/pending → released transition through actual packet confirmation, prove other learners' work and superseded/excluded work do not count, prove stale LMS history neither exposes nor preserves an uploaded-scan exam, and keep profile exclusions non-vacuous. Detail tests must prove unmatched learners 404 after release while matched ungraded work remains viewable after release.
