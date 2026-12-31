"""Real RabbitMQ/Celery broker + worker integration tests (P02-07).

These tests exercise the *actual* dispatch pipeline — post-commit
publish, durable Job/JobItem state in PostgreSQL, at-least-once
delivery, sweeper recovery, worker/broker restart — plus the LMS job
kinds against the deterministic fake provider. They spawn a real
``celery worker`` subprocess bound to the pytest test database; the
in-test ``CELERY_TASK_ALWAYS_EAGER`` setting is disabled so ``.delay()``
truly traverses RabbitMQ. Workers use a one-concurrency threads pool:
the solo pool blocks the consumer event loop for the whole task, which
would artificially delay even early broker acknowledgements.

Skipped automatically when the configured broker is unreachable.
``CORNMARK_BROKER_CONTAINER`` names a docker container to restart for
the broker-outage scenario (optional).
"""

import json
import os
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import timedelta
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import pytest
from django.conf import settings
from django.db import connections, transaction
from django.utils import timezone

from apps.accounts import services as account_services
from apps.accounts.models import PasswordResetRequest, User
from apps.accounts.tasks import send_password_reset as password_reset_task
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course, CourseMember
from apps.exams import matching as exam_matching
from apps.exams import services as exam_services
from apps.exams.models import ExamPacket, PacketStatus
from apps.grouping import services as grouping_services
from apps.grouping.models import AnswerRecognition, AnswerStatus, RunStatus
from apps.jobs import services
from apps.jobs.models import Job, JobItem
from apps.jobs.tasks import TERMINAL_ITEM_STATUSES, run_job, sweep_dispatch
from apps.lms import fixtures
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionFile,
    SubmissionVersion,
)
from apps.lms.pdf_fixtures import PdfPage, build_pdf
from apps.projects import envbuild
from apps.projects import services as project_services
from apps.projects import submissions as project_submissions
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ProjectTest,
    ProjectVersion,
    TestRun,
)
from apps.storage import default_store

BACKEND_ROOT = Path(__file__).resolve().parents[3]
pytestmark = [pytest.mark.django_db(transaction=True)]


def _broker_address() -> tuple[str, int]:
    parts = urlparse(settings.CELERY_BROKER_URL)
    return parts.hostname or "localhost", parts.port or (5671 if parts.scheme == "amqps" else 5672)


def _broker_reachable(timeout: float = 2.0) -> bool:
    host, port = _broker_address()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


BROKER_UP = _broker_reachable()
pytestmark.append(
    pytest.mark.skipif(not BROKER_UP, reason="configured Celery broker is unreachable")
)


# --- worker subprocess --------------------------------------------------------


class _Worker:
    """A real ``celery worker`` process the tests can kill and restart."""

    def __init__(self, env: dict[str, str], log_path: Path) -> None:
        self._env = env
        self._log_path = log_path
        self._log = log_path.open("ab")
        self.proc: subprocess.Popen[bytes] | None = None
        self._log_offset = 0
        self._queues = "sync,celery"
        self._nodename: str | None = None

    def start(self, queues: str = "sync,celery", nodename: str | None = None) -> None:
        self._queues = queues
        self._nodename = nodename
        celery = Path(sys.executable).with_name("celery")
        if celery.exists():
            cmd = [str(celery)]
        elif shutil.which("celery"):
            cmd = [shutil.which("celery") or "celery"]
        else:
            cmd = [sys.executable, "-m", "celery"]
        # Only scan bytes written by *this* process for the ready line —
        # restarts append to the same log.
        self._log_offset = self._log_path.stat().st_size
        self.proc = subprocess.Popen(
            [
                *cmd,
                "-A",
                "config",
                "worker",
                "--pool=threads",
                "--concurrency=1",
                "--loglevel=INFO",
                "-Q",
                self._queues,
                *(["-n", nodename] if nodename else []),
            ],
            cwd=BACKEND_ROOT,
            env=self._env,
            stdout=self._log,
            stderr=subprocess.STDOUT,
        )
        self._wait_ready()

    def _wait_ready(self, timeout: float = 90.0) -> None:
        assert self.proc is not None
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(
                    f"celery worker exited early (rc={self.proc.returncode}); see {self._log_path}"
                )
            try:
                data = self._log_path.read_bytes()
                if b"ready." in data[self._log_offset :]:
                    return
            except OSError:
                pass
            time.sleep(0.5)
        raise RuntimeError(f"celery worker did not become ready; see {self._log_path}")

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def kill(self) -> None:
        assert self.proc is not None
        self.proc.kill()
        self.proc.wait(timeout=10)

    def restart(self) -> None:
        self.start(self._queues, self._nodename)

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=10)
        self._log.close()


class _SmtpSink:
    """Tiny SMTP sink used by the real worker subprocess.

    It implements just enough of RFC 5321 for Django's SMTP backend. The
    message counter increments only after the sink sends final DATA
    acceptance, and the configurable acceptance delay gives tests a
    deterministic window in which to kill the worker mid-delivery.
    """

    def __init__(self) -> None:
        self.delay_seconds = 0.0
        self.accept_deliveries = threading.Event()
        self.accept_deliveries.set()
        self.port = 0
        self._messages = 0
        self._active = 0
        self._lock = threading.Lock()
        self._server: socketserver.ThreadingTCPServer | None = None
        self._thread: threading.Thread | None = None
        outer = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                self.wfile.write(b"220 cornmark-test-smtp\r\n")
                in_data = False
                while True:
                    try:
                        line = self.rfile.readline()
                    except OSError:
                        return
                    if not line:
                        return
                    if in_data:
                        if line in (b".\r\n", b".\n"):
                            in_data = False
                            delay = outer.delay_seconds
                            if delay:
                                with outer._lock:
                                    outer._active += 1
                                try:
                                    time.sleep(delay)
                                    # Worker-kill tests use this gate to hold
                                    # acceptance deterministically. Polling
                                    # the active-delivery counter can otherwise
                                    # race the end of the delay under load and
                                    # count the doomed first delivery.
                                    outer.accept_deliveries.wait(timeout=30)
                                finally:
                                    with outer._lock:
                                        outer._active -= 1
                            try:
                                self.wfile.write(b"250 OK\r\n")
                            except OSError:
                                return
                            with outer._lock:
                                outer._messages += 1
                        continue
                    command = line.upper()
                    if command.startswith((b"EHLO", b"HELO")):
                        self.wfile.write(b"250-cornmark-test-smtp\r\n250 8BITMIME\r\n")
                    elif command.startswith((b"MAIL FROM:", b"RCPT TO:", b"RSET", b"NOOP")):
                        self.wfile.write(b"250 OK\r\n")
                    elif command.startswith(b"DATA"):
                        self.wfile.write(b"354 End data with <CR><LF>.<CR><LF>\r\n")
                        in_data = True
                    elif command.startswith(b"QUIT"):
                        self.wfile.write(b"221 Bye\r\n")
                        return
                    else:
                        self.wfile.write(b"502 Command not implemented\r\n")

        self._handler_class: type[socketserver.StreamRequestHandler] = Handler

    def start(self) -> None:
        assert self._server is None
        self._server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), self._handler_class)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self.port = int(self._server.server_address[1])

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()

    @property
    def messages(self) -> int:
        with self._lock:
            return self._messages

    @property
    def active_deliveries(self) -> int:
        with self._lock:
            return self._active

    def clear(self) -> None:
        with self._lock:
            self._messages = 0


