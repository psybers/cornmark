"""Unit tests for the JavaScript language runtime and npm dependency policy."""

import os
import subprocess
from pathlib import Path

import pytest

from cornmark_runner import javascript_harness, jsdeps
from cornmark_runner.languages import get_language
from cornmark_runner.languages import javascript as javascript_module
from cornmark_runner.languages.base import LanguageError, LanguageRuntime
from cornmark_runner.requirements import RequirementsError
from cornmark_runner.service import RunnerConfig


def _javascript() -> LanguageRuntime:
    return get_language("javascript")


# --- jsdeps.py npm spec policy ---------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "lodash",
        "lodash@4.17.21",
        "@scope/pkg",
        "@scope/pkg@^1.2.3",
        "react@~18.2||^19.0.0",
        "typescript@next",
        "pkg@1.x",
    ],
)
def test_jsdeps_accepts_plain_specs(line: str) -> None:
    assert jsdeps.validate_dependencies(line)


@pytest.mark.parametrize(
    "line",
    [
        "-Ddev",  # leading dash → option
        "--save-dev",  # option
        "https://evil.example/x.tgz",  # URL
        "git+ssh://git@evil/x.git",  # git spec
        "file:../local",  # alias/path protocol
        "npm:other@1.0.0",  # npm alias
        "lodash@4.17.21; rm -rf /",  # shell metachar
        "../relative/path",  # relative path
        "/abs/path",  # absolute path
        "pkg name",  # whitespace
        "pkg@1.0.0 extra",  # whitespace in range
        "pkg$HOME",  # banned char
        "pkg`id`",  # backtick
        "pkg@",  # empty range
    ],
)
def test_jsdeps_rejects_unsafe_lines(line: str) -> None:
    with pytest.raises(RequirementsError):
        jsdeps.validate_dependencies(line)


def test_jsdeps_skips_blank_and_comment_lines() -> None:
    assert jsdeps.validate_dependencies("\n# comment\nlodash  # trailing\n") == ["lodash"]


def test_jsdeps_rejects_multiline_option() -> None:
    with pytest.raises(RequirementsError):
        jsdeps.validate_dependencies("--save-dev\nlodash")


def test_jsdeps_rejects_line_continuation() -> None:
    with pytest.raises(RequirementsError):
        jsdeps.validate_dependencies("lodash \\\n@4")


def test_jsdeps_rejects_oversize_payload() -> None:
    with pytest.raises(RequirementsError):
        jsdeps.validate_dependencies("a\n" * 200000)


def test_jsdeps_normalizes_case_and_renders() -> None:
    lines = jsdeps.validate_dependencies("  Lodash@4.17.21  \n\n@Scope/Pkg\n")
    assert lines == ["lodash@4.17.21", "@scope/pkg"]
    text = jsdeps.dependencies_to_text(lines)
    assert "lodash@4.17.21" in text and text.endswith("\n")


def test_jsdeps_dependency_key_strips_range() -> None:
    assert jsdeps.dependency_key("Lodash@4.17.21") == "lodash"
    assert jsdeps.dependency_key("@Scope/Pkg@^1") == "@scope/pkg"
    assert jsdeps.dependency_key("lodash") == "lodash"


# --- JavaScriptRuntime hooks -------------------------------------------------


def test_javascript_runtime_registered() -> None:
    rt = _javascript()
    assert rt.name == "javascript"
    assert rt.is_source_member("src/index.js")
    assert rt.is_source_member("mod.mjs")
    assert rt.is_source_member("legacy.cjs")
    assert rt.is_source_member("UPPER.JS")
    assert not rt.is_source_member("index.jsx")
    assert not rt.is_source_member("index.js.map")


def test_javascript_runtime_version() -> None:
    assert _javascript().validate_runtime_version("22") == "22"
    with pytest.raises(LanguageError):
        _javascript().validate_runtime_version("22.11.0")
    with pytest.raises(LanguageError):
        _javascript().validate_runtime_version("lts")


def test_javascript_entrypoint_rules() -> None:
    rt = _javascript()
    assert rt.validate_entrypoint("src/index.js") == "src/index.js"
    assert rt.validate_entrypoint("cli.mjs") == "cli.mjs"
    assert rt.validate_entrypoint("legacy.cjs") == "legacy.cjs"
    for bad in ("../index.js", "/abs.js", "index.jsx", "index.txt", "dir/"):
        with pytest.raises(LanguageError):
            rt.validate_entrypoint(bad)


def test_javascript_requirements_delegate_to_jsdeps() -> None:
    rt = _javascript()
    assert rt.validate_requirements("lodash@4") == ["lodash@4"]
    with pytest.raises(LanguageError):
        rt.validate_requirements("https://evil.example/x.tgz")
    assert rt.requirements_filename() == "dependencies.txt"
    assert "lodash" in rt.requirements_text(["lodash"])


