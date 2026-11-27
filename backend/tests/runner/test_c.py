"""Unit tests for the C language runtime, dependency policy, and the
harness's source-scanning / signature-recovery helpers (ADR 0061).
"""

from pathlib import Path

import pytest

from cornmark_runner import cdeps
from cornmark_runner.languages import get_language
from cornmark_runner.languages.base import LanguageError, LanguageRuntime
from cornmark_runner.requirements import RequirementsError
from cornmark_runner.service import RunnerConfig


def _c() -> LanguageRuntime:
    return get_language("c")


# --- cdeps.py dependency policy --------------------------------------------


def test_cdeps_accepts_empty_and_comments() -> None:
    assert cdeps.validate_dependencies(None) == []
    assert cdeps.validate_dependencies("") == []
    assert cdeps.validate_dependencies("# nothing needed\n\n   \n# more\n") == []


@pytest.mark.parametrize("line", ["zlib", "libfoo.a", "https://x", "-lm"])
def test_cdeps_rejects_any_requirement(line: str) -> None:
    with pytest.raises(RequirementsError):
        cdeps.validate_dependencies(f"# ok\n{line}\n")


def test_cdeps_render_and_key() -> None:
    assert cdeps.dependencies_to_text([]) == ""
    assert cdeps.dependency_key("anything") == ""


# --- CRuntime contract hooks ------------------------------------------------


def test_c_runtime_registered() -> None:
    rt = _c()
    assert rt.name == "c"
    assert rt.is_source_member("src/main.c")
    assert rt.is_source_member("Util.H")
    assert rt.is_source_member("calc.c")
    assert not rt.is_source_member("main.cc")
    assert not rt.is_source_member("main.py")


def test_c_runtime_version() -> None:
    assert _c().validate_runtime_version("14") == "14"
    for bad in ("14.2", "latest", "gcc", ""):
        with pytest.raises(LanguageError):
            _c().validate_runtime_version(bad)


def test_c_entrypoint_rules() -> None:
    rt = _c()
    assert rt.validate_entrypoint("src/main.c") == "src/main.c"
    for bad in (
        "main.h",
        "main.cc",
        "../main.c",
        "/abs/main.c",
        "a\\b.c",
        "main.c/",
        "",
    ):
        with pytest.raises(LanguageError):
            rt.validate_entrypoint(bad)


def test_c_requirements_delegate_to_cdeps() -> None:
    rt = _c()
    assert rt.validate_requirements(None) == []
    assert rt.validate_requirements("# only comments\n") == []
    with pytest.raises(LanguageError):
        rt.validate_requirements("zlib")
    assert rt.requirements_filename() == "dependencies.txt"
    assert rt.requirements_text([]) == ""


def test_c_images() -> None:
    rt = _c()
    cfg = RunnerConfig()
    assert rt.sandbox_image(cfg, "14") == "cornmark-runner-sandbox:c14"
    assert rt.sandbox_dockerfile() == "backend/sandbox.c.Dockerfile"
    tag = rt.environment_image_tag(cfg, "14", [], "sha256:abc")
    assert tag.startswith("cornmark-runner-env:c14-")
    assert tag == rt.environment_image_tag(cfg, "14", [], "sha256:abc")
    assert tag != rt.environment_image_tag(cfg, "14", [], "sha256:abd")


def test_c_compile_and_exec_argv() -> None:
    rt = _c()
    argv = rt.compile_argv(src_dir="/work/src", build_dir="/work/build")
    assert argv is not None
    script = argv[-1]
    assert "gcc" in script and "/work/src" in script and "/work/build" in script
    exec_argv = rt.exec_argv()
    assert exec_argv[0] == "python3"
    assert exec_argv[1].endswith("c_harness.py")
    env = rt.exec_env()
    assert any(e.startswith("PYTHONPATH=/opt/cornmark") for e in env)
    assert any(e.startswith("PATH=") for e in env)


