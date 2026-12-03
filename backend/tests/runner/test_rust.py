"""Unit tests for the Rust language runtime, the rustdeps policy module,
and the cargo-backed harness helpers (ADR 0107).
"""

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from cornmark_runner import rust_harness, rustdeps
from cornmark_runner.languages import get_language
from cornmark_runner.languages.base import LanguageError, LanguageRuntime
from cornmark_runner.requirements import RequirementsError
from cornmark_runner.service import RunnerConfig


def _rust() -> LanguageRuntime:
    return get_language("rust")


# --- RustRuntime contract hooks ---------------------------------------------


def test_rust_runtime_registered() -> None:
    rt = _rust()
    assert rt.name == "rust"
    assert rt.is_source_member("src/main.rs")
    assert rt.is_source_member("lib/utils.rs")
    assert rt.is_source_member("MAIN.RS")
    assert not rt.is_source_member("main.py")
    assert not rt.is_source_member("main.c")


def test_rust_runtime_version() -> None:
    assert _rust().validate_runtime_version("1.85.0") == "1.85.0"
    for bad in ("1.85", "latest", "stable", ""):
        with pytest.raises(LanguageError):
            _rust().validate_runtime_version(bad)


def test_rust_entrypoint_rules() -> None:
    rt = _rust()
    assert rt.validate_entrypoint("src/main.rs") == "src/main.rs"
    assert rt.validate_entrypoint("prog.rs") == "prog.rs"
    for bad in (
        "main.py",
        "main.c",
        "../main.rs",
        "/abs/main.rs",
        "a\\b.rs",
        "main.rs/",
        "",
    ):
        with pytest.raises(LanguageError):
            rt.validate_entrypoint(bad)


def test_rust_requirements_delegate_to_rustdeps() -> None:
    rt = _rust()
    assert rt.validate_requirements(None) == []
    assert rt.validate_requirements("# only comments\n") == []
    assert rt.validate_requirements('serde = "1"') == ['serde = "1"']
    with pytest.raises(LanguageError):
        rt.validate_requirements('serde = { git = "https://example.com/x" }')
    assert rt.requirements_filename() == "dependencies.txt"
    assert rt.requirements_text(['serde = "1"']) == 'serde = "1"\n'


# --- rustdeps policy ---------------------------------------------------------


def test_rustdeps_accepts_manifest_entries() -> None:
    lines = rustdeps.validate_dependencies(
        "# comment\n"
        'serde = "1"\n'
        'tokio = { version = "1", features = ["full"], default-features = false }\n'
    )
    assert lines == [
        'serde = "1"',
        'tokio = { version = "1", features = ["full"], default-features = false }',
    ]


def test_rustdeps_rejects_unsafe_entries() -> None:
    for bad in (
        'serde = { git = "https://example.com/x" }',
        'serde = { path = "../serde" }',
        "serde.workspace = true",
        "[dependencies.serde]",
        'serde = "1"; rm -rf /',
        "serde = `id`",
        'serde = "1" $(whoami)',
        "https://crates.io/api/v1/crates/serde/1.0.0/download",
        '= "1"',
        "serde =",
        '"serde" = "1"',
    ):
        with pytest.raises(RequirementsError):
            rustdeps.validate_dependencies(bad)


def test_rustdeps_key() -> None:
    assert rustdeps.dependency_key('serde = "1"') == "serde"
    assert rustdeps.dependency_key('tokio = { version = "1" }') == "tokio"


# --- RustRuntime images / stages ---------------------------------------------


def test_rust_images() -> None:
    rt = _rust()
    cfg = RunnerConfig()
    assert rt.sandbox_image(cfg, "1.85.0") == "cornmark-runner-sandbox:rust1.85.0"
    assert rt.sandbox_dockerfile() == "backend/sandbox.rust.Dockerfile"
    tag = rt.environment_image_tag(cfg, "1.85.0", ['serde = "1"'], "sha256:abc")
    assert tag.startswith("cornmark-runner-env:rust1.85.0-")
    assert tag == rt.environment_image_tag(cfg, "1.85.0", ['serde = "1"'], "sha256:abc")
    assert tag != rt.environment_image_tag(cfg, "1.85.0", [], "sha256:abc")


