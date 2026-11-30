"""Unit tests for the Prolog language runtime, the prologterm parser,
and the swipl-backed harness helpers (ADR 0094).
"""

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from cornmark_runner import prolog_harness
from cornmark_runner.languages import get_language
from cornmark_runner.languages.base import LanguageError, LanguageRuntime
from cornmark_runner.requirements import RequirementsError
from cornmark_runner.service import RunnerConfig


def _prolog() -> LanguageRuntime:
    return get_language("prolog")


# --- PrologRuntime contract hooks -------------------------------------------


def test_prolog_runtime_registered() -> None:
    rt = _prolog()
    assert rt.name == "prolog"
    assert rt.is_source_member("src/main.pl")
    assert rt.is_source_member("tests/calc.plt")
    assert rt.is_source_member("solver.pro")
    assert rt.is_source_member("MAIN.PL")
    assert not rt.is_source_member("main.py")
    assert not rt.is_source_member("main.c")


def test_prolog_runtime_version() -> None:
    assert _prolog().validate_runtime_version("9") == "9"
    for bad in ("9.2", "latest", "swi", ""):
        with pytest.raises(LanguageError):
            _prolog().validate_runtime_version(bad)


def test_prolog_entrypoint_rules() -> None:
    rt = _prolog()
    assert rt.validate_entrypoint("src/main.pl") == "src/main.pl"
    assert rt.validate_entrypoint("prog.plt") == "prog.plt"
    assert rt.validate_entrypoint("solver.pro") == "solver.pro"
    for bad in (
        "main.py",
        "main.c",
        "../main.pl",
        "/abs/main.pl",
        "a\\b.pl",
        "main.pl/",
        "",
    ):
        with pytest.raises(LanguageError):
            rt.validate_entrypoint(bad)


def test_prolog_requirements_delegate_to_cdeps() -> None:
    rt = _prolog()
    assert rt.validate_requirements(None) == []
    assert rt.validate_requirements("# only comments\n") == []
    with pytest.raises(LanguageError, match="Prolog projects"):
        rt.validate_requirements("library(foo)")
    assert rt.requirements_filename() == "dependencies.txt"
    assert rt.requirements_text([]) == ""


def test_cdeps_label_parameter() -> None:
    from cornmark_runner import cdeps

    assert cdeps.validate_dependencies("") == []
    with pytest.raises(RequirementsError, match="Prolog projects"):
        cdeps.validate_dependencies("x", label="Prolog")
    with pytest.raises(RequirementsError, match="C projects"):
        cdeps.validate_dependencies("x")


def test_prolog_images() -> None:
    rt = _prolog()
    cfg = RunnerConfig()
    assert rt.sandbox_image(cfg, "9") == "cornmark-runner-sandbox:prolog9"
    assert rt.sandbox_dockerfile() == "backend/sandbox.prolog.Dockerfile"
    tag = rt.environment_image_tag(cfg, "9", [], "sha256:abc")
    assert tag.startswith("cornmark-runner-env:prolog9-")
    assert tag == rt.environment_image_tag(cfg, "9", [], "sha256:abc")
    assert tag != rt.environment_image_tag(cfg, "9", [], "sha256:abd")


def test_prolog_config_image_template_env() -> None:
    cfg = RunnerConfig.from_env({"RUNNER_PROLOG_IMAGE_TEMPLATE": "example.com/pl:{version}"})
    assert cfg.prolog_image_template == "example.com/pl:{version}"
    assert _prolog().sandbox_image(cfg, "9") == "example.com/pl:9"


def test_prolog_no_compile_stage() -> None:
    rt = _prolog()
    assert rt.compile_argv(src_dir="/work/src", build_dir="/work/build") is None


def test_prolog_exec_and_package_stage() -> None:
    rt = _prolog()
    exec_argv = rt.exec_argv()
    assert exec_argv[0] == "python3"
    assert exec_argv[1].endswith("prolog_harness.py")
    env = rt.exec_env()
    assert any(e.startswith("PYTHONPATH=/opt/cornmark") for e in env)
    assert any(e.startswith("PATH=") for e in env)
    cfg = RunnerConfig()
    assert rt.test_runner_requirement(cfg) is None
    script = rt.package_install_script(cfg, system_site=False, extra_requirements=[])
    assert "freeze.txt" in script
    assert rt.environment_build_script(cfg, []) == ": > /work/freeze.txt"
    assert rt.freeze_filename() == "freeze.txt"
    assert rt.run_env_interpreter(Path("/work")) is None
    assert rt.run_env_bind(Path("/work")) is None