class _Broker:
    """Shared fixture state: worker process plus fault/log/root paths."""

    def __init__(
        self,
        worker: _Worker,
        faults: Path,
        calls_log: Path,
        private_root: Path,
        env: dict[str, str],
        smtp_sink: _SmtpSink,
    ) -> None:
        self.worker = worker
        self.faults = faults
        self.calls_log = calls_log
        self.private_root = private_root
        self.env = env
        self.smtp_sink = smtp_sink

    def write_faults(self, payload: dict[str, Any]) -> None:
        self.faults.write_text(json.dumps(payload), encoding="utf-8")

    def clear_faults(self) -> None:
        self.write_faults({})

    def calls(self) -> str:
        return self.calls_log.read_text() if self.calls_log.exists() else ""


def _test_db_url() -> str:
    db = connections["default"].settings_dict
    assert db["ENGINE"].endswith("postgresql"), "broker tests require PostgreSQL"
    return "postgres://{}:{}@{}:{}/{}".format(
        quote(str(db["USER"]), safe=""),
        quote(str(db["PASSWORD"]), safe=""),
        db["HOST"] or "localhost",
        db["PORT"] or 5432,
        db["NAME"],
    )


@pytest.fixture(scope="module")
def broker(tmp_path_factory: pytest.TempPathFactory, django_db_setup: None) -> Any:
    # django_db_setup must run first: the worker's DATABASE_URL is built
    # from the *test* database name, which only exists after setup.
    root = tmp_path_factory.mktemp("broker-integration")
    faults = root / "faults.json"
    faults.write_text("{}", encoding="utf-8")
    calls_log = root / "calls.log"
    private_root = root / "private-files"
    smtp_sink = _SmtpSink()
    smtp_sink.start()
    env = dict(os.environ)
    env.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings",
            "DJANGO_DEBUG": "1",
            "DJANGO_SECRET_KEY": "broker-integration-only",
            # pytest-env forces eager for in-process tests; the worker and
            # any test-side publish must traverse the real broker instead.
            "CELERY_TASK_ALWAYS_EAGER": "0",
            "DATABASE_URL": _test_db_url(),
            "CELERY_BROKER_URL": settings.CELERY_BROKER_URL,
            "PYTHONPATH": str(BACKEND_ROOT),
            "CORNMARK_FAKE_LMS_FAULTS": str(faults),
            "DJANGO_PRIVATE_FILE_ROOT": str(private_root),
            "DJANGO_EMAIL_BACKEND": "django.core.mail.backends.smtp.EmailBackend",
            "DJANGO_EMAIL_HOST": "127.0.0.1",
            "DJANGO_EMAIL_PORT": str(smtp_sink.port),
        }
    )
    worker = _Worker(env, root / "worker.log")
    # The pytest process itself must publish through the real broker too:
    # pytest-env sets CELERY_TASK_ALWAYS_EAGER=1, which would make every
    # test-side .delay() execute in-process. Disabled for this module and
    # restored afterwards so other suites keep eager execution.
    from config.celery import app as celery_app

    celery_app.conf.task_always_eager = False
    worker.start()
    broker_state = _Broker(worker, faults, calls_log, private_root, env, smtp_sink)
    try:
        yield broker_state
    finally:
        worker.stop()
        smtp_sink.stop()
        celery_app.conf.task_always_eager = True


@pytest.fixture(autouse=True)
def _clean_faults(broker: _Broker) -> None:
    """Reset the shared fault file and call log before every test."""
    broker.clear_faults()
    if broker.calls_log.exists():
        broker.calls_log.unlink()


# --- helpers ------------------------------------------------------------------


def _wait_for(
    predicate: Callable[[], bool], *, timeout: float = 60.0, interval: float = 0.3
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(interval)
    raise AssertionError("timed out waiting for condition")


def _password_reset_task_events(broker: _Broker) -> int:
    log_path = broker.faults.parent / "worker.log"
    try:
        return log_path.read_text(errors="ignore").count("accounts.send_password_reset[")
    except OSError:
        return 0


def _received_task_events(broker: _Broker, task_name: str) -> int:
    """Count consumer receipt log lines, excluding task success lines."""
    log_path = broker.faults.parent / "worker.log"
    try:
        lines = log_path.read_text(errors="ignore").splitlines()
    except OSError:
        return 0
    marker = f"Task {task_name}["
    return sum(1 for line in lines if marker in line and line.endswith(" received"))


def _wait_job(job_id: int, *, timeout: float = 90.0) -> Job:
    def done() -> bool:
        return Job.objects.filter(pk=job_id, status__in=Job.TERMINAL_STATUSES).exists()

    _wait_for(done, timeout=timeout)
    return Job.objects.get(pk=job_id)


def _course(name: str = "Broker Test") -> Course:
    return Course.objects.create(name=name)


def _connection() -> LmsConnection:
    owner = User.objects.create_user(
        email=f"owner-{uuid.uuid4().hex[:8]}@example.com", password="pw"
    )
    return LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://fake.example.com",
        status=LmsConnection.Status.ACTIVE,
    )


def _linked_course(connection: LmsConnection) -> Course:
    return Course.objects.create(
        name="Bio 101",
        lms_connection=connection,
        external_course_id=fixtures.COURSE_ID,
    )


def _assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id=fixtures.ASSIGNMENT_ID,
        name="Exam 1",
        points_possible=Decimal("10"),
    )


def _pending_file(
    assignment: Assignment, provider_file_id: str, *, position: int = 0
) -> SubmissionFile:
    connection = assignment.course.lms_connection
    assert connection is not None
    student = Student.objects.create(
        connection=connection,
        provider_user_id=f"u-{provider_file_id}-{position}",
        name="Student",
    )
    enrollment = Enrollment.objects.create(course=assignment.course, student=student)
    submission = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    version = SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        provider_submission_id=f"ps-{provider_file_id}-{position}",
    )
    return SubmissionFile.objects.create(
        version=version,
        position=position,
        provider_file_id=provider_file_id,
        filename=f"{provider_file_id}.pdf",
        content_type="application/pdf",
        size_bytes=1,
        status=SubmissionFile.Status.PENDING,
    )


