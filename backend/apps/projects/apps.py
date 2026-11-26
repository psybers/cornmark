from django.apps import AppConfig


class ProjectsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.projects"
    label = "projects"

    def ready(self) -> None:
        # Registers job kinds on dedicated queues with apps.jobs.registry:
        # attempt execution (P16-02), publish-triggered regrades and
        # instructor-approved Canvas export (P17-02) — all on ``runner``.
        import apps.projects.envbuild
        import apps.projects.export
        import apps.projects.regrade
        import apps.projects.submissions  # noqa: F401
