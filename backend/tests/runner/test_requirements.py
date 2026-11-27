"""Tests for requirements.txt policy validation."""

import pytest

from cornmark_runner import requirements


def ok(text: str | None) -> list[str]:
    return requirements.validate_requirements(text)


@pytest.mark.parametrize(
    "text",
    [
        "requests==2.31.0\n",
        "requests>=2,<3  # comment\nflask[async]~=2.0\n",
        "pkg; python_version < '3.13'\n",
        "name-with-dash_and.dots==1.0.*\n",
        "pkg==1.0 --hash=sha256:" + "a" * 64 + "\n",
        "\n\n   \n# only comments\n",
        "",
    ],
)
def test_valid_requirements(text: str) -> None:
    assert isinstance(ok(text), list)


@pytest.mark.parametrize(
    "text",
    [
        "-e git+https://github.com/x/y\n",
        "--editable .\n",
        "git+https://github.com/x/y.git\n",
        "https://example.com/pkg.whl\n",
        "pkg @ https://example.com/pkg.whl\n",
        "pkg @ file:///etc/passwd\n",
        "file:../local/pkg\n",
        "./localpkg\n",
        "../outside\n",
        "/abs/path\n",
        "~/home/pkg\n",
        "--index-url https://evil.example.com/simple\n",
        "--extra-index-url http://evil\n",
        "-i https://evil\n",
        "--no-index\n",
        "--find-links /tmp/wheels\n",
        "-f /tmp/wheels\n",
        "-r other.txt\n",
        "--requirement other.txt\n",
        "-c constraints.txt\n",
        "--trusted-host evil.com\n",
        "pkg==1.0 --config-settings x=y\n",
        "pkg==1.0 --index-url=http://evil\n",
        "$HOME/pkg\n",
        "pkg${HOME}\n",
        "name`whoami`\n",
        "pkg==1.0 \\\n    --hash=sha256:abc\n",
    ],
)
def test_rejected_requirements(text: str) -> None:
    with pytest.raises(requirements.RequirementsError):
        ok(text)


def test_error_reports_line_number() -> None:
    with pytest.raises(requirements.RequirementsError) as excinfo:
        ok("requests==2.0\n-e evil\n")
    assert excinfo.value.line == 2


def test_none_and_empty() -> None:
    assert ok(None) == []
    assert ok("") == []


def test_requirements_to_text_roundtrip() -> None:
    lines = ok("a==1\nb>=2\n")
    assert requirements.requirements_to_text(lines) == "a==1\nb>=2\n"