def _seed_roster_enrollments(course: Course, connection: LmsConnection) -> None:
    """Enroll every fixture student that has provider submissions so the
    submission import maps them instead of skipping unknown users."""
    user_ids = {s.user_id for s in fixtures.SUBMISSIONS if s.course_id == fixtures.COURSE_ID}
    for provider_user_id in user_ids:
        student = Student.objects.create(
            connection=connection, provider_user_id=provider_user_id, name="Student"
        )
        Enrollment.objects.create(course=course, student=student)


# --- broker/worker lifecycle ---------------------------------------------------


class TestBrokerLifecycle:
    def test_password_reset_delivery_traverses_real_broker(self, broker: _Broker) -> None:
        """A reset request publishes post-commit and reaches a real worker.

        The task message carries only the PasswordResetRequest ID; the worker
        resolves current account state and marks the durable intent processed.
        Console mail is the debug backend, so successful processing does not
        require an external SMTP server.
        """
        user = User.objects.create_user(
            email=f"reset-{uuid.uuid4().hex[:8]}@example.com", password="old-pass"
        )
        account_services.queue_password_reset(email=user.email, app_origin="http://testserver")
        reset_request = PasswordResetRequest.objects.get(user=user)

        _wait_for(
            lambda: PasswordResetRequest.objects.filter(
                pk=reset_request.pk,
                processed_at__isnull=False,
                dispatch_pending=False,
            ).exists()
        )

    def test_password_reset_unknown_email_still_processes_intent(self, broker: _Broker) -> None:
        """Unknown addresses create identical dispatch work without storing email."""
        email = f"missing-{uuid.uuid4().hex[:8]}@example.com"
        account_services.queue_password_reset(email=email, app_origin="http://testserver")
        reset_request = PasswordResetRequest.objects.get(user__isnull=True)

        _wait_for(
            lambda: PasswordResetRequest.objects.filter(
                pk=reset_request.pk,
                processed_at__isnull=False,
                dispatch_pending=False,
            ).exists()
        )

    def test_password_reset_duplicate_delivery_sends_one_email(self, broker: _Broker) -> None:
        """An explicit duplicate broker message races the automatic dispatch;
        both tasks execute/ACK but the task-fenced database claim admits one
        SMTP delivery."""
        broker.smtp_sink.clear()
        baseline = _password_reset_task_events(broker)
        user = User.objects.create_user(
            email=f"reset-dupe-{uuid.uuid4().hex[:8]}@example.com", password="old-pass"
        )
        account_services.queue_password_reset(email=user.email, app_origin="http://testserver")
        reset_request = PasswordResetRequest.objects.get(user=user)
        password_reset_task.delay(reset_request.pk)  # explicit duplicate delivery

        _wait_for(
            lambda: PasswordResetRequest.objects.filter(
                pk=reset_request.pk,
                processed_at__isnull=False,
                dispatch_pending=False,
            ).exists()
        )
        # Each delivery logs received+succeeded (the loser is a guarded no-op);
        # waiting for both proves the duplicate was actually consumed.
        _wait_for(lambda: _password_reset_task_events(broker) >= baseline + 4, timeout=30)
        assert broker.smtp_sink.messages == 1

    def test_password_reset_worker_kill_redelivers_same_task(self, broker: _Broker) -> None:
        """Kill the worker after SMTP DATA but before acceptance/ACK. RabbitMQ
        redelivers the same Celery task ID on restart, and that same delivery
        reclaims the dead worker's fresh lease instead of being ACKed as a
        no-op; no sweeper is invoked."""
        broker.smtp_sink.clear()
        broker.smtp_sink.delay_seconds = 8.0
        broker.smtp_sink.accept_deliveries.clear()
        user = User.objects.create_user(
            email=f"reset-loss-{uuid.uuid4().hex[:8]}@example.com", password="old-pass"
        )
        restarted = False
        try:
            account_services.queue_password_reset(email=user.email, app_origin="http://testserver")
            reset_request = PasswordResetRequest.objects.get(user=user)
            _wait_for(lambda: broker.smtp_sink.active_deliveries == 1, timeout=30)
            broker.worker.kill()
            broker.smtp_sink.delay_seconds = 0.0
            broker.smtp_sink.accept_deliveries.set()
            broker.worker.restart()
            restarted = True

            _wait_for(
                lambda: PasswordResetRequest.objects.filter(
                    pk=reset_request.pk,
                    processed_at__isnull=False,
                    dispatch_pending=False,
                ).exists(),
                timeout=90,
            )
            _wait_for(lambda: broker.smtp_sink.messages == 1, timeout=30)
        finally:
            broker.smtp_sink.delay_seconds = 0.0
            broker.smtp_sink.accept_deliveries.set()
            if not restarted and not broker.worker.alive():
                broker.worker.restart()

    def test_post_commit_dispatch_runs_job_to_success(self, broker: _Broker) -> None:
        """A committed job row is visible to the worker and completes."""
        course = _course()
        job, created = services.create_job(kind="jobs.selftest", actor=None, course=course)
        assert created
        done = _wait_job(job.pk)
        assert done.status == Job.Status.SUCCEEDED
        assert done.dispatch_pending is False
        item = JobItem.objects.get(job=done)
        assert item.status == JobItem.Status.SUCCEEDED

    def test_rolled_back_creation_never_dispatches(self, broker: _Broker) -> None:
        """A job created inside a rolled-back transaction leaves no row and
        therefore nothing for the broker to execute."""
        try:
            with transaction.atomic():
                services.create_job(kind="jobs.selftest", actor=None, course=_course())
                raise RuntimeError("rollback")
        except RuntimeError:
            pass
        assert not Job.objects.filter(kind="jobs.selftest").exists()
        # Give any stray publish a moment, then confirm nothing executed:
        # the sweeper finds no pending dispatch to recover.
        time.sleep(2)
        assert sweep_dispatch() == 0

    def test_sweeper_recovers_missed_publication(self, broker: _Broker) -> None:
        """dispatch_pending past the grace period is republished by the
        sweeper — the missed-publication recovery path."""
        course = _course()
        job = Job.objects.create(
            course=course,
            kind="jobs.selftest",
            dedup_key=f"jobs.selftest:course:{course.pk}",
            dispatch_pending=True,
        )
        JobItem.objects.create(job=job, key="main", position=0)
        Job.objects.filter(pk=job.pk).update(created_at=timezone.now() - timedelta(seconds=120))
        assert sweep_dispatch() == 1
        done = _wait_job(job.pk)
        assert done.status == Job.Status.SUCCEEDED

    def test_duplicate_delivery_runs_handler_once(self, broker: _Broker) -> None:
        """A second delivery of the same job message is guarded: the item
        is claimed once and the duplicate delivery is a no-op."""
        course = _course()
        job, _ = services.create_job(kind="jobs.selftest", actor=None, course=course)
        run_job.delay(job.pk)  # explicit duplicate alongside the auto publish
        done = _wait_job(job.pk)
        assert done.status == Job.Status.SUCCEEDED
        item = JobItem.objects.get(job=done)
        assert item.attempts == 1

    @pytest.mark.skipif(
        not os.environ.get("CORNMARK_BROKER_CONTAINER"),
        reason="CORNMARK_BROKER_CONTAINER not set",
    )
    def test_broker_restart_recovers_queued_dispatch(self, broker: _Broker) -> None:
        """A job created while the broker is down keeps dispatch_pending;
        after the broker returns, the sweeper delivers it."""
        container = os.environ["CORNMARK_BROKER_CONTAINER"]
        subprocess.run(["docker", "stop", container], check=True, timeout=120)
        try:
            assert not _broker_reachable(timeout=5)
            course = _course()
            job, _ = services.create_job(kind="jobs.selftest", actor=None, course=course)
            job.refresh_from_db()
            assert job.dispatch_pending is True
            assert job.status == Job.Status.PENDING
        finally:
            subprocess.run(["docker", "start", container], check=True, timeout=120)
        _wait_for(lambda: _broker_reachable(timeout=5), timeout=90)
        Job.objects.filter(pk=job.pk).update(created_at=timezone.now() - timedelta(seconds=120))
        # TCP reachability precedes AMQP readiness; failed publishes keep
        # dispatch_pending, so retry the sweep until it lands.
        _wait_for(lambda: sweep_dispatch() >= 1, timeout=90)
        done = _wait_job(job.pk, timeout=120)
        assert done.status == Job.Status.SUCCEEDED


