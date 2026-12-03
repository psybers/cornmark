"""Unit tests for the Kotlin language runtime (ADR 0104)."""

from pathlib import Path

import pytest

from cornmark_runner import kotlin_harness, maven
from cornmark_runner.languages import get_language
from cornmark_runner.languages.base import LanguageError, LanguageRuntime
from cornmark_runner.service import RunnerConfig


def _kotlin() -> LanguageRuntime:
    return get_language("kotlin")


# --- KotlinRuntime contract hooks ----------------------------------------


def test_kotlin_runtime_registered() -> None:
    rt = _kotlin()
    assert rt.name == "kotlin"
    assert rt.is_source_member("src/com/example/Main.kt")
    assert rt.is_source_member("UPPER.KT")
    assert not rt.is_source_member("Main.java")
    assert not rt.is_source_member("Main.kts")
    assert not rt.is_source_member("Main.kt.bak")


def test_kotlin_runtime_version() -> None:
    assert _kotlin().validate_runtime_version("2.4.21") == "2.4.21"
    for bad in ("2.4", "2.4.21.1", "latest", "v2.4.21", ""):
        with pytest.raises(LanguageError):
            _kotlin().validate_runtime_version(bad)


def test_kotlin_entrypoint_rules() -> None:
    rt = _kotlin()
    assert rt.validate_entrypoint("com.example.MainKt") == "com.example.MainKt"
    assert rt.validate_entrypoint("Main") == "Main"
    for bad in ("com.example.Main.class", "../Main", "a b.C", "a..b", "/abs/Main"):
        with pytest.raises(LanguageError):
            rt.validate_entrypoint(bad)


def test_kotlin_requirements_delegate_to_maven() -> None:
    rt = _kotlin()
    assert rt.validate_requirements("com.x:y:1") == ["com.x:y:1"]
    with pytest.raises(LanguageError):
        rt.validate_requirements("not-a-coordinate")
    assert rt.requirements_filename() == "dependencies.txt"
    assert "com.x:y:1" in rt.requirements_text(["com.x:y:1"])
    assert maven.dependency_key("Com.X:Y:1") == "Com.X:Y"


def test_kotlin_images() -> None:
    rt = _kotlin()
    cfg = RunnerConfig()
    assert rt.sandbox_image(cfg, "2.4.21") == "cornmark-runner-sandbox:kotlin2.4.21"
    assert rt.sandbox_image(RunnerConfig(kotlin_image_template="img:kt{version}"), "2.4.21") == (
        "img:kt2.4.21"
    )
    assert rt.sandbox_dockerfile() == "backend/sandbox.kotlin.Dockerfile"
    tag = rt.environment_image_tag(cfg, "2.4.21", ["com.x:y:1"], "sha256:abc")
    assert tag.startswith("cornmark-runner-env:kotlin2.4.21-")
    assert tag == rt.environment_image_tag(cfg, "2.4.21", ["com.x:y:1"], "sha256:abc")
    assert tag != rt.environment_image_tag(cfg, "2.4.21", ["com.x:y:2"], "sha256:abc")
    # Distinct prefix from Java — env images never collide.
    java_tag = get_language("java").environment_image_tag(cfg, "25", ["com.x:y:1"], "sha256:abc")
    assert java_tag.startswith("cornmark-runner-env:java25-")
    assert tag != java_tag


def test_kotlin_config_image_template_env() -> None:
    cfg = RunnerConfig.from_env({"RUNNER_KOTLIN_IMAGE_TEMPLATE": "example.com/kt:{version}"})
    assert cfg.kotlin_image_template == "example.com/kt:{version}"
    assert _kotlin().sandbox_image(cfg, "2.4.21") == "example.com/kt:2.4.21"


def test_kotlin_compile_argv_uses_kotlinc() -> None:
    argv = _kotlin().compile_argv(src_dir="/work/src", build_dir="/work/build")
    assert argv is not None
    script = argv[-1]
    assert "kotlinc" in script and "/work/src" in script and "/work/build" in script
    # kotlinc has no classpath wildcard support — the script enumerates jars.
    assert "-no-stdlib" in script and "-no-reflect" in script
    assert "/opt/kotlinc/lib/kotlin-stdlib.jar" in script


def test_kotlin_exec_argv_and_env() -> None:
    rt = _kotlin()
    argv = rt.exec_argv()
    assert argv[0] == "python3"
    assert argv[1].endswith("kotlin_harness.py")
    env = rt.exec_env()
    assert any(e.startswith("PYTHONPATH=/opt/cornmark") for e in env)
    path = next(e for e in env if e.startswith("PATH="))
    assert "/opt/java/openjdk/bin" in path
    assert "/opt/kotlinc/bin" in path
    assert "/opt/maven/bin" in path


def test_kotlin_package_scripts_match_java() -> None:
    rt = _kotlin()
    cfg = RunnerConfig()
    script = rt.package_install_script(cfg, system_site=True, extra_requirements=[])
    assert "mvn" in script and "dependency-plugin" in script
    assert "maven-settings.xml" in script and "/work/libs" in script
    env_script = rt.environment_build_script(cfg, ["com.x:y:1"])
    assert "/opt/cornmark-libs" in env_script and "freeze.txt" in env_script


def test_kotlin_test_runner_requirement_none() -> None:
    # JUnit is baked into the sandbox image — nothing to install per run.
    assert _kotlin().test_runner_requirement(RunnerConfig()) is None


def test_kotlin_run_env_bind_points_at_work_libs(tmp_path: Path) -> None:
    rt = _kotlin()
    assert rt.run_env_bind(tmp_path) is None
    libs = tmp_path / "libs"
    libs.mkdir()
    assert rt.run_env_bind(tmp_path) == (str(libs), "/work/libs:ro")


def test_kotlin_declared_class_handles_kotlin_modifiers() -> None:
    assert kotlin_harness._declared_class("package com.example\n\nannotation class Marker\n") == (
        "com.example.Marker",
        "Marker",
    )
    assert kotlin_harness._declared_class(
        "package com.example\n\nenum class Direction { NORTH }\n"
    ) == ("com.example.Direction", "Direction")
    assert kotlin_harness._declared_class(
        "// class CommentedOut\nclass CalcTest {\n    @Test fun works() {}\n}\n"
    ) == ("CalcTest", "CalcTest")