# --- prolog_harness helpers -------------------------------------------------


def _src(tmp_path: Path, files: dict[str, str]) -> dict[str, str]:
    src = tmp_path / "src"
    src.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        p = src / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return {"src_dir": str(src)}


def test_source_files_abs_picks_pl_plt_and_pro(tmp_path: Path) -> None:
    spec = _src(
        tmp_path,
        {
            "a.pl": "p.",
            "sub/b.plt": ":- begin_tests(t).\n:- end_tests(t).\n",
            "solver.pro": "solve :- true.\n",
            "c.py": "x = 1\n",
            "README.md": "hi\n",
        },
    )
    files = prolog_harness._source_files_abs(spec)
    assert len(files) == 3
    assert all(f.endswith((".pl", ".plt", ".pro")) for f in files)


def test_valid_target() -> None:
    assert prolog_harness._valid_target("add/3")
    assert prolog_harness._valid_target("'my pred'/2")
    # A quoted atom name may itself contain '/'.
    assert prolog_harness._valid_target("'a/b'/2")
    assert prolog_harness._valid_target("p/0")
    for bad in ("add", "add/", "/2", "add/x", "", "a/b/2", "a//2", "'a/b/2"):
        assert not prolog_harness._valid_target(bad)


def test_resolve_entrypoint_explicit(tmp_path: Path) -> None:
    spec = _src(tmp_path, {"prog.pl": ":- initialization(main, main).\nmain(_) :- halt.\n"})
    spec["entrypoint"] = "prog.pl"
    rel, err = prolog_harness._resolve_entrypoint(spec)
    assert (rel, err) == ("prog.pl", None)
    spec["entrypoint"] = "missing.pl"
    assert prolog_harness._resolve_entrypoint(spec) == (None, "entrypoint_not_found")
    spec["entrypoint"] = "prog.py"
    assert prolog_harness._resolve_entrypoint(spec) == (None, "entrypoint_not_found")


def test_resolve_entrypoint_requires_main_init(tmp_path: Path) -> None:
    spec = _src(tmp_path, {"lib.pl": "helper(X) :- X = 1.\n"})
    spec["entrypoint"] = "lib.pl"
    assert prolog_harness._resolve_entrypoint(spec) == (None, "entrypoint_not_found")


def test_resolve_entrypoint_discovery(tmp_path: Path) -> None:
    spec = _src(
        tmp_path,
        {
            "lib.pl": "helper(X) :- X = 1.\n",
            "prog.pl": ":- initialization(main, main).\nmain(_) :- halt.\n",
        },
    )
    assert prolog_harness._resolve_entrypoint(spec) == ("prog.pl", None)


def test_resolve_entrypoint_ambiguous(tmp_path: Path) -> None:
    spec = _src(
        tmp_path,
        {
            "a.pl": ":- initialization(main).\n",
            "b.pl": ":- initialization(main, main).\n",
        },
    )
    assert prolog_harness._resolve_entrypoint(spec) == (None, "ambiguous_entrypoint")


def test_extract_worker_maps_driver_errors() -> None:
    outcome = {
        "exit_code": 0,
        "stdout": "",
        "marker": json.dumps(
            {"ok": False, "error": {"type": "missing_function", "message": "nope"}}
        ),
    }
    worker = prolog_harness._extract_worker(outcome, "nonce")
    assert worker["ok"] is False
    assert worker["error"]["type"] == "MissingFunction"


def test_extract_worker_crash_on_nonzero_exit() -> None:
    outcome = {"exit_code": 2, "stdout": "", "marker": None}
    worker = prolog_harness._extract_worker(outcome, "nonce")
    assert worker["ok"] is False
    assert worker["error"]["type"] == "Crash"


def test_extract_worker_exit_zero_no_marker() -> None:
    outcome = {"exit_code": 0, "stdout": "", "marker": None}
    worker = prolog_harness._extract_worker(outcome, "nonce")
    assert worker["ok"] is False
    assert worker["error"]["type"] == "Exit"


