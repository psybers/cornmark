"""Unit tests for the Haskell language runtime, Hackage policy, and the
in-sandbox harness's pure source/discovery helpers (ADR 0092).

Live ``ghc``/``cabal`` verification requires the sandbox image; these
tests cover the contract and generated-source shape without a toolchain.
"""

from pathlib import Path

import pytest

from cornmark_runner import harness as _h
from cornmark_runner import haskell_harness as hh
from cornmark_runner import hdeps
from cornmark_runner.languages import get_language
from cornmark_runner.languages.base import LanguageError, LanguageRuntime
from cornmark_runner.requirements import RequirementsError
from cornmark_runner.service import RunnerConfig


def _hs() -> LanguageRuntime:
    return get_language("haskell")


# --- hdeps.py Hackage policy -----------------------------------------------


def test_hdeps_accepts_empty_comments_names_and_pins() -> None:
    assert hdeps.validate_dependencies(None) == []
    assert hdeps.validate_dependencies("") == []
    assert hdeps.validate_dependencies("# nothing\n\n   \n") == []
    assert hdeps.validate_dependencies("text\naeson==2.2.5.1  # pinned\n") == [
        "text",
        "aeson==2.2.5.1",
    ]


@pytest.mark.parametrize(
    "line",
    [
        "-O2",  # option/flag
        "https://example.com/pkg.tar.gz",  # URL
        "name @ https://example.com/x",  # cabal source reference
        "./local-pkg",  # path
        "name; rm -rf /",  # shell metachar
        "name==",  # empty version
        "==1.0",  # missing name
        "name==1.0 extra",  # whitespace inside spec
        "name `id`",  # backtick
    ],
)
def test_hdeps_rejects_unsafe_specs(line: str) -> None:
    with pytest.raises(RequirementsError):
        hdeps.validate_dependencies(f"# ok\n{line}\n")


def test_hdeps_rejects_line_continuation_and_oversize() -> None:
    with pytest.raises(RequirementsError):
        hdeps.validate_dependencies("text \\\n  --flag")
    with pytest.raises(RequirementsError):
        hdeps.validate_dependencies("a" * (hdeps.MAX_REQUIREMENT_LINE_LENGTH + 1))


def test_hdeps_render_key_and_cabal_target() -> None:
    lines = hdeps.validate_dependencies("Text\naeson==2.2.5.1")
    assert hdeps.dependencies_to_text(lines) == "Text\naeson==2.2.5.1\n"
    assert hdeps.dependency_key("Text==1.0") == "text"
    assert hdeps.cabal_target("aeson==2.2.5.1") == "aeson-2.2.5.1"
    assert hdeps.cabal_target("text") == "text"


# --- HaskellRuntime contract hooks -----------------------------------------


def test_haskell_runtime_registered() -> None:
    rt = _hs()
    assert rt.name == "haskell"
    assert rt.is_source_member("src/Calc.hs")
    assert rt.is_source_member("Main.HS")
    assert not rt.is_source_member("Calc.lhs")
    assert not rt.is_source_member("Calc.py")


def test_haskell_runtime_version() -> None:
    assert _hs().validate_runtime_version("9.12.4") == "9.12.4"
    for bad in ("9.12", "latest", "ghc-9.12.4", ""):
        with pytest.raises(LanguageError):
            _hs().validate_runtime_version(bad)


def test_haskell_entrypoint_rules() -> None:
    rt = _hs()
    assert rt.validate_entrypoint("src/Main.hs") == "src/Main.hs"
    for bad in (
        "Main.lhs",
        "../Main.hs",
        "/abs/Main.hs",
        "a\\b.hs",
        "Main.hs/",
        "a//b.hs",
        "",
    ):
        with pytest.raises(LanguageError):
            rt.validate_entrypoint(bad)


