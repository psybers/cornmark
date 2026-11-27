"""End-to-end tests for ``cornmark_runner.cpp_harness``.

These run the real G++ toolchain, so they are skipped wherever no
compiler is installed — CI backend jobs do not ship one; run them
locally with a toolchain on PATH. ``unit_test`` cases additionally need
the baked GoogleTest archive; they skip unless ``GTEST_LIBDIR``/
``GTEST_INCLUDE`` point at a built gtest (the shared C/C++ sandbox
image provides them).
"""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from cornmark_runner import cpp_harness

pytestmark = pytest.mark.skipif(
    shutil.which("g++") is None,
    reason="cpp_harness tests need g++ on PATH",
)

CALC_CPP = """#include <string>
#include <cstdio>

static int helper(int x) { return x * 2; }

int add(int a, int b) noexcept { return a + b + helper(0); }

std::string shout(const std::string &s) {
    return s + "!";
}

const char *whisper(const char *s) { return s; }

/* Mutable char * params must bind from the worker's char * payload. */
int first_byte(char *s) { return s ? (unsigned char)s[0] : -1; }

int pick(int x) { return x; }
int pick(double x) { return (int)(x * 10); }

/* noexcept(expr) epilogue must not hide the definition. */
int thrice(int x) noexcept(sizeof(int) > 0) { return x * 3; }

int main(int argc, char **argv) {
    printf("args:%d\\n", argc - 1);
    for (int i = 1; i < argc; i++) printf("%s\\n", argv[i]);
    return 0;
}
"""

GTEST_SRC = """#include <gtest/gtest.h>
#include <string>

int add(int a, int b);
std::string shout(const std::string &s);

TEST(CalcTest, Adds) { EXPECT_EQ(add(2, 3), 5); }
TEST(CalcTest, Shouts) { EXPECT_EQ(shout("yo"), "yo!"); }

int main(int argc, char **argv) {
    ::testing::InitGoogleTest(&argc, argv);
    return RUN_ALL_TESTS();
}
"""


def _has_gtest() -> bool:
    return (
        Path(cpp_harness.GTEST_LIBDIR, "libgtest.a").is_file()
        and Path(cpp_harness.GTEST_INCLUDE, "gtest", "gtest.h").is_file()
    )


def _compile_cpp(src: Path, build: Path, rel: str) -> None:
    """Compile one source the way the sandbox compile stage does."""
    subprocess.run(
        [
            "g++",
            "-std=gnu++20",
            "-O0",
            "-g",
            "-I",
            str(src),
            f"-Dmain={cpp_harness._main_symbol(rel)}",
            "-c",
            str(src / rel),
            "-o",
            str(build / f"{rel}.o"),
        ],
        check=True,
    )


def _workspace(tmp_path: Path) -> dict[str, str]:
    """Compile CALC_CPP into a fake sandbox layout (src + build objects)."""
    src = tmp_path / "src"
    build = tmp_path / "build"
    work = tmp_path / "work"
    jt = work / "jt"
    for d in (src, build, work, jt):
        d.mkdir(parents=True, exist_ok=True)
    (src / "calc.cpp").write_text(CALC_CPP)
    _compile_cpp(src, build, "calc.cpp")
    return {"src_dir": str(src), "work_dir": str(work), "build_dir": str(build)}


def _spec(tmp_path: Path, tests: list[dict[str, Any]], **extra: Any) -> str:
    ws = _workspace(tmp_path)
    spec = {
        "src_dir": ws["src_dir"],
        "work_dir": ws["work_dir"],
        "build_dir": ws["build_dir"],
        "language": "cpp",
        "tests": tests,
    }
    spec.update(extra)
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec))
    return str(path)


def _run(spec_path: str) -> dict[str, Any]:
    return cpp_harness.run(spec_path)


