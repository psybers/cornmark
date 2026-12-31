"""LMS-imported data model (PLAN.md §3 subset for demo fixtures).

These models persist the normalized provider records the fake LMS serves
so the offline demo reproduces stable fixture identities without network
access. They intentionally cover only what the Phase 1 demo seed needs;
Phase 2 adds connections management, jobs, file serving, and the remaining
§3 entities (templates, batches, candidates, questions, results).

Point values use DecimalField(max_digits=8, decimal_places=2) per ADR 0014.
"""

import secrets
import string
from typing import Any

from django.conf import settings
from django.contrib.postgres.indexes import GinIndex, OpClass
from django.db import models
from django.db.models.functions import Upper
from django.utils.translation import gettext_lazy as _


class LmsConnection(models.Model):
    """A provider connection owned by one instructor (PLAN.md §2/§3).

    Provider tokens are stored Fernet-encrypted in
    ``credentials_encrypted`` and are never serialized by the API;
    ``key_version`` counts rewrites performed by the
    ``reencrypt_lms_tokens`` rotation command — operational metadata
    only. It is never consulted for decryption (MultiFernet tries every
    configured key) and API credential writes do not bump it, so it must
    not be read as "which key encrypted the current ciphertext".
    ``status`` carries the reconnect state: ``revoked``/``error`` mean
    the owner must reconnect before sync.
    """

    class Provider(models.TextChoices):
        FAKE = "fake", _("Offline fake")
        CANVAS = "canvas", _("Canvas")
        D2L = "d2l", _("D2L Brightspace")
        MOODLE = "moodle", _("Moodle")
        BLACKBOARD = "blackboard", _("Blackboard Learn")
        # LTI deployments are platform-level, not user credentials; the
        # connection row only anchors sync scope (ADR 0096).
        LTI = "lti", _("LTI 1.3")

    class Status(models.TextChoices):
        ACTIVE = "active", _("Active")
        ERROR = "error", _("Error")
        REVOKED = "revoked", _("Revoked")
        # OAuth providers sit here between create and callback completion.
        PENDING = "pending", _("Pending authorization")

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="lms_connections",
    )
    provider = models.CharField(max_length=32, choices=Provider.choices)
    # Normalized approved base URL; the fake provider uses a non-network URL.
    base_url = models.CharField(max_length=2048)
    credentials_encrypted = models.TextField(blank=True, default="")
    key_version = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    # Stamped when a connection-scoped metadata sync completes; per-course
    # syncs update their own Course.last_sync_at instead.
    last_synced_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("provider", "id")
        constraints = (
            models.UniqueConstraint(
                fields=("owner", "provider", "base_url"),
                name="unique_lms_connection",
            ),
        )

    def __str__(self) -> str:
        return f"{self.provider} connection {self.pk} ({self.owner.email})"


class Student(models.Model):
    """A provider-side learner identity. Never a login user (PLAN.md).

    ``connection`` is null for CornMark-native learners: students approved
    into a course that has no LMS/LTI connection get a ``Student`` row with
    no provider identity (``provider_user_id`` is a generated ``native-``
    key). Native students are shared across disconnected courses the same
    way provider students are shared across a connection's courses, and
    roster sync never touches them because every sync path scopes by
    ``student__connection``.
    """

    connection = models.ForeignKey(
        LmsConnection,
        on_delete=models.CASCADE,
        related_name="students",
        null=True,
        blank=True,
    )
    provider_user_id = models.CharField(max_length=255)
    name = models.CharField(max_length=255)
    sis_user_id = models.CharField(max_length=255, null=True, blank=True)
    login_id = models.CharField(max_length=255, null=True, blank=True)
    # True only for roster identities explicitly entered by course staff
    # (ADR 0130). Native join-created students and provider-synced students
    # remain false; manual rows are outside provider roster reconciliation.
    manually_added = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("name", "id")
        indexes = (
            GinIndex(
                OpClass(Upper("name"), name="gin_trgm_ops"),
                name="student_name_trgm",
            ),
        )
        constraints = (
            models.UniqueConstraint(
                fields=("connection", "provider_user_id"), name="unique_student_provider_id"
            ),
            # Postgres treats NULL connections as distinct, so the
            # provider-scoped constraint above cannot dedupe native rows;
            # their generated provider_user_id is globally unique instead.
            models.UniqueConstraint(
                fields=("provider_user_id",),
                condition=models.Q(connection__isnull=True),
                name="unique_native_student_provider_id",
            ),
        )

    def __str__(self) -> str:
        return f"{self.name} ({self.provider_user_id})"