class TestWorkerRecovery:
    def test_queued_follower_trigger_is_acknowledged_before_pool_acceptance(
        self, broker: _Broker, settings: Any
    ) -> None:
        """A trigger reserved behind an occupied one-concurrency worker is
        acknowledged in the consumer path, before pool acceptance.

        This is the ADR 0148 regression test for the production failure:
        if only ``acks_late=False`` were used, the follower would remain
        unacknowledged while queued in Celery and RabbitMQ would requeue
        it when the worker died. Here the receipt count must not increase
        after restart until the sweeper deliberately republishes durable
        work.
        """
        settings.PRIVATE_FILE_ROOT = broker.private_root
        connection = _connection()
        course = _linked_course(connection)
        assignment = _assignment(course)
        _pending_file(assignment, "file-queued-follower")
        baseline = _received_task_events(broker, "jobs.run_job")
        broker.write_faults({"delay_seconds": 12.0, "log": str(broker.calls_log)})
        killed = False
        try:
            blocking_job, _ = services.create_job(kind="lms.file_import", actor=None, course=course)
            _wait_for(lambda: "get_file" in broker.calls(), timeout=60)

            follower_job, _ = services.create_job(
                kind="jobs.selftest", actor=None, course=_course("Queued follower")
            )
            # Prefetch 1 lets the consumer reserve exactly one follower
            # while the first job occupies the single pool thread.
            _wait_for(
                lambda: _received_task_events(broker, "jobs.run_job") >= baseline + 2,
                timeout=30,
            )
            assert Job.objects.get(pk=follower_job.pk).status == Job.Status.PENDING

            broker.worker.kill()
            killed = True
            broker.clear_faults()
            old = timezone.now() - timedelta(minutes=20)
            JobItem.objects.filter(job=blocking_job).update(claimed_at=old, updated_at=old)
            Job.objects.filter(pk=follower_job.pk).update(
                created_at=timezone.now() - timedelta(seconds=120)
            )

            broker.worker.restart()
            killed = False
            # Broker redelivery, if the follower had remained unacked,
            # happens immediately when the replacement consumer starts.
            # Give it a brief opportunity to appear; the correct count is
            # still just the two original receipts.
            time.sleep(2)
            assert _received_task_events(broker, "jobs.run_job") == baseline + 2

            assert sweep_dispatch() >= 1
            blocking_done = _wait_job(blocking_job.pk, timeout=180)
            follower_done = _wait_job(follower_job.pk, timeout=180)
            assert blocking_done.status == Job.Status.SUCCEEDED
            assert follower_done.status == Job.Status.SUCCEEDED
            assert blocking_done.completed_items == blocking_done.total_items
            assert follower_done.completed_items == follower_done.total_items
            assert sweep_dispatch() == 0
        finally:
            broker.clear_faults()
            if killed and not broker.worker.alive():
                broker.worker.restart()

    def test_worker_kill_mid_download_recovers_and_completes(
        self, broker: _Broker, settings: Any
    ) -> None:
        """SIGKILL the worker mid-download: the already-acknowledged
        trigger does not broker-redeliver, the sweeper republishes the
        stalled job, and the idempotent re-run completes exactly once."""
        settings.PRIVATE_FILE_ROOT = broker.private_root
        connection = _connection()
        course = _linked_course(connection)
        assignment = _assignment(course)
        pending = _pending_file(assignment, "file-work-a")
        broker.write_faults({"delay_seconds": 10.0, "log": str(broker.calls_log)})
        job, _ = services.create_job(kind="lms.file_import", actor=None, course=course)
        # Wait until the worker is inside a provider call, then kill it.
        _wait_for(lambda: "get_file" in broker.calls(), timeout=60)
        broker.worker.kill()
        # Simulate lease expiry for the abandoned claim and clear the
        # delay fault so the replacement delivery can reclaim and re-run quickly.
        JobItem.objects.filter(job=job).update(
            claimed_at=timezone.now() - timedelta(minutes=20),
            updated_at=timezone.now() - timedelta(minutes=20),
        )
        broker.clear_faults()
        broker.worker.restart()
        # ADR 0148: the original broker trigger was acknowledged on
        # receipt, so worker-loss recovery is the database/sweeper path.
        assert sweep_dispatch() == 1
        done = _wait_job(job.pk, timeout=180)
        assert done.status == Job.Status.SUCCEEDED
        assert done.completed_items == done.total_items
        pending.refresh_from_db()
        assert pending.status == SubmissionFile.Status.IMPORTED
        assert pending.sha256 and len(pending.sha256) == 64
        item = JobItem.objects.get(job=done)
        assert item.attempts >= 2  # reclaimed and re-executed after worker loss
        # With the job complete, the sweeper has nothing left to republish.
        assert sweep_dispatch() == 0