def test_c_no_package_stage() -> None:
    rt = _c()
    cfg = RunnerConfig()
    assert rt.test_runner_requirement(cfg) is None
    script = rt.package_install_script(cfg, system_site=False, extra_requirements=[])
    assert "freeze.txt" in script
    assert rt.environment_build_script(cfg, []) == ": > /work/freeze.txt"
    assert rt.freeze_filename() == "freeze.txt"
    assert rt.run_env_interpreter(None) is None  # type: ignore[arg-type]
    assert rt.run_env_bind(None) is None  # type: ignore[arg-type]


# --- c_harness source scanning ----------------------------------------------


CALC_C = """#include <stdio.h>
#include "util.h"

static int helper(int x) { return x * 2; }

int add(int a, int b) { return a + b + helper(0); }

const char *greet(const char *name) { return name; }

unsigned long area(unsigned int w, unsigned int h) { return (unsigned long)w * h; }

int main(void) { return add(1, 2); }
"""


def _src(tmp_path: Path, text: str = CALC_C, name: str = "calc.c") -> dict[str, str]:
    src = tmp_path / "src"
    src.mkdir(parents=True, exist_ok=True)
    (src / name).write_text(text)
    return {"src_dir": str(src)}


def test_discover_function_finds_unique_definition(tmp_path: Path) -> None:
    from cornmark_runner import c_harness

    spec = _src(tmp_path)
    sig, err = c_harness._discover_function_c(spec, "add")
    assert err is None and sig is not None
    assert sig.ret.kind == "int" and len(sig.params) == 2
    assert sig.source_rel == "calc.c"
    # static functions are discoverable (the worker #includes the TU).
    sig, err = c_harness._discover_function_c(spec, "helper")
    assert err is None and sig is not None and len(sig.params) == 1


def test_discover_function_string_and_unsigned(tmp_path: Path) -> None:
    from cornmark_runner import c_harness

    spec = _src(tmp_path)
    sig, _ = c_harness._discover_function_c(spec, "greet")
    assert sig is not None
    assert sig.ret.kind == "string" and sig.params[0].kind == "string"
    sig, _ = c_harness._discover_function_c(spec, "area")
    assert sig is not None
    assert sig.ret.decl == "unsigned long" and sig.ret.is_unsigned
    assert all(p.kind == "int" and p.is_unsigned for p in sig.params)


def test_discover_function_errors(tmp_path: Path) -> None:
    from cornmark_runner import c_harness

    spec = _src(tmp_path)
    assert c_harness._discover_function_c(spec, "missing") == (None, "function_not_found")
    (tmp_path / "src" / "other.c").write_text("int add(int a, int b) { return a - b; }\n")
    assert c_harness._discover_function_c(spec, "add") == (None, "ambiguous_function")


def test_discover_function_unsupported_signatures(tmp_path: Path) -> None:
    from cornmark_runner import c_harness

    cases = {
        "struct": "struct point { int x; };\nstruct point origin(struct point p) { return p; }\n",
        "fnptr": "typedef int (*cb)(int);\nint apply(cb f, int x) { return f(x); }\n",
        "array": "int first(int vals[4]) { return vals[0]; }\n",
        "longdouble": "long double pi(void) { return 3.14L; }\n",
        "varargs": "int sum(int n, ...) { return n; }\n",
    }
    for label, text in cases.items():
        spec = _src(tmp_path / label, text, "x.c")
        sig, err = c_harness._discover_function_c(
            spec,
            {
                "struct": "origin",
                "fnptr": "apply",
                "array": "first",
                "longdouble": "pi",
                "varargs": "sum",
            }[label],
        )
        assert sig is None and err == "unsupported_signature", label


