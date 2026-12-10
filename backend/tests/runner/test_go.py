"""Unit tests for the Go language runtime and module dependency policy."""

import os
from pathlib import Path

import pytest

from cornmark_runner import gomoddeps
from cornmark_runner.languages import get_language
from cornmark_runner.languages.base import LanguageError, LanguageRuntime
from cornmark_runner.requirements import RequirementsError
from cornmark_runner.service import RunnerConfig


def _go() -> LanguageRuntime:
    return get_language("go")


# --- gomoddeps.py module spec policy --------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "github.com/stretchr/testify@v1.10.0",
        "golang.org/x/mod@v0.21.0",
        "gopkg.in/yaml.v3@v3.0.1",
        "github.com/foo/bar@v0.0.0-20191109021931-daa7c04131f5",
        "example.com/mod@v1.2.3-rc.1+incompatible",
    ],
)
def test_gomoddeps_accepts_pinned_modules(line: str) -> None:
    assert gomoddeps.validate_dependencies(line) == [line]


@pytest.mark.parametrize(
    "line",
    [
        "github.com/stretchr/testify",  # unpinned
        "github.com/stretchr/testify@latest",  # dist-tag, not semver
        "github.com/stretchr/testify@v1",  # not full semver
        "https://evil.example/x.zip",  # URL
        "git+ssh://git@evil/x.git",  # git spec
        "github.com/x/y@v1.0.0; rm -rf /",  # shell metachar
        "../relative@v1.0.0",  # relative path
        "/abs@v1.0.0",  # absolute path
        "github.com/x y@v1.0.0",  # whitespace
        "github.com/x/y@v1.0.0 extra",  # whitespace in version
        "localhost/mod@v1.0.0",  # no dot in first segment
        "github.com/x/y@v1.0.0`id`",  # backtick
        "-mod=mod",  # option
    ],
)
def test_gomoddeps_rejects_unsafe_lines(line: str) -> None:
    with pytest.raises(RequirementsError):
        gomoddeps.validate_dependencies(line)


def test_gomoddeps_skips_blank_and_comment_lines() -> None:
    assert gomoddeps.validate_dependencies("\n# comment\ngithub.com/x/y@v1.0.0  # trailing\n") == [
        "github.com/x/y@v1.0.0"
    ]


def test_gomoddeps_rejects_multiline_option() -> None:
    with pytest.raises(RequirementsError):
        gomoddeps.validate_dependencies("-mod=mod\ngithub.com/x/y@v1.0.0")


def test_gomoddeps_rejects_line_continuation() -> None:
    with pytest.raises(RequirementsError):
        gomoddeps.validate_dependencies("github.com/x/y@v1.0.0 \\\nextra")


def test_gomoddeps_rejects_oversize_payload() -> None:
    with pytest.raises(RequirementsError):
        gomoddeps.validate_dependencies("github.com/x/y@v1.0.0\n" * 200000)


def test_gomoddeps_dependency_key_strips_version() -> None:
    assert gomoddeps.dependency_key("GitHub.com/X/Y@v1.0.0") == "github.com/x/y"
    assert gomoddeps.dependency_key("github.com/x/y@v2") == "github.com/x/y"


# --- GoRuntime hooks -------------------------------------------------------


def test_go_runtime_registered() -> None:
    rt = _go()
    assert rt.name == "go"
    assert rt.is_source_member("main.go")
    assert rt.is_source_member("cmd/app/main.go")
    assert rt.is_source_member("UPPER.GO")
    assert not rt.is_source_member("main.go.txt")


def test_go_runtime_version() -> None:
    assert _go().validate_runtime_version("1.25") == "1.25"
    with pytest.raises(LanguageError):
        _go().validate_runtime_version("1.25.3")
    with pytest.raises(LanguageError):
        _go().validate_runtime_version("latest")


def test_go_entrypoint_rules() -> None:
    rt = _go()
    assert rt.validate_entrypoint("main.go") == "main.go"
    assert rt.validate_entrypoint("cmd/app/main.go") == "cmd/app/main.go"
    for bad in ("../main.go", "/abs.go", "main.go.txt", "main_test.go", "dir/", "a\\b.go"):
        with pytest.raises(LanguageError):
            rt.validate_entrypoint(bad)


def test_go_requirements_delegate_to_gomoddeps() -> None:
    rt = _go()
    assert rt.validate_requirements("github.com/x/y@v1.0.0") == ["github.com/x/y@v1.0.0"]
    with pytest.raises(LanguageError):
        rt.validate_requirements("https://evil.example/x.zip")
    assert rt.requirements_filename() == "dependencies.txt"
    assert "github.com/x/y@v1.0.0" in rt.requirements_text(["github.com/x/y@v1.0.0"])


