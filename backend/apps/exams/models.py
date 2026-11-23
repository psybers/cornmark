"""Exam template models (P03-02, PLAN.md §3, ADR 0007).

An ``ExamTemplate`` binds one ``Assignment`` to the uploaded-scan
ingestion mode. ``TemplateRevision`` rows are immutable snapshots: the
blank PDF object key, page geometry, instructor-marked identity
regions, and processing settings are fixed at creation. Any change —
new blank PDF, adjusted regions, or new rotation/alignment settings —
creates the next revision; batches/candidates pin the revision they were
split against (P03-03), and reprocessing proposals are P03-06.
"""

from django.conf import settings as django_settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.jobs.models import Job
from apps.lms.models import Assignment


class RegionKind(models.TextChoices):
    NAME = "name", _("Name")
    ID = "id", _("ID")
    # Per-question grading regions frame the workspace default view;
    # they carry a ``question_id`` and are never identity/OCR evidence.
    QUESTION = "question", _("Question")


class TemplateRevision(models.Model):
    """One immutable version of an exam template's setup.

    ``regions`` is a JSON list of ``{kind, page, rect}`` entries where
    ``rect`` is ``[x, y, width, height]`` in normalized page coordinates
    (0-1, origin top-left). ``settings`` carries bounded processing
    options (currently ``rotation_degrees`` for crop alignment).
    ``page_dimensions`` records each page's MediaBox size in points so
    normalized regions map to pixels deterministically.
    """

    template = models.ForeignKey(
        "exams.ExamTemplate", on_delete=models.CASCADE, related_name="revisions"
    )
    revision = models.PositiveIntegerField()
    object_key = models.CharField(max_length=512)
    sha256 = models.CharField(max_length=64)
    page_count = models.PositiveIntegerField()
    page_dimensions = models.JSONField(default=list)
    regions = models.JSONField(default=list)
    settings = models.JSONField(default=dict)
    # Processing pipeline version pin (OCR/render settings), distinct
    # from the template revision number.
    processing_version = models.CharField(max_length=64, default="p03-02")
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-revision",)
        constraints = (
            models.UniqueConstraint(
                fields=("template", "revision"), name="unique_template_revision"
            ),
        )

    def __str__(self) -> str:
        return f"{self.template} revision {self.revision}"


class ExamTemplate(models.Model):
    """Uploaded-scan exam configuration for one assignment."""

    assignment = models.OneToOneField(
        Assignment, on_delete=models.CASCADE, related_name="exam_template"
    )
    current_revision = models.ForeignKey(
        TemplateRevision,
        on_delete=models.PROTECT,
        related_name="+",
        null=True,
        blank=True,
    )
    created_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"Exam template for {self.assignment}"


class BatchStatus(models.TextChoices):
    QUEUED = "queued", _("Queued")
    PROCESSING = "processing", _("Processing")
    READY = "ready", _("Ready")
    FAILED = "failed", _("Failed")