def test_discover_function_ignores_comments_strings_and_calls(tmp_path: Path) -> None:
    from cornmark_runner import c_harness

    text = """
// int fake(int a) { return a; }
/* char *also_fake(void) { return 0; } */
const char *s = "int stringlit(int x) { return x; }";
int caller(int a) {
    int r = add(a, a);   /* add(a,a) is a call, not a definition */
    return r;
}
int add(int a, int b) { return a + b; }
"""
    spec = _src(tmp_path, text)
    sig, err = c_harness._discover_function_c(spec, "add")
    assert err is None and sig is not None
    assert c_harness._discover_function_c(spec, "fake") == (None, "function_not_found")
    assert c_harness._discover_function_c(spec, "stringlit") == (None, "function_not_found")
    assert c_harness._discover_function_c(spec, "also_fake") == (None, "function_not_found")


def test_discover_function_header_definition(tmp_path: Path) -> None:
    from cornmark_runner import c_harness

    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "util.h").write_text("static inline int twice(int x) { return x * 2; }\n")
    spec = _src(tmp_path, "int use(void) { return 0; }\n", "use.c")
    sig, err = c_harness._discover_function_c(spec, "twice")
    assert err is None and sig is not None and sig.source_rel == "util.h"


def test_entrypoint_discovery_and_explicit(tmp_path: Path) -> None:
    from cornmark_runner import c_harness

    spec = _src(tmp_path)
    assert c_harness._discover_entrypoint_c(spec) == ("calc.c", None)
    spec["entrypoint"] = "calc.c"
    assert c_harness._resolve_entrypoint_c(spec) == ("calc.c", None)
    spec["entrypoint"] = "missing.c"
    assert c_harness._resolve_entrypoint_c(spec) == (None, "entrypoint_not_found")
    # No main → discovery fails.
    spec2 = _src(tmp_path / "nomain", "int f(void) { return 0; }\n")
    assert c_harness._discover_entrypoint_c(spec2) == (None, "entrypoint_not_found")


def test_worker_source_shape(tmp_path: Path) -> None:
    from cornmark_runner import c_harness

    spec = _src(tmp_path)
    sig, _ = c_harness._discover_function_c(spec, "add")
    assert sig is not None
    src = c_harness._worker_source(sig, sig.source_rel)
    assert '#include "/work/src/calc.c"' in src
    assert "#define main cornmark_program_main" in src
    assert "cm_emit_int" in src and "fork()" in src


def test_encode_arg_and_protocol(tmp_path: Path) -> None:
    from cornmark_runner import c_harness, literals

    spec = _src(tmp_path)
    sig, _ = c_harness._discover_function_c(spec, "add")
    assert sig is not None
    nonce = "ab" * 16
    data, err = c_harness._protocol_bytes(sig, ["1", "2"], nonce)
    assert err is None and data == b"nonce " + nonce.encode() + b"\n2\ni\t1\ni\t2\n"
    # Wrong arity → TypeError worker error.
    _, err = c_harness._protocol_bytes(sig, ["1"], nonce)
    assert err is not None and err["error"]["type"] == "TypeError"
    # Bad literal → BadLiteral (config error upstream).
    _, err = c_harness._protocol_bytes(sig, ["not-a-literal", "2"], nonce)
    assert err is not None and err["error"]["type"] == "BadLiteral"
    # String signature accepts str/bytes/None.
    sig2, _ = c_harness._discover_function_c(spec, "greet")
    assert sig2 is not None
    data, err = c_harness._protocol_bytes(sig2, ['"world"'], nonce)
    assert err is None and data is not None and b"s\t776f726c64" in data
    data, err = c_harness._protocol_bytes(sig2, ["None"], nonce)
    assert err is None and data is not None and data.endswith(b"n\t\n")
    _, err = c_harness._protocol_bytes(sig2, ["123"], nonce)
    assert err is not None and err["error"]["type"] == "TypeError"
    # Out-of-range int → TypeError.
    _, err = c_harness._protocol_bytes(sig, ["99999999999999999999", "1"], nonce)
    assert err is not None and err["error"]["type"] == "TypeError"
    assert literals.literal_eval_source("1", where="argument") == 1
