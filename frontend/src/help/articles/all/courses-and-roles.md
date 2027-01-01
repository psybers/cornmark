---
title: Courses, roles, and joining
description: How courses, memberships, invite codes, and join requests work.
category: Getting started
order: 2
---

## Courses

Everything in CornMark happens inside a **course**. Staff see a list of their courses on the home page; each course has tabs for Overview, Roster, Exams, Assignments, Quizzes, Code projects, Extensions, and Settings, with its own exam templates, assignments, quizzes, projects, and grading data.

Courses normally come from an LMS sync or an LTI launch, but instructors can also choose **New course** to create a CornMark-native course with no LMS connection. Disconnected courses support the same assignment types; learners join by invite code and LMS sync, submission import, and grade export stay unavailable unless the course is later linked to an LMS.

Instructors edit course settings such as name/description/term/year, **anonymous grading**, default rubric scoring, **staff-action permission policies** (grade release, LMS export, extensions, and learner-roster updates), and the **regrade-request window** — how many days after grade release learners may file regrade requests (default 14; 0 disables new requests). Individual assignments, quizzes, and projects can override the course default in their own settings. TAs cannot change the course default, but can edit assessment-level operational settings where that domain shares configuration with them.

See [Course settings](course-settings.md) for the tab-by-tab details.

![Course overview page](images/course-overview.png)

The overview's coursework table shows each coursework item's state and type badges and provides the same workflow phase navigation as the type-specific exam, assignment, quiz, and code-project pages. In these workflow steppers, a filled green check marks completed tracked steps, a blue circle with a white right arrow marks current tracked steps, an unfilled blue circle with a blue right arrow marks steps that are open but not current, and unavailable steps stay disabled with a lock. Submission collection shows the blue arrow once prerequisite setup is complete and no learner work exists, then the green check after the first learner submission. Grading remains current until every gradable submitted item is complete; review opens after the first grade and shows the available arrow while grading is partial. Parallel workspaces without a server completion signal remain plain. Unmapped coursework links to the setup chooser instead. The course-statistics cards are actionable: use their text links to open the matching roster queue — active or inactive learners, rows changed by sync, rows missing institutional IDs, or the student join-request queue. Learner counts suppress provider rows for people the LMS now reports as active staff, matching the roster table they link to.

The course overview also has portable assessment-package actions. Instructors can use **Export** to choose any subset of the course's configured exams, Assignments, quizzes, and code projects (all are selected by default) and download a `.cornmark.zip` file containing their reusable structure, rubrics, templates, questions, tests, images, and optionally availability/policy settings. Instructors and TAs can use **Import** to inspect a package, select some or all assessments, and map each one to clean target coursework; imports always create unpublished drafts. Packages never contain students, roster or membership data, submissions, attempts, grades, review state, extensions, comments, credentials, or history. Treat downloaded packages as sensitive because they can contain answer keys and hidden test expectations.

## Staff roles

- **Instructor** — full control: course setup, membership, exam templates, grading setup, review approval, post-grading identity corrections, and grade export.
- **TA** — shares much of the operational workflow: creating an exam for existing coursework, editing exam regrade-window settings, deleting an unused exam configuration, uploading scan batches, matching packets, grading, reviewing, downloading review/gradebook-import CSV files, and approving/rejecting/revoking student join requests. Course settings control whether TAs may also release grades, export grades to the LMS, manage extensions, update learner roster rows, and edit grading setup. Structural boundaries stay with instructors — later template revisions/versions, post-grading identity corrections, instructor/TA membership and invites, review approval, and the permission settings themselves.

See the [staff permissions matrix](staff-permissions.md) for the exact capability-by-capability breakdown, including which permissions instructors can delegate or restrict in course settings.

Staff accounts are administered by a superadmin. Instructors can add existing users to a course or use **Add person** on the roster to add an instructor/TA; when that email has no account, CornMark creates one without a password and emails a reset link. An email already used for a learner account cannot be added as staff through this form. A staff flag alone does not grant access to any course.

## Students and the roster

The course **roster** is the list of students synced from the institution's LMS, manually added by course staff, or — for a disconnected course — added through approved join requests. Staff can search names and institutional identifiers, filter by role, enrollment state, review status, or missing identifiers, use the **Name** column header buttons to choose A–Z/Z–A direction and first-last or last-first ordering/display, and page through learners 50 rows at a time. Student roster entries are not login accounts — they are the identities that scanned exam packets are matched against. Manually added rows show a **Manual** badge and are not changed by LMS roster sync. They can be graded in CornMark, but they are not LMS people: grade export does not write their scores to the LMS, and gradebook-import CSV output omits their local generated IDs.

Student rows can be corrected or removed through each row's actions — by instructors always, and by TAs unless the course restricts roster updates to instructors only (see the [staff permissions matrix](staff-permissions.md)). Manual students allow name, email/login ID, and SIS ID edits. LMS-synced student identity fields stay locked because the LMS owns them. Only instructors manage staff rows: staff can be switched between instructor and TA, but students cannot be converted into staff from the roster. Deleting an unused student removes the local row; deleting one referenced by grading or workflow history marks it inactive instead so the history remains intact. LMS-backed rows may reappear or regain provider-owned values on the next roster sync.

