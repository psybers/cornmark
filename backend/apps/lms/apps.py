from django.apps import AppConfig


class LmsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.lms"
    label = "lms"

    def ready(self) -> None:
        # Registers the LMS job kinds (P02-03) with apps.jobs.registry.
        import apps.lms.sync  # noqa: F401