# --- fake provider through the real worker ------------------------------------


class TestFakeProviderThroughWorker:
    def test_file_import_caches_pdf_end_to_end(self, broker: _Broker, settings: Any) -> None:
        settings.PRIVATE_FILE_ROOT = broker.private_root
        connection = _connection()
        course = _linked_course(connection)
        assignment = _assignment(course)
        pending = _pending_file(assignment, "file-work-a")
        broker.write_faults({"log": str(broker.calls_log)})
        job, _ = services.create_job(kind="lms.file_import", actor=None, course=course)
        done = _wait_job(job.pk)
        assert done.status == Job.Status.SUCCEEDED
        pending.refresh_from_db()
        assert pending.status == SubmissionFile.Status.IMPORTED
        assert pending.sha256 and len(pending.sha256) == 64
        assert pending.page_count and pending.page_count > 0
        assert pending.object_key
        assert default_store.exists(pending.object_key)
        # Provider evidence: the worker really called the fake adapter.
        assert "get_file" in broker.calls()

    def test_submission_import_auto_fanout_caches_pdfs(
        self, broker: _Broker, settings: Any
    ) -> None:
        """lms.submission_import creates pending files and auto-fans-out
        lms.file_import inside the worker; PDFs end up cached."""
        settings.PRIVATE_FILE_ROOT = broker.private_root
        connection = _connection()
        course = _linked_course(connection)
        _assignment(course)
        _seed_roster_enrollments(course, connection)
        broker.write_faults({"log": str(broker.calls_log)})
        job, _ = services.create_job(kind="lms.submission_import", actor=None, course=course)
        done = _wait_job(job.pk, timeout=120)
        assert done.status == Job.Status.SUCCEEDED
        _wait_for(
            lambda: (
                not SubmissionFile.objects.filter(status=SubmissionFile.Status.PENDING).exists()
            ),
            timeout=120,
        )
        imported = SubmissionFile.objects.filter(status=SubmissionFile.Status.IMPORTED)
        assert imported.exists()
        assert all(f.sha256 and f.object_key for f in imported)
        # The auto-created file-import job also runs to completion. The
        # submission rows can reach their terminal state while that fan-out
        # job is still finishing its bookkeeping, so wait on the job itself.
        fanout = Job.objects.filter(kind="lms.file_import", course=course).first()
        assert fanout is not None
        assert _wait_job(fanout.pk, timeout=120).status == Job.Status.SUCCEEDED
        assert "list_submissions" in broker.calls()

    def test_partial_success_mixed_file_outcomes(self, broker: _Broker) -> None:
        """One missing provider file fails permanently while its sibling
        imports — partial success survives a failed unit."""
        connection = _connection()
        course = _linked_course(connection)
        assignment = _assignment(course)
        good = _pending_file(assignment, "file-work-a", position=0)
        bad = _pending_file(assignment, "file-work-b", position=1)
        broker.write_faults({"errors": {"get_file:file-work-b": "not_found"}})
        job, _ = services.create_job(kind="lms.file_import", actor=None, course=course)
        done = _wait_job(job.pk)
        assert done.status == Job.Status.SUCCEEDED
        good.refresh_from_db()
        bad.refresh_from_db()
        assert good.status == SubmissionFile.Status.IMPORTED
        assert bad.status == SubmissionFile.Status.FAILED
        assert bad.import_error

    def test_transient_provider_error_stays_pending_then_recovers(
        self, broker: _Broker, settings: Any
    ) -> None:
        """An interrupted download leaves the file PENDING with a
        sanitized error; clearing the fault and re-running imports it."""
        settings.PRIVATE_FILE_ROOT = broker.private_root
        connection = _connection()
        course = _linked_course(connection)
        assignment = _assignment(course)
        pending = _pending_file(assignment, "file-work-a")
        broker.write_faults({"errors": {"get_file": "provider"}})
        job, _ = services.create_job(kind="lms.file_import", actor=None, course=course)
        done = _wait_job(job.pk)
        assert done.status == Job.Status.SUCCEEDED  # item records error, job completes
        pending.refresh_from_db()
        assert pending.status == SubmissionFile.Status.PENDING
        assert pending.import_error
        broker.clear_faults()
        job2, created2 = services.create_job(kind="lms.file_import", actor=None, course=course)
        assert created2
        done2 = _wait_job(job2.pk)
        assert done2.status == Job.Status.SUCCEEDED
        pending.refresh_from_db()
        assert pending.status == SubmissionFile.Status.IMPORTED

    def test_rate_limit_backoff_recovers(self, broker: _Broker, settings: Any) -> None:
        """A single throttled provider call is retried after bounded
        backoff and the job still succeeds."""
        settings.PRIVATE_FILE_ROOT = broker.private_root
        connection = _connection()
        course = _linked_course(connection)
        assignment = _assignment(course)
        pending = _pending_file(assignment, "file-work-a")
        broker.write_faults({"once": {"list_submissions": "rate_limit"}})
        job, _ = services.create_job(kind="lms.file_import", actor=None, course=course)
        done = _wait_job(job.pk, timeout=120)
        assert done.status == Job.Status.SUCCEEDED
        pending.refresh_from_db()
        assert pending.status == SubmissionFile.Status.IMPORTED

    def test_token_revocation_revokes_connection_and_fails_item(self, broker: _Broker) -> None:
        """An auth failure marks the connection revoked and fails the
        item rather than silently continuing."""
        connection = _connection()
        course = _linked_course(connection)
        assignment = _assignment(course)
        pending = _pending_file(assignment, "file-work-a")
        broker.write_faults({"once": {"get_file": "auth"}})
        job, _ = services.create_job(kind="lms.file_import", actor=None, course=course)
        done = _wait_job(job.pk)
        assert done.status == Job.Status.FAILED
        connection.refresh_from_db()
        assert connection.status == LmsConnection.Status.REVOKED
        pending.refresh_from_db()
        assert pending.status == SubmissionFile.Status.PENDING

    def test_cancellation_skips_remaining_files(self, broker: _Broker, settings: Any) -> None:
        """Cancelling mid-item stops before the next file: the first
        imports, the second stays pending, the job ends cancelled."""
        settings.PRIVATE_FILE_ROOT = broker.private_root
        connection = _connection()
        course = _linked_course(connection)
        assignment = _assignment(course)
        first = _pending_file(assignment, "file-work-a", position=0)
        second = _pending_file(assignment, "file-work-b", position=1)
        broker.write_faults({"delay_seconds": 4.0, "log": str(broker.calls_log)})
        job, _ = services.create_job(kind="lms.file_import", actor=None, course=course)
        # Wait until the first download is in flight, then cancel.
        _wait_for(lambda: "get_file" in broker.calls(), timeout=60)
        services.request_cancel(job)
        # request_cancel flips job.status immediately; the worker may still
        # be mid-handler. Wait for the item to reach a terminal state —
        # JobAborted marks it SKIPPED — before asserting file outcomes.
        item = JobItem.objects.get(job=job)
        _wait_for(
            lambda: JobItem.objects.filter(pk=item.pk, status__in=TERMINAL_ITEM_STATUSES).exists(),
            timeout=120,
        )
        done = Job.objects.get(pk=job.pk)
        assert done.status == Job.Status.CANCELLED
        first.refresh_from_db()
        second.refresh_from_db()
        assert first.status == SubmissionFile.Status.IMPORTED
        assert second.status == SubmissionFile.Status.PENDING
        assert "get_file fake-course-bio101 file-work-b" not in broker.calls()