class Enrollment(models.Model):
    """A student's enrollment in a course, with roster sync state."""

    class State(models.TextChoices):
        ACTIVE = "active", _("Active")
        INACTIVE = "inactive", _("Inactive")

    course = models.ForeignKey(
        "courses.Course", on_delete=models.CASCADE, related_name="enrollments"
    )
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="enrollments")
    state = models.CharField(max_length=20, choices=State.choices, default=State.ACTIVE)
    # Random per-course staff-facing identifier ("XXXX XXXX", letters
    # and digits) shown instead of the student's name while the course's
    # anonymous-grading setting is on (ADR 0065). Generated once and
    # stable across toggles; unique within the course.
    anon_id = models.CharField(max_length=9, blank=True, default="")
    # Set when roster sync observes an identity change (name/SIS/login ID)
    # or an enrollment state transition, so instructors can review it
    # (PLAN.md: refresh flags enrollment/identity changes for review).
    needs_review = models.BooleanField(default=False)
    # Compact old/new entries for provider-observed changes accumulated
    # since staff last acknowledged the row. Internal sync/launch code owns
    # this JSON shape; it is read-only through the roster API.
    review_changes = models.JSONField(default=list, blank=True)
    # Provider course-section labels joined for display (ADR 0103).
    # Populated by REST roster sync where the provider exposes sections
    # (Canvas today) and by LTI launches carrying a platform-configured
    # ``custom.cornmark_section`` claim; blank means unknown.
    section = models.CharField(max_length=255, blank=True, default="")
    last_synced_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("student__name", "id")
        indexes = (
            models.Index(fields=("course", "state"), name="enrollment_course_state"),
            GinIndex(
                OpClass(Upper("anon_id"), name="gin_trgm_ops"),
                name="enrollment_anon_trgm",
            ),
        )
        constraints = (
            models.UniqueConstraint(fields=("course", "student"), name="unique_course_enrollment"),
            models.UniqueConstraint(
                fields=("course", "anon_id"),
                condition=models.Q(anon_id__gt=""),
                name="unique_course_anon_id",
            ),
        )

    _ANON_CHARS = string.ascii_uppercase + string.digits

    def _generate_anon_id(self) -> str:
        for _attempt in range(100):
            candidate = " ".join(
                "".join(secrets.choice(self._ANON_CHARS) for _ in range(4)) for _ in range(2)
            )
            clash = (
                type(self)
                .objects.filter(course_id=self.course_id, anon_id=candidate)
                .exclude(pk=self.pk)
                .exists()
            )
            if not clash:
                return candidate
        raise RuntimeError("Could not allocate a unique anonymous identifier.")

    def save(self, *args: Any, **kwargs: Any) -> None:
        # Only generate when the value can actually be persisted: a full
        # save, an explicit ``anon_id`` in ``update_fields``, or a new row.
        update_fields = kwargs.get("update_fields")
        if not self.anon_id and (
            self._state.adding or update_fields is None or "anon_id" in update_fields
        ):
            self.anon_id = self._generate_anon_id()
        super().save(*args, **kwargs)

    @property
    def display_name(self) -> str:
        """Name shown to staff: the random identifier while the course's
        anonymous-grading setting is on, else the student's real name.
        Learner-facing surfaces must keep using ``student.name``."""
        if self.course.anonymous_grading and self.anon_id:
            return self.anon_id
        return self.student.name

    @property
    def display_name_is_person(self) -> bool:
        """Whether ``display_name`` is a person name rather than an anonymous ID."""
        return not (self.course.anonymous_grading and self.anon_id)

    def __str__(self) -> str:
        return f"{self.student.name} in {self.course.name}"


