---
title: Course settings
description: Course details, permission policies, grading behavior, and rubric defaults.
category: Getting started
order: 5
---

The course **Settings** page groups course-wide configuration into four tabs. Instructors can change these settings; TAs can view the current values but cannot change them.

## Course details

The **Course** tab controls the name, description, term, and year shown across CornMark. On an LMS-linked course, the fields start from the provider values and **Reset to LMS defaults** clears local overrides. On a disconnected course, staff enter these display values directly.

## Permissions

The **Permissions** tab controls whether each staff action is open to all course staff or restricted to instructors: grading-setup editing, grade release, LMS grade export, extension management, and learner roster updates. Instructors always retain every permission. Grading-setup editing also has a per-assignment override that inherits this course default until changed.

See the [staff permissions matrix](staff-permissions.md) for the exact fixed and configurable role boundaries.

## Grading settings

The **Grading** tab controls course-wide grading behavior:

- **Anonymous grading** shows each student as a random identifier on staff grading surfaces instead of showing the student's name.
- **Regrade request window** is the course default for how long learners may file regrade requests after grades are released. A zero-day window disables new requests; unlimited leaves them open. Individual assignments, quizzes, and projects can override the course default in their own settings.

## Rubric defaults

The **Rubric defaults** tab chooses the scoring configuration assigned to newly created leaf questions in this course's exam and direct-upload assignment outlines. Existing questions keep their current configuration, and individual questions can be changed independently in their outlines.

- **Additive** rubrics start at zero and add nonnegative rubric-item points.
- **Deductive** rubrics start at the question maximum and apply negative rubric-item penalties.
- **Manual** scoring does not use rubric items; the question needs a numeric base score before the outline can be published.

**Allow negative** permits scores below zero, and **Allow over max** permits scores above the question maximum. When either is off, calculated scores are clamped at that boundary.