def test_haskell_requirements_delegate_to_hdeps() -> None:
    rt = _hs()
    assert rt.validate_requirements("text\naeson==2.2.5.1") == ["text", "aeson==2.2.5.1"]
    with pytest.raises(LanguageError):
        rt.validate_requirements("git+https://example.com/repo")
    assert rt.requirements_filename() == "dependencies.txt"
    assert "text" in rt.requirements_text(["text"])


def test_haskell_images() -> None:
    rt = _hs()
    cfg = RunnerConfig()
    assert rt.sandbox_image(cfg, "9.12.4") == "cornmark-runner-sandbox:haskell9.12.4"
    assert rt.sandbox_dockerfile() == "backend/sandbox.haskell.Dockerfile"
    tag = rt.environment_image_tag(cfg, "9.12.4", ["text"], "sha256:abc")
    assert tag.startswith("cornmark-runner-env:haskell9.12.4-")
    assert tag == rt.environment_image_tag(cfg, "9.12.4", ["text"], "sha256:abc")
    assert tag != rt.environment_image_tag(cfg, "9.12.4", ["bytestring"], "sha256:abc")
    assert tag != rt.environment_image_tag(cfg, "9.12.4", ["text"], "sha256:abd")


def test_haskell_resource_overrides() -> None:
    """Cold GHC package compilation gets bounded language-specific resources."""
    cfg = RunnerConfig()
    assert cfg.haskell_memory == "2g"
    assert cfg.haskell_package_timeout_seconds == 1800
    assert _hs().sandbox_memory(cfg) == "2g"
    assert _hs().package_timeout_seconds(cfg) == 1800

    configured = RunnerConfig.from_env(
        {
            "RUNNER_HASKELL_MEMORY": "3g",
            "RUNNER_HASKELL_PACKAGE_TIMEOUT_SECONDS": "900",
        }
    )
    assert _hs().sandbox_memory(configured) == "3g"
    assert _hs().package_timeout_seconds(configured) == 900


def test_haskell_compile_and_exec_argv() -> None:
    rt = _hs()
    assert rt.compile_argv(src_dir="/work/src", build_dir="/work/build") is None
    argv = rt.exec_argv()
    assert argv[0] == "python3"
    assert argv[1].endswith("haskell_harness.py")
    env = rt.exec_env()
    assert any(e.startswith("PYTHONPATH=/opt/cornmark") for e in env)
    path = next(e for e in env if e.startswith("PATH="))
    assert "/opt/cornmark-haskell/bin" in path


def test_haskell_package_stage_and_env_scripts() -> None:
    rt = _hs()
    cfg = RunnerConfig()
    assert rt.test_runner_requirement(cfg) is None
    assert rt.test_runner_requirements(cfg, {"unit_test"}) == ["HUnit-1.6.2.0"]
    assert rt.test_runner_requirements(cfg, {"function"}) == ["aeson-2.2.5.1"]
    assert set(rt.test_runner_requirements(cfg, {"unit_test", "function", "cli"})) == {
        "HUnit-1.6.2.0",
        "aeson-2.2.5.1",
    }
    assert rt.test_runner_requirements(cfg, {"cli"}) == []
    assert rt.test_runner_in_environment_image(cfg) is False
    script = rt.package_install_script(cfg, system_site=True, extra_requirements=["HUnit-1.6.2.0"])
    assert "cabal update" in script
    # --store-dir is a cabal global option: it must precede the subcommand.
    assert (
        "cabal --store-dir=/work/home/store install -j2 --lib "
        "--package-env=/work/home/cornmark.environment" in script
    )
    assert "/work/dependencies.txt" in script
    assert "HUnit-1.6.2.0" in script
    # Env-image runs seed the per-run store/index/cache from the image so
    # cabal reuses compiled units instead of rebuilding the closure.
    assert "cp -a /opt/cornmark-haskell/store /work/home/store.partial" in script
    assert "cp -a /opt/cornmark-haskell/cabal /work/home/cabal.partial" in script
    cold = rt.package_install_script(cfg, system_site=False, extra_requirements=[])
    assert "cp -a /opt/cornmark-haskell" not in cold
    build = rt.environment_build_script(cfg, ["text"])
    assert (
        "cabal --store-dir=/opt/cornmark-haskell/store install -j2 --lib "
        "--package-env=/opt/cornmark-haskell/cornmark.environment" in build
    )
    assert "HUnit-1.6.2.0" in build and "aeson-2.2.5.1" in build and "text-" not in build
    assert "text" in build  # unpinned spec installs newest compatible release
    assert rt.freeze_filename() == "freeze.txt"
    assert rt.run_env_interpreter(None) is None  # type: ignore[arg-type]