class StaffEnrollment(models.Model):
    """A provider-side instructor/TA roster row for a course.

    Cached by roster sync alongside student ``Enrollment`` rows so the
    roster page can list course staff for every provider (PLAN.md roster
    sync covers the full provider roster, not only learners). Never a
    login user and never a ``CourseMember`` — CornMark membership stays
    instructor-managed; this is provider-reported roster state only.
    ``role`` uses the normalized provider values that intentionally match
    ``courses.CourseMember.Role`` (see ``adapter.ProviderRole``).
    """

    class Role(models.TextChoices):
        INSTRUCTOR = "instructor", _("Instructor")
        TA = "ta", _("Teaching assistant")

    class State(models.TextChoices):
        ACTIVE = "active", _("Active")
        INACTIVE = "inactive", _("Inactive")

    course = models.ForeignKey(
        "courses.Course", on_delete=models.CASCADE, related_name="staff_enrollments"
    )
    connection = models.ForeignKey(
        LmsConnection, on_delete=models.CASCADE, related_name="staff_enrollments"
    )
    provider_user_id = models.CharField(max_length=255)
    name = models.CharField(max_length=255)
    sis_user_id = models.CharField(max_length=255, null=True, blank=True)
    login_id = models.CharField(max_length=255, null=True, blank=True)
    role = models.CharField(max_length=20, choices=Role.choices)
    state = models.CharField(max_length=20, choices=State.choices, default=State.ACTIVE)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("name", "id")
        constraints = (
            models.UniqueConstraint(
                fields=("course", "connection", "provider_user_id"),
                name="unique_course_staff_provider_id",
            ),
        )

    def __str__(self) -> str:
        return f"{self.name} ({self.role}) in {self.course.name}"


class Assignment(models.Model):
    """An LMS assignment imported for a course.

    Configuration/published state and grading revisions are Phase 4-6
    concerns; the demo stores identity and points only.
    """

    course = models.ForeignKey(
        "courses.Course", on_delete=models.CASCADE, related_name="assignments"
    )
    external_assignment_id = models.CharField(max_length=255)
    name = models.CharField(max_length=255)
    points_possible = models.DecimalField(max_digits=8, decimal_places=2)
    published = models.BooleanField(default=True)
    # False for CornMark-native assignments created inside an LTI course
    # or a disconnected course (ADR 0101/0109) before a platform lineitem
    # is bound. Such rows keep a
    # generated ``cm-local-`` external id so provider sync never touches
    # them, and LMS grade export/submission import stay disabled until a
    # deep link or AGS sync links them to a real lineitem.
    lms_linked = models.BooleanField(default=True)
    # Cached provider availability window (provider ``unlock_at``/``due_at``) used
    # to prefill code-project open/due dates; None when the provider
    # does not set them.
    unlock_at = models.DateTimeField(null=True, blank=True)
    due_at = models.DateTimeField(null=True, blank=True)
    # Grading-setup authoring override: null inherits the course policy
    # live. When set, instructors_only restricts outline/rubric-style
    # authoring to instructors; all_staff includes TAs.
    grading_setup_edit_policy = models.CharField(
        max_length=20,
        choices=(
            ("instructors_only", _("Instructors only")),
            ("all_staff", _("All staff")),
        ),
        null=True,
        blank=True,
    )
    # Exam/assignment regrade-request window override: null days inherits
    # the course default live; ``unlimited`` removes the deadline and
    # ``0`` days disables new requests. PDF/quiz/project profiles carry
    # their own overrides for their regrade surfaces.
    regrade_request_window_days = models.PositiveIntegerField(null=True, blank=True)
    regrade_request_window_unlimited = models.BooleanField(default=False)
    ingestion_mode = models.CharField(
        max_length=32,
        choices=(
            ("lms_submissions", _("LMS submissions")),
            ("uploaded_scans", _("Uploaded scans")),
            ("student_uploads", _("Student PDF uploads")),
        ),
        default="lms_submissions",
    )
    grading_started_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Set atomically with the first saved grading result (P06-02). "
            "Once set, the published configuration cannot be unpublished "
            "or republished (PLAN.md: unpublish/edit only before grading)."
        ),
    )
    # Monotonic results revision (PLAN.md §3 "active grading revision";
    # P06-04). Bumped by every grading-relevant mutation — result saves,
    # attempt acknowledgment/exclusion, identity corrections, accepted
    # student-upload attempts, and LMS re-import changes to attempts or
    # eligibility — so Phase 9 review acknowledgment can bind to the exact
    # results state the instructor reviewed and detect any later invalidation.
    grading_revision = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("name", "id")
        constraints = (
            models.UniqueConstraint(
                fields=("course", "external_assignment_id"), name="unique_course_assignment"
            ),
        )

    def __str__(self) -> str:
        return f"{self.name} ({self.course.name})"


