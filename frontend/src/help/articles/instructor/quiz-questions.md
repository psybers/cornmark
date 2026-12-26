---
title: Quiz questions and the outline
description: Authoring the quiz question tree — all eight question types, points, images, and publish locking.
category: Quizzes
order: 11
---

The quiz **Outline** page builds a nested tree of **groups** and **leaf questions** — only leaves carry points and types.

## Question types

Eight question types are supported:

- **Short answer** — accepted strings with normalization flags (strip spaces, ignore case); optionally enable regular expressions to treat each line as an anchored whole-answer pattern. Patterns are validated and resource-bounded.
- **Numeric** — expected value plus tolerance.
- **Multiple choice** — single- or multi-select options with a randomize-order option.
- **Ordering** — items sequenced into the correct order.
- **Matching** — left/right pairs.
- **True/False** — a fixed key.
- **Essay** and **File upload** — always manually graded; file answers upload through private storage. File-upload questions can restrict accepted file types to a subset of the supported set (PDF, images, CSV, text/Markdown, Office docs) via removable chips — learners only see and can upload those types.

Each leaf has a point value, Markdown body, and an expected-answer configuration where the type supports one. You can upload private images (PNG/JPEG/GIF/WebP) and insert them into question text. Inserting an image asks for a **description (alt text)** — write what the image shows for students who cannot see it; a filename like "IMG_1234" is not a meaningful description, and if the image carries essential question content the description must convey it. The bracketed text can be edited in the Markdown afterwards.

![Quiz question editor](images/quiz-rubric.png)

## Points, publishing, and locking

The header shows the **leaf total vs. assignment maximum** — publishing is blocked until they match. For an unlinked CornMark assignment, staff can change the maximum points on the quiz **Settings** tab before the first learner attempt. Once published, the question tree is read-only until you **Unpublish** from the **Settings** tab; after the first learner attempt, unpublish and delete are permanently blocked (attempts are retained academic records).

See [Quizzes for staff](quizzes-staff.md) for the overall quiz workflow.