def test_haskell_run_env_bind_uses_package_environment(tmp_path: Path) -> None:
    rt = _hs()
    home = tmp_path / "home"
    home.mkdir()
    assert rt.run_env_bind(tmp_path) is None
    (home / "cornmark.environment").write_text("package-id text-2.1\n")
    assert rt.run_env_bind(tmp_path) == (str(home), "/work/home:ro")


# --- haskell_harness pure helpers ------------------------------------------


def test_strip_hs_blanks_comments_strings_and_preserves_primes() -> None:
    src = (
        "module M where\n"
        "-- add :: Int -> Int -> Int\n"
        "add :: Int -> Int -> Int\n"
        "add x y = x + y {- nested {- inner -} done -}\n"
        "foldl' xs z = \"--not a comment\" ++ show (length xs) ++ 'x'\n"
    )
    stripped = hh._strip_hs(src)
    assert len(stripped) == len(src)
    assert stripped.count("\n") == src.count("\n")
    assert "add :: Int -> Int -> Int" in stripped
    assert "nested" not in stripped
    assert "--not a comment" not in stripped
    assert "foldl'" in stripped
    assert "'x'" not in stripped


def test_hs_type_kinds_supported_subset() -> None:
    assert hh._hs_type_kinds("Int -> [Int] -> Bool") == (["int", "list:int"], "bool")
    assert hh._hs_type_kinds("String -> Integer") == (["string"], "integer")
    assert hh._hs_type_kinds("Maybe Int -> Int") is None
    assert hh._hs_type_kinds("Int -> IO Int") is None
    assert hh._hs_type_kinds("Int Int -> Int") is None


def _hs_src(tmp_path: Path, files: dict[str, str]) -> dict[str, str]:
    src = tmp_path / "src"
    src.mkdir(parents=True, exist_ok=True)
    for rel, text in files.items():
        path = src / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return {"src_dir": str(src)}


CALC_HS = """module Calc where

add :: Int -> Int -> Int
add x y = x + y

greet :: String -> String
greet name = "hi " ++ name
"""


def test_discover_function_finds_unique_supported_definition(tmp_path: Path) -> None:
    spec = _hs_src(tmp_path, {"Calc.hs": CALC_HS})
    target, err = hh._discover_function_haskell(spec, "add")
    assert err is None
    assert target is not None
    assert target.module == "Calc"
    assert target.args == ["int", "int"]
    assert target.ret == "int"
    target, err = hh._discover_function_haskell(spec, "greet")
    assert err is None and target is not None and target.args == ["string"]


def test_discover_function_reports_ambiguous_and_unsupported(tmp_path: Path) -> None:
    spec = _hs_src(
        tmp_path,
        {
            "A.hs": "module A where\nadd :: Int -> Int -> Int\nadd x y = x + y\n",
            "B.hs": "module B where\nadd :: Int -> Int -> Int\nadd x y = x - y\n",
        },
    )
    _, err = hh._discover_function_haskell(spec, "add")
    assert err == "ambiguous_function"

    spec = _hs_src(tmp_path / "bad", {"Calc.hs": "module Calc where\nmaybe :: Maybe Int -> Int\n"})
    _, err = hh._discover_function_haskell(spec, "maybe")
    assert err == "unsupported_signature"
    _, err = hh._discover_function_haskell(spec, "missing")
    assert err == "function_not_found"


