from django.apps import AppConfig


class ProjectsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.projects"
    label = "projects"

    def ready(self) -> None:
        # Registers the attempt-execution job kind (P16-02) on the
        # dedicated runner queue with apps.jobs.registry.
        import apps.projects.submissions  # noqa: F401