def test_rust_config_image_template_env() -> None:
    cfg = RunnerConfig.from_env({"RUNNER_RUST_IMAGE_TEMPLATE": "example.com/rs:{version}"})
    assert cfg.rust_image_template == "example.com/rs:{version}"
    assert _rust().sandbox_image(cfg, "1.85.0") == "example.com/rs:1.85.0"


def test_rust_memory_override() -> None:
    cfg = RunnerConfig()
    assert cfg.rust_memory == "4g"
    assert _rust().sandbox_memory(cfg) == "4g"
    cfg2 = RunnerConfig.from_env({"RUNNER_RUST_MEMORY": "8g"})
    assert _rust().sandbox_memory(cfg2) == "8g"


def test_rust_no_compile_stage() -> None:
    rt = _rust()
    assert rt.compile_argv(src_dir="/work/src", build_dir="/work/build") is None


def test_rust_exec_and_package_stage() -> None:
    rt = _rust()
    exec_argv = rt.exec_argv()
    assert exec_argv[0] == "python3"
    assert exec_argv[1].endswith("rust_harness.py")
    env = rt.exec_env()
    assert any(e.startswith("PYTHONPATH=/opt/cornmark") for e in env)
    assert any(e.startswith("PATH=") and "/opt/cornmark-rust/bin" in e for e in env)
    assert any(e == "CARGO_NET_OFFLINE=true" for e in env)
    cfg = RunnerConfig()
    assert rt.test_runner_requirement(cfg) is None
    assert rt.requires_package_stage(cfg) is True
    assert rt.test_runner_in_environment_image(cfg) is False
    script = rt.package_install_script(cfg, system_site=False, extra_requirements=[])
    assert "cargo fetch" in script
    assert "freeze.txt" in script
    assert "dependencies.txt" in script
    env_script = rt.environment_build_script(cfg, ['serde = "1"'])
    assert "cargo fetch" in env_script and "cargo build" in env_script
    assert "serde" in env_script
    assert rt.freeze_filename() == "freeze.txt"
    assert rt.run_env_interpreter(Path("/work")) is None
    # The run-environment bind only appears once the package stage has
    # created /work/home/cargo.
    assert rt.run_env_bind(Path("/work")) is None


def test_rust_run_env_bind_when_seeded(tmp_path: Path) -> None:
    (tmp_path / "home" / "cargo").mkdir(parents=True)
    bind = _rust().run_env_bind(tmp_path)
    assert bind is not None
    host, container = bind
    assert host == str(tmp_path / "home")
    assert container == "/work/home:rw"


# --- rust_harness helpers ----------------------------------------------------


def _src(tmp_path: Path, files: dict[str, str]) -> dict[str, Any]:
    src = tmp_path / "src"
    src.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        p = src / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return {"src_dir": str(src)}


def test_strip_rs_blanks_comments_and_strings() -> None:
    text = (
        "fn f() { // fn fake() {}\n"
        "/* nested /* fn nope() */ still comment */\n"
        'let s = "fn in_string() {}";\n'
        "let c = 'x'; let l: &'static str = \"a\";\n"
        'let r = r#"fn raw() {}"#;\n'
    )
    stripped = rust_harness._strip_rs(text)
    assert "fn fake" not in stripped
    assert "fn nope" not in stripped
    assert "fn in_string" not in stripped
    assert "fn raw" not in stripped
    # real fn survives (there is none here besides fake ones)
    assert stripped.count("fn") == stripped.count("fn f")


def test_fn_items_finds_file_scope_only() -> None:
    code = rust_harness._strip_rs(
        "pub fn add(a: i32) -> i32 { a }\n"
        "mod m { fn inner() {} }\n"
        "impl S { fn method(&self) {} }\n"
        "type F = fn(i32) -> i32;\n"
        "fn top() {}\n"
    )
    items = rust_harness._fn_items(code)
    names = [name for _pos, name, _end in items]
    assert names == ["add", "top"]


def _ty(text: str, *, allow_borrow: bool = False) -> rust_harness.RsType:
    t = rust_harness._parse_rs_type(text, allow_borrow=allow_borrow)
    assert t is not None
    return t


