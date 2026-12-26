from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("courses", "0018_observer_access"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="courseobservergrant",
            name="observe_all",
        ),
    ]