def test_go_images() -> None:
    rt = _go()
    cfg = RunnerConfig()
    assert rt.sandbox_image(cfg, "1.25") == "cornmark-runner-sandbox:go1.25"
    assert rt.sandbox_dockerfile() == "backend/sandbox.go.Dockerfile"
    tag = rt.environment_image_tag(cfg, "1.25", ["github.com/x/y@v1.0.0"], "sha256:abc")
    assert tag.startswith("cornmark-runner-env:go1.25-")
    assert tag == rt.environment_image_tag(cfg, "1.25", ["github.com/x/y@v1.0.0"], "sha256:abc")
    assert tag != rt.environment_image_tag(cfg, "1.25", ["github.com/x/y@v2.0.0"], "sha256:abc")


def test_go_compile_argv_runs_go_build() -> None:
    argv = _go().compile_argv(src_dir="/work/src", build_dir="/work/build")
    assert argv is not None
    script = argv[-1]
    assert "go build ./..." in script and "/work/build" in script


def test_go_exec_argv_and_env() -> None:
    rt = _go()
    argv = rt.exec_argv()
    assert argv[0] == "python3"
    assert argv[1].endswith("go_harness.py")
    env = rt.exec_env()
    assert any(e.startswith("PYTHONPATH=/opt/cornmark") for e in env)
    path = next(e for e in env if e.startswith("PATH="))
    assert "/usr/local/go/bin" in path


def test_go_package_script_mentions_go_mod_and_proxy() -> None:
    script = _go().package_install_script(RunnerConfig(), system_site=True, extra_requirements=[])
    assert "go mod download" in script and "goenv.py" in script
    assert "proxy.golang.org" in script and "/work/gomodcache" in script
    assert "instructor-deps.txt" in script and "go.sum" in script


def test_go_package_script_extra_requirements() -> None:
    script = _go().package_install_script(
        RunnerConfig(), system_site=False, extra_requirements=["github.com/x/y@v1.0.0"]
    )
    assert "extra-deps.txt" in script and "github.com/x/y@v1.0.0" in script


def test_go_env_build_script_outputs_opt_go() -> None:
    script = _go().environment_build_script(RunnerConfig(), ["github.com/x/y@v1.0.0"])
    assert "/opt/cornmark-go" in script and "freeze.txt" in script


def test_go_run_env_bind_points_at_gomodcache(tmp_path: Path) -> None:
    rt = _go()
    assert rt.run_env_bind(tmp_path) is None
    cache = tmp_path / "gomodcache"
    cache.mkdir()
    assert rt.run_env_bind(tmp_path) == (str(cache), "/work/gomodcache:ro")


def test_go_test_runner_requirement_none() -> None:
    assert _go().test_runner_requirement(RunnerConfig()) is None


def test_goenv_copy_sources_preserves_existing_dst(tmp_path: Path) -> None:
    """``_copy_sources`` must clear ``dst``'s contents without removing
    ``dst`` itself — the compile stage mounts ``/work/build`` as a bind
    mount under a read-only ``/work``, where ``rmtree(dst)`` fails with
    EROFS (live-suite regression)."""
    from cornmark_runner import goenv

    src = tmp_path / "src"
    dst = tmp_path / "build"
    src.mkdir()
    dst.mkdir()
    (src / "calc.go").write_text("package main\n")
    (src / "go.mod").write_text("module student\n")
    (src / "sub").mkdir()
    (src / "sub" / "x.go").write_text("package main\n")
    (dst / "stale.txt").write_text("old")
    inode = dst.stat().st_ino

    goenv._copy_sources(src, dst)

    assert dst.stat().st_ino == inode
    assert (dst / "calc.go").is_file()
    assert (dst / "sub" / "x.go").is_file()
    assert not (dst / "go.mod").exists()
    assert not (dst / "stale.txt").exists()


def test_goenv_copy_sources_does_not_preserve_metadata(tmp_path: Path) -> None:
    """The copy must not copystat the pre-created build directory.

    In the sandbox ``/work/build`` is a writable bind mount owned by the
    runner host user, not by sandbox user 65534. Preserving directory
    metadata there raises EPERM even though file writes are permitted.
    """
    from cornmark_runner import goenv

    src = tmp_path / "src"
    dst = tmp_path / "build"
    src.mkdir()
    dst.mkdir()
    source_file = src / "calc.go"
    source_file.write_text("package main\n")
    old_time = 946684800
    os.utime(src, (old_time, old_time))
    os.utime(source_file, (old_time, old_time))

    goenv._copy_sources(src, dst)

    assert int(dst.stat().st_mtime) != old_time
    assert int((dst / "calc.go").stat().st_mtime) != old_time
