---
title: Quizzes for staff
description: The quiz workflow — creating and settings, questions, attempts, grading, release, and export.
category: Quizzes
order: 10
---

Quizzes are timed, auto-graded assessments linked to a course assignment — the in-app counterpart to assignments and code projects. Each quiz links to one assignment, inherits its availability dates unless you override them, and has its own publish lifecycle. On LMS-linked courses the assignment normally comes from the LMS; on LTI-linked or disconnected courses you can also pick **+ New CornMark assignment…** in the create form to make the assignment inline. An assignment already used by an exam, code project, direct-upload assignment, or another quiz can't be linked.

The quiz page shows section tabs for **Settings**, **Outline**, **Submissions**, **Grading**, and **Review & export** that stay visible under the course tabs on every quiz page.

## Creating and settings

On the course **Quizzes** tab, **New quiz** links an unmapped assignment and prefills the open/due window from the LMS when the assignment has one. The quiz page shows the effective window, points, and state (**draft** or **published**). Settings let you publish or unpublish the quiz, override the open/due dates, and write a Markdown description shown to students. **Paginate by outline group** (off by default) splits the quiz into one page per top-level outline group while learners take it — ungrouped questions render on the preceding group's page (a leading run gets its own page) — with previous/next controls and a jump list; the student preview shows the same pagination. **Shuffle top-level questions** (off by default) gives each learner a stable shuffled order of top-level questions and groups while questions inside a group keep their authored order. **Time limit in minutes** (optional) auto-submits each attempt that many minutes after the learner starts — the ordinary clock never runs past the due date, so a late start gets a shorter limit (extension-granted extra minutes may extend only that learner's tail), and learners see a live countdown while taking the quiz. **Preview as student** renders exactly what learners see.

The **Duplicate / import** button copies a quiz's settings, description, questions, expected answers, and images into a new draft on an unmapped assignment. Any course where you are an instructor or TA can be the target, but the source list is limited to courses where you are an instructor; if you have no instructor role in any course, no copy source is available, but the dialog still offers import from a CornMark package file. Attempts, responses, grades, releases, and history are never copied. When the target is an LTI-linked or disconnected course you instruct, the target picker also offers **+ New CornMark assignment…**; otherwise choose an existing unmapped assignment.

When LMS assignment metadata changes (dates or points), a **LMS changes to review** prompt appears on the quizzes page: **Use LMS …** adopts the LMS value for a date override, **Keep override** retains yours, and **Dismiss** closes the prompt; a points change instead offers **Open quiz**/**Dismiss** since quiz points live on questions.

![Quizzes list](images/quizzes.png)

## Questions

The **Outline** page authors a nested tree of groups and leaf questions in eight types — short answer, numeric, multiple choice, ordering, matching, true/false, essay, and file upload — with points, expected answers, Markdown bodies, and private images. Publishing requires the leaf total to match the assignment maximum, and the tree locks while published. See [Quiz questions and the outline](quiz-questions.md).

## Attempts and submissions

Learners get one autosaving attempt per quiz inside the open window; timed attempts auto-submit at their deadline. The **Submissions** page lists every attempt with per-question responses and read-only timing details, plus visible-name search, submission-state filtering, and 50-row pagination. Timed-quiz **extra time** is granted per learner through quiz extensions and can re-open submitted attempts. See [Quiz attempts and submissions](quiz-submissions.md).

## Grading

**Grading** is a per-question matrix across attempts, with per-question **answer groups** that let you score identical answers together. Auto-gradable types score themselves on save; essay and file-upload questions stay staff-graded. See [Quiz grading, review, and export](quiz-grading.md).

## Review, release, and export

**Review & export** releases grades to learners (permanent and course-wide, subject to the course grade-release policy), handles regrade requests filed after release, and exports released totals to the LMS subject to the course grade-export policy. Release also closes quiz starts, edits, and submissions. See [Quiz grading, review, and export](quiz-grading.md#review-release-and-export).

See [Quizzes for students](quizzes-learner.md) for the learner side.
