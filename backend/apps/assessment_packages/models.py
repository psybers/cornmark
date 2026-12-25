"""Portable assessment-package artifacts and per-assessment outcomes."""

from django.conf import settings
from django.db import models


class AssessmentPackageArtifact(models.Model):
    """A staged import or generated export package in private storage.

    Rows are retained as job metadata after artifact expiry; expiry
    cleanup clears ``object_key`` and deletes the bytes rather than
    deleting the audit/progress row itself. The object key is
    server-generated and never exposes user-controlled path segments.
    """

    class Kind(models.TextChoices):
        EXPORT = "export", "Generated export"
        IMPORT = "import", "Staged import"

    course = models.ForeignKey(
        "courses.Course", on_delete=models.CASCADE, related_name="assessment_package_artifacts"
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    job = models.ForeignKey(
        "jobs.Job", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    kind = models.CharField(max_length=16, choices=Kind.choices)
    object_key = models.CharField(max_length=512, blank=True, default="")
    filename = models.CharField(max_length=255, blank=True, default="")
    size_bytes = models.PositiveIntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True, default="")
    include_settings = models.BooleanField(null=True, blank=True)
    summary = models.JSONField(default=dict, blank=True)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-id")

    def __str__(self) -> str:
        return f"{self.kind} package {self.pk} for course {self.course_id}"


class AssessmentPackageImportResult(models.Model):
    """Per-assessment outcome for a portable-package import job."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"

    artifact = models.ForeignKey(
        AssessmentPackageArtifact,
        on_delete=models.CASCADE,
        related_name="import_results",
    )
    job_item = models.OneToOneField(
        "jobs.JobItem", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    assessment_key = models.CharField(max_length=64)
    assessment_kind = models.CharField(max_length=32)
    assessment_name = models.CharField(max_length=255)
    target_assignment = models.ForeignKey(
        "lms.Assignment", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    error = models.TextField(blank=True, default="")
    created_object_id = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("id",)
        constraints = (
            models.UniqueConstraint(
                fields=("artifact", "assessment_key"), name="uniq_import_result_assessment"
            ),
        )

    def __str__(self) -> str:
        return f"{self.assessment_name}: {self.status}"
