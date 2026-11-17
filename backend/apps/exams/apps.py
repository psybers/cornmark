from django.apps import AppConfig


class ExamsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.exams"
    label = "exams"

    def ready(self) -> None:
        # Registers the exam job kinds (P03-03) with apps.jobs.registry.
        import apps.exams.services  # noqa: F401