# --- exam jobs through the real heavy worker ---------------------------------


_EXAM_NAME_REGION = {"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.5, 0.08]}
_EXAM_ID_REGION = {"kind": "id", "page": 0, "rect": [0.1, 0.2, 0.5, 0.06]}


def _exam_fixture(broker: _Broker) -> tuple[Any, Any, Any, list[ExamPacket]]:
    """Template + one split batch of candidate packets, built in-process.

    Splitting is invoked directly (no job dispatch) so the only work the
    real workers see is the OCR job under test.
    """
    from apps.lms.fixtures import EXAM_PDF_3PAGE

    owner = User.objects.create_user(
        email=f"exam-owner-{uuid.uuid4().hex[:8]}@example.com", password="pw"
    )
    instructor = User.objects.create_user(
        email=f"exam-inst-{uuid.uuid4().hex[:8]}@example.com", password="pw"
    )
    connection = LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://fake.example.com",
        status=LmsConnection.Status.ACTIVE,
    )
    course = Course.objects.create(
        name="Gate Bio",
        lms_connection=connection,
        external_course_id="cg1",
        last_roster_sync_at=timezone.now(),
    )
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-exam-1",
        name="Exam 1",
        points_possible=Decimal("10"),
    )
    template = exam_services.create_template(
        assignment=assignment, actor=instructor, pdf_bytes=EXAM_PDF_3PAGE
    )
    exam_services.create_revision(
        template=template,
        actor=instructor,
        regions=[_EXAM_NAME_REGION, _EXAM_ID_REGION],
    )
    scan = build_pdf([PdfPage(f"scan p{i}", (f"scan page {i}",)) for i in range(12)])
    batch, _ = exam_services.create_scan_batch(template=template, actor=instructor, pdf_bytes=scan)
    # Split in-process via a manually-created (undispatched) job row.
    split_job = Job.objects.create(
        course=course,
        kind=exam_services.KIND_BATCH_SPLIT,
        dedup_key=f"exams.batch_split:course:{course.pk}",
        total_items=1,
        dispatch_pending=False,
    )
    split_item = JobItem.objects.create(job=split_job, key=str(batch.pk), position=0)
    exam_services.split_scan_batch(split_item, split_job)
    packets = list(ExamPacket.objects.filter(batch=batch).order_by("packet_index"))
    assert len(packets) == 4
    return course, assignment, instructor, packets


class TestExamJobRecovery:
    def test_exam_ocr_job_recovers_after_heavy_worker_kill(
        self, broker: _Broker, settings: Any
    ) -> None:
        """SIGKILL the heavy worker mid-OCR: the already-acknowledged
        trigger does not broker-redeliver, the sweeper republishes the
        stalled job, and every packet finishes exactly once."""
        settings.PRIVATE_FILE_ROOT = broker.private_root
        _unused, assignment, instructor, packets = _exam_fixture(broker)

        # split_scan_batch auto-enqueues OCR for the pending packets, so
        # the job may already exist; enqueue_ocr dedups onto the active
        # job either way and the returned row is the one under test.
        job, _created = exam_services.enqueue_ocr(assignment, actor=instructor)

        heavy = _Worker(broker.env, broker.faults.parent / "heavy-worker.log")
        heavy.start("heavy", nodename="heavy@%h")
        try:
            # Wait until an item holds a live claim — proof the worker is
            # inside the job, not merely queued, and that killing now
            # abandons in-flight work the replacement delivery must reclaim.
            # (OCR evidence alone is not enough: reads commit inside the item
            # handler, before the next item is claimed.)
            _wait_for(
                lambda: JobItem.objects.filter(job=job, status=JobItem.Status.RUNNING).exists(),
                timeout=300,
            )
            assert Job.objects.get(pk=job.pk).status == Job.Status.RUNNING
            heavy.kill()

            # Simulate lease expiry for the abandoned claim, then let the
            # restarted worker reclaim it. ADR 0148: the original broker
            # trigger was acknowledged on receipt, so recovery comes from
            # the sweeper's database-backed republication.
            JobItem.objects.filter(job=job).update(
                claimed_at=timezone.now() - timedelta(minutes=20),
                updated_at=timezone.now() - timedelta(minutes=20),
            )
            heavy.restart()
            assert sweep_dispatch() == 1
            done = _wait_job(job.pk, timeout=600)
            assert done.status == Job.Status.SUCCEEDED
        finally:
            heavy.stop()

        # The in-flight item was reclaimed and re-executed after worker
        # loss; finished items kept their single attempt.
        attempts = list(JobItem.objects.filter(job=done).values_list("attempts", flat=True))
        assert max(attempts) >= 2
        # Wholesale per-run replacement means repeated execution cannot
        # duplicate reads: exactly the region crops per packet.
        for packet in packets:
            packet.refresh_from_db()
            assert packet.status == PacketStatus.CANDIDATE
            assert packet.identity_reads.count() == 2
            assert packet.suggestion.get("status") in (
                "suggested",
                "ambiguous",
                "unresolved",
            )
        # Nothing was confirmed — suggestions never bypass verification.
        assert not Submission.objects.filter(assignment=assignment).exists()
        # With the job terminal, the sweeper has nothing left to publish.
        assert sweep_dispatch() == 0


