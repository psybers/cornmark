"""Clear rubric configuration stranded on non-leaf questions.

Before the leaf→parent guard, a leaf with rubric entries/config could
gain children; the config then became unreachable (rubric endpoints are
leaf-only) and could silently reactivate if the children were later
deleted. Outline services now reject that transition, so this migration
removes the stranded state: entries on questions that have children are
deleted and the leaf-scoped fields reset to defaults. Irreversible —
the stranded data was unreachable through the API anyway.
"""

from django.db import migrations


def clear_stranded_rubric(apps, schema_editor):
    Question = apps.get_model("assignments", "Question")
    RubricEntry = apps.get_model("assignments", "RubricEntry")
    parents = Question.objects.filter(children__isnull=False).distinct()
    RubricEntry.objects.filter(question__in=parents).delete()
    parents.update(
        scoring_mode="additive",
        manual_base=None,
        allow_negative=False,
        allow_over_max=False,
    )


class Migration(migrations.Migration):
    dependencies = [
        ("assignments", "0003_question_allow_negative_question_allow_over_max_and_more"),
    ]

    operations = [
        migrations.RunPython(clear_stranded_rubric, migrations.RunPython.noop),
    ]
