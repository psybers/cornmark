---
title: Quizzes for students
description: Starting and taking a quiz, autosave, submitting, released scores, and regrade requests.
category: Quizzes
order: 10
---

Quizzes are timed assessments your instructor publishes inside CornMark — everything from short answers and multiple choice to essays and file uploads. Each quiz links to an LMS assignment and has an open date and due date set by your instructor (or inherited from the LMS).

## Taking a quiz

Published quizzes appear in your coursework list under **Currently open**; scheduled ones show under **Upcoming** until their open date. Open the quiz and choose **Start quiz** — you get **one attempt**, so start when you're ready.

- Questions are grouped and ordered by your instructor; each shows its point value. If your instructor enabled **Shuffle top-level questions**, your order of top-level questions and groups is shuffled for you while questions inside a group keep their authored order. If your instructor enabled **Paginate by outline group**, the quiz splits into pages — one per top-level group (each also carries any ungrouped questions that follow it; only a leading run of ungrouped questions gets its own page, labeled **Start**) — with **Previous**/**Next** buttons and a page list for jumping between sections; otherwise everything is on a single page.
- Answers **save automatically** as you type — a per-question save indicator shows the status. The persistent progress summary near the top and the submit button shows how many questions are answered and whether any answers are still saving or need attention; paginated quizzes also summarize the current section. If you lose connection or your session expires, your saved answers are preserved.
- If the same answer changes in another tab or on another device, CornMark keeps your local draft and shows it next to the latest saved answer. Choose **Use saved answer** or **Save my local answer instead** — neither version is overwritten silently, and drafts for other questions stay untouched.
- **File upload** questions accept a file through the same picker; the upload saves like any other answer. The question lists its accepted file types and maximum size (10 MiB) before you choose — the picker only offers suitable types, oversize or wrong-type files are rejected before upload when the browser can tell, and the server remains the final check.
- If your instructor set a **time limit**, the start screen states it before you commit — along with any extra time already granted to you — and a countdown appears once you start. The quiz **submits itself** when time runs out, even if you leave the page. Unless late submissions are allowed, the ordinary limit never extends past the due date, so starting late means less time. If you have a disability accommodation or need **extra time**, contact your instructor **before you start** — extra time is granted by course staff, and since you only get one attempt, confirm the arrangement first. If your instructor grants you extra time, the countdown extends accordingly — and if your attempt was already submitted when the grant increased, it re-opens so you can keep editing; the extra-time clock starts when you open it again, with just the extra minutes.
- The quiz **freezes at the deadline** — the due time, or the time limit for timed quizzes — after that, answers are locked even if you haven't submitted.
- Choose **Submit quiz** and confirm to finalize. After submitting you can't change answers, and the attempt shows as submitted with its timestamp. Once grades are released, the quiz can no longer be started, edited, or submitted; an unfinished attempt becomes read-only.

## Grades

Auto-graded question types (short answer, numeric, choice, ordering, matching, true/false) are scored when you submit; essays and file uploads are graded by staff. You see **no scores, answer keys, or right/wrong marks** until your instructor or TA releases grades — after release, reopening the quiz marks each auto-graded answer green/red (or amber for partial credit) against the correct answer shown below it, plus a per-question score breakdown on your submitted attempt (with a note if some questions aren't graded yet), and a submitted quiz moves to **Grades released** on your coursework list.

![Released quiz scores](images/learner-quiz.png)

## Regrade requests

If a released grade looks wrong, use **Request a regrade** on that question with a short reason. The question's full request history — each request's text, status, and resolution note, upheld, adjusted, or denied — appears in the same panel. When staff adjust a grade, the history also shows how the score changed (before and after). Any resolved request can be disputed again, and a pending one blocks duplicates. Requests are only accepted during the regrade window your instructor set — a number of days after grades are released (or unlimited); once it closes the regrade action is no longer available.

See [Coursework for students](code-projects-learner.md) for how the coursework list works.
