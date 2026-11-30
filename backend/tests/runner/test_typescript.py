"""Unit tests for the TypeScript language runtime (ADR 0090)."""

from pathlib import Path

import pytest

from cornmark_runner.languages import get_language
from cornmark_runner.languages.base import LanguageError, LanguageRuntime
from cornmark_runner.service import RunnerConfig


def _typescript() -> LanguageRuntime:
    return get_language("typescript")


# --- TypeScriptRuntime contract hooks ----------------------------------------


def test_typescript_runtime_registered() -> None:
    rt = _typescript()
    assert rt.name == "typescript"
    assert rt.is_source_member("src/index.ts")
    assert rt.is_source_member("mod.mts")
    assert rt.is_source_member("legacy.cts")
    assert rt.is_source_member("UPPER.TS")
    # Declaration files are types-only — never runnable source.
    assert not rt.is_source_member("types.d.ts")
    assert not rt.is_source_member("mod.d.mts")
    assert not rt.is_source_member("legacy.d.cts")
    # Plain JS is not TypeScript source (mixed archives still work —
    # .js members are copied through the compile stage).
    assert not rt.is_source_member("index.js")
    assert not rt.is_source_member("index.jsx")
    assert not rt.is_source_member("index.js.map")


def test_typescript_runtime_version_is_node_major() -> None:
    # Shares the JavaScript Node pin — the sandbox is node:<major>+tsc.
    assert _typescript().validate_runtime_version("22") == "22"
    with pytest.raises(LanguageError):
        _typescript().validate_runtime_version("22.11.0")
    with pytest.raises(LanguageError):
        _typescript().validate_runtime_version("lts")


def test_typescript_entrypoint_rules() -> None:
    rt = _typescript()
    assert rt.validate_entrypoint("src/index.ts") == "src/index.ts"
    assert rt.validate_entrypoint("cli.mts") == "cli.mts"
    assert rt.validate_entrypoint("legacy.cts") == "legacy.cts"
    # Plain-JS entrypoints are legal in mixed submissions.
    assert rt.validate_entrypoint("helper.js") == "helper.js"
    assert rt.validate_entrypoint("mod.mjs") == "mod.mjs"
    for bad in (
        "../index.ts",
        "/abs.ts",
        "index.tsx",
        "index.txt",
        "dir/",
        "types.d.ts/",
        # Declaration files are skipped by the compile stage — they can
        # never be a runnable entrypoint.
        "types.d.ts",
        "mod.d.mts",
        "legacy.d.cts",
    ):
        with pytest.raises(LanguageError):
            rt.validate_entrypoint(bad)


def test_typescript_requirements_delegate_to_jsdeps() -> None:
    rt = _typescript()
    assert rt.validate_requirements("lodash@4") == ["lodash@4"]
    with pytest.raises(LanguageError):
        rt.validate_requirements("https://evil.example/x.tgz")
    assert rt.requirements_filename() == "dependencies.txt"
    assert "lodash" in rt.requirements_text(["lodash"])


def test_typescript_images() -> None:
    rt = _typescript()
    cfg = RunnerConfig()
    assert rt.sandbox_image(cfg, "22") == "cornmark-runner-sandbox:ts22"
    assert (
        rt.sandbox_image(RunnerConfig(typescript_image_template="img:ts{version}"), "22")
        == "img:ts22"
    )
    assert rt.sandbox_dockerfile() == "backend/sandbox.typescript.Dockerfile"
    tag = rt.environment_image_tag(cfg, "22", ["lodash@4"], "sha256:abc")
    assert tag.startswith("cornmark-runner-env:ts22-")
    assert tag == rt.environment_image_tag(cfg, "22", ["lodash@4"], "sha256:abc")
    assert tag != rt.environment_image_tag(cfg, "22", ["lodash@5"], "sha256:abc")
    # Distinct prefix from JavaScript — env images never collide.
    js_tag = get_language("javascript").environment_image_tag(cfg, "22", ["lodash@4"], "sha256:abc")
    assert js_tag.startswith("cornmark-runner-env:js22-")
    assert tag != js_tag


def test_typescript_compile_argv_runs_compile_mjs() -> None:
    argv = _typescript().compile_argv(src_dir="/work/src", build_dir="/work/build")
    assert argv is not None
    assert argv[0] == "node"
    assert argv[1].endswith("tsharness/compile.mjs")
    assert argv[2:] == ["src", "/work/src", "/work/build"]


def test_typescript_exec_argv_and_env() -> None:
    rt = _typescript()
    argv = rt.exec_argv()
    assert argv[0] == "python3"
    assert argv[1].endswith("typescript_harness.py")
    env = rt.exec_env()
    assert any(e.startswith("PYTHONPATH=/opt/cornmark") for e in env)
    path = next(e for e in env if e.startswith("PATH="))
    assert "/usr/local/bin" in path


def test_typescript_package_scripts_match_javascript() -> None:
    # npm install/freeze plumbing is inherited unchanged.
    rt = _typescript()
    script = rt.package_install_script(RunnerConfig(), system_site=True, extra_requirements=[])
    assert "npm install" in script and "tools.mjs" in script
    assert "/work/node_modules" in script and "freeze.txt" in script
    env_script = rt.environment_build_script(RunnerConfig(), ["lodash@4"])
    assert "/opt/cornmark-node" in env_script and "/node_modules" in env_script


def test_typescript_test_runner_requirement_none() -> None:
    # node:test is built into the Node runtime — nothing to install per run.
    assert _typescript().test_runner_requirement(RunnerConfig()) is None


def test_typescript_run_env_bind_points_at_work_node_modules(tmp_path: Path) -> None:
    rt = _typescript()
    assert rt.run_env_bind(tmp_path) is None
    nm = tmp_path / "node_modules"
    nm.mkdir()
    assert rt.run_env_bind(tmp_path) == (str(nm), "/work/node_modules:ro")


def test_typescript_run_env_interpreter_none() -> None:
    assert _typescript().run_env_interpreter(Path("/work")) is None
