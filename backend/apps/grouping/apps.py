from django.apps import AppConfig


class GroupingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.grouping"
    label = "grouping"

    def ready(self) -> None:
        # Registers the answer-grouping job kind with apps.jobs.registry.
        import apps.grouping.services  # noqa: F401