class Submission(models.Model):
    """Logical per-(assignment, subject) submission record (PLAN.md §3).

    The subject is exactly one of a roster ``enrollment`` (individual
    work) or a ``submission_group`` (shared PDF-assignment group work,
    ADR 0073) — enforced by check constraint and per-kind partial
    unique constraints.
    """

    class State(models.TextChoices):
        MISSING = "missing", _("Missing")
        SUBMITTED = "submitted", _("Submitted")
        EXCLUDED = "excluded", _("Excluded")

    assignment = models.ForeignKey(Assignment, on_delete=models.CASCADE, related_name="submissions")
    enrollment = models.ForeignKey(
        Enrollment,
        on_delete=models.CASCADE,
        related_name="submissions",
        null=True,
        blank=True,
    )
    submission_group = models.ForeignKey(
        "pdfassignments.PdfAssignmentGroup",
        on_delete=models.PROTECT,
        related_name="submissions",
        null=True,
        blank=True,
        help_text=(
            "Shared group submission subject (M7); exactly one of "
            "enrollment/submission_group is set. PROTECT keeps group "
            "rows alive while submissions reference them."
        ),
    )
    state = models.CharField(max_length=20, choices=State.choices, default=State.MISSING)
    # Set when import records a newer attempt alongside existing history;
    # the active-attempt acknowledgment flow (P06) owns clearing it.
    pending_replacement = models.BooleanField(default=False)
    # Sanitized per-submission import failure; distinguishes import-failed
    # work from missing/excluded. Cleared on the next successful import.
    import_error = models.CharField(max_length=500, null=True, blank=True)
    # Instructor exclusion audit (P06-03): a recorded reason is required
    # and the exclusion is visible in review/export. Cleared on reinstate.
    excluded_reason = models.CharField(max_length=500, blank=True)
    excluded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="submission_exclusions",
    )
    excluded_at = models.DateTimeField(null=True, blank=True)
    # Active-attempt acknowledgment audit (P06-03): who accepted the new
    # attempt and when. ``pending_replacement`` is the flag; these fields
    # record the decision for review/export audit.
    attempt_acknowledged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attempt_acknowledgments",
    )
    attempt_acknowledged_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)
        constraints = (
            models.CheckConstraint(
                condition=(
                    models.Q(enrollment__isnull=False, submission_group__isnull=True)
                    | models.Q(enrollment__isnull=True, submission_group__isnull=False)
                ),
                name="submission_exactly_one_subject",
            ),
            models.UniqueConstraint(
                fields=("assignment", "enrollment"),
                condition=models.Q(enrollment__isnull=False),
                name="unique_assignment_enrollment_submission",
            ),
            models.UniqueConstraint(
                fields=("assignment", "submission_group"),
                condition=models.Q(submission_group__isnull=False),
                name="unique_assignment_group_submission",
            ),
        )

    @property
    def display_name(self) -> str:
        """Staff-facing subject label (ADR 0073).

        Individual submissions show the enrollment's display name
        (anonymized while the course setting is on); group submissions
        show a stable ``Group <id>`` label that reveals no member
        identity under anonymous grading.
        """
        if self.enrollment_id is not None and self.enrollment is not None:
            return self.enrollment.display_name
        return f"Group {self.submission_group_id}"

    @property
    def record_name(self) -> str:
        """Name for permanent records and re-import artifacts (the
        review CSV): the real student name even while the course's
        anonymous-grading setting anonymizes staff-facing surfaces.
        Group submissions keep the stable ``Group <id>`` label — it
        reveals no member identity."""
        if self.enrollment_id is not None and self.enrollment is not None:
            return self.enrollment.student.name
        return f"Group {self.submission_group_id}"

    def __str__(self) -> str:
        subject = (
            self.enrollment.student.name
            if self.enrollment_id is not None and self.enrollment is not None
            else f"group {self.submission_group_id}"
        )
        return f"{subject} / {self.assignment.name} ({self.state})"


