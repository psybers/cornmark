"""Unit tests for the Java language runtime and Maven coordinate policy."""

import os
import subprocess
from pathlib import Path

import pytest

from cornmark_runner import maven
from cornmark_runner.languages import get_language
from cornmark_runner.languages import java as java_module
from cornmark_runner.languages.base import LanguageError, LanguageRuntime
from cornmark_runner.requirements import RequirementsError
from cornmark_runner.service import RunnerConfig


def _java() -> LanguageRuntime:
    return get_language("java")


# --- maven.py coordinate policy -------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "com.google.guava:guava:33.4.8-jre",
        "org.junit.jupiter:junit-jupiter:6.1.2",
        "com.example:lib:1.0:tests",
        "a.b:c_d-e.f:2.0-SNAPSHOT",
    ],
)
def test_maven_accepts_plain_coordinates(line: str) -> None:
    assert maven.validate_dependencies(line) == [line]


@pytest.mark.parametrize(
    "line",
    [
        "-Dfoo=bar:com.x:y:1",  # leading dash → option
        "https://evil.example/x.jar",  # URL
        "com.x:y:1; rm -rf /",  # shell metachar
        "com.x:y",  # too few segments
        "com.x:y:1:classifier:extra",  # too many segments
        "com x:y:1",  # whitespace in groupId
        "group:artifact:",  # empty version
        ":artifact:1.0",  # empty groupId
        "com.x:y:1$HOME",  # banned char
        "com.x:y:1 `id`",  # backtick
    ],
)
def test_maven_rejects_unsafe_lines(line: str) -> None:
    with pytest.raises(RequirementsError):
        maven.validate_dependencies(line)


def test_maven_rejects_multiline_option() -> None:
    with pytest.raises(RequirementsError):
        maven.validate_dependencies("--settings /tmp/evil.xml\ncom.x:y:1")


def test_maven_rejects_oversize_payload() -> None:
    with pytest.raises(RequirementsError):
        maven.validate_dependencies("com.x:y:1\n" * 40000)


def test_maven_normalizes_and_renders() -> None:
    lines = maven.validate_dependencies("  com.x:y:1  \n\ncom.a:b:2\n")
    assert lines == ["com.x:y:1", "com.a:b:2"]
    text = maven.dependencies_to_text(lines)
    assert "com.x:y:1" in text and text.endswith("\n")
    assert maven.dependency_key("Com.X:Y:1") == "Com.X:Y"


# --- JavaRuntime hooks -----------------------------------------------------


def test_java_runtime_registered() -> None:
    rt = _java()
    assert rt.name == "java"
    assert rt.is_source_member("src/com/example/Foo.java")
    assert not rt.is_source_member("Foo.py")
    assert not rt.is_source_member("Foo.JAVA.bak")


def test_java_runtime_version() -> None:
    assert _java().validate_runtime_version("25") == "25"
    with pytest.raises(LanguageError):
        _java().validate_runtime_version("25.0.1")
    with pytest.raises(LanguageError):
        _java().validate_runtime_version("latest")


def test_java_entrypoint_rules() -> None:
    rt = _java()
    assert rt.validate_entrypoint("com.example.Main") == "com.example.Main"
    assert rt.validate_entrypoint("Main") == "Main"
    for bad in ("com.example.Main.class", "../Main", "a b.C", "a..b", "/abs/Main"):
        with pytest.raises(LanguageError):
            rt.validate_entrypoint(bad)


def test_java_requirements_delegate_to_maven() -> None:
    rt = _java()
    assert rt.validate_requirements("com.x:y:1") == ["com.x:y:1"]
    with pytest.raises(LanguageError):
        rt.validate_requirements("not-a-coordinate")
    assert rt.requirements_filename() == "dependencies.txt"
    assert "com.x:y:1" in rt.requirements_text(["com.x:y:1"])


