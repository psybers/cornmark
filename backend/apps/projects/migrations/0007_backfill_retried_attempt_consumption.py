# Generated manually — data backfill, no schema change.

from django.db import migrations
from django.db.models import Count


def backfill_retried_attempts(apps, schema_editor):
    """Mark staff-retried attempts non-consuming (ADR 0044 follow-up).

    ``retry_attempt`` now clears ``consumes_attempt`` so a retried
    attempt never counts toward the limit/cooldown. Attempts retried
    under the old code that already reached a consuming terminal state
    kept ``consumes_attempt=True``. A staff retry is identifiable
    post-hoc: it is the only path that creates a second
    ``projects.attempt_run`` Job for the same attempt (job redelivery
    reuses the same Job; regrades use ``projects.regrade``).
    """
    CodeAttempt = apps.get_model("projects", "CodeAttempt")
    Job = apps.get_model("jobs", "Job")
    prefix = "projects.attempt_run:"
    dedup_keys = (
        Job.objects.filter(dedup_key__startswith=prefix)
        .values("dedup_key")
        .annotate(n=Count("id"))
        .filter(n__gt=1)
        .values_list("dedup_key", flat=True)
    )
    attempt_ids = []
    for key in dedup_keys:
        suffix = key[len(prefix) :]
        if suffix.isdigit():
            attempt_ids.append(int(suffix))
    CodeAttempt.objects.filter(pk__in=attempt_ids).update(consumes_attempt=False)


class Migration(migrations.Migration):

    dependencies = [
        ("projects", "0006_codeattempt_consumes_attempt"),
    ]

    operations = [
        migrations.RunPython(backfill_retried_attempts, migrations.RunPython.noop),
    ]