class TestGroupingJobDelivery:
    def test_grouping_run_completes_through_real_broker(
        self, broker: _Broker, settings: Any
    ) -> None:
        """P12-01: a grouping run publishes after commit, the heavy
        worker claims each answer item, and every eligible answer lands
        in exactly one of the six accounting states."""
        settings.PRIVATE_FILE_ROOT = broker.private_root
        course, assignment, instructor, packets = _exam_fixture(broker)

        # A leaf question plus its single marked region on a new
        # template revision (regions are immutable per revision). Created
        # through the outline service so the exam versions' applicable
        # question sets pick it up (ADR 0058).
        from apps.assignments import services as outline_services

        leaf = outline_services.create_question(
            assignment=assignment, title="Question 1", points=Decimal("5")
        )
        template = assignment.exam_template
        assert template is not None and template.current_revision is not None
        current_regions = list(template.current_revision.regions or [])
        current_regions.append(
            {
                "kind": "question",
                "page": 0,
                "rect": [0.1, 0.6, 0.8, 0.3],
                "question_id": leaf.pk,
            }
        )
        exam_services.create_revision(template=template, actor=instructor, regions=current_regions)

        # Confirm two packets to two students → two eligible answers.
        connection = assignment.course.lms_connection
        assert connection is not None
        for index, packet in enumerate(packets[:2]):
            student = Student.objects.create(
                connection=connection,
                provider_user_id=f"grp-u{index}",
                name=f"Grouping Student {index}",
            )
            enrollment = Enrollment.objects.create(course=course, student=student)
            exam_matching.confirm_packet(packet=packet, enrollment=enrollment, actor=instructor)

        run = grouping_services.start_analysis(
            assignment=assignment, question=leaf, actor=instructor
        )
        assert run.status == RunStatus.QUEUED or run.status == RunStatus.RUNNING
        assert run.job_id is not None

        heavy = _Worker(broker.env, broker.faults.parent / "grouping-worker.log")
        heavy.start("heavy", nodename="grouping-heavy@%h")
        try:

            def run_done() -> bool:
                run.refresh_from_db()
                return run.status in (
                    RunStatus.SUCCEEDED,
                    RunStatus.FAILED,
                    RunStatus.CANCELLED,
                )

            _wait_for(run_done, timeout=600)
            run.refresh_from_db()
            assert run.status == RunStatus.SUCCEEDED, run.error
        finally:
            heavy.stop()

        # Exactly-once accounting: one recognition per eligible answer,
        # each in a contract state; the counter matches the universe.
        eligible = grouping_services.eligible_versions(assignment=assignment)
        assert run.total_answers == len(eligible) == 2
        assert run.processed_answers == 2
        recs = list(AnswerRecognition.objects.filter(run=run))
        assert len(recs) == 2
        assert {r.status for r in recs} <= set(AnswerStatus.values)
        assert all(r.status != AnswerStatus.UNGROUPED or r.comparison_key for r in recs)


# --- runner-queue end-to-end (P18-01, issue #149) -----------------------------
#
# P16-GATE noted no real-broker test drove a job onto the ``runner``
# queue end-to-end (routing was unit-asserted only). These tests close
# that gap: a real Celery worker consumes the ``runner`` queue and the
# job handler performs a real HTTP ``POST /v1/runs`` against a stub
# runner service — genuine RabbitMQ → queue routing → worker → HTTP →
# PostgreSQL persistence, with only the gVisor sandbox itself stubbed
# (covered by ``tests/runner/test_live.py`` on the Linux runsc host).


class _StubRunnerService:
    """Minimal stand-in for the runner HTTP contract.

    Answers ``POST /v1/runs`` with an all-pass ``evaluate`` response
    keyed on the request's test specs, ``POST /v1/environments`` with a
    synthetic built image (ADR 0044), and ``/v1/environments/prune``
    with an empty removal list. Records every payload so tests can
    assert on the exact contract document the worker sent.
    """

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.env_requests: list[dict[str, Any]] = []
        self.url = ""
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:  # keep test output clean
                return

            def do_GET(self) -> None:
                if self.path == "/healthz":
                    self._reply(200, {"status": "ok"})
                else:
                    self._reply(404, {"error": {"code": "nf", "message": "nf"}})

            def do_POST(self) -> None:
                if self.path == "/v1/environments":
                    length = int(self.headers.get("Content-Length") or 0)
                    payload = json.loads(self.rfile.read(length) or b"{}")
                    outer.env_requests.append(payload)
                    self._reply(
                        200,
                        {
                            "request_id": payload.get("request_id", ""),
                            "status": "ok",
                            "image": (f"cornmark-runner-env:stub-{payload.get('request_id', 'x')}"),
                            "cached": False,
                            "resolved_requirements": "pytest==9.2.0\n",
                        },
                    )
                    return
                if self.path == "/v1/environments/prune":
                    self._reply(200, {"status": "ok", "removed": []})
                    return
                if self.path != "/v1/runs":
                    self._reply(404, {"error": {"code": "nf", "message": "nf"}})
                    return
                length = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(length) or b"{}")
                outer.requests.append(payload)
                tests = [
                    {
                        "id": str(spec.get("id")),
                        "kind": spec.get("kind"),
                        "status": "passed",
                        "exit_code": 0,
                        "stdout": "ok",
                        "stderr": "",
                    }
                    for spec in payload.get("tests") or []
                ]
                self._reply(
                    200,
                    {
                        "request_id": payload.get("request_id", ""),
                        "status": "ok",
                        "resolved_requirements": "numpy==1.26.4\n",
                        "tests": tests,
                        "timing": {},
                    },
                )

            def _reply(self, code: int, body: dict[str, Any]) -> None:
                data = json.dumps(body).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self._handler_class: type[BaseHTTPRequestHandler] = Handler

    def start(self) -> str:
        assert self._server is None
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler_class)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        host, port = self._server.server_address[:2]
        self.url = f"http://{host!s}:{port}"
        return self.url

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()


@pytest.fixture
def runner_stub(tmp_path: Path) -> Iterator[_StubRunnerService]:
    stub = _StubRunnerService()
    stub.start()
    try:
        yield stub
    finally:
        stub.stop()


@pytest.fixture
def runner_worker(
    broker: _Broker, runner_stub: _StubRunnerService, tmp_path: Path
) -> Iterator[_Worker]:
    """A real ``celery worker`` consuming only the ``runner`` queue,
    with ``CORNMARK_CODE_RUNNER_URL`` pointed at the stub service."""
    env = dict(broker.env)
    env["CORNMARK_CODE_RUNNER_URL"] = runner_stub.url
    worker = _Worker(env, tmp_path / "runner-worker.log")
    worker.start("runner", nodename="runner-e2e@%h")
    try:
        yield worker
    finally:
        worker.stop()


def _code_project_fixture(course: Course, assignment: Any, owner: User) -> CodeProject:
    project = project_services.create_project(course=course, assignment=assignment)
    project_services.create_test(
        project=project,
        name="unit",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=__import__("decimal").Decimal("10.00"),
        source="def test_x(): pass",
    )
    project_services.create_criterion(
        project=project, name="style", max_points=__import__("decimal").Decimal("10.00")
    )
    project_services.publish_project(project=project, actor=owner)
    project.refresh_from_db()
    return project