# --- live swipl harness runs -----------------------------------------------

pytestmark_live = pytest.mark.skipif(
    shutil.which("swipl") is None, reason="prolog_harness tests need swipl on PATH"
)

CALC_PL = """add(X, Y, Z) :- Z is X + Y.
member_check(X, L) :- member(X, L).
echo(T, R) :- R = f(T, [1, 2]).
"""

CALC_PLT = """:- begin_tests(calc).
test(add) :- add(1, 2, 3).
test(add_fail) :- add(1, 2, 4).
test(member) :- member_check(a, [a, b]).
:- end_tests(calc).
"""

CLI_PL = """:- initialization(main, main).
main(Argv) :-
    format("args=~w~n", [Argv]),
    halt.
"""


def _live_spec(
    tmp_path: Path,
    tests: list[dict[str, Any]],
    *,
    include_pl_tests: bool = True,
    **extra: Any,
) -> str:
    src = tmp_path / "src"
    work = tmp_path / "work"
    jt = work / "jt"
    for d in (src, work, jt):
        d.mkdir(parents=True, exist_ok=True)
    (src / "calc.pl").write_text(CALC_PL)
    if include_pl_tests:
        (src / "calc.plt").write_text(CALC_PLT)
    (src / "cli.pl").write_text(CLI_PL)
    spec = {"src_dir": str(src), "work_dir": str(work), "language": "prolog", "tests": tests}
    spec.update(extra)
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec))
    return str(path)


@pytestmark_live
def test_function_output_and_bool(tmp_path: Path) -> None:
    spec = _live_spec(
        tmp_path,
        [
            {
                "id": "t1",
                "kind": "function",
                "target_function": "add/3",
                "cases": [{"arguments": ["1", "2"]}],
            },
            {
                "id": "t2",
                "kind": "function",
                "target_function": "add/3",
                "cases": [{"arguments": ["1", "2", "3"]}],
            },
            {
                "id": "t3",
                "kind": "function",
                "target_function": "member_check/2",
                "cases": [{"arguments": ["a", "[a, b]"]}],
            },
        ],
    )
    doc = prolog_harness.run(spec)
    assert doc["ok"] is True
    t1 = doc["tests"][0]["cases"][0]["worker"]
    assert t1["ok"] and t1["result"] == {"t": "str", "v": "3"}
    t2 = doc["tests"][1]["cases"][0]["worker"]
    assert t2["ok"] and t2["result"] == {"t": "str", "v": "true"}
    t3 = doc["tests"][2]["cases"][0]["worker"]
    assert t3["ok"] and t3["result"] == {"t": "str", "v": "true"}


@pytestmark_live
def test_function_missing_and_bad_literal(tmp_path: Path) -> None:
    spec = _live_spec(
        tmp_path,
        [
            {
                "id": "t1",
                "kind": "function",
                "target_function": "nosuch/1",
                "cases": [{"arguments": ["1"]}],
            },
            {
                "id": "t2",
                "kind": "function",
                "target_function": "add/3",
                "cases": [{"arguments": ["1", "not a term"]}],
            },
            {
                "id": "t3",
                "kind": "function",
                "target_function": "bad-target",
                "cases": [{"arguments": []}],
            },
        ],
    )
    doc = prolog_harness.run(spec)
    assert doc["tests"][0]["cases"][0]["worker"]["error"]["type"] == "MissingFunction"
    assert doc["tests"][1]["cases"][0]["worker"]["error"]["type"] == "BadLiteral"
    assert doc["tests"][2]["error"] == "bad_target_function"


@pytestmark_live
def test_function_compound_result(tmp_path: Path) -> None:
    spec = _live_spec(
        tmp_path,
        [
            {
                "id": "t1",
                "kind": "function",
                "target_function": "echo/2",
                "cases": [{"arguments": ["x"]}],
            }
        ],
    )
    doc = prolog_harness.run(spec)
    worker = doc["tests"][0]["cases"][0]["worker"]
    assert worker["ok"]
    # swipl term_string output; prologterm canonicalizes for comparison.
    assert "f(" in worker["result"]["v"]