class SubmissionVersion(models.Model):
    """One immutable attempt of a submission.

    ``source_type`` distinguishes provider-imported attempts, uploaded
    exam packets (Phase 3), and direct student PDF uploads (M7);
    provider imports and the demo seed produce ``lms`` versions.
    """

    class SourceType(models.TextChoices):
        LMS = "lms", _("LMS")
        UPLOADED_EXAM = "uploaded_exam", _("Uploaded exam")
        STUDENT_UPLOAD = "student_upload", _("Student upload")

    submission = models.ForeignKey(Submission, on_delete=models.CASCADE, related_name="versions")
    attempt = models.PositiveIntegerField()
    source_type = models.CharField(
        max_length=20, choices=SourceType.choices, default=SourceType.LMS
    )
    # Provenance for uploaded-exam attempts: the confirmed packet this
    # version was created from (null for LMS imports).
    exam_packet = models.ForeignKey(
        "exams.ExamPacket",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="submission_versions",
    )
    # ADR 0119: for fixed-length PDF-assignment uploads, the template
    # revision whose page geometry the submission matched at intake.
    template_revision = models.ForeignKey(
        "pdfassignments.PdfTemplateRevision",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="submission_versions",
    )
    # Set when an instructor override moves the packet to a different
    # enrollment; the version row is preserved as history but no longer
    # counts as the submission's active work.
    superseded = models.BooleanField(default=False)
    # CornMark-generated identifier for student uploads (e.g. the
    # private object key); provider imports keep the provider's id.
    # Nullable so student_upload versions never fabricate provider ids.
    provider_submission_id = models.CharField(max_length=255, null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    # ADR 0118: staff on-behalf uploads record the acting user and mark
    # the version; ordinary learner uploads also record the uploader here
    # so group submissions can attribute each attempt to the member who
    # uploaded it. ``late_penalty_exempt`` waives the ADR 0117 penalty
    # for this version while keeping the receipt timestamp truthful.
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    submitted_on_behalf = models.BooleanField(default=False)
    late_penalty_exempt = models.BooleanField(default=False)
    score = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    excused = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("attempt", "id")
        constraints = (
            models.UniqueConstraint(
                fields=("submission", "attempt"), name="unique_submission_attempt"
            ),
            models.UniqueConstraint(
                fields=("submission", "provider_submission_id"),
                name="unique_version_provider_id",
            ),
        )

    def __str__(self) -> str:
        return f"{self.submission} attempt {self.attempt}"


class SubmissionFile(models.Model):
    """An immutable private PDF attachment of a submission version.

    Bytes live under ``settings.PRIVATE_FILE_ROOT`` at ``object_key``;
    ``object_key`` is relative to that root and never served publicly.
    """

    class Status(models.TextChoices):
        # PENDING: provider metadata imported; bytes/checksum are stored by
        # the file-caching job (P02-06), so object_key/sha256 stay null.
        PENDING = "pending", _("Pending download")
        IMPORTED = "imported", _("Imported")
        # UNSUPPORTED: non-PDF attachment; never downloaded or graded.
        UNSUPPORTED = "unsupported", _("Unsupported")
        FAILED = "failed", _("Failed")

    class PageTextStatus(models.TextChoices):
        """Extraction lifecycle for the per-page text alternative (LA-01).

        NONE: never dispatched (pre-existing or not yet triggered).
        PENDING: extraction dispatched/in flight. COMPLETE: ``page_texts``
        is authoritative. FAILED: extraction failed; the lazy learner-read
        path re-dispatches so transient worker loss self-heals.
        """

        NONE = "none", _("Not extracted")
        PENDING = "pending", _("Extraction pending")
        COMPLETE = "complete", _("Extraction complete")
        FAILED = "failed", _("Extraction failed")

    version = models.ForeignKey(SubmissionVersion, on_delete=models.CASCADE, related_name="files")
    position = models.PositiveIntegerField()
    provider_file_id = models.CharField(max_length=255)
    filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=255)
    size_bytes = models.PositiveIntegerField()
    object_key = models.CharField(max_length=512, null=True, blank=True)
    sha256 = models.CharField(max_length=64, null=True, blank=True)
    # Populated by the file-import job once bytes are validated/cached.
    page_count = models.PositiveIntegerField(null=True, blank=True)
    # Sanitized download/validation failure; distinguishes a failed file
    # from missing/unsupported work. Transient provider errors leave the
    # file PENDING and record the last attempt's error here instead.
    import_error = models.CharField(max_length=500, null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.IMPORTED)
    # Per-page plain-text alternative (LA-01/LA-09): a list of
    # {"page", "text", "source"} entries written by the heavy-queue
    # extraction task — embedded text for born-digital pages, OCR for
    # scanned ones. Empty until extraction completes.
    page_texts = models.JSONField(default=list, blank=True)
    page_text_status = models.CharField(
        max_length=20, choices=PageTextStatus.choices, default=PageTextStatus.NONE
    )
    page_text_dispatched_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("position", "id")
        constraints = (
            models.UniqueConstraint(
                fields=("version", "provider_file_id"), name="unique_version_file"
            ),
        )

    def __str__(self) -> str:
        return f"{self.filename} ({self.version})"