def test_parse_rs_type_subset() -> None:
    p = rust_harness._parse_rs_type
    assert _ty("i32").kind == "int"
    assert _ty("isize").kind == "isize"
    assert _ty("usize").kind == "usize"
    assert _ty("u64").kind == "uint"
    assert _ty("f32").bits == 32
    assert _ty("bool").kind == "bool"
    assert _ty("String").kind == "string"
    assert _ty("std::string::String").kind == "string"
    assert _ty("&str", allow_borrow=True).kind == "str"
    assert _ty("&'a str", allow_borrow=True).kind == "str"
    assert p("&str", allow_borrow=False) is None
    assert _ty("Option<Vec<i32>>").kind == "option"
    assert _ty("Vec<Option<String>>").kind == "vec"
    assert _ty("()").kind == "unit"
    for bad in (
        "i128",
        "u128",
        "char",
        "Result<i32, E>",
        "Vec",
        "[i32; 3]",
        "&String",
        "&&str",
        "Option<Option<Option<Option<Option<i32>>>>>",
        "HashMap<String, i32>",
        "impl Display",
        "dyn Fn()",
    ):
        assert p(bad, allow_borrow=True) is None, bad


def test_module_name_for_sanitizes_and_dedupes() -> None:
    taken: set[str] = set()
    assert rust_harness._module_name_for("src/main.rs", taken) == "main"
    assert rust_harness._module_name_for("src/mod.rs", taken) == "mod_"
    assert rust_harness._module_name_for("src/foo-bar.rs", taken) == "foo_bar"
    assert rust_harness._module_name_for("src/foo_bar.rs", taken) == "foo_bar_2"
    assert rust_harness._module_name_for("src/9lives.rs", taken) == "_9lives"


def test_discover_function(tmp_path: Path) -> None:
    spec = _src(
        tmp_path,
        {
            "calc.rs": "pub fn add(a: i32, b: i32) -> i32 { a + b }\n",
            "util.rs": "fn helper() {}\n",
        },
    )
    spec.update({"work_dir": str(tmp_path)})
    fn_, err = rust_harness._discover_function(spec, "add")
    assert err is None
    assert fn_ is not None and fn_.relpath == "calc.rs" and fn_.module == "calc"
    assert [p.name for p in fn_.params] == ["a", "b"]
    fn2, err2 = rust_harness._discover_function(spec, "calc::add")
    assert err2 is None and fn2 is not None
    # File-private functions are callable through the include! worker.
    fn3, err3 = rust_harness._discover_function(spec, "helper")
    assert err3 is None and fn3 is not None and fn3.relpath == "util.rs"
    assert rust_harness._discover_function(spec, "nosuch")[1] == "function_not_found"


def test_discover_function_ambiguous(tmp_path: Path) -> None:
    spec = _src(
        tmp_path,
        {"a.rs": "fn dup() {}\n", "b.rs": "fn dup() {}\n"},
    )
    spec.update({"work_dir": str(tmp_path)})
    assert rust_harness._discover_function(spec, "dup")[1] == "ambiguous_function"
    # module-qualified target disambiguates
    fn_, err = rust_harness._discover_function(spec, "b::dup")
    assert err is None and fn_ is not None and fn_.relpath == "b.rs"


def test_discover_function_unsupported_signature(tmp_path: Path) -> None:
    spec = _src(tmp_path, {"x.rs": "unsafe fn f() {}\nfn g<T>(x: T) -> T { x }\n"})
    spec.update({"work_dir": str(tmp_path)})
    assert rust_harness._discover_function(spec, "f")[1] == "unsupported_signature"
    assert rust_harness._discover_function(spec, "g")[1] == "unsupported_signature"


def test_resolve_entrypoint(tmp_path: Path) -> None:
    spec = _src(tmp_path, {"main.rs": 'fn main() { println!("hi"); }\n'})
    spec.update({"work_dir": str(tmp_path), "entrypoint": "main.rs"})
    assert rust_harness._resolve_entrypoint(spec) == ("main.rs", None)
    spec["entrypoint"] = "lib.rs"
    assert rust_harness._resolve_entrypoint(spec) == (None, "entrypoint_not_found")


def test_resolve_entrypoint_discovery_and_ambiguous(tmp_path: Path) -> None:
    spec = _src(
        tmp_path,
        {
            "lib.rs": "pub fn f() {}\n",
            "main.rs": "fn main() {}\n",
        },
    )
    spec.update({"work_dir": str(tmp_path), "entrypoint": None})
    assert rust_harness._resolve_entrypoint(spec) == ("main.rs", None)
    (Path(spec["src_dir"]) / "other.rs").write_text("fn main() {}\n")
    assert rust_harness._resolve_entrypoint(spec) == (None, "ambiguous_entrypoint")


