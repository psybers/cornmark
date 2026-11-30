from django.apps import AppConfig


class QuizzesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.quizzes"
    label = "quizzes"

    def ready(self) -> None:
        # Registers the ``quizzes.export`` job kind on the default
        # ``sync`` queue with apps.jobs.registry (P29-01).
        import apps.quizzes.export  # noqa: F401
