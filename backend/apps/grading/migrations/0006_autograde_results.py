from django.db import migrations, models
from django.utils import timezone


def grade_existing_drafts(apps, schema_editor):
    """Results are always graded on save now; flip legacy drafts so they
    do not block review approval forever (no UI path remains to grade
    them). ``graded_at`` falls back to the row's last update time."""
    GradingResult = apps.get_model("grading", "GradingResult")
    now = timezone.now()
    for result in GradingResult.objects.filter(status="draft"):
        result.status = "graded"
        result.graded_at = result.updated_at or now
        result.save(update_fields=["status", "graded_at"])


class Migration(migrations.Migration):
    dependencies = [
        ("grading", "0005_exportbatch_exportitem"),
    ]

    operations = [
        # Default flips to graded so no ORM-level create can produce a
        # draft; the DRAFT choice stays for reading any legacy rows.
        migrations.AlterField(
            model_name="gradingresult",
            name="status",
            field=models.CharField(
                choices=[("draft", "Draft"), ("graded", "Graded")],
                default="graded",
                max_length=10,
            ),
        ),
        migrations.RunPython(grade_existing_drafts, migrations.RunPython.noop),
    ]
