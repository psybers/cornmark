"""Unit tests for the C++ language runtime, dependency policy, and the
harness's source-scanning / signature-recovery helpers (ADR 0062).
"""

from pathlib import Path

import pytest

from cornmark_runner import cdeps
from cornmark_runner.languages import get_language
from cornmark_runner.languages.base import LanguageError, LanguageRuntime
from cornmark_runner.requirements import RequirementsError
from cornmark_runner.service import RunnerConfig


def _cpp() -> LanguageRuntime:
    return get_language("cpp")


# --- cdeps.py dependency policy (shared with C) ------------------------------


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


# --- CppRuntime contract hooks ------------------------------------------------


def test_cpp_runtime_registered() -> None:
    rt = _cpp()
    assert rt.name == "cpp"
    assert rt.is_source_member("src/main.cpp")
    assert rt.is_source_member("src/main.C")
    assert rt.is_source_member("Util.HPP")
    assert rt.is_source_member("calc.cc")
    assert rt.is_source_member("calc.hxx")
    assert rt.is_source_member("calc.h")
    assert not rt.is_source_member("main.c")
    assert not rt.is_source_member("main.py")


def test_cpp_runtime_version() -> None:
    assert _cpp().validate_runtime_version("14") == "14"
    for bad in ("14.2", "latest", "g++", ""):
        with pytest.raises(LanguageError):
            _cpp().validate_runtime_version(bad)


def test_cpp_entrypoint_rules() -> None:
    rt = _cpp()
    assert rt.validate_entrypoint("src/main.cpp") == "src/main.cpp"
    assert rt.validate_entrypoint("main.C") == "main.C"
    for bad in (
        "main.c",
        "main.h",
        "main.hpp",
        "../main.cpp",
        "/abs/main.cpp",
        "a\\b.cpp",
        "main.cpp/",
        "",
    ):
        with pytest.raises(LanguageError):
            rt.validate_entrypoint(bad)


def test_cpp_requirements_delegate_to_cdeps() -> None:
    rt = _cpp()
    assert rt.validate_requirements(None) == []
    assert rt.validate_requirements("# only comments\n") == []
    with pytest.raises(LanguageError):
        rt.validate_requirements("zlib")
    assert rt.requirements_filename() == "dependencies.txt"
    assert rt.requirements_text([]) == ""


def test_cpp_images() -> None:
    rt = _cpp()
    cfg = RunnerConfig()
    # C++ shares the C sandbox image (g++ + baked GoogleTest).
    assert rt.sandbox_image(cfg, "14") == "cornmark-runner-sandbox:c14"
    assert rt.sandbox_dockerfile() == "backend/sandbox.c.Dockerfile"
    tag = rt.environment_image_tag(cfg, "14", [], "sha256:abc")
    assert tag.startswith("cornmark-runner-env:cpp14-")
    assert tag == rt.environment_image_tag(cfg, "14", [], "sha256:abc")
    assert tag != rt.environment_image_tag(cfg, "14", [], "sha256:abd")


def test_cpp_compile_and_exec_argv() -> None:
    rt = _cpp()
    argv = rt.compile_argv(src_dir="/work/src", build_dir="/work/build")
    assert argv is not None
    script = argv[-1]
    assert "g++" in script and "gnu++20" in script
    assert "/work/src" in script and "/work/build" in script
    exec_argv = rt.exec_argv()
    assert exec_argv[0] == "python3"
    assert exec_argv[1].endswith("cpp_harness.py")
    env = rt.exec_env()
    assert any(e.startswith("PYTHONPATH=/opt/cornmark") for e in env)
    assert any(e.startswith("PATH=") for e in env)


def test_cpp_no_package_stage() -> None:
    rt = _cpp()
    cfg = RunnerConfig()
    assert rt.test_runner_requirement(cfg) is None
    script = rt.package_install_script(cfg, system_site=False, extra_requirements=[])
    assert "freeze.txt" in script
    assert rt.environment_build_script(cfg, []) == ": > /work/freeze.txt"
    assert rt.freeze_filename() == "freeze.txt"
    assert rt.run_env_interpreter(None) is None  # type: ignore[arg-type]
    assert rt.run_env_bind(None) is None  # type: ignore[arg-type]