def test_resolve_entrypoint_requires_unique_main(tmp_path: Path) -> None:
    main_hs = 'module Main where\nmain :: IO ()\nmain = putStrLn "hi"\n'
    spec = _hs_src(tmp_path, {"Main.hs": main_hs, "Calc.hs": CALC_HS})
    entrypoint, err = hh._resolve_entrypoint_haskell(spec)
    assert err is None and entrypoint == "Main.hs"

    spec = _hs_src(
        tmp_path / "two",
        {
            "A.hs": main_hs.replace("module Main", "module A"),
            "B.hs": main_hs.replace("module Main", "module B"),
        },
    )
    _, err = hh._resolve_entrypoint_haskell(spec)
    assert err == "ambiguous_entrypoint"

    spec = _hs_src(tmp_path / "none", {"Calc.hs": CALC_HS})
    _, err = hh._resolve_entrypoint_haskell(spec)
    assert err == "entrypoint_not_found"

    spec = _hs_src(tmp_path / "explicit", {"Main.hs": main_hs, "Other.hs": main_hs})
    entrypoint, err = hh._resolve_entrypoint_haskell({**spec, "entrypoint": "Other.hs"})
    assert err is None and entrypoint == "Other.hs"


def test_worker_source_uses_tagged_json_and_deep_case_layout() -> None:
    target = hh.HSFunction(
        name="add", module="Calc", relpath="Calc.hs", args=["int", "int"], ret="int"
    )
    source = hh._worker_source_haskell(target)
    assert "import qualified Calc as CM" in source
    assert "__CORNMARK_RESULT__" in source
    assert "(cm_to_int v0), (cm_to_int v1)" in source
    assert "\n                (Just a0, Just a1) ->" in source
    assert "\n                _ -> cm_emit_err" in source
    assert "CM.add a0 a1" in source


def test_hunit_runner_source_matches_hunit_api() -> None:
    source = hh._hunit_runner_source("CalcTest")
    assert "import qualified CalcTest as T" in source
    assert "performTest repStart repErr repFail () T.cornmarkTests" in source
    assert "testCasePaths T.cornmarkTests" in source
    assert "CMCASE\\t" in source
    assert 'repErr _loc msg ss _ = addProb "error" ss msg' in source


def test_hunit_cases_parses_statuses() -> None:
    stdout = (
        "noise\n"
        "CMCASE\tadds\tpassed\t\n"
        "CMCASE\tfails\tfailed\texpected 3\n"
        "CMCASE\tbad\tweird\tdetail\n"
        "CMCASE\tbadline\n"
    )
    assert hh._hunit_cases(stdout) == [
        {"name": "adds", "status": "passed", "detail": ""},
        {"name": "fails", "status": "failed", "detail": "expected 3"},
        {"name": "bad", "status": "error", "detail": "detail"},
    ]


def test_write_hunit_source_preserves_or_wraps_module(tmp_path: Path) -> None:
    spec = {"work_dir": str(tmp_path), "src_dir": str(tmp_path / "src")}
    path, module, err = hh._write_hunit_source(
        spec, {"id": "t1", "source": "module CalcTest where\ncornmarkTests = undefined\n"}
    )
    assert err is None and module == "CalcTest"
    assert path == tmp_path / "jt" / "CalcTest.hs"
    assert path.read_text().startswith("module CalcTest where")

    path, module, err = hh._write_hunit_source(
        spec, {"id": "t2", "source": "cornmarkTests = undefined\n"}
    )
    assert err is None and module == "CornMarkTestt2"
    assert path.read_text().startswith("module CornMarkTestt2 where")