class LtiDeployment(models.Model):
    """One LTI 1.3 platform deployment CornMark is registered with.

    Managed by staff via ``apps.lms.services.create_lti_deployment``
    (shell); instructors never create these.
    Each deployment owns exactly one ``LmsConnection(provider="lti")``
    that anchors roster/grade sync scope (ADR 0096) — the connection's
    ``credentials_encrypted`` holds non-secret deployment JSON (endpoint
    URLs, deployment id), never platform secrets.
    """

    class Status(models.TextChoices):
        ACTIVE = "active", _("Active")
        DISABLED = "disabled", _("Disabled")

    name = models.CharField(max_length=255)
    issuer = models.CharField(max_length=2048)
    client_id = models.CharField(max_length=255)
    # Platforms may omit deployment_id; blank is a valid single value.
    deployment_id = models.CharField(max_length=255, blank=True, default="")
    # Platform OIDC endpoints from registration/dynamic registration.
    auth_login_url = models.URLField(max_length=2048)
    auth_token_url = models.URLField(max_length=2048)
    # Platform public keys for launch JWT validation: JWKS URL preferred;
    # ``public_key_pem`` is a static-key fallback for platforms without
    # a JWKS endpoint.
    jwks_url = models.URLField(max_length=2048, blank=True, default="")
    public_key_pem = models.TextField(blank=True, default="")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    connection = models.OneToOneField(
        LmsConnection,
        on_delete=models.PROTECT,
        related_name="lti_deployment",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="lti_deployments",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("name",)
        constraints = (
            models.UniqueConstraint(
                fields=("issuer", "client_id", "deployment_id"),
                name="unique_lti_deployment",
            ),
        )

    def __str__(self) -> str:
        return f"{self.name} ({self.issuer})"


class LtiCourseLink(models.Model):
    """Binding between a CornMark course and an LTI context.

    Created by the deep-linking flow; caches the per-context Advantage
    endpoints (NRPS members URL, AGS lineitems URL) captured from launch
    claims so sync/export jobs can call them without a live launch.
    """

    course = models.OneToOneField(
        "courses.Course",
        on_delete=models.CASCADE,
        related_name="lti_link",
    )
    deployment = models.ForeignKey(
        LtiDeployment, on_delete=models.CASCADE, related_name="course_links"
    )
    context_id = models.CharField(max_length=255)
    context_title = models.CharField(max_length=255, blank=True, default="")
    context_label = models.CharField(max_length=255, blank=True, default="")
    # LTI NRPS: members endpoint for this context.
    nrps_members_url = models.URLField(max_length=2048, blank=True, default="")
    # LTI AGS: lineitems collection endpoint for this context.
    ags_lineitems_url = models.URLField(max_length=2048, blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="lti_course_links",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    last_launch_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("course__name",)
        constraints = (
            models.UniqueConstraint(
                fields=("deployment", "context_id"), name="unique_lti_context_link"
            ),
        )

    def __str__(self) -> str:
        return f"{self.course.name} ↔ {self.deployment.name}:{self.context_id}"


class LtiLineItem(models.Model):
    """An AGS lineitem created for a CornMark assignment.

    The AGS lineitem ``id`` is a platform URL that can exceed
    ``Assignment.external_assignment_id``'s 255-char cap, so the link is
    stored here and the assignment carries the short ``lti-li-<pk>`` key
    (ADR 0096).
    """

    link = models.ForeignKey(LtiCourseLink, on_delete=models.CASCADE, related_name="line_items")
    assignment = models.OneToOneField(
        "lms.Assignment",
        on_delete=models.CASCADE,
        related_name="lti_line_item",
        null=True,
        blank=True,
    )
    lineitem_id = models.URLField(max_length=2048)
    label = models.CharField(max_length=255)
    score_maximum = models.DecimalField(max_digits=8, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("link", "lineitem_id"), name="unique_link_lineitem"),
        )

    def __str__(self) -> str:
        return f"{self.label} ({self.lineitem_id})"