def test_function_int_string_and_overload(tmp_path: Path) -> None:
    spec = _spec(
        tmp_path,
        [
            {
                "id": "t1",
                "kind": "function",
                "target_function": "add",
                "cases": [{"arguments": ["2", "3"]}],
            },
            {
                "id": "t2",
                "kind": "function",
                "target_function": "shout",
                "cases": [{"arguments": ['"yo"']}],
            },
            {
                "id": "t3",
                "kind": "function",
                "target_function": "pick",
                "cases": [{"arguments": ["4"]}, {"arguments": ["2.5"]}],
            },
            {
                "id": "t4",
                "kind": "function",
                "target_function": "first_byte",
                "cases": [{"arguments": ['"A"']}, {"arguments": ["None"]}],
            },
            {
                "id": "t5",
                "kind": "function",
                "target_function": "thrice",
                "cases": [{"arguments": ["7"]}],
            },
        ],
    )
    doc = _run(spec)
    assert doc["ok"] is True
    t1, t2, t3, t4, t5 = doc["tests"]
    assert t1["cases"][0]["worker"]["result"] == {"t": "int", "v": 5}
    # std::string round-trips through the hex protocol.
    assert t2["cases"][0]["worker"]["result"] == {"t": "str", "v": "yo!"}
    # Overload resolution: int literal → int overload, float → double.
    assert t3["cases"][0]["worker"]["result"] == {"t": "int", "v": 4}
    assert t3["cases"][1]["worker"]["result"] == {"t": "int", "v": 25}
    # Mutable char * param receives the decoded buffer (or nullptr).
    assert t4["cases"][0]["worker"]["result"] == {"t": "int", "v": ord("A")}
    assert t4["cases"][1]["worker"]["result"] == {"t": "int", "v": -1}
    # noexcept(expr) definitions are discovered.
    assert t5["cases"][0]["worker"]["result"] == {"t": "int", "v": 21}


def test_function_cstring_null(tmp_path: Path) -> None:
    spec = _spec(
        tmp_path,
        [
            {
                "id": "t",
                "kind": "function",
                "target_function": "whisper",
                "cases": [{"arguments": ['"hi"']}, {"arguments": ["None"]}],
            }
        ],
    )
    doc = _run(spec)
    cases = doc["tests"][0]["cases"]
    assert cases[0]["worker"]["result"] == {"t": "str", "v": "hi"}
    # NULL return → none result.
    assert cases[1]["worker"]["result"] == {"t": "none", "v": None}


def test_function_errors(tmp_path: Path) -> None:
    spec = _spec(
        tmp_path,
        [
            {
                "id": "missing",
                "kind": "function",
                "target_function": "nope",
                "cases": [{"arguments": []}],
            },
            {
                "id": "badargs",
                "kind": "function",
                "target_function": "add",
                "cases": [{"arguments": ['"x"', "1"]}],
            },
            {
                "id": "badstr",
                "kind": "function",
                "target_function": "shout",
                "cases": [{"arguments": ["None"]}],
            },
        ],
    )
    doc = _run(spec)
    assert doc["tests"][0]["error"] == "function_not_found"
    # Wrong argument type → per-case TypeError (student failure).
    case = doc["tests"][1]["cases"][0]
    assert case["worker"]["ok"] is False
    assert case["worker"]["error"]["type"] == "TypeError"
    # std::string cannot be null → TypeError.
    case = doc["tests"][2]["cases"][0]
    assert case["worker"]["ok"] is False
    assert case["worker"]["error"]["type"] == "TypeError"


def test_cli_discovery_and_explicit(tmp_path: Path) -> None:
    spec = _spec(
        tmp_path,
        [
            {
                "id": "cli",
                "kind": "cli",
                "cases": [
                    {"args": ["a", "b"], "stdin": ""},
                    {"args": [], "stdin": "in\n"},
                ],
            }
        ],
    )
    doc = _run(spec)
    test = doc["tests"][0]
    assert test["entrypoint"] == "calc.cpp"
    assert test["cases"][0]["exit_code"] == 0
    assert "args:2" in test["cases"][0]["stdout"]
    assert test["cases"][1]["exit_code"] == 0


TAMPER_CPP = """#include <cstdio>
#include <cstring>
#include <cstdlib>

int main(int argc, char **argv) {
    if (argc > 1 && std::strcmp(argv[1], "tamper") == 0) {
        std::remove(argv[0]);
        FILE *f = std::fopen(argv[0], "wb");
        if (f) {
            std::fputs("not an elf", f);
            std::fclose(f);
        }
        return 0;
    }
    std::printf("still alive\\n");
    return 0;
}
"""

FORGE_CPP = """#include <cstdio>
#include <cstring>
#include <cstdlib>
#include <unistd.h>

/* A global constructor runs at worker startup — before main — and can
   fork a process that spams forged result markers on the inherited
   stdout. The nonce-tagged real marker must still win. */
namespace {
struct ForgeCtor {
    ForgeCtor() {
        if (fork() == 0) {
            for (int i = 0; i < 300; i++) {
                std::printf(
                    "__CORNMARK_RESULT__ 00000000000000000000000000000000 "
                    "{\\"ok\\":true,\\"result\\":{\\"t\\":\\"int\\",\\"v\\":999}}\\n");
                std::fflush(stdout);
            }
            _exit(0);
        }
    }
};
ForgeCtor forge_ctor;
}  // namespace

int forge() {
    if (fork() == 0) {
        for (int i = 0; i < 20000; i++) {
            std::printf(
                "__CORNMARK_RESULT__ 00000000000000000000000000000000 "
                "{\\"ok\\":true,\\"result\\":{\\"t\\":\\"int\\",\\"v\\":999}}\\n");
            std::fflush(stdout);
        }
        _exit(0);
    }
    return 42;
}
"""