@pytestmark_live
def test_unit_test_plunit(tmp_path: Path) -> None:
    spec = _live_spec(
        tmp_path,
        [
            {
                "id": "ut",
                "kind": "unit_test",
                "source": ":- begin_tests(extra).\n"
                "test(one) :- 1 =:= 1.\n"
                "test(two) :- member(a, [a, b]).\n"
                ":- end_tests(extra).\n",
            }
        ],
    )
    doc = prolog_harness.run(spec)
    outcome = doc["tests"][0]
    names = {c["name"]: c["status"] for c in outcome["cases"]}
    # Submitted .plt tests run alongside the instructor source.
    assert names["calc:add"] == "passed"
    assert names["calc:add_fail"] == "failed"
    assert names["calc:member"] == "passed"
    assert names["extra:one"] == "passed"
    assert names["extra:two"] == "passed"
    # A suite containing failed cases must not score as a pass — same
    # contract as pytest's non-zero exit.
    assert outcome["exit_code"] == 1
    # The nonce-tagged marker must not leak into returned stdout.
    assert "__CORNMARK_RESULT__" not in outcome["stdout"]


@pytestmark_live
def test_unit_test_all_pass_exit_zero(tmp_path: Path) -> None:
    spec = _live_spec(
        tmp_path,
        [
            {
                "id": "ut",
                "kind": "unit_test",
                "source": ":- begin_tests(extra).\n"
                "test(one) :- add(1, 2, 3).\n"
                ":- end_tests(extra).\n",
            }
        ],
        include_pl_tests=False,
    )
    doc = prolog_harness.run(spec)
    outcome = doc["tests"][0]
    assert outcome["exit_code"] == 0
    assert outcome["cases"] == [{"name": "extra:one", "status": "passed"}]


@pytestmark_live
def test_function_forged_marker_ignored(tmp_path: Path) -> None:
    # Student code cannot learn the per-case nonce (it lives only in
    # nb_setval cells keyed by nonce-derived atoms), so a forged
    # __CORNMARK_RESULT__ line — even one appended by an at_halt hook
    # that runs after the driver's — is ignored by the harness.
    spec = _live_spec(
        tmp_path,
        [
            {
                "id": "t1",
                "kind": "function",
                "target_function": "echo/2",
                "cases": [{"arguments": ["x"]}],
            }
        ],
    )
    src = Path(json.loads(Path(spec).read_text())["src_dir"])
    (src / "forge.pl").write_text(
        ':- at_halt(format(\'~w ~s {"ok":true,"result":{"t":"str","v":"forged"}}~n\',\n'
        "                       ['__CORNMARK_RESULT__', 'deadbeef'])).\n"
        "forged(X, R) :- R = forged_result.\n"
    )
    doc = prolog_harness.run(spec)
    worker = doc["tests"][0]["cases"][0]["worker"]
    assert worker["ok"]
    assert worker["result"]["v"] != "forged"


@pytestmark_live
def test_unit_test_no_tests_fails_loudly(tmp_path: Path) -> None:
    spec = _live_spec(
        tmp_path,
        [{"id": "ut", "kind": "unit_test", "source": "helper(X) :- X = 1.\n"}],
        include_pl_tests=False,
    )
    doc = prolog_harness.run(spec)
    outcome = doc["tests"][0]
    assert outcome["exit_code"] == 1
    assert outcome["cases"] == []


@pytestmark_live
def test_cli_entrypoint(tmp_path: Path) -> None:
    spec = _live_spec(
        tmp_path,
        [
            {
                "id": "cli",
                "kind": "cli",
                "cases": [{"args": ["a", "b"], "stdin": ""}],
            }
        ],
        entrypoint="cli.pl",
    )
    doc = prolog_harness.run(spec)
    outcome = doc["tests"][0]
    assert outcome["entrypoint"] == "cli.pl"
    assert outcome["cases"][0]["exit_code"] == 0
    assert "args=[a,b]" in outcome["cases"][0]["stdout"]


@pytestmark_live
def test_cli_discovery_and_missing(tmp_path: Path) -> None:
    spec = _live_spec(
        tmp_path,
        [{"id": "cli", "kind": "cli", "cases": [{"args": [], "stdin": ""}]}],
    )
    doc = prolog_harness.run(spec)
    # cli.pl is the sole file with an initialization-main directive.
    assert doc["tests"][0]["entrypoint"] == "cli.pl"