def test_java_images() -> None:
    rt = _java()
    cfg = RunnerConfig()
    assert rt.sandbox_image(cfg, "25") == "cornmark-runner-sandbox:java25"
    assert rt.sandbox_dockerfile() == "backend/sandbox.java.Dockerfile"
    tag = rt.environment_image_tag(cfg, "25", ["com.x:y:1"], "sha256:abc")
    assert tag.startswith("cornmark-runner-env:java25-")
    # Same inputs → same tag; different reqs → different tag.
    assert tag == rt.environment_image_tag(cfg, "25", ["com.x:y:1"], "sha256:abc")
    assert tag != rt.environment_image_tag(cfg, "25", ["com.x:y:2"], "sha256:abc")


def test_java_compile_argv_uses_javac() -> None:
    argv = _java().compile_argv(src_dir="/work/src", build_dir="/work/build")
    assert argv is not None
    script = argv[-1]
    assert "javac" in script and "/work/src" in script and "/work/build" in script


def test_java_exec_argv_and_env() -> None:
    rt = _java()
    argv = rt.exec_argv()
    assert argv[0] == "python3"
    assert argv[1].endswith("java_harness.py")
    env = rt.exec_env()
    assert any(e.startswith("PYTHONPATH=/opt/cornmark") for e in env)
    # Env images bake the package stage's minimal PATH via docker
    # commit; the JDK toolchain must be re-asserted for java/javac.
    path = next(e for e in env if e.startswith("PATH="))
    assert "/opt/java/openjdk/bin" in path


def test_java_package_script_mentions_maven_and_proxy() -> None:
    script = _java().package_install_script(RunnerConfig(), system_site=True, extra_requirements=[])
    assert "mvn" in script and "dependency-plugin" in script
    # Proxy config reaches Maven through a generated settings.xml —
    # the JVM/resolver ignores HTTP_PROXY and proxyHost system props.
    assert "maven-settings.xml" in script and "<proxies>" in script and "/work/libs" in script
    assert "/work/m2" in script


def _run_proxy_fragment(tmp_path: Path, proxy_env: str | None) -> tuple[str, Path]:
    """Execute the settings-generation fragment under ``sh``.

    ``/work`` is not writable on dev hosts, so the literal path is
    rewritten to a tmp file (both the redirect target and the ``-s``
    argument move together).
    """
    target = tmp_path / "maven-settings.xml"
    frag = java_module._PROXY_SETTINGS.replace("/work/maven-settings.xml", str(target))
    env = {"PATH": os.defpath}
    if proxy_env is not None:
        env["HTTPS_PROXY"] = proxy_env
    proc = subprocess.run(
        ["sh", "-c", frag + 'echo "S=$S"'],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip(), target


def test_java_proxy_fragment_writes_settings_xml(tmp_path: Path) -> None:
    s_value, target = _run_proxy_fragment(tmp_path, "http://proxy.internal:3128")
    assert s_value == f"S=-s {target}"
    xml = target.read_text()
    assert xml.count("<host>proxy.internal</host><port>3128</port>") == 2
    assert "cornmark-http" in xml and "cornmark-https" in xml


def test_java_proxy_fragment_no_proxy_env_skips_settings(tmp_path: Path) -> None:
    s_value, target = _run_proxy_fragment(tmp_path, None)
    assert s_value == "S="
    assert not target.exists()


def test_java_env_build_script_outputs_opt_libs() -> None:
    script = _java().environment_build_script(RunnerConfig(), ["com.x:y:1"])
    assert "/opt/cornmark-libs" in script
    assert "freeze.txt" in script


def test_java_run_env_bind_points_at_work_libs(tmp_path: Path) -> None:
    rt = _java()
    assert rt.run_env_bind(tmp_path) is None
    libs = tmp_path / "libs"
    libs.mkdir()
    assert rt.run_env_bind(tmp_path) == (str(libs), "/work/libs:ro")


def test_java_test_runner_requirement_none() -> None:
    # JUnit is baked into the sandbox image — nothing to install per run.
    assert _java().test_runner_requirement(RunnerConfig()) is None