class ScanBatch(models.Model):
    """One uploaded scan PDF batch for an exam template (P03-03).

    The original scan is stored privately and never rewritten; packets
    are derived from it. ``page_count`` must be a positive multiple of
    the template's page count — non-divisible batches are rejected at
    upload. ``sha256`` deduplicates re-uploads per template.
    """

    template = models.ForeignKey(
        ExamTemplate, on_delete=models.CASCADE, related_name="scan_batches"
    )
    uploaded_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    object_key = models.CharField(max_length=512)
    sha256 = models.CharField(max_length=64)
    original_filename = models.CharField(max_length=255, blank=True)
    page_count = models.PositiveIntegerField()
    page_dimensions = models.JSONField(default=list)
    status = models.CharField(
        max_length=16, choices=BatchStatus.choices, default=BatchStatus.QUEUED
    )
    error = models.TextField(blank=True)
    job = models.ForeignKey(Job, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    # Effective page order: a permutation of range(page_count) that
    # packets are chunked from at the template page count. Empty means
    # identity (original scan order). Corrections — including boundary
    # fixes that move pages between packets — are permutations of this
    # list; each change is audited in page_order_history.
    page_order = models.JSONField(default=list)
    page_order_history = models.JSONField(default=list)
    page_order_version = models.PositiveIntegerField(default=1)
    # The template revision/page count this batch was validated and will
    # be split against. Pinned at upload so a later template revision
    # cannot change packet size mid-flight; null only on rows created
    # before pinning (split falls back to the current revision).
    packet_size = models.PositiveIntegerField(null=True, blank=True)
    split_revision = models.ForeignKey(
        "exams.TemplateRevision",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)
        constraints = (
            models.UniqueConstraint(
                fields=("template", "sha256"), name="unique_batch_sha_per_template"
            ),
        )

    def effective_page_order(self) -> list[int]:
        """The batch page order packets are chunked from (identity if unset)."""
        order = self.page_order or list(range(self.page_count))
        return [int(p) for p in order]

    def __str__(self) -> str:
        return f"Scan batch {self.pk} ({self.status})"


class PacketStatus(models.TextChoices):
    CANDIDATE = "candidate", _("Candidate")
    CONFIRMED = "confirmed", _("Confirmed")
    EXCLUDED = "excluded", _("Excluded")


class ExamPacket(models.Model):
    """One fixed-size candidate packet split from a scan batch.

    ``page_map`` is the ordered list of source page indices (0-based,
    within the batch PDF) that make up this packet — a slice of the
    batch's ``page_order`` at the template page count. It preserves page
    order and blank pages and is the provenance record. Corrections
    regenerate the packet PDF from the batch source and append to
    ``page_map_history``.

    ``status`` tracks instructor verification (P03-04): CANDIDATE until
    confirmed to a roster enrollment or explicitly excluded with a
    reason. ``match_version`` increments on every match mutation so bulk
    operations can reject stale revisions; ``match_history`` is an
    append-only audit of confirm/exclude/override actions.
    """

    template = models.ForeignKey(
        ExamTemplate, on_delete=models.CASCADE, related_name="exam_packets"
    )
    # Denormalized from template.assignment: scopes match queries and
    # backs the partial unique constraint preventing two confirmed
    # packets mapping to the same enrollment on one assignment.
    assignment = models.ForeignKey(
        "lms.Assignment", on_delete=models.CASCADE, related_name="exam_packets"
    )
    batch = models.ForeignKey(ScanBatch, on_delete=models.CASCADE, related_name="packets")
    packet_index = models.PositiveIntegerField()
    page_map = models.JSONField(default=list)
    page_map_history = models.JSONField(default=list)
    page_order_version = models.PositiveIntegerField(default=1)
    object_key = models.CharField(max_length=512)
    sha256 = models.CharField(max_length=64)
    size_bytes = models.PositiveIntegerField(default=0)
    status = models.CharField(
        max_length=16, choices=PacketStatus.choices, default=PacketStatus.CANDIDATE
    )
    enrollment = models.ForeignKey(
        "lms.Enrollment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="exam_packets",
    )
    confirmed_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    excluded_reason = models.CharField(max_length=500, blank=True)
    excluded_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    excluded_at = models.DateTimeField(null=True, blank=True)
    match_version = models.PositiveIntegerField(default=1)
    match_history = models.JSONField(default=list)
    # OCR roster suggestion (P03-05): evidence only — a suggestion never
    # confirms a packet. ``suggested_enrollment`` is set only for a
    # unique, non-conflicting match; ``suggestion`` records the status
    # (suggested/ambiguous/unresolved), basis, reasons, and engine
    # provenance for the Verify Matches UI.
    suggested_enrollment = models.ForeignKey(
        "lms.Enrollment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    suggestion = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("batch_id", "packet_index")
        constraints = (
            models.UniqueConstraint(
                fields=("batch", "packet_index"), name="unique_packet_per_batch"
            ),
            models.UniqueConstraint(
                fields=("assignment", "enrollment"),
                condition=models.Q(status=PacketStatus.CONFIRMED)
                & ~models.Q(enrollment__isnull=True),
                name="unique_confirmed_packet_per_enrollment",
            ),
        )

    def __str__(self) -> str:
        return f"Packet {self.batch_id}/{self.packet_index}"


class IdentityRead(models.Model):
    """One OCR result for a single identity-region crop on a packet.

    Rows are replaced wholesale on each OCR run for the packet (the
    handler deletes prior reads inside its transaction), so a packet's
    reads always describe one engine/settings/template-revision
    combination. ``crop_object_key`` points at the private PNG the
    engine consumed; ``raw_text`` is the engine output verbatim and
    ``normalized_text`` the comparison form (whitespace removed,
    case-folded; leading zeros preserved). ``confidence`` is the
    engine's mean per-line recognition score — evidence for the
    instructor, never an auto-confirm signal. ``error`` records a
    per-crop failure without failing the whole packet.
    """

    packet = models.ForeignKey(ExamPacket, on_delete=models.CASCADE, related_name="identity_reads")
    ordinal = models.PositiveIntegerField()
    region = models.JSONField(default=dict)
    kind = models.CharField(max_length=16)
    page = models.PositiveIntegerField()
    crop_object_key = models.CharField(max_length=512, blank=True)
    template_revision = models.ForeignKey(
        TemplateRevision,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    raw_text = models.TextField(blank=True)
    normalized_text = models.CharField(max_length=500, blank=True)
    confidence = models.FloatField(null=True, blank=True)
    engine = models.CharField(max_length=64, blank=True)
    engine_version = models.CharField(max_length=128, blank=True)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("ordinal", "id")

    def __str__(self) -> str:
        return f"IdentityRead {self.pk} ({self.kind} p{self.page})"
