"""Unit tests for the Racket language runtime and catalog-package policy."""

from pathlib import Path

import pytest

from cornmark_runner import racketpkgs
from cornmark_runner.languages import get_language
from cornmark_runner.languages.base import LanguageError, LanguageRuntime
from cornmark_runner.requirements import RequirementsError
from cornmark_runner.service import RunnerConfig


def _racket() -> LanguageRuntime:
    return get_language("racket")


# --- racketpkgs.py dependency policy ---------------------------------------

_SHA1 = "a" * 40
_SHA256 = "b" * 64


@pytest.mark.parametrize(
    "line",
    [
        "data",
        "math-lib",
        "rackunit-lib",
        "author/pkg",
        "some-pkg_1.2",
        f"data:{_SHA1}",
        f"math-lib:{_SHA256.upper()}",
    ],
)
def test_racketpkgs_accepts_catalog_names(line: str) -> None:
    assert racketpkgs.validate_dependencies(line) == [line.lower() if ":" in line else line]


def test_racketpkgs_normalizes_checksum_case() -> None:
    lines = racketpkgs.validate_dependencies(f"data:{_SHA1.upper()}")
    assert lines == [f"data:{_SHA1}"]


@pytest.mark.parametrize(
    "line",
    [
        "-Dfoo=bar",  # leading dash → option
        "--auto",  # flag
        "https://evil.example/x",  # URL
        "git+https://github.com/x/y",  # git source syntax
        "pkg:foo@1.0",  # pkg reference
        "file:../local",  # file source
        "dir:./path",  # dir source
        "pkg@1.0",  # @-reference
        "foo bar",  # whitespace
        "foo;rm -rf /",  # shell metachar
        "foo`id`",  # backtick
        "foo$HOME",  # variable expansion
        "foo\\bar",  # backslash
        "../evil",  # path traversal segment
        "./foo",  # dot segment
        "foo:abc",  # bad checksum length
        "foo:zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz",  # non-hex
        "foo:",  # empty checksum
        ":foo",  # empty name
    ],
)
def test_racketpkgs_rejects_unsafe_lines(line: str) -> None:
    with pytest.raises(RequirementsError):
        racketpkgs.validate_dependencies(line)


def test_racketpkgs_rejects_multiline_option() -> None:
    with pytest.raises(RequirementsError):
        racketpkgs.validate_dependencies("--auto\ndata")


def test_racketpkgs_rejects_oversize_payload() -> None:
    with pytest.raises(RequirementsError):
        racketpkgs.validate_dependencies("data\n" * 30000)


def test_racketpkgs_normalizes_and_renders() -> None:
    lines = racketpkgs.validate_dependencies("  data  # a comment\n\nmath-lib\n")
    assert lines == ["data", "math-lib"]
    text = racketpkgs.dependencies_to_text(lines)
    assert "data" in text and text.endswith("\n")
    assert racketpkgs.dependency_key("Data:deadbeef") == "data"


# --- RacketRuntime hooks -----------------------------------------------------


def test_racket_runtime_registered() -> None:
    rt = _racket()
    assert rt.name == "racket"
    assert rt.is_source_member("src/main.rkt")
    assert rt.is_source_member("MAIN.RKT")
    assert not rt.is_source_member("main.py")
    assert not rt.is_source_member("main.rkt.bak")


def test_racket_runtime_version() -> None:
    assert _racket().validate_runtime_version("9.3") == "9.3"
    assert _racket().validate_runtime_version("8.11.1.5") == "8.11.1.5"
    with pytest.raises(LanguageError):
        _racket().validate_runtime_version("latest")
    with pytest.raises(LanguageError):
        _racket().validate_runtime_version("9.3;rm -rf /")


def test_racket_entrypoint_rules() -> None:
    rt = _racket()
    assert rt.validate_entrypoint("main.rkt") == "main.rkt"
    assert rt.validate_entrypoint("src/calc/add.rkt") == "src/calc/add.rkt"
    for bad in (
        "/abs/main.rkt",
        "../main.rkt",
        "src/../main.rkt",
        "main.py",
        "main.rkt\\x",
        "a b.rkt",
        "",
    ):
        with pytest.raises(LanguageError):
            rt.validate_entrypoint(bad)


def test_racket_requirements_delegate_to_racketpkgs() -> None:
    rt = _racket()
    assert rt.validate_requirements("data") == ["data"]
    with pytest.raises(LanguageError):
        rt.validate_requirements("https://evil.example/x")
    assert rt.requirements_filename() == "dependencies.txt"
    assert "data" in rt.requirements_text(["data"])


def test_racket_images() -> None:
    rt = _racket()
    cfg = RunnerConfig()
    assert rt.sandbox_image(cfg, "9.3") == "cornmark-runner-sandbox:racket9.3"
    assert rt.sandbox_dockerfile() == "backend/sandbox.racket.Dockerfile"
    tag = rt.environment_image_tag(cfg, "9.3", ["data"], "sha256:abc")
    assert tag.startswith("cornmark-runner-env:racket9.3-")
    # Same inputs → same tag; different reqs → different tag.
    assert tag == rt.environment_image_tag(cfg, "9.3", ["data"], "sha256:abc")
    assert tag != rt.environment_image_tag(cfg, "9.3", ["math-lib"], "sha256:abc")


def test_racket_compile_argv_uses_raco_make() -> None:
    argv = _racket().compile_argv(src_dir="/work/src", build_dir="/work/build")
    assert argv is not None
    script = argv[-1]
    assert "raco make" in script and "/work/src" in script and "/work/build" in script
    # The build directory is a pre-created writable bind mount not owned
    # by the sandbox user; copying must not preserve directory metadata.
    assert "cp -R /work/src/. /work/build/" in script
    assert "cp -a /work/src/. /work/build/" not in script


def test_racket_exec_argv_and_env() -> None:
    rt = _racket()
    argv = rt.exec_argv()
    assert argv[0] == "python3"
    assert argv[1].endswith("racket_harness.py")
    env = rt.exec_env()
    assert any(e.startswith("PYTHONPATH=/opt/cornmark") for e in env)
    assert "PLTADDONDIR=/work/racketpkgs" in env
    assert "HOME=/tmp" in env


def test_racket_package_script_mentions_raco_pkg_and_proxy() -> None:
    script = _racket().package_install_script(
        RunnerConfig(), system_site=True, extra_requirements=[]
    )
    assert "raco pkg install" in script and "--scope user" in script
    # HTTP(S)_PROXY are honored natively by raco pkg / net/url — no
    # settings-file fragment is needed (unlike Maven).
    assert "PLTADDONDIR=/work/racketpkgs" in script
    assert "/work/dependencies.txt" in script


def test_racket_env_build_script_outputs_freeze() -> None:
    script = _racket().environment_build_script(RunnerConfig(), ["data"])
    assert "--scope installation" in script
    assert "freeze.txt" in script
    assert "/work/dependencies.txt" in script


def test_racket_run_env_bind_points_at_work_pkgs(tmp_path: Path) -> None:
    rt = _racket()
    assert rt.run_env_bind(tmp_path) is None
    pkgs = tmp_path / "racketpkgs"
    pkgs.mkdir()
    assert rt.run_env_bind(tmp_path) == (str(pkgs), "/work/racketpkgs:ro")