# --- cpp_harness source scanning / signature classification --------------------

CALC_CPP = """#include <string>

static int helper(int x) { return x * 2; }

int add(int a, int b) noexcept { return a + b + helper(0); }

std::string greet(const std::string &name) { return "hi " + name; }

const char *shout(const char *s) { return s; }

unsigned long long area(unsigned int w, unsigned int h) {
    return (unsigned long long)w * h;
}

namespace hidden {
int add(int a, int b) { return a - b; }  // namespaced: not discovered
}

int main(int argc, char **argv) { return add(1, 2); }
"""


def _src(tmp_path: Path, text: str = CALC_CPP, name: str = "calc.cpp") -> dict[str, str]:
    src = tmp_path / "src"
    src.mkdir(parents=True, exist_ok=True)
    (src / name).write_text(text)
    return {"src_dir": str(src)}


def test_discover_function_finds_unique_definition(tmp_path: Path) -> None:
    from cornmark_runner import cpp_harness

    spec = _src(tmp_path)
    candidates, err = cpp_harness._discover_functions_cpp(spec, "add")
    assert err is None and candidates is not None
    assert len(candidates) == 1
    sig = candidates[0].sig
    assert sig.ret.kind == "int" and len(sig.params) == 2
    assert sig.source_rel == "calc.cpp"
    # static functions are discoverable (the worker #includes the TU).
    candidates, err = cpp_harness._discover_functions_cpp(spec, "helper")
    assert err is None and candidates is not None and len(candidates[0].sig.params) == 1


def test_discover_function_cpp_signature_kinds(tmp_path: Path) -> None:
    from cornmark_runner import cpp_harness

    spec = _src(tmp_path)
    candidates, _ = cpp_harness._discover_functions_cpp(spec, "greet")
    assert candidates is not None
    sig = candidates[0].sig
    assert sig.ret.kind == "string" and sig.params[0].kind == "string"
    candidates, _ = cpp_harness._discover_functions_cpp(spec, "shout")
    assert candidates is not None
    sig = candidates[0].sig
    assert sig.ret.kind == "cstring" and sig.params[0].kind == "cstring"
    candidates, _ = cpp_harness._discover_functions_cpp(spec, "area")
    assert candidates is not None
    sig = candidates[0].sig
    assert sig.ret.decl == "unsigned long long" and sig.ret.is_unsigned


def test_discover_function_overloads(tmp_path: Path) -> None:
    from cornmark_runner import cpp_harness

    text = """
int pick(int x) { return x; }
int pick(double x) { return (int)x; }
std::string pick(const std::string &s) { return s; }
"""
    spec = _src(tmp_path, text)
    candidates, err = cpp_harness._discover_functions_cpp(spec, "pick")
    assert err is None and candidates is not None
    assert len(candidates) == 3
    # Overload resolution picks by argument literal kind.
    sig, sel_err = cpp_harness._select_signature(candidates, [1])
    assert sel_err is None and sig is not None
    assert sig.params[0].kind == "int"
    sig, sel_err = cpp_harness._select_signature(candidates, [1.5])
    assert sel_err is None and sig is not None
    assert sig.params[0].kind == "double"
    sig, sel_err = cpp_harness._select_signature(candidates, ["x"])
    assert sel_err is None and sig is not None
    assert sig.params[0].kind == "string"
    # Arity mismatch → TypeError worker error.
    _, sel_err = cpp_harness._select_signature(candidates, [1, 2])
    assert sel_err is not None and sel_err["error"]["type"] == "TypeError"


def test_discover_function_errors(tmp_path: Path) -> None:
    from cornmark_runner import cpp_harness

    spec = _src(tmp_path)
    candidates, err = cpp_harness._discover_functions_cpp(spec, "missing")
    assert candidates is None and err == "function_not_found"
    (tmp_path / "src" / "other.cpp").write_text("int add(int a, int b) { return a - b; }\n")
    candidates, err = cpp_harness._discover_functions_cpp(spec, "add")
    assert candidates is None and err == "ambiguous_function"


