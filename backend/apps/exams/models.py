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

from apps.lms.models import Assignment


class RegionKind(models.TextChoices):
    NAME = "name", _("Name")
    ID = "id", _("ID")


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