When a roster sync detects a changed name, institutional ID, enrollment state, or section, the row shows a **Changed — review** badge with a compact old-to-new summary of the latest provider-observed change; rows with several unacknowledged changes include an expandable list. Staff check that evidence and clear the flag with **Mark reviewed** (or **Mark all reviewed** for the whole list); the flag and its recorded change evidence stay until then.

The learner-filter links above the roster table narrow the table to all, active, inactive, needs-review, or missing-ID learner rows. Opening one applies the Students role filter and the matching state filter, and keeps that preset in the page URL (`?filter=…`), so it can be shared with another staff member or bookmarked. Staff can then adjust the ordinary search, role, state, and pagination controls locally for further triage; the **Name** column header has separate buttons for switching direction between A–Z and Z–A and for choosing first-last or last-first ordering/display.

![Course roster page](images/course-roster.png)

## Observers

An **observer** is a read-only delegate who can view what selected students see in a course: coursework, submissions, group information, quiz state, and released feedback. Observers cannot upload files, start or submit quizzes, change groups or page selections, submit code, or file regrade requests. They receive no CornMark notification emails for the observed student's work.

Only instructors manage observer access; TAs cannot manage observers even when learner-roster updates are delegated. On the roster page an instructor can add an observer by name and email, select one or more active students, edit that selection, or revoke manual access. If the email already belongs to an eligible CornMark account, that account is reused; otherwise CornMark creates an active passwordless account and queues a password-reset email. Manual observer access is independent of LMS synchronization.

When the LMS reports an observer, parent, guardian, or mentor-style course role, roster synchronization adds that person as an LMS observer with **no students selected**. An instructor must edit the LMS observer row and choose students before the observer can view coursework; choosing zero students is the default and remains valid. Synchronization uses the provider login ID as the account email only when it is a valid email address; invalid or missing login IDs do not receive access. Later roster syncs do not overwrite the instructor-selected students. Removing the LMS observer role deactivates the LMS-backed access but never removes a separate manually added grant for the same person.

Observers choose a student from **Observed students** on the home page. If only one student is available, the student is selected automatically; when several are available, the observer can switch students inside the course. A persistent banner names the observed student and makes clear that the view is read-only.

For the observer's own workflow — signing in, choosing and switching students, and exactly what the read-only view shows — see [Observing students](observing-students.md).

## Joining a course (students)

Students self-register for course access with one reusable account per email:

1. Register with an email address, or log in if you already have an account. Registering does not grant course access by itself.
2. Open the course's **invite code** link or enter the code on the join page, then provide your institutional student ID. A student ID is required on every join request. A student who registered before receiving the invite reuses the same email and password so the request attaches to the existing registration.
3. The invite controls approval:
   - **Manual approval** sends the request to the course staff queue, where an instructor or TA links it to an active roster enrollment (including a manually added row) or rejects it. The queue's roster picker can be searched by name, login ID, SIS ID, provider ID, section, manual/provider origin, or state. After staff choose a row, CornMark keeps a textual claim-versus-roster comparison next to the approval action, including exact/partial email, student ID, and name evidence; claimed email and student ID are compared with both roster login ID and SIS ID because either roster field can carry institutional identifier evidence. That evidence is informational only: it never selects a row or confirms identity by itself. On a disconnected course, staff may instead leave the enrollment choice empty to create the learner's native roster row directly.
   - **Auto-approve on roster match** approves the request immediately only when exactly one active LMS-synced roster student has a login ID or SIS ID equal to either the claimed email or the claimed student ID; zero, multiple, or conflicting matches stay in the manual queue. This mode needs an LMS-linked course — disconnected courses always use manual approval.

An instructor or TA may revoke approved access later. Access is never inferred from a claimed email or name alone except under the exact auto-approve rule above.

Once approved, the course appears as a tab under **Your courses** on the home page; selecting the tab shows that course's coursework and keeps the choice in the page URL (`?course=<id>`). The **Deadlines and next actions** list above the tabs gathers open and upcoming work across every active course so a learner does not need to inspect each tab to find the next deadline. A pending join request also appears as a tab — opening it shows that the request is awaiting course-staff approval, with a **Cancel request** option (confirmed before it takes effect) if you no longer want the course.

When an instructor or TA approves or rejects a manually reviewed request, CornMark emails the decision to the address on the request — including for a first course, where you cannot sign in until approval. The approval email explains how to sign in or reset a forgotten password; a rejection email never creates a login account and does not include staff-only details. If the decision email does not arrive, check your spam folder and contact the course instructor. Rejected, revoked, or cancelled course links on the home page explain the next step and link back to the invite-code form where rejoining is possible.

![Learner home page](images/learner-home.png)

See [Account and settings](account-settings.md) for profile details.
