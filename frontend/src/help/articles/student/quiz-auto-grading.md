---
title: How quiz questions are auto-graded
description: How CornMark scores each auto-gradable quiz question type, including partial credit.
category: Quizzes
order: 20
---

Most quiz question types are scored automatically the moment you submit — no waiting for your instructor. Each question type has its own rule, and partial credit is possible on several of them. Scores are rounded to two decimal places.

## Question types

- **Short answer** — full credit when your answer matches one of the instructor's accepted answers. Depending on the question's settings, capitalization and spaces may be ignored, and when enabled, instructor-set regular-expression patterns (one per line) can also earn credit. Anything else scores zero.
- **Numeric** — full credit when your value is within the allowed tolerance of the expected answer.
- **True/false** — full credit for the correct choice, zero otherwise.
- **Multiple choice** — scored on the set of options you selected, not the order you clicked them. Each correct pick earns a share of the points, and each incorrect pick cancels one correct pick:

  `points earned = question points × max(0, correct picks − wrong picks) ÷ number of correct answers`

  For example, if a question is worth 4 points with 2 correct answers out of 4 options, selecting both correct answers plus one wrong option earns `4 × (2 − 1) ÷ 2 = 2` points. Selecting only one correct answer and two wrong ones earns zero. Selecting exactly the correct set earns full credit.
- **Ordering** — you earn the fraction of positions that match the correct sequence. Placing 3 of 4 items correctly earns three quarters of the points.
- **Matching** — you earn the fraction of left-to-right pairs you matched correctly.

## Things to know

- **Essays and file uploads are never auto-graded** — your instructor scores them by hand and may leave a comment.
- An **unanswered auto-graded question scores zero** — the quiz window had already closed when grades were computed.
- After your instructor **releases grades**, each auto-graded question shows right/wrong marks on your answer plus the correct answer, so you can see exactly how it was scored.
- If you think an auto-graded score is wrong, you can **file a regrade request** on the released quiz — see [Quizzes for students](quizzes-learner.md).
