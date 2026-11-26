"""Force re-run a code-project attempt through the runner.

``submissions.retry_attempt`` only accepts refunded failures
(``infrastructure``/``dependency_resolution``) via the staff endpoint;
this command wraps it for operators who need to re-execute any terminal
attempt — e.g. one that completed while the sandbox/env image was
broken. The attempt is normalized to a refunded ``infrastructure``
failure and re-dispatched through the normal ``projects.attempt_run``
path: the SAME attempt row, its stored archive, and its pinned
version; ``TestRun`` rows are overwritten via ``update_or_create``.
``pending`` attempts are already running and rejected.

Attempts are addressed the way the instructor UI shows them — the ids
in the attempt page URL::

    /courses/<course_id>/code-projects/<project_id>/submissions/<attempt_id>

so::

    manage.py rerun_attempt 4 1 9

re-runs the attempt whose page is
``/courses/4/code-projects/1/submissions/9``. The attempt must belong
to that course+project or the command refuses.

``consumes_attempt`` keeps its pre-command value by default — a forced
re-run neither refunds nor re-charges the learner's attempt. Pass
``--refund`` to clear it so the re-run never counts toward the
limit/cooldown in any state (staff-retry semantics).
"""

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from apps.projects import submissions
from apps.projects.models import CodeAttempt
from config.exceptions import ConflictError


class Command(BaseCommand):
    help = "Force re-run a code-project attempt (any terminal state) via the runner."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("course_id", type=int, help="Course id (URL segment).")
        parser.add_argument("project_id", type=int, help="Code project id (URL segment).")
        parser.add_argument(
            "attempt_id",
            type=int,
            help="Attempt id — the last segment of the instructor attempt-page URL.",
        )
        parser.add_argument(
            "--refund",
            action="store_true",
            help="Clear consumes_attempt so the re-run never counts toward the attempt limit.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        attempt = (
            CodeAttempt.objects.select_related(
                "project__course", "enrollment__student", "submitted_by"
            )
            .filter(pk=options["attempt_id"])
            .first()
        )
        if attempt is None:
            raise CommandError(f"No code attempt with id {options['attempt_id']}.")
        if (
            attempt.project_id != options["project_id"]
            or attempt.project.course_id != options["course_id"]
        ):
            raise CommandError(
                f"Attempt {attempt.pk} belongs to project {attempt.project_id} "
                f"(course {attempt.project.course_id}), not "
                f"{options['course_id']}/{options['project_id']}."
            )

        if attempt.state == CodeAttempt.State.PENDING:
            raise CommandError(f"Attempt {attempt.pk} is pending — already running.")
        if not attempt.archive_object_key:
            raise CommandError(
                f"Attempt {attempt.pk} has no stored archive to re-run "
                f"(state={attempt.state}, failure_kind={attempt.failure_kind})."
            )

        prior_state = attempt.state
        prior_kind = attempt.failure_kind
        prior_consumes = attempt.consumes_attempt
        already_refundable = (
            prior_state == CodeAttempt.State.FAILED
            and prior_kind in submissions.REFUNDED_FAILURE_KINDS
        )
        if not already_refundable:
            CodeAttempt.objects.filter(pk=attempt.pk).update(
                state=CodeAttempt.State.FAILED,
                failure_kind=CodeAttempt.FailureKind.INFRASTRUCTURE,
                failure_detail="force re-run via `manage.py rerun_attempt`",
            )
        try:
            submissions.retry_attempt(attempt=attempt)
        except ConflictError as exc:
            raise CommandError(str(exc)) from exc

        desired_consumes = prior_consumes and not options["refund"]
        CodeAttempt.objects.filter(pk=attempt.pk).update(consumes_attempt=desired_consumes)
        prior = f"{prior_state}/{prior_kind}" if prior_kind else str(prior_state)
        self.stdout.write(
            self.style.SUCCESS(
                f"Attempt {attempt.pk} (attempt {attempt.attempt_number}, "
                f"{attempt.enrollment.student.name}) re-queued (was {prior}); "
                f"consumes_attempt={desired_consumes}."
            )
        )
