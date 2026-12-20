---
title: Code projects for staff
description: Creating projects, authoring tests, grading attempts, and releasing results.
category: Code projects
order: 20
---

## Projects

Instructors and TAs create code projects linked to a course assignment. On LMS-linked courses the assignment normally comes from the LMS; on LTI-linked or disconnected courses the create form also offers **+ New CornMark assignment…** to create the assignment inline. Choose an enabled language — Python, Java, Kotlin, C, C++, JavaScript, TypeScript, Haskell, Racket, Prolog (SWI-Prolog), Go, Swift, or Rust (fixed at creation) — set open/due dates, attempt limit, cooldown, required packages where the language supports dependencies, a Markdown description, and optional group submissions with a maximum size. Where the language supports dependencies, **Allow students to add dependencies** controls whether learners can specify extra packages — when off, the submission form hides the field and any packages listed in an upload's manifest are rejected, so only the required packages are installed. The projects list shows draft/published state, configured-vs-LMS points, attempt settings, and submission progress.

Publishing creates an immutable project-version snapshot and automatically regrades retained attempts; manual scores carry forward for unchanged criteria. Publish and unpublish controls live on the **Settings** tab, matching quizzes and direct-upload assignments; the **Tests** tab focuses on test/criteria authoring and points readiness. Unpublishing keeps version history, and deletion is only available while the project has no retained submission history.

The **Duplicate** button copies any existing project's settings — schedule, limits, packages, description, group rules, language, tests, and manual criteria — into a new draft project on an LMS assignment you choose, in any course you belong to. Submissions, grades, and version history are never copied; points may need rebalancing before the copy can publish.

![Code projects list](images/code-projects.png)

## Tests and criteria

Tests, manual criteria, and the points total live on the project's **Tests** tab (between **Settings** and **Submissions** in the section navigation).

Tests support three kinds: unit-test source, CLI cases (argv/stdin → stdout/exit), and function cases (typed arguments → result). Each test has points, visibility, a timeout, and controls for which input/output details students can see. Hidden tests and their details are never exposed to students — before or after release; the server enforces this on every endpoint.

Language notes: Python supports pip requirements and pytest unit tests; Java and Kotlin support Maven coordinates and JUnit unit tests; C and C++ accept no external packages (any `dependencies.txt` content is rejected) and use GoogleTest unit tests; Prolog accepts no packages either, runs unit tests through plunit (`begin_tests`/`test` blocks in `.pl`/`.plt`/`.pro` sources), and names function-test targets as `name/arity` with Prolog term arguments and expected results; Go accepts pinned `module/path@version` specs and runs `go test` unit tests. Swift accepts no packages either, runs unit tests through XCTest (`XCTestCase` subclasses with `test*` methods), compiles CLI cases from a `main.swift` top-level entry point or an `@main` type, and discovers function-test targets as top-level `func` declarations; function and unit-test compiles treat submissions as libraries, so `main.swift` top-level code is not allowed there (use `@main` for the entry point instead). `Set` parameters take set literals (`{1, 2}`) rather than lists, and `Float` results are compared as their exact `Double` value. Rust accepts Cargo dependency entries (`dependencies.txt`), runs unit tests through `cargo test` on `#[test]` functions in submitted `.rs` files, and names function-test targets as `name` or `module::name` with scalar/`String`/`Vec` arguments.

Manual rubric criteria are configured separately for instructor-graded aspects. The combined test + criteria total must match the LMS assignment maximum before publishing; zero-point LMS assignments require all tests at 0 points and no manual criteria.

![Project tests and manual criteria](images/code-project-detail.png)

## Groups and extensions

When **Group submissions** is enabled, students can form groups up to the configured size. Group members share submissions, attempt limits, cooldowns, and the exported grade; staff can also create or edit groups from the project's **Submissions** tab — including a **Not in a group** list that adds a missing student to an existing group in one step. Membership changes invalidate review approval and exports.

The course **Extensions** tab lets instructors grant accommodations on one assignment: extra attempts and/or a later absolute due date on a code project, and a later due date on a direct-upload assignment or quiz. Extra attempts add to the project limit, and due overrides can only move the deadline later. Assignment and quiz extensions target a single student (or an assignment submission group, which applies to the whole group); quiz extensions are enrollment-only. If that student is in a project group, the extension applies to the whole group; otherwise it applies to that student's individual scope. TAs can view extensions but cannot create, edit, or delete them.

## Submissions

The **Submissions** tab tracks upload processing, attempt state, groups, and staff submissions on behalf of students. Upload intake stores a canonical archive: wrapper folders are normalized and language-specific disposable noise (OS metadata, caches, virtual environments, dependency directories, and build artifacts) is omitted. Submissions run through a sandboxed harness; per-test automated results honor visibility rules. Some infrastructure or dependency failures do not count against attempt limits.

## Grading

- The **Grading** tab shows a roster matrix with the same submission-state/grading-state filters and 50-row pagination used by exam and quiz matrices: rows are students, automated-test columns show current-version outcomes, and manual-criterion columns show grading progress. Select a student or automated-test cell to inspect and grade the student's whole project; select a manual-entry cell for a focused one-student-at-a-time grading form with previous/next navigation. Manual scores use revision checks, and missing work is never converted to zero.
- Instructors and TAs can also annotate source ranges in the whole-project read-only viewer.
- Publishing a new test/rubric version can trigger regrading of existing attempts with progress tracking.

## Review, release, and export

- The **Review & export** tab shows completion counts, total/automated/manual distributions, per-test and per-criterion statistics, and a total-score histogram. It is also where staff release results, resolve regrade requests, re-evaluate selected attempts when tests change, approve the current grading revision, and export or re-export approved totals.
- **Release grades to learners** publishes grades course-wide so students see outcomes, automated totals, and released feedback. The action requires inline confirmation. Release also closes learner submissions even if time or attempts would otherwise remain. Release is permanent and idempotent.
- **Regrade requests** on the review page lists learner disputes. Criterion disputes are upheld or denied directly, or adjusted by re-saving the manual score with a revision check; test disputes can be denied directly or trigger a forced whole-attempt re-execution under the current version, resolving automatically once the new run lands. New requests are accepted only within the regrade-request window set in the project's settings (inheriting the course default unless overridden).
- **Export grades to LMS** writes approved grade totals after inline confirmation. If approved totals change after an export, the review offers a targeted re-export action that writes only the students whose totals differ from the LMS, also after confirmation.
- Review approval, LMS export, and extension management remain instructor-only. TAs can grade and release grades; for regrade requests, instructors can resolve any item, while TAs resolve criterion items they last graded and automated-test disputes by re-running or denying them as ineligible.

![Project submissions](images/code-project-submissions.png)

See [Code projects for students](code-projects-learner.md) for the student side.
