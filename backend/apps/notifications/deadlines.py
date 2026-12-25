"""Opt-in deadline reminders and daily/weekly digests (ADR 0141).

Both are scheduled notifications: a Celery beat sweep queues durable
``NotificationOutbox`` intents, and the delivery worker re-checks
eligibility (still enrolled, preference still on, deadline unchanged
and still upcoming) from the row's ``context`` before sending.

Completion rule shared by reminders and digests: an item is actionable
while the learner's submission scope has not submitted anything yet.
Quizzes close entirely at submission (one attempt per learner); code
projects and PDF assignments accept resubmission, but the reminder's
purpose is preventing missed work — learners who have already engaged
are not re-reminded (documented tradeoff in ADR 0141).

All deadline arithmetic compares aware UTC instants against
``timezone.now()``; course time zones affect only display formatting.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import CourseJoinRequest, User
from apps.notifications import services
from apps.notifications.models import NotificationOutbox

logger = logging.getLogger(__name__)

KIND_LEARNER_DEADLINE_REMINDER = "learner_deadline_reminder"
KIND_LEARNER_DIGEST = "learner_digest"

# One fixed lead time keeps copy and expectations simple (ADR 0141).
REMINDER_LEAD = timedelta(hours=24)
# Digests list open actionable deadlines this far ahead.
DIGEST_HORIZON = timedelta(days=7)
# Digests go out at the first hourly beat at/after this UTC hour so a
# paused worker still delivers same-day rather than skipping it.
DIGEST_SEND_HOUR_UTC = 13
DIGEST_WEEKLY_WEEKDAY = 0  # Monday


@dataclass
class ActionableItem:
    """One open deadline a learner can still act on."""

    item_kind: str  # "quiz" | "project" | "pdf"
    item_id: int
    # The id the learner route resolves: the item's own primary key for
    # quizzes, projects, and PDF assignments alike (the learner route is
    # ``/learner/courses/<id>/assignments/<pdf pk>``; the staff-side
    # ``/courses/<id>/assignments/<lms assignment id>`` convention does not
    # apply to learner links).
    link_id: int
    course_id: int
    course_name: str
    time_zone: str | None
    item_label: str  # e.g. "quiz 'Midterm'"
    item_name: str
    due_at: datetime
    open_at: datetime | None
    enrollment_id: int
    user: User

    @property
    def link_path(self) -> str:
        base = f"/learner/courses/{self.course_id}"
        if self.item_kind == "quiz":
            return f"{base}/quizzes/{self.link_id}"
        if self.item_kind == "project":
            return f"{base}/code-projects/{self.link_id}"
        return f"{base}/assignments/{self.link_id}"


def format_instant(instant: datetime, time_zone: str | None) -> str:
    """Plain-language local time; falls back to UTC for missing/bad zones."""
    try:
        zone = ZoneInfo(time_zone) if time_zone else ZoneInfo("UTC")
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    local = instant.astimezone(zone)
    # %-I is the unpadded hour on the Linux/macOS deployment targets; the
    # day of month is interpolated unpadded directly.
    return f"{local.strftime('%A, %B')} {local.day}, {local.strftime('%Y at %-I:%M %p %Z')}"


def _link(path: str) -> str:
    origin = getattr(settings, "APP_ORIGIN", "") or ""
    return f"{origin}{path}" if origin else path


def learner_users_by_enrollment(course_id: int) -> dict[int, User]:
    """Active-enrollment login users with an approved join in one course."""
    from apps.lms.models import Enrollment

    links = CourseJoinRequest.objects.filter(
        course_id=course_id,
        status=CourseJoinRequest.Status.APPROVED,
        enrollment__state=Enrollment.State.ACTIVE,
        enrollment_id__isnull=False,
        registration__user__is_active=True,
    ).select_related("registration__user")
    result: dict[int, User] = {}
    for link in links:
        user = link.registration.user
        if link.enrollment_id is not None and user is not None and link.enrollment_id not in result:
            result[link.enrollment_id] = user
    return result


# --- per-kind actionable-item scans -----------------------------------------


def _quiz_items(now: datetime, horizon: datetime) -> list[ActionableItem]:
    from apps.quizzes import extensions as quiz_extensions
    from apps.quizzes.models import Quiz, QuizAttempt, QuizRelease

    due_in_window = (
        Q(due_at__gt=now, due_at__lte=horizon)
        | Q(due_at__isnull=True, assignment__due_at__gt=now, assignment__due_at__lte=horizon)
        | Q(extensions__extended_due_at__gt=now, extensions__extended_due_at__lte=horizon)
    )
    quizzes = (
        Quiz.objects.filter(state=Quiz.State.PUBLISHED)
        .filter(due_in_window)
        .select_related("course", "assignment")
        .distinct()
    )
    items: list[ActionableItem] = []
    for quiz in quizzes:
        if QuizRelease.objects.filter(quiz=quiz).exists():
            continue  # answers are frozen; nothing left to act on
        open_at, _base_due = quiz.effective_window()
        learners = learner_users_by_enrollment(quiz.course_id)
        if not learners:
            continue
        enrollment_ids = list(learners)
        dues = quiz_extensions.effective_dues_for_enrollments(quiz, enrollment_ids)
        submitted = set(
            QuizAttempt.objects.filter(
                quiz=quiz,
                enrollment_id__in=enrollment_ids,
                state=QuizAttempt.State.SUBMITTED,
            ).values_list("enrollment_id", flat=True)
        )
        for enrollment_id, user in learners.items():
            due = dues.get(enrollment_id)
            if due is None or not now < due <= horizon:
                continue
            if enrollment_id in submitted:
                continue
            items.append(
                ActionableItem(
                    item_kind="quiz",
                    item_id=quiz.pk,
                    link_id=quiz.pk,
                    course_id=quiz.course_id,
                    course_name=quiz.course.name,
                    time_zone=quiz.course.lms_time_zone,
                    item_label=f"quiz '{quiz.assignment.name}'",
                    item_name=quiz.assignment.name,
                    due_at=due,
                    open_at=open_at,
                    enrollment_id=enrollment_id,
                    user=user,
                )
            )
    return items


def _project_items(now: datetime, horizon: datetime) -> list[ActionableItem]:
    from apps.projects import extensions as project_extensions
    from apps.projects.models import (
        CodeAttempt,
        CodeProject,
        ProjectExtension,
        ProjectGroupMember,
        ProjectRelease,
    )

    due_in_window = Q(due_at__gt=now, due_at__lte=horizon) | Q(
        extensions__extended_due_at__gt=now, extensions__extended_due_at__lte=horizon
    )
    projects = (
        CodeProject.objects.filter(state=CodeProject.State.PUBLISHED)
        .filter(due_in_window)
        .select_related("course", "assignment")
        .distinct()
    )
    items: list[ActionableItem] = []
    for project in projects:
        if project.active_version_id is None:
            continue  # nothing to submit against
        if ProjectRelease.objects.filter(project=project).exists():
            continue  # submissions close at release
        learners = learner_users_by_enrollment(project.course_id)
        if not learners:
            continue
        enrollment_ids = list(learners)
        group_by_enrollment: dict[int, int] = {}
        if project.group_submissions:
            group_by_enrollment = dict(
                ProjectGroupMember.objects.filter(
                    project=project, enrollment_id__in=enrollment_ids
                ).values_list("enrollment_id", "group_id")
            )
        ext_by_enrollment: dict[int, ProjectExtension] = {}
        ext_by_group: dict[int, ProjectExtension] = {}
        for ext in ProjectExtension.objects.filter(project=project):
            if ext.enrollment_id is not None:
                ext_by_enrollment[ext.enrollment_id] = ext
            elif ext.group_id is not None:
                ext_by_group[ext.group_id] = ext
        attempted_enrollments = set(
            CodeAttempt.objects.filter(project=project, group__isnull=True).values_list(
                "enrollment_id", flat=True
            )
        )
        attempted_groups = set(
            CodeAttempt.objects.filter(project=project, group__isnull=False).values_list(
                "group_id", flat=True
            )
        )
        for enrollment_id, user in learners.items():
            group_id = group_by_enrollment.get(enrollment_id)
            if group_id is not None:
                if group_id in attempted_groups:
                    continue
                extension = ext_by_group.get(group_id)
            else:
                if enrollment_id in attempted_enrollments:
                    continue
                extension = ext_by_enrollment.get(enrollment_id)
            due = project_extensions.effective_due_at(project, extension)
            if due is None or not now < due <= horizon:
                continue
            items.append(
                ActionableItem(
                    item_kind="project",
                    item_id=project.pk,
                    link_id=project.pk,
                    course_id=project.course_id,
                    course_name=project.course.name,
                    time_zone=project.course.lms_time_zone,
                    item_label=f"project '{project.assignment.name}'",
                    item_name=project.assignment.name,
                    due_at=due,
                    open_at=project.open_at,
                    enrollment_id=enrollment_id,
                    user=user,
                )
            )
    return items


def _pdf_items(now: datetime, horizon: datetime) -> list[ActionableItem]:
    from apps.lms.models import Submission
    from apps.pdfassignments import extensions as pdf_extensions
    from apps.pdfassignments.models import (
        PdfAssignment,
        PdfAssignmentExtension,
        PdfAssignmentGradeRelease,
        PdfAssignmentGroupMember,
    )

    due_in_window = (
        Q(due_at__gt=now, due_at__lte=horizon)
        | Q(due_at__isnull=True, assignment__due_at__gt=now, assignment__due_at__lte=horizon)
        | Q(extensions__extended_due_at__gt=now, extensions__extended_due_at__lte=horizon)
    )
    pdfs = (
        PdfAssignment.objects.filter(state=PdfAssignment.State.PUBLISHED)
        .filter(due_in_window)
        .select_related("course", "assignment")
        .distinct()
    )
    items: list[ActionableItem] = []
    for pdf in pdfs:
        if PdfAssignmentGradeRelease.objects.filter(pdf_assignment=pdf).exists():
            continue  # submissions close at release; nothing left to act on
        open_at, _base_due = pdf.effective_window()
        learners = learner_users_by_enrollment(pdf.course_id)
        if not learners:
            continue
        enrollment_ids = list(learners)
        group_by_enrollment: dict[int, int] = {}
        if pdf.group_submissions:
            group_by_enrollment = dict(
                PdfAssignmentGroupMember.objects.filter(
                    pdf_assignment=pdf, enrollment_id__in=enrollment_ids
                ).values_list("enrollment_id", "group_id")
            )
        ext_by_enrollment: dict[int, PdfAssignmentExtension] = {}
        ext_by_group: dict[int, PdfAssignmentExtension] = {}
        for ext in PdfAssignmentExtension.objects.filter(pdf_assignment=pdf):
            if ext.enrollment_id is not None:
                ext_by_enrollment[ext.enrollment_id] = ext
            elif ext.group_id is not None:
                ext_by_group[ext.group_id] = ext
        individual_states = dict(
            Submission.objects.filter(
                assignment=pdf.assignment, enrollment_id__in=enrollment_ids
            ).values_list("enrollment_id", "state")
        )
        group_states = dict(
            Submission.objects.filter(
                assignment=pdf.assignment, submission_group__isnull=False
            ).values_list("submission_group_id", "state")
        )
        closed = (Submission.State.SUBMITTED, Submission.State.EXCLUDED)
        for enrollment_id, user in learners.items():
            group_id = group_by_enrollment.get(enrollment_id)
            if group_id is not None:
                if group_states.get(group_id) in closed:
                    continue
                extension = ext_by_group.get(group_id)
            else:
                if individual_states.get(enrollment_id) in closed:
                    continue
                extension = ext_by_enrollment.get(enrollment_id)
            due = pdf_extensions.effective_due_at(pdf, extension)
            if due is None or not now < due <= horizon:
                continue
            items.append(
                ActionableItem(
                    item_kind="pdf",
                    item_id=pdf.pk,
                    link_id=pdf.pk,
                    course_id=pdf.course_id,
                    course_name=pdf.course.name,
                    time_zone=pdf.course.lms_time_zone,
                    item_label=f"assignment '{pdf.assignment.name}'",
                    item_name=pdf.assignment.name,
                    due_at=due,
                    open_at=open_at,
                    enrollment_id=enrollment_id,
                    user=user,
                )
            )
    return items


def actionable_items(now: datetime, horizon: datetime) -> list[ActionableItem]:
    """All actionable upcoming deadlines across courses (UTC comparisons)."""
    return [
        *_quiz_items(now, horizon),
        *_project_items(now, horizon),
        *_pdf_items(now, horizon),
    ]


# --- deadline reminders -------------------------------------------------------


def _reminder_body(item: ActionableItem) -> str:
    due_text = format_instant(item.due_at, item.time_zone)
    action = {
        "quiz": "complete it",
        "project": "submit your work",
        "pdf": "upload your submission",
    }[item.item_kind]
    return (
        f"The {item.item_label} in {item.course_name} is due {due_text}.\n\n"
        f"You have not submitted it yet. Sign in to {action} before the "
        f"deadline:\n{_link(item.link_path)}\n\n"
        "This reminder does not include any grades. You can turn off "
        "deadline reminders in your account settings."
    )


def sweep_deadline_reminders() -> dict[str, int]:
    """Queue one reminder per (item, learner, deadline) entering the lead window.

    Runs from Celery beat well inside ``REMINDER_LEAD`` granularity, so
    every deadline is caught while 0 < due - now <= lead. The dedupe key
    embeds the exact effective deadline: a staff extension that moves the
    deadline produces a new key, so the learner is re-reminded against the
    new deadline exactly once.
    """
    now = timezone.now()
    horizon = now + REMINDER_LEAD
    counts = {"quiz": 0, "project": 0, "pdf_assignment": 0}
    key = {"quiz": "quiz", "project": "project", "pdf": "pdf_assignment"}
    for item in actionable_items(now, horizon):
        # Not-yet-open work is not actionable yet; the sweep re-scans and
        # catches it once it opens (still within the lead window in the
        # normal case, or not at all if the window never overlaps).
        if item.open_at is not None and item.open_at > now:
            continue
        if not services.user_allows(item.user, KIND_LEARNER_DEADLINE_REMINDER):
            continue
        queued = services.queue_outbox_email(
            kind=KIND_LEARNER_DEADLINE_REMINDER,
            dedupe_key=(
                f"deadline-reminder:{item.item_kind}:{item.item_id}:"
                f"{item.user.pk}:{item.due_at.isoformat()}"
            ),
            recipient_email=item.user.email,
            recipient_user=item.user,
            subject=f"Deadline approaching — {item.item_name} — {item.course_name}",
            body=_reminder_body(item),
            context={
                "item_kind": item.item_kind,
                "item_id": item.item_id,
                "enrollment_id": item.enrollment_id,
                "due_at": item.due_at.isoformat(),
            },
        )
        if queued:
            counts[key[item.item_kind]] += 1
    return counts


# --- digests ------------------------------------------------------------------


def digest_frequency_for(user: User) -> str:
    from apps.notifications.models import NotificationPreference

    preference = (
        NotificationPreference.objects.filter(user=user).only("learner_digest_frequency").first()
    )
    if preference is None:
        return "off"
    return str(preference.learner_digest_frequency)


def _digest_period(frequency: str, now: datetime) -> str:
    if frequency == "weekly":
        iso = now.isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    return now.date().isoformat()


def _digest_body(items: list[ActionableItem], frequency: str, now: datetime) -> str:
    lines = [
        "Here are your upcoming CornMark deadlines"
        + (" this week" if frequency == "weekly" else ""),
        "",
    ]
    by_course: dict[str, list[ActionableItem]] = {}
    for item in sorted(items, key=lambda i: (i.course_name, i.due_at)):
        by_course.setdefault(item.course_name, []).append(item)
    for course_name, course_items in by_course.items():
        lines.append(f"{course_name}:")
        for item in course_items:
            due_text = format_instant(item.due_at, item.time_zone)
            line = f"  - {item.item_name} — due {due_text}"
            if item.open_at is not None and item.open_at > now:
                line += f" (opens {format_instant(item.open_at, item.time_zone)})"
            lines.append(line)
            lines.append(f"    {_link(item.link_path)}")
        lines.append("")
    lines.append(
        "You have not submitted these items yet. Sign in to CornMark to act "
        "on them. This digest does not include any grades. You can change or "
        "turn off digest emails in your account settings."
    )
    return "\n".join(lines)


def send_due_digests() -> dict[str, int]:
    """Queue daily/weekly digest emails for opted-in learners.

    Runs hourly from Celery beat. Digests go out at the first run at or
    after ``DIGEST_SEND_HOUR_UTC`` (UTC) — weekly digests only on Monday —
    so a worker paused through the send hour still delivers the same day.
    The per-period dedupe key makes repeated hourly scans and redeliveries
    safe. Learners with nothing actionable get no email.
    """
    now = timezone.now()
    counts = {"daily": 0, "weekly": 0}
    if now.hour < DIGEST_SEND_HOUR_UTC:
        return counts
    frequencies = ["daily"]
    if now.weekday() == DIGEST_WEEKLY_WEEKDAY:
        frequencies.append("weekly")
    from apps.notifications.models import NotificationPreference

    preferences = NotificationPreference.objects.filter(
        learner_digest_frequency__in=frequencies
    ).select_related("user")
    horizon = now + DIGEST_HORIZON
    items = actionable_items(now, horizon)
    # Group actionable items per user; a user appears once per enrollment
    # but the digest is per login.
    items_by_user: dict[int, list[ActionableItem]] = {}
    users: dict[int, User] = {}
    for item in items:
        items_by_user.setdefault(item.user.pk, []).append(item)
        users[item.user.pk] = item.user
    for preference in preferences:
        user = preference.user
        if not user.is_active:
            continue
        frequency = str(preference.learner_digest_frequency)
        user_items = items_by_user.get(user.pk, [])
        if not user_items:
            continue
        period = _digest_period(frequency, now)
        queued = services.queue_outbox_email(
            kind=KIND_LEARNER_DIGEST,
            dedupe_key=f"digest:{frequency}:{user.pk}:{period}",
            recipient_email=user.email,
            recipient_user=user,
            subject=(
                f"Your {'weekly' if frequency == 'weekly' else 'daily'} CornMark deadlines digest"
            ),
            body=_digest_body(user_items, frequency, now),
            context={"frequency": frequency, "period": period},
        )
        if queued:
            counts[frequency] += 1
    return counts


# --- worker-side eligibility re-checks ----------------------------------------


def _user_still_enrolled(user: User, enrollment_id: int) -> bool:
    from apps.lms.models import Enrollment

    return CourseJoinRequest.objects.filter(
        enrollment_id=enrollment_id,
        enrollment__state=Enrollment.State.ACTIVE,
        status=CourseJoinRequest.Status.APPROVED,
        registration__user=user,
        registration__user__is_active=True,
    ).exists()


def _effective_due_now(item_kind: str, item_id: int, enrollment_id: int) -> datetime | None:
    """Re-resolve one learner's effective deadline from current rows."""
    if item_kind == "quiz":
        from apps.quizzes import extensions as quiz_extensions
        from apps.quizzes.models import Quiz

        quiz = Quiz.objects.filter(pk=item_id).select_related("assignment").first()
        if quiz is None:
            return None
        return cast("datetime | None", quiz_extensions.effective_due_at(quiz, enrollment_id))
    if item_kind == "project":
        from apps.projects import extensions as project_extensions
        from apps.projects import groups as project_groups
        from apps.projects.models import CodeProject

        project = CodeProject.objects.filter(pk=item_id).first()
        if project is None:
            return None
        from apps.lms.models import Enrollment

        enrollment = Enrollment.objects.filter(pk=enrollment_id).first()
        if enrollment is None:
            return None
        group = project_groups.group_for(project, enrollment)
        return cast(
            "datetime | None",
            project_extensions.effective_due_at(
                project, project_extensions.extension_for_scope(project, enrollment, group)
            ),
        )
    from apps.lms.models import Enrollment
    from apps.pdfassignments import extensions as pdf_extensions
    from apps.pdfassignments.models import PdfAssignment

    pdf = PdfAssignment.objects.filter(pk=item_id).select_related("assignment").first()
    if pdf is None:
        return None
    enrollment = Enrollment.objects.filter(pk=enrollment_id).first()
    if enrollment is None:
        return None
    return cast(
        "datetime | None",
        pdf_extensions.effective_due_at(pdf, pdf_extensions.extension_for_learner(pdf, enrollment)),
    )


