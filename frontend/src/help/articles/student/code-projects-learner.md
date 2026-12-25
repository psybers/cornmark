---
title: Coursework for students
description: Registering, joining courses, submitting coursework, and viewing released feedback.
category: Getting started
order: 4
---

## Getting access

1. Register with your email on the register page — one account per email, reusable across courses — or log in if you already have one. Registering does not grant course access by itself.
2. Enter your course's **invite code** (or open the instructor's invite link) and provide your institutional student ID. A student ID is required on every join request, even if you did not provide one when registering. If you already registered but do not yet have course access, use the same email and password on the invite form so the request attaches to that existing registration.
3. If the invite uses **auto-approve on roster match**, your request is approved immediately only when exactly one active roster student has a login ID or SIS ID equal to either your account email or the student ID you entered. Zero, multiple, or conflicting matches remain pending for instructor review before the course's coursework appears for you.

## Coursework list

Your approved courses appear as tabs on the home page. The selected course is kept in the page URL as `?course=<id>`, so you can reopen or share that course's tab directly. Above the tabs, **Deadlines and next actions** gathers open and upcoming quizzes, projects, and assignments from every active course in one text list. Each row names the course, assessment type, open/due times, and the next action. Submitted work, closed items, released feedback, and matched exam receipt state stay in the complete per-course coursework list below.

The coursework panel groups items into four sections:

- **Currently open** — quizzes, projects, and assignments you can work on now (see [Quizzes for students](quizzes-learner.md) and [Assignments for students](pdf-assignments-learner.md)).
- **Upcoming** — published items whose open date is still in the future. Use **View details** to read instructions, availability, and constraints; submission controls stay unavailable until the opening time.
- **Grades pending** — matched exams, quizzes, assignments, and past-due projects whose grade has not been released yet.
- **Grades released** — exams, quizzes, assignments, and projects whose grade has been released to you.

Action links are state-specific — for example **Start quiz**, **Continue quiz**, **Submit assignment**, **Resubmit project**, **Review submission**, or **View grade** — rather than a generic View link. When submissions close or grades are released, the card says so explicitly instead of presenting unused attempts as if another submission were currently possible.

Exams appear only after your instructor matches exam work to you — normally a confirmed scanned exam packet. Before grades are released, the exam appears under **Grades pending** with **Submitted — awaiting grade release** receipt text and no feedback link. Once your instructor releases its grades, the card moves to **Grades released** and gains a **View grade** link. If no exam work is matched to you, the exam does not appear.

An item's card shows **Opens** with its open date before it opens and **Opened** with that date once it's open.

![Learner homepage coursework tab](images/learner-coursework.png)

## Submitting

Open a project to see its description, due date, attempt limit, and cooldown. The displayed deadline and remaining attempts already include any extension granted to you or your group.

If the project enables **group submissions**, use the **Your group** section to start or manage a group up to the configured size. Group members share submissions, attempt limits, cooldowns, and the exported grade; a group attempt is attributed to the member who submitted it.

Once course staff release project results, submissions close even if the deadline or retry settings would otherwise allow more attempts. Upload your project files or a ZIP archive — the file types depend on the project's language (Python, Java, Kotlin, C, C++, JavaScript, TypeScript, Haskell, Racket, Prolog `.pl`/`.plt`/`.pro`, Go `.go`, Swift `.swift`, or Rust `.rs` sources). To preserve folders, choose the project folder or upload a ZIP; a normal multi-file selection places files at the archive root. The page previews the paths it will submit and shows the current server's upload size, archive-entry, and extracted-size limits. Repeated identical paths are renamed with a number so no selected file overwrites another. CornMark automatically leaves out disposable noise such as OS metadata, editor/VCS folders, caches, virtual environments, dependency directories, and build artifacts for the project's language, including when those files are inside a ZIP. When your instructor allows it and the language supports dependencies, an extra-packages field is available; if it is hidden, only the instructor-provided packages are installed. Track progress while the run executes; certain failed attempts (for example dependency-resolution, compile-error, or infrastructure failures) do not count against your attempt limit.

![Learner project page](images/learner-project.png)

## Results and feedback

- **Before release:** you see per-test outcomes and your automated total in the attempt row. Visible function tests identify the function they call, and revealed cases display compact calls such as `f(2, 3)` with literal expected values shown directly. Revealed CLI arguments display as compact command-line-style text. Hidden tests appear as "Hidden N" — their names, source, and expected output stay private.
- **After your instructor releases results:** the attempt row also shows available manual and combined totals, and the expanded attempt adds manual criterion scores and comments plus source annotations on your own attempts. The attempt list marks the attempt selected for your grade with a **Selected for grade** badge, so you do not need to expand each attempt to find it.
- **Released exams:** **View grade** opens your own scanned exam beside a per-question breakdown — each question's score, the rubric items applied, any adjustment, and instructor comments. If a grade looks wrong, use **Request a regrade** on that question to dispute it; the question's full request history — each request's text, status, and resolution note — appears in the same panel. When staff adjust a grade, the history also shows how the score changed (before and after).
- **Released project results:** each automated test and manual criterion offers a regrade action once results are released. Automated-test disputes can trigger a forced re-run; manual-criterion disputes let the instructor re-score. Each item's full request history — request text, status, and resolution note — appears in the same panel; any resolved request can be disputed again, and a pending one blocks duplicates. When staff adjust a score, the history also shows how it changed (before and after).
- Regrade requests on released exams and project results are only accepted during the regrade window your instructor set after release — a number of days, or unlimited.
- You can review your attempt history and resubmit if the project's retry settings allow it and grades have not been released.

![Learner released-exam view](images/learner-exam.png)

If your join request is still awaiting instructor approval, its course appears as a tab on the home page; opening it shows the pending state and lets you cancel the request.

## Email updates

CornMark emails you when a staff member approves or rejects your join request, when new work opens, when grades are released, and when a regrade request you filed is resolved. Accepted PDF, quiz, and code-project submissions also trigger a short receipt email confirming that CornMark received your work — the receipt never contains your answers, files, or grades. You can turn optional emails off in **Settings** under **Email notifications**; the site itself always shows the same state, so nothing depends on reading email.

Two optional deadline emails are off until you opt in on the same settings page. **Deadline reminders** email you once when an open quiz, assignment, or project you have not submitted is due within 24 hours — the reminder uses your own deadline, including any extension staff granted you or your group, and it names the course and work item with a link but never any grades. The **deadline digest** is a daily or weekly (Monday) summary of unsubmitted work due in the next 7 days across all your active courses; if nothing is due soon, no email is sent. Once you or your group has submitted an item it drops out of both — they exist to prevent missed work, not to track improvements.