def test_write_hunit_source_keeps_language_pragma_before_module(tmp_path: Path) -> None:
    spec = {"work_dir": str(tmp_path), "src_dir": str(tmp_path / "src")}
    source = "{-# LANGUAGE OverloadedStrings #-}\n-- a comment\ncornmarkTests = undefined\n"
    path, module, err = hh._write_hunit_source(spec, {"id": "t-3", "source": source})
    assert err is None
    # ``-`` is illegal in a module name, so the generated name is sanitized.
    assert module == "CornMarkTestt3"
    text = path.read_text()
    expected_head = (
        "{-# LANGUAGE OverloadedStrings #-}\n-- a comment\nmodule CornMarkTestt3 where\n"
    )
    assert text.startswith(expected_head)


def test_hs_ident_strips_module_illegal_characters() -> None:
    assert hh._hs_ident("t-1.x y") == "t1xy"
    assert hh._hs_ident("!!!") == "x"


def test_compiled_binary_matches_compile_name_truncation(tmp_path: Path) -> None:
    jt = tmp_path / "jt"
    name = hh._compile_name("hunit", "x" * 200)
    binary = hh._compiled_binary(jt, name)
    assert binary.name == f"bin-{_h._sanitize_test_id(name)}"


def test_module_shadowing_helpers(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "Data").mkdir()
    (src / "Data" / "Aeson.hs").write_text("module Data.Aeson where\n", encoding="utf-8")
    (src / "Calc.hs").write_text("module Calc where\n", encoding="utf-8")
    assert hh._student_module_names(src) == {"Data.Aeson", "Calc"}

    # A fake store package db contributes exposed/reexported modules.
    store = tmp_path / "home" / "store" / "ghc-9.12.4" / "package.db"
    store.mkdir(parents=True)
    (store / "aeson-2.2.5.1.conf").write_text(
        "name: aeson\nexposed-modules: Data.Aeson Data.Aeson.Types\n"
        "reexported-modules: Data.Aeson.Key\nother-modules: Internal\n",
        encoding="utf-8",
    )
    names = hh._package_db_modules(store)
    assert {"Data.Aeson", "Data.Aeson.Types", "Data.Aeson.Key"} <= names
    assert "Internal" not in names

    # ghc-pkg/.conf wrap long module lists onto indented continuation
    # lines — the parser must not stop at the first line.
    (store / "wrapped-1.0.conf").write_text(
        "name: wrapped\n"
        "exposed-modules:\n"
        "    Data.Wrapped.One Data.Wrapped.Two\n"
        "    Data.Wrapped.Three\n"
        "\n"
        "hidden-modules:       Internal.Only\n",
        encoding="utf-8",
    )
    names = hh._package_db_modules(store)
    assert {"Data.Wrapped.One", "Data.Wrapped.Two", "Data.Wrapped.Three"} <= names
    assert "Internal.Only" not in names


def test_compile_haskell_adds_package_env_and_extra_packages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: object) -> dict[str, object]:
        captured.append(cmd)
        return {"exit_code": 0, "stdout": "", "stderr": "", "timed_out": False}

    monkeypatch.setattr(hh, "_run", fake_run)
    work = tmp_path / "work"
    src = tmp_path / "src"
    (work / "home").mkdir(parents=True)
    (work / "home" / "cornmark.environment").write_text("package-id text-2.1\n")
    src.mkdir()
    spec = {"work_dir": str(work), "src_dir": str(src)}
    hh._compile_haskell(
        spec,
        name="fn-t1",
        sources=["Worker.hs"],
        timeout=1.0,
        max_output=1024,
        extra_packages=["aeson", "vector"],
    )
    cmd = captured[0]
    assert cmd[0] == "ghc" and "--make" in cmd
    assert cmd[cmd.index("-package-env") + 1] == str(work / "home" / "cornmark.environment")
    assert cmd[cmd.index("-package") + 1] == "aeson"
    assert cmd.count("-package") == 2
    assert "-o" in cmd and cmd[-1] == "Worker.hs"