def _submission_still_open(item_kind: str, item_id: int, enrollment_id: int) -> bool:
    """False when the learner's scope already submitted or grading was released.

    Delivery can lag queueing (worker downtime/backlog); a learner who
    submits in between, or staff releasing grades, must suppress the stale
    "you have not submitted yet" reminder copy.
    """
    if item_kind == "quiz":
        from apps.quizzes.models import Quiz, QuizAttempt, QuizRelease

        quiz = Quiz.objects.filter(pk=item_id).first()
        if quiz is None or QuizRelease.objects.filter(quiz=quiz).exists():
            return False
        return not QuizAttempt.objects.filter(
            quiz=quiz, enrollment_id=enrollment_id, state=QuizAttempt.State.SUBMITTED
        ).exists()
    if item_kind == "project":
        from apps.projects import groups as project_groups
        from apps.projects.models import CodeAttempt, CodeProject, ProjectRelease

        project = CodeProject.objects.filter(pk=item_id).first()
        if project is None or ProjectRelease.objects.filter(project=project).exists():
            return False
        from apps.lms.models import Enrollment

        enrollment = Enrollment.objects.filter(pk=enrollment_id).first()
        if enrollment is None:
            return False
        group = project_groups.group_for(project, enrollment)
        if group is not None:
            return not CodeAttempt.objects.filter(project=project, group=group).exists()
        return not CodeAttempt.objects.filter(
            project=project, enrollment_id=enrollment_id, group__isnull=True
        ).exists()
    from apps.lms.models import Enrollment, Submission
    from apps.pdfassignments.models import (
        PdfAssignment,
        PdfAssignmentGradeRelease,
        PdfAssignmentGroupMember,
    )

    pdf = PdfAssignment.objects.filter(pk=item_id).first()
    if pdf is None or PdfAssignmentGradeRelease.objects.filter(pdf_assignment=pdf).exists():
        return False
    enrollment = Enrollment.objects.filter(pk=enrollment_id).first()
    if enrollment is None:
        return False
    closed = (Submission.State.SUBMITTED, Submission.State.EXCLUDED)
    if pdf.group_submissions:
        group_id = (
            PdfAssignmentGroupMember.objects.filter(pdf_assignment=pdf, enrollment_id=enrollment_id)
            .values_list("group_id", flat=True)
            .first()
        )
        if group_id is not None:
            return not Submission.objects.filter(
                assignment=pdf.assignment, submission_group_id=group_id, state__in=closed
            ).exists()
    return not Submission.objects.filter(
        assignment=pdf.assignment, enrollment_id=enrollment_id, state__in=closed
    ).exists()