def test_discover_function_unsupported_signatures(tmp_path: Path) -> None:
    from cornmark_runner import cpp_harness

    cases = {
        "struct": "struct point { int x; };\nstruct point origin(struct point p) { return p; }\n",
        "fnptr": "typedef int (*cb)(int);\nint apply(cb f, int x) { return f(x); }\n",
        "array": "int first(int vals[4]) { return vals[0]; }\n",
        "mutref": "void bump(int &x) { x++; }\n",
        "rref": "void bump(int &&x) { }\n",
        "vector": "#include <vector>\nint size(std::vector<int> v) { return (int)v.size(); }\n",
        "namespace-fn": "namespace ns { int deep(int x) { return x; } }\n",
        "auto": "auto ident(auto x) { return x; }\n",
    }
    names = {
        "struct": "origin",
        "fnptr": "apply",
        "array": "first",
        "mutref": "bump",
        "rref": "bump",
        "vector": "size",
        "namespace-fn": "deep",
        "auto": "ident",
    }
    for label, text in cases.items():
        sub = tmp_path / label
        spec = _src(sub, text, "x.cpp")
        candidates, err = cpp_harness._discover_functions_cpp(spec, names[label])
        assert candidates is None, label
        assert err in {"function_not_found", "unsupported_signature"}, (label, err)


def test_discover_function_ignores_comments_strings_and_calls(tmp_path: Path) -> None:
    from cornmark_runner import cpp_harness

    text = """
// int fake(int a) { return a; }
/* char *also_fake() { return nullptr; } */
const char *s = "int stringlit(int x) { return x; }";
int caller(int a) {
    int r = add(a, a);   // add(a,a) is a call, not a definition
    return r;
}
int add(int a, int b) { return a + b; }
"""
    spec = _src(tmp_path, text)
    candidates, err = cpp_harness._discover_functions_cpp(spec, "add")
    assert err is None and candidates is not None
    for name in ("fake", "stringlit", "also_fake"):
        c, e = cpp_harness._discover_functions_cpp(spec, name)
        assert c is None and e == "function_not_found", name


def test_discover_function_header_definition(tmp_path: Path) -> None:
    from cornmark_runner import cpp_harness

    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "util.hpp").write_text("inline int twice(int x) { return x * 2; }\n")
    spec = _src(tmp_path, "int use() { return 0; }\n", "use.cpp")
    candidates, err = cpp_harness._discover_functions_cpp(spec, "twice")
    assert err is None and candidates is not None
    assert candidates[0].sig.source_rel == "util.hpp"


def test_discover_function_cpp_lexical_edge_cases(tmp_path: Path) -> None:
    """Digit separators and raw strings must not desync the scanner."""
    from cornmark_runner import cpp_harness

    text = """
const char *blob = R"json({"a":1} "quoted" })json";
int magic() {
    int x = 1'000'000;
    unsigned long long y = 0xDEAD'BEEF;
    return x + (int)(y & 0xff);
}
int after() noexcept(sizeof(int) > 0) { return 7; }
int with_default(int x = magic() % 3) { return x; }
"""
    spec = _src(tmp_path, text)
    candidates, err = cpp_harness._discover_functions_cpp(spec, "magic")
    assert err is None and candidates is not None
    candidates, err = cpp_harness._discover_functions_cpp(spec, "after")
    assert err is None and candidates is not None
    candidates, err = cpp_harness._discover_functions_cpp(spec, "with_default")
    assert err is None and candidates is not None
    assert candidates[0].sig.params[0].kind == "int"


def test_classify_param_cpp_unnamed_and_char_families(tmp_path: Path) -> None:
    from cornmark_runner import cpp_harness

    text = """
int a(const char *) { return 1; }
int b(char *) { return 2; }
int c(signed char *p) { return 3; }
int d(unsigned char *) { return 4; }
int e(std::string &&s) { return 5; }
int f(const std::string &) { return 6; }
"""
    spec = _src(tmp_path, text)
    for name, kind in (("a", "cstring"), ("b", "cstring"), ("f", "string")):
        candidates, err = cpp_harness._discover_functions_cpp(spec, name)
        assert err is None and candidates is not None, name
        assert candidates[0].sig.params[0].kind == kind, name
    # signed/unsigned char* cannot bind the worker's char* buffer, and
    # rvalue references are unsupported — all fail closed.
    for name in ("c", "d", "e"):
        candidates, err = cpp_harness._discover_functions_cpp(spec, name)
        assert candidates is None, name
        assert err == "unsupported_signature", (name, err)


