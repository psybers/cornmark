"""Dependency policy for C code projects: no external packages.

C has no standard package manager comparable to pip or Maven, and the
sandbox has no resolver to run one through the allowlisting proxy, so
C projects cannot declare dependencies at all (ADR 0061). Any
non-comment, non-blank line in the dependency manifest is a policy
violation — comments and blank lines are tolerated so an emptied or
annotated manifest still validates.

Both the Django adapter (``apps.projects.languages``) and the runner
runtime (``cornmark_runner.languages.c``) delegate here so authoring
and execution enforce identical policy.
"""

from cornmark_runner.requirements import RequirementsError


def _fail(message: str, *, line: int | None = None) -> None:
    raise RequirementsError(message, line=line)


def validate_dependencies(text: str | None, *, label: str = "C") -> list[str]:
    """Validate dependency text; always returns ``[]``.

    Raises :class:`RequirementsError` when the text contains anything
    other than blank lines and ``#`` comments. ``label`` names the
    language in the rejection message (``"C"``/``"C++"``/``"Prolog"``).
    """
    if text is None:
        return []
    if not isinstance(text, str):
        _fail("dependencies must be text.")
    for line_no, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        _fail(
            f"{label} projects do not support external packages; remove this line.",
            line=line_no,
        )
    return []


def dependencies_to_text(lines: list[str]) -> str:
    """Render validated lines back to manifest text (always empty)."""
    return ""


def dependency_key(line: str) -> str:
    """C has no packages; no dependency identity exists."""
    return ""