def recheck_deadline_reminder(message: NotificationOutbox) -> bool:
    """Re-verify a queued reminder immediately before delivery.

    Drops the intent when the learner's enrollment ended, the preference
    was turned off, the deadline passed, the deadline moved (a moved
    deadline re-queues fresh under its own dedupe key, so sending the
    stale copy would misstate the deadline), or the work is no longer
    actionable because the learner's scope submitted or grades were
    released while delivery was delayed.
    """
    context = message.context or {}
    user = message.recipient_user
    enrollment_id = context.get("enrollment_id")
    due_text = context.get("due_at")
    if user is None or not user.is_active or enrollment_id is None or not due_text:
        return False
    if not services.user_allows(user, KIND_LEARNER_DEADLINE_REMINDER):
        return False
    if not _user_still_enrolled(user, int(enrollment_id)):
        return False
    try:
        queued_due = datetime.fromisoformat(str(due_text))
    except ValueError:
        return False
    now = timezone.now()
    if queued_due <= now:
        return False
    item_kind = str(context.get("item_kind"))
    item_id = int(context.get("item_id") or 0)
    current_due = _effective_due_now(item_kind, item_id, int(enrollment_id))
    if current_due is None or current_due != queued_due:
        return False
    return _submission_still_open(item_kind, item_id, int(enrollment_id))


def recheck_digest(message: NotificationOutbox) -> bool:
    """Re-verify a queued digest: preference unchanged and still enrolled."""
    context = message.context or {}
    user = message.recipient_user
    frequency = context.get("frequency")
    if user is None or not user.is_active or frequency not in ("daily", "weekly"):
        return False
    if digest_frequency_for(user) != frequency:
        return False
    from apps.lms.models import Enrollment

    return CourseJoinRequest.objects.filter(
        status=CourseJoinRequest.Status.APPROVED,
        enrollment__state=Enrollment.State.ACTIVE,
        registration__user=user,
    ).exists()