def test_literal_kind_scores_bytes_as_str() -> None:
    from cornmark_runner import cpp_harness

    ctype = cpp_harness._CSTRING
    assert cpp_harness._arg_score(ctype, b"hi") == 3
    assert cpp_harness._literal_kind(b"hi") == "str"


def test_entrypoint_discovery_and_explicit(tmp_path: Path) -> None:
    from cornmark_runner import cpp_harness

    spec = _src(tmp_path)
    assert cpp_harness._discover_entrypoint_cpp(spec) == ("calc.cpp", None)
    spec["entrypoint"] = "calc.cpp"
    assert cpp_harness._resolve_entrypoint_cpp(spec) == ("calc.cpp", None)
    spec["entrypoint"] = "missing.cpp"
    assert cpp_harness._resolve_entrypoint_cpp(spec) == (None, "entrypoint_not_found")
    spec["entrypoint"] = "calc.c"  # .c is not a C++ impl member
    assert cpp_harness._resolve_entrypoint_cpp(spec) == (None, "entrypoint_not_found")
    spec2 = _src(tmp_path / "nomain", "int f() { return 0; }\n")
    assert cpp_harness._discover_entrypoint_cpp(spec2) == (None, "entrypoint_not_found")


def test_trampoline_types() -> None:
    from cornmark_runner import cpp_harness

    assert cpp_harness._trampoline_types("void") == []
    assert cpp_harness._trampoline_types("") == []
    assert cpp_harness._trampoline_types("int argc, char **argv") == ["int", "char **"]
    assert cpp_harness._trampoline_types("int argc, char *argv[]") == ["int", "char **"]
    assert cpp_harness._trampoline_types("char **envp") == ["char **"]
    assert cpp_harness._trampoline_types("int a, char **b, int c, char **d") is None
    assert cpp_harness._trampoline_types("double x") is None


def test_worker_source_shape(tmp_path: Path) -> None:
    from cornmark_runner import cpp_harness

    spec = _src(tmp_path)
    candidates, _ = cpp_harness._discover_functions_cpp(spec, "add")
    assert candidates is not None
    sig = candidates[0].sig
    src = cpp_harness._worker_source_cpp(sig, sig.source_rel, str(tmp_path / "src"))
    assert '#include "' in src and "calc.cpp" in src
    assert "#define main cornmark_program_main" in src
    assert "cm_emit_int" in src and "fork()" in src
    assert "#include <string>" in src


def test_encode_arg_cpp_and_protocol(tmp_path: Path) -> None:
    from cornmark_runner import cpp_harness

    spec = _src(tmp_path)
    candidates, _ = cpp_harness._discover_functions_cpp(spec, "add")
    assert candidates is not None
    sig = candidates[0].sig
    nonce = "ab" * 16
    stdin_bytes, err = cpp_harness._protocol_bytes_cpp(sig, [1, 2], nonce)
    assert err is None and stdin_bytes == b"nonce " + nonce.encode() + b"\n2\ni\t1\ni\t2\n"
    # std::string accepts str/bytes but not None.
    candidates, _ = cpp_harness._discover_functions_cpp(spec, "greet")
    assert candidates is not None
    sig2 = candidates[0].sig
    data, err = cpp_harness._protocol_bytes_cpp(sig2, ["world"], nonce)
    assert err is None and data is not None and b"s\t776f726c64" in data
    _, err = cpp_harness._protocol_bytes_cpp(sig2, [None], nonce)
    assert err is not None and err["error"]["type"] == "TypeError"
    # const char * accepts None as nullptr.
    candidates, _ = cpp_harness._discover_functions_cpp(spec, "shout")
    assert candidates is not None
    sig3 = candidates[0].sig
    data, err = cpp_harness._protocol_bytes_cpp(sig3, [None], nonce)
    assert err is None and data is not None and data.endswith(b"n\t\n")
    # Out-of-range int → TypeError.
    _, err = cpp_harness._protocol_bytes_cpp(sig, [99999999999999999999, 1], nonce)
    assert err is not None and err["error"]["type"] == "TypeError"