def test_worker_source_shape(tmp_path: Path) -> None:
    spec = _src(tmp_path, {"calc.rs": "pub fn add(a: i32, b: i32) -> i32 { a + b }\n"})
    spec.update({"work_dir": str(tmp_path)})
    fn_, _ = rust_harness._discover_function(spec, "add")
    assert fn_ is not None
    members = rust_harness._member_modules(Path(spec["src_dir"]))
    src = rust_harness._worker_source(fn_, members)
    assert 'include!("../calc.rs")' in src
    assert "__cornmark_invoke" in src
    assert "__CORNMARK_RESULT__" in src
    # i32 params/return dedupe to a single codec node pair.
    assert "fn cm_d0" in src and "fn cm_e0" in src


def test_cargo_test_cases_parsing() -> None:
    out = (
        "running 3 tests\n"
        "test adds ... ok\n"
        "test sub::divides ... FAILED\n"
        "test ignored_one ... ignored\n"
        "test result: FAILED. 1 passed; 1 failed; 1 ignored\n"
    )
    cases = rust_harness._cargo_test_cases(out)
    assert cases == [
        {"name": "adds", "status": "passed", "detail": ""},
        {"name": "sub::divides", "status": "failed", "detail": ""},
        {"name": "ignored_one", "status": "skipped", "detail": ""},
    ]


def test_discover_function_mixed_signature_ambiguity(tmp_path: Path) -> None:
    """A supported ``fn dup`` in one module and an ``unsafe fn dup`` in
    another still makes a bare ``dup`` target ambiguous."""
    spec = _src(tmp_path, {"a.rs": "fn dup() {}\n", "b.rs": "unsafe fn dup() {}\n"})
    spec.update({"work_dir": str(tmp_path)})
    assert rust_harness._discover_function(spec, "dup")[1] == "ambiguous_function"
    fn_, err = rust_harness._discover_function(spec, "a::dup")
    assert err is None and fn_ is not None and fn_.relpath == "a.rs"


def test_parse_rs_type_rejects_foreign_qualified_paths() -> None:
    p = rust_harness._parse_rs_type
    assert p("mycrate::Vec<i32>", allow_borrow=False) is None
    assert p("crate::String", allow_borrow=False) is None
    assert p("std::vec::Vec<i32>", allow_borrow=False) is not None
    assert p("alloc::string::String", allow_borrow=False) is not None
    assert p("core::option::Option<i32>", allow_borrow=False) is not None


def test_rustdeps_rejects_duplicate_inline_keys() -> None:
    with pytest.raises(RequirementsError):
        rustdeps.validate_dependencies('serde = { version = "1", version = "2" }')
    with pytest.raises(RequirementsError):
        rustdeps.validate_dependencies('serde = { features = ["a"], features = ["b"] }')


def test_iter_rs_files_matches_intake_for_dotfile(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / ".rs").write_text("fn main() {}\n")
    (src / "notes.txt").write_text("x")
    files = rust_harness._iter_rs_files(src)
    assert [p.name for p in files] == [".rs"]


def test_ensure_project_avoids_lib_name_collision(tmp_path: Path) -> None:
    """A submitted ``cornmark_lib.rs`` must not be clobbered by the
    generated lib when unit tests are present."""
    spec = _src(
        tmp_path,
        {
            "cornmark_lib.rs": "pub fn student_item() {}\n",
            "calc.rs": "pub fn add(a: i32, b: i32) -> i32 { a + b }\n",
        },
    )
    work = tmp_path / "work"
    (work / "home").mkdir(parents=True)
    spec.update(
        {
            "work_dir": str(work),
            "tests": [{"id": "u", "kind": "unit_test", "source": "#[test] fn t() {}\n"}],
        }
    )
    state: dict[str, Any] = {}
    proj, err = rust_harness._ensure_project(spec, state)
    assert err is None and proj is not None
    assert (proj / "src" / "cornmark_lib_gen.rs").is_file()
    # The student's own file is preserved as a normal module member.
    assert (proj / "src" / "cornmark_lib.rs").is_file()
    toml = (proj / "Cargo.toml").read_text(encoding="utf-8")
    assert 'path = "src/cornmark_lib_gen.rs"' in toml