def test_javascript_images() -> None:
    rt = _javascript()
    cfg = RunnerConfig()
    assert rt.sandbox_image(cfg, "22") == "cornmark-runner-sandbox:js22"
    assert rt.sandbox_dockerfile() == "backend/sandbox.javascript.Dockerfile"
    tag = rt.environment_image_tag(cfg, "22", ["lodash@4"], "sha256:abc")
    assert tag.startswith("cornmark-runner-env:js22-")
    assert tag == rt.environment_image_tag(cfg, "22", ["lodash@4"], "sha256:abc")
    assert tag != rt.environment_image_tag(cfg, "22", ["lodash@5"], "sha256:abc")


def test_javascript_compile_argv_is_none() -> None:
    # Interpreted language: no compilation stage.
    assert _javascript().compile_argv(src_dir="/work/src", build_dir="/work/build") is None


def test_javascript_exec_argv_and_env() -> None:
    rt = _javascript()
    argv = rt.exec_argv()
    assert argv[0] == "python3"
    assert argv[1].endswith("javascript_harness.py")
    env = rt.exec_env()
    assert any(e.startswith("PYTHONPATH=/opt/cornmark") for e in env)
    path = next(e for e in env if e.startswith("PATH="))
    assert "/usr/local/bin" in path


def test_javascript_package_script_mentions_npm_and_proxy() -> None:
    script = _javascript().package_install_script(
        RunnerConfig(), system_site=True, extra_requirements=[]
    )
    assert "npm install" in script and "tools.mjs" in script
    # .npmrc derives proxy settings from the injected proxy env — npm
    # ignores HTTP_PROXY/HTTPS_PROXY otherwise.
    assert ".npmrc" in script and "proxy=" in script
    assert "/work/node_modules" in script and "freeze.txt" in script


def test_javascript_package_script_extra_requirements(tmp_path: Path) -> None:
    script = _javascript().package_install_script(
        RunnerConfig(), system_site=False, extra_requirements=["jest@29"]
    )
    assert "extra-deps.txt" in script and "jest@29" in script


def test_javascript_env_build_script_outputs_opt_node() -> None:
    script = _javascript().environment_build_script(RunnerConfig(), ["lodash@4"])
    assert "/opt/cornmark-node" in script
    assert "freeze.txt" in script and "/node_modules" in script


def test_javascript_run_env_bind_points_at_work_node_modules(tmp_path: Path) -> None:
    rt = _javascript()
    assert rt.run_env_bind(tmp_path) is None
    nm = tmp_path / "node_modules"
    nm.mkdir()
    assert rt.run_env_bind(tmp_path) == (str(nm), "/work/node_modules:ro")


def test_javascript_test_runner_requirement_none() -> None:
    # node:test is built into the Node runtime — nothing to install per run.
    assert _javascript().test_runner_requirement(RunnerConfig()) is None


def test_javascript_npmrc_fragment_writes_proxy_config(tmp_path: Path) -> None:
    """Execute the .npmrc generation fragment under ``sh``."""
    target = tmp_path / "npmrc"
    frag = javascript_module._NPMRC.replace(".npmrc", str(target))
    env = {"PATH": os.defpath, "HTTPS_PROXY": "http://proxy.internal:3128"}
    proc = subprocess.run(
        ["sh", "-c", frag + "cat " + str(target)],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.count("proxy.internal:3128") == 2


def test_javascript_npmrc_fragment_no_proxy_writes_nothing(tmp_path: Path) -> None:
    target = tmp_path / "npmrc"
    frag = javascript_module._NPMRC.replace(".npmrc", str(target))
    env = {"PATH": os.defpath}
    subprocess.run(["sh", "-c", frag], env=env, capture_output=True, text=True, check=True)
    assert not target.exists()


# --- javascript_harness source scanning (no node required) -------------------


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        # Regex literals must not corrupt scanning (quotes/braces/commas
        # inside them are blanked like strings/comments).
        ('const re = /"/;\nexport function add() {}', {"add"}),
        ("const re = /'/;\nexport const x = 1;", {"x"}),
        ("const re = /{,}/;\nexport function f() {}", {"f"}),
        ("const r = /[/}]{2}/g;\nexport function j() {}", {"j"}),
        ("foo(/a\\/b/);\nexport function i() {}", {"i"}),
        # Division is not a regex and must leave code intact.
        ("const y = a / b / c;\nexport function g() {}", {"g"}),
        ("function t() { return 1 / 2; }\nexport function h() {}", {"h"}),
        # ``export default <ident>`` discovery.
        ("function add() {}\nexport default add", {"add"}),
        ("function add() {}\nexport default add; // trailing", {"add"}),
        # Destructured exports bind the right-hand names only.
        ("const o = {};\nexport const { a, b: c } = o;", {"a", "c"}),
        ("export const [p, , [q]] = arr;", {"p", "q"}),
        # Quoted CommonJS keys and defineProperty names.
        ("module.exports = { \"add\": function(a,b){}, 'sub': s };", {"add", "sub"}),
        ("module.exports = { add(x) { return x; }, mul: f };", {"add", "mul"}),
        ("Object.defineProperty(exports, 'mul', { value: m });", {"mul"}),
        # Method params are not keys.
        ("module.exports = { add(a, b) { return a + b; } };", {"add"}),
    ],
)
def test_js_export_names_scanning(source: str, expected: set[str]) -> None:
    assert javascript_harness._js_export_names(source) == expected
