import uuid

from django.db import migrations, models


def backfill_public_id(apps, schema_editor):
    QuizQuestionOption = apps.get_model("quizzes", "QuizQuestionOption")
    for option in QuizQuestionOption.objects.all().iterator():
        option.public_id = uuid.uuid4()
        option.save(update_fields=["public_id"])


class Migration(migrations.Migration):
    dependencies = [
        ("quizzes", "0009_quizexportitem_needs_reexport_quizregraderequest_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="quizquestionoption",
            name="public_id",
            field=models.UUIDField(null=True),
        ),
        migrations.RunPython(backfill_public_id, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="quizquestionoption",
            name="public_id",
            field=models.UUIDField(default=uuid.uuid4, unique=True),
        ),
    ]