def test_package_script_seed_ordering() -> None:
    """The env-image seed needs /work/home to exist but the cargo/target
    rename targets must still be absent when it runs."""
    rt = _rust()
    script = rt.package_install_script(RunnerConfig(), system_site=True, extra_requirements=[])
    mkdir_home = script.index("mkdir -p /work/home;")
    seed_copy = script.index("cp -a /opt/cornmark-rust/cargo")
    cargo_home = script.index("CARGO_HOME=/work/home/cargo")
    assert mkdir_home < seed_copy < cargo_home
    plain = rt.package_install_script(RunnerConfig(), system_site=False, extra_requirements=[])
    assert "cp -a" not in plain


def test_cli_compile_error_is_student_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A nonzero ``cargo build`` for a CLI test yields per-case failures
    carrying compiler stderr — not a harness-level ``error``."""
    spec = _src(tmp_path, {"main.rs": "fn main() {}\n"})
    work = tmp_path / "work"
    (work / "home").mkdir(parents=True)
    case = {"args": [], "stdin": ""}
    spec.update(
        {
            "work_dir": str(work),
            "entrypoint": "main.rs",
            "tests": [{"id": "c1", "kind": "cli", "cases": [case]}],
        }
    )
    state: dict[str, Any] = {}
    proj, err = rust_harness._ensure_project(spec, state)
    assert err is None and proj is not None

    def fake_compile(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {
            "exit_code": 1,
            "stdout": "",
            "stderr": "error[E0308]: mismatched types",
            "timed_out": False,
            "output_exceeded": False,
            "spawn_error": None,
            "truncated": False,
        }

    monkeypatch.setattr(rust_harness, "_compile_bin", fake_compile)
    out, entrypoint = rust_harness._run_cli_test(
        spec, spec["tests"][0], proj, 5.0, 65536, state, [rust_harness._UNSET]
    )
    assert entrypoint == "main.rs"
    assert "error" not in out
    assert len(out["cases"]) == 1
    assert out["cases"][0]["exit_code"] == 1
    assert "E0308" in out["cases"][0]["stderr"]


def test_rust_env_pins_cargo_dirs_under_work_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the production exec_env vars, cargo must still build into
    ``work/home/target`` — the location ``_built_binary`` inspects."""
    monkeypatch.delenv("CARGO_TARGET_DIR", raising=False)
    monkeypatch.delenv("CARGO_HOME", raising=False)
    spec = _src(tmp_path, {"main.rs": "fn main() {}\n"})
    work = tmp_path / "work"
    (work / "home" / "cargo").mkdir(parents=True)
    (work / "home" / "target").mkdir(parents=True)
    spec["work_dir"] = str(work)
    env = rust_harness._rust_env(spec)
    assert env["CARGO_HOME"] == str(work / "home" / "cargo")
    assert env["CARGO_TARGET_DIR"] == str(work / "home" / "target")
    assert rust_harness._built_binary(spec, "cm_fn_x") == (
        work / "home" / "target" / "debug" / "cm_fn_x"
    )


# --- live cargo harness runs -------------------------------------------------

pytestmark_live = pytest.mark.skipif(
    shutil.which("cargo") is None, reason="rust_harness tests need cargo on PATH"
)

CALC_RS = """pub fn add(a: i32, b: i32) -> i32 { a + b }
pub fn greet(name: &str) -> String { format!("hi {}", name) }
pub fn pick(x: Option<Vec<i32>>) -> Option<i32> { x.and_then(|v| v.first().copied()) }
fn private_helper() -> i32 { 41 }
pub fn answer() -> i32 { private_helper() + 1 }
"""

CLI_RS = """fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    println!("args={}", args.join(","));
    let mut input = String::new();
    let _ = std::io::Read::read_to_string(&mut std::io::stdin(), &mut input);
    println!("stdin={}", input.trim());
}
"""

UT_RS = """use cornmark_student::calc::add;

#[test]
fn adds() { assert_eq!(add(1, 2), 3); }

#[test]
fn adds_fail() { assert_eq!(add(1, 2), 4); }
"""


def _live_spec(
    tmp_path: Path,
    tests: list[dict[str, Any]],
    *,
    entrypoint: str | None = None,
    **extra: Any,
) -> str:
    src = tmp_path / "src"
    work = tmp_path / "work"
    for d in (src, work, work / "home" / "cargo", work / "jt"):
        d.mkdir(parents=True, exist_ok=True)
    (work / "home" / "target").mkdir(parents=True, exist_ok=True)
    (src / "calc.rs").write_text(CALC_RS)
    (src / "cli.rs").write_text(CLI_RS)
    spec = {
        "src_dir": str(src),
        "work_dir": str(work),
        "language": "rust",
        "tests": tests,
    }
    if entrypoint is not None:
        spec["entrypoint"] = entrypoint
    spec.update(extra)
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec))
    return str(path)


