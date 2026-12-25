from django.apps import AppConfig


class AssessmentPackagesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.assessment_packages"
    label = "assessment_packages"

    def ready(self) -> None:
        # Registers portable export/import job kinds with apps.jobs.registry.
        import apps.assessment_packages.services  # noqa: F401