def _approved_learner_for_project(
    course: Course, lms_connection: LmsConnection
) -> tuple[User, Any]:
    student = __import__("apps.lms.models", fromlist=["Student"]).Student.objects.create(
        connection=lms_connection, provider_user_id="s-e2e", name="E2E Learner"
    )
    enrollment = __import__("apps.lms.models", fromlist=["Enrollment"]).Enrollment.objects.create(
        course=course, student=student
    )
    user = User.objects.create_user(email=f"e2e-{uuid.uuid4().hex[:8]}@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name="E2E Learner")
    return user, enrollment


class TestRunnerQueueEndToEnd:
    def test_attempt_run_executes_over_real_broker_and_runner_http(
        self,
        broker: _Broker,
        runner_worker: _Worker,
        runner_stub: _StubRunnerService,
        settings: Any,
    ) -> None:
        """submit_attempt → RabbitMQ ``runner`` queue → real worker →
        HTTP /v1/runs → TestRun rows + completed attempt in PostgreSQL."""
        settings.PRIVATE_FILE_ROOT = broker.private_root
        owner = User.objects.create_user(
            email=f"owner-{uuid.uuid4().hex[:8]}@example.com", password="pw"
        )
        course = Course.objects.create(name="Runner E2E")
        CourseMember.objects.create(course=course, user=owner, role=CourseMember.Role.INSTRUCTOR)
        connection = LmsConnection.objects.create(
            owner=owner,
            provider=LmsConnection.Provider.FAKE,
            base_url="https://runner-e2e.fake.invalid",
        )
        course.lms_connection = connection
        course.external_course_id = "runner-e2e-course"
        course.save()
        assignment = Assignment.objects.create(
            course=course,
            external_assignment_id="ext-runner-e2e",
            name="Runner Project",
            points_possible=Decimal("20"),
        )
        project = _code_project_fixture(course, assignment, owner)
        user, _enrollment = _approved_learner_for_project(course, connection)

        # ADR 0044: publish enqueued an env build; the attempt must wait
        # for the image or it fails dependency_resolution (refunded).
        env_job = Job.objects.get(course=course, kind="projects.env_build")
        assert _wait_job(env_job.pk, timeout=120).status == Job.Status.SUCCEEDED

        prepared = project_submissions.prepare_submission(
            project=project, filename="solution.py", data=b"def main():\n    return 1\n"
        )
        attempt, created = project_submissions.submit_attempt(
            user=user, project=project, prepared=prepared
        )
        assert created
        assert attempt.job_id is not None

        done = _wait_job(attempt.job_id, timeout=120)
        assert done.status == Job.Status.SUCCEEDED

        attempt.refresh_from_db()
        assert attempt.state == CodeAttempt.State.COMPLETED
        assert attempt.resolved_requirements == "numpy==1.26.4\n"
        runs = TestRun.objects.filter(attempt=attempt)
        assert runs.count() == 1
        assert runs.get().status == "passed"
        # The worker really called the runner HTTP contract once.
        assert len(runner_stub.requests) == 1
        assert runner_stub.requests[0]["request_id"] == f"attempt-{attempt.pk}"
        assert runner_stub.requests[0]["kind"] == "evaluate"

    def test_publish_regrade_executes_over_real_broker_and_runner_http(
        self,
        broker: _Broker,
        runner_worker: _Worker,
        runner_stub: _StubRunnerService,
        settings: Any,
    ) -> None:
        """A publish-triggered regrade job also rides the real ``runner``
        queue: durable Job/JobItem → worker → /v1/runs → version-pinned
        TestRun rows, with the attempt state untouched."""
        settings.PRIVATE_FILE_ROOT = broker.private_root
        owner = User.objects.create_user(
            email=f"owner-{uuid.uuid4().hex[:8]}@example.com", password="pw"
        )
        course = Course.objects.create(name="Regrade E2E")
        CourseMember.objects.create(course=course, user=owner, role=CourseMember.Role.INSTRUCTOR)
        connection = LmsConnection.objects.create(
            owner=owner,
            provider=LmsConnection.Provider.FAKE,
            base_url="https://regrade-e2e.fake.invalid",
        )
        course.lms_connection = connection
        course.external_course_id = "regrade-e2e-course"
        course.save()
        assignment = Assignment.objects.create(
            course=course,
            external_assignment_id="ext-regrade-e2e",
            name="Regrade Project",
            points_possible=Decimal("20"),
        )
        project = _code_project_fixture(course, assignment, owner)
        user, _enrollment = _approved_learner_for_project(course, connection)

        prepared = project_submissions.prepare_submission(
            project=project, filename="solution.py", data=b"x = 1\n"
        )
        attempt, _created = project_submissions.submit_attempt(
            user=user, project=project, prepared=prepared
        )
        assert attempt.job_id is not None
        assert _wait_job(attempt.job_id, timeout=120).status == Job.Status.SUCCEEDED
        attempt.refresh_from_db()
        assert attempt.state == CodeAttempt.State.COMPLETED
        runner_stub.requests.clear()

        # Publish v2 (timeout-only change) → env build, then the
        # deferred regrade job once the image lands (ADR 0044).
        unit = project.tests.get(name="unit")
        project_services.update_test(test=unit, timeout_seconds=30)
        project_services.publish_project(project=project, actor=owner)
        project.refresh_from_db()
        version2 = project.active_version
        assert version2 is not None and version2.version == 2
        version2_id = version2.pk

        def env_built() -> bool:
            return (
                envbuild.environment_image(ProjectVersion.objects.get(pk=version2_id)) is not None
            )

        _wait_for(env_built, timeout=120)

        def regrade_job_ready() -> bool:
            return Job.objects.filter(course=course, kind="projects.regrade").exists()

        _wait_for(regrade_job_ready, timeout=60)
        regrade_job = Job.objects.get(course=course, kind="projects.regrade")
        done = _wait_job(regrade_job.pk, timeout=120)
        assert done.status == Job.Status.SUCCEEDED, list(
            JobItem.objects.filter(job=regrade_job).values("status", "error")
        )

        v2_runs = TestRun.objects.filter(attempt=attempt, project_version=version2)
        assert v2_runs.count() == 1
        assert v2_runs.get().status == "passed"
        attempt.refresh_from_db()
        assert attempt.state == CodeAttempt.State.COMPLETED
        # The regrade hit the runner over HTTP exactly once more.
        assert len(runner_stub.requests) == 1
        assert runner_stub.requests[0]["request_id"] == f"attempt-{attempt.pk}"