@pytestmark_live
def test_function_scalars_strings_options(tmp_path: Path) -> None:
    spec = _live_spec(
        tmp_path,
        [
            {
                "id": "t1",
                "kind": "function",
                "target_function": "add",
                "cases": [{"arguments": ["1", "2"]}, {"arguments": ["-5", "10"]}],
            },
            {
                "id": "t2",
                "kind": "function",
                "target_function": "greet",
                "cases": [{"arguments": ['"bob"']}],
            },
            {
                "id": "t3",
                "kind": "function",
                "target_function": "pick",
                "cases": [
                    {"arguments": ["[7, 8]"]},
                    {"arguments": ["None"]},
                ],
            },
            {
                "id": "t4",
                "kind": "function",
                "target_function": "answer",
                "cases": [{"arguments": []}],
            },
        ],
    )
    doc = rust_harness.run(spec)
    assert doc["ok"] is True
    assert doc["tests"][0]["cases"][0]["worker"]["result"] == {"t": "int", "v": 3}
    assert doc["tests"][0]["cases"][1]["worker"]["result"] == {"t": "int", "v": 5}
    assert doc["tests"][1]["cases"][0]["worker"]["result"] == {"t": "str", "v": "hi bob"}
    assert doc["tests"][2]["cases"][0]["worker"]["result"] == {"t": "int", "v": 7}
    assert doc["tests"][2]["cases"][1]["worker"]["result"] == {"t": "none", "v": None}
    assert doc["tests"][3]["cases"][0]["worker"]["result"] == {"t": "int", "v": 42}


@pytestmark_live
def test_function_type_mismatch_and_bad_literal(tmp_path: Path) -> None:
    spec = _live_spec(
        tmp_path,
        [
            {
                "id": "t1",
                "kind": "function",
                "target_function": "add",
                "cases": [{"arguments": ['"x"', "1"]}, {"arguments": ["1"]}],
            },
            {
                "id": "t2",
                "kind": "function",
                "target_function": "nosuch",
                "cases": [{"arguments": []}],
            },
        ],
    )
    doc = rust_harness.run(spec)
    t1_cases = doc["tests"][0]["cases"]
    assert t1_cases[0]["worker"]["error"]["type"] == "TypeError"
    assert t1_cases[1]["worker"]["error"]["type"] == "TypeError"
    assert doc["tests"][1]["error"] == "function_not_found"


@pytestmark_live
def test_cli_entrypoint(tmp_path: Path) -> None:
    spec = _live_spec(
        tmp_path,
        [{"id": "cli", "kind": "cli", "cases": [{"args": ["a", "b"], "stdin": "hello"}]}],
        entrypoint="cli.rs",
    )
    doc = rust_harness.run(spec)
    outcome = doc["tests"][0]
    assert outcome["entrypoint"] == "cli.rs"
    case = outcome["cases"][0]
    assert case["exit_code"] == 0
    assert "args=a,b" in case["stdout"]
    assert "stdin=hello" in case["stdout"]


@pytestmark_live
def test_unit_test_cargo_test(tmp_path: Path) -> None:
    spec = _live_spec(
        tmp_path,
        [{"id": "ut", "kind": "unit_test", "source": UT_RS}],
    )
    doc = rust_harness.run(spec)
    outcome = doc["tests"][0]
    names = {c["name"]: c["status"] for c in outcome["cases"]}
    assert names["adds"] == "passed"
    assert names["adds_fail"] == "failed"
    assert outcome["exit_code"] != 0


@pytestmark_live
def test_unit_test_compile_error_is_failed_not_harness_error(tmp_path: Path) -> None:
    spec = _live_spec(
        tmp_path,
        [
            {
                "id": "ut",
                "kind": "unit_test",
                "source": "use cornmark_student::nope::x;\n#[test]\nfn t() {}\n",
            }
        ],
    )
    doc = rust_harness.run(spec)
    outcome = doc["tests"][0]
    assert "error" not in outcome
    assert outcome["exit_code"] != 0
    assert outcome["cases"] == []