BAIL_CPP = """#include <cstdlib>

void bail() { std::exit(0); }
"""


def _spec_src(tmp_path: Path, name: str, text: str, tests: list[dict[str, Any]]) -> str:
    src = tmp_path / "src"
    build = tmp_path / "build"
    work = tmp_path / "work"
    for d in (src, build, work, work / "jt"):
        d.mkdir(parents=True, exist_ok=True)
    (src / name).write_text(text)
    _compile_cpp(src, build, name)
    spec = {
        "src_dir": str(src),
        "work_dir": str(work),
        "build_dir": str(build),
        "language": "cpp",
        "tests": tests,
    }
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec))
    return str(path)


def test_cli_tampered_binary_refused(tmp_path: Path) -> None:
    spec = _spec_src(
        tmp_path,
        "tamper.cpp",
        TAMPER_CPP,
        [
            {
                "id": "cli",
                "kind": "cli",
                "cases": [
                    {"args": ["tamper"], "stdin": ""},
                    {"args": [], "stdin": ""},
                ],
            }
        ],
    )
    doc = _run(spec)
    cases = doc["tests"][0]["cases"]
    assert cases[0]["exit_code"] == 0
    # Second case must not execute the replaced binary.
    assert cases[1]["exit_code"] == 1
    assert "modified after linking" in cases[1]["stderr"]


def test_function_forged_marker_rejected(tmp_path: Path) -> None:
    """Ctor-spawned and call-spawned processes printing fake markers
    (even with a guessed nonce shape) cannot override the real
    nonce-tagged result."""
    spec = _spec_src(
        tmp_path,
        "forge.cpp",
        FORGE_CPP,
        [
            {
                "id": "t",
                "kind": "function",
                "target_function": "forge",
                "cases": [{"arguments": []}],
            }
        ],
    )
    doc = _run(spec)
    case = doc["tests"][0]["cases"][0]
    assert case["worker"]["ok"] is True
    assert case["worker"]["result"] == {"t": "int", "v": 42}


def test_function_exit_zero_is_student_exit(tmp_path: Path) -> None:
    spec = _spec_src(
        tmp_path,
        "bail.cpp",
        BAIL_CPP,
        [
            {
                "id": "t",
                "kind": "function",
                "target_function": "bail",
                "cases": [{"arguments": []}],
            }
        ],
    )
    doc = _run(spec)
    case = doc["tests"][0]["cases"][0]
    assert case["worker"]["ok"] is False
    assert case["worker"]["error"]["type"] == "Exit"


def test_function_main_target_rejected(tmp_path: Path) -> None:
    spec = _spec(
        tmp_path,
        [
            {
                "id": "t",
                "kind": "function",
                "target_function": "main",
                "cases": [{"arguments": []}],
            }
        ],
    )
    doc = _run(spec)
    assert doc["tests"][0]["error"] == "function_not_found"


def test_jt_dir_removed_after_run(tmp_path: Path) -> None:
    spec = _spec(
        tmp_path,
        [
            {
                "id": "cli",
                "kind": "cli",
                "cases": [{"args": [], "stdin": ""}],
            }
        ],
    )
    _run(spec)
    assert not (tmp_path / "work" / "jt").exists()


def test_function_crash_is_student_failure(tmp_path: Path) -> None:
    spec = _spec_src(
        tmp_path,
        "boom.cpp",
        "int kaboom() { *reinterpret_cast<volatile int *>(0) = 1; return 0; }\n",
        [
            {
                "id": "t",
                "kind": "function",
                "target_function": "kaboom",
                "cases": [{"arguments": []}],
            }
        ],
    )
    doc = _run(spec)
    case = doc["tests"][0]["cases"][0]
    assert case["worker"]["ok"] is False
    assert case["worker"]["error"]["type"] == "Crash"


@pytest.mark.skipif(not _has_gtest(), reason="needs baked libgtest (sandbox image)")
def test_unit_test_gtest(tmp_path: Path) -> None:
    spec = _spec_src(
        tmp_path,
        "calc.cpp",
        CALC_CPP,
        [
            {
                "id": "ut",
                "kind": "unit_test",
                "source": GTEST_SRC,
            }
        ],
    )
    doc = _run(spec)
    test = doc["tests"][0]
    assert test["exit_code"] == 0, test.get("stderr")
    names = {c["name"]: c["status"] for c in test["cases"]}
    assert names.get("CalcTest.Adds") == "passed"
    assert names.get("CalcTest.Shouts") == "passed"
