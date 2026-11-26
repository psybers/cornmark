# Generated manually for ADR 0046: replace the three function-only
# show_* booleans with the per-kind ``revealed_fields`` list.

from django.db import migrations, models


def _backfill_revealed_fields(apps, schema_editor):
    """Map the old function-test flags onto the new field vocabulary."""
    ProjectTest = apps.get_model("projects", "ProjectTest")
    for test in ProjectTest.objects.all().iterator():
        fields = []
        if test.show_arguments:
            fields.append("arguments")
        if test.show_expected:
            fields.append("expected")
        if test.show_actual:
            fields.append("actual")
        if fields:
            ProjectTest.objects.filter(pk=test.pk).update(revealed_fields=sorted(fields))


class Migration(migrations.Migration):

    dependencies = [
        ("projects", "0008_projectversion_environment"),
    ]

    operations = [
        migrations.AddField(
            model_name="projecttest",
            name="revealed_fields",
            field=models.JSONField(
                blank=True,
                default=list,
                help_text=(
                    "Detail fields revealed to students for a visible test; "
                    "validated against REVEALED_FIELDS[kind] at authoring time."
                ),
            ),
        ),
        migrations.AlterField(
            model_name="projecttest",
            name="visibility",
            field=models.CharField(
                choices=[
                    ("visible", "Visible to students"),
                    ("hidden", "Hidden from students"),
                ],
                default="hidden",
                max_length=20,
            ),
        ),
        migrations.RunPython(_backfill_revealed_fields, migrations.RunPython.noop),
        migrations.RemoveField(model_name="projecttest", name="show_arguments"),
        migrations.RemoveField(model_name="projecttest", name="show_expected"),
        migrations.RemoveField(model_name="projecttest", name="show_actual"),
    ]
