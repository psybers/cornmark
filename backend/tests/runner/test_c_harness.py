"""End-to-end tests for ``cornmark_runner.c_harness``.

These run the real GCC toolchain (gcc/g++), so they are skipped
wherever no compiler is installed — CI backend jobs do not ship one;
run them locally with a toolchain on PATH. ``unit_test`` cases
additionally need the baked GoogleTest archive; they skip unless
``GTEST_LIBDIR``/``GTEST_INCLUDE`` point at a built gtest (the sandbox
image provides them; locally build googletest's ``gtest-all.cc`` or
point the constants at a checkout).
"""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from cornmark_runner import c_harness

pytestmark = pytest.mark.skipif(
    shutil.which("gcc") is None or shutil.which("g++") is None,
    reason="c_harness tests need gcc/g++ on PATH",
)

CALC_C = """#include <stdio.h>
#include <string.h>

static int helper(int x) { return x * 2; }

int add(int a, int b) { return a + b + helper(0); }

const char *shout(const char *s) {
    static char buf[128];
    snprintf(buf, sizeof buf, "%s!", s ? s : "");
    return buf;
}

int main(int argc, char **argv) {
    printf("args:%d\\n", argc - 1);
    for (int i = 1; i < argc; i++) printf("%s\\n", argv[i]);
    return 0;
}
"""

GTEST_SRC = """#include <gtest/gtest.h>

extern "C" int add(int a, int b);
extern "C" const char *shout(const char *s);

TEST(CalcTest, Adds) { EXPECT_EQ(add(2, 3), 5); }
TEST(CalcTest, Shouts) { EXPECT_STREQ(shout("yo"), "yo!"); }

int main(int argc, char **argv) {
    ::testing::InitGoogleTest(&argc, argv);
    return RUN_ALL_TESTS();
}
"""


def _has_gtest() -> bool:
    return (
        Path(c_harness.GTEST_LIBDIR, "libgtest.a").is_file()
        and Path(c_harness.GTEST_INCLUDE, "gtest", "gtest.h").is_file()
    )


def _compile_c(src: Path, build: Path, rel: str) -> None:
    """Compile one source the way the sandbox compile stage does."""
    subprocess.run(
        [
            "gcc",
            "-std=gnu17",
            "-O0",
            "-g",
            "-I",
            str(src),
            f"-Dmain={c_harness._main_symbol(rel)}",
            "-c",
            str(src / rel),
            "-o",
            str(build / f"{rel[:-2]}.o"),
        ],
        check=True,
    )


def _workspace(tmp_path: Path) -> dict[str, str]:
    """Compile CALC_C into a fake sandbox layout (src + build objects)."""
    src = tmp_path / "src"
    build = tmp_path / "build"
    work = tmp_path / "work"
    jt = work / "jt"
    for d in (src, build, work, jt):
        d.mkdir(parents=True, exist_ok=True)
    (src / "calc.c").write_text(CALC_C)
    _compile_c(src, build, "calc.c")
    return {"src_dir": str(src), "work_dir": str(work), "build_dir": str(build)}


def _spec(tmp_path: Path, tests: list[dict[str, Any]], **extra: Any) -> str:
    ws = _workspace(tmp_path)
    spec = {
        "src_dir": ws["src_dir"],
        "work_dir": ws["work_dir"],
        "build_dir": ws["build_dir"],
        "language": "c",
        "tests": tests,
    }
    spec.update(extra)
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec))
    return str(path)


def _run(spec_path: str) -> dict[str, Any]:
    return c_harness.run(spec_path)


def test_function_int_and_string(tmp_path: Path) -> None:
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
        ],
    )
    doc = _run(spec)
    assert doc["ok"] is True
    t1, t2 = doc["tests"]
    case = t1["cases"][0]
    assert case["worker"]["ok"] is True
    assert case["worker"]["result"] == {"t": "int", "v": 5}
    case2 = t2["cases"][0]
    assert case2["worker"]["ok"] is True
    assert case2["worker"]["result"] == {"t": "str", "v": "yo!"}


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
        ],
    )
    doc = _run(spec)
    assert doc["tests"][0]["error"] == "function_not_found"
    # Wrong argument type → per-case TypeError (student failure).
    case = doc["tests"][1]["cases"][0]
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
    assert test["entrypoint"] == "calc.c"
    assert test["cases"][0]["exit_code"] == 0
    assert "args:2" in test["cases"][0]["stdout"]
    assert test["cases"][1]["exit_code"] == 0


def test_function_crash_is_student_failure(tmp_path: Path) -> None:
    src = tmp_path / "src"
    build = tmp_path / "build"
    work = tmp_path / "work"
    for d in (src, build, work, work / "jt"):
        d.mkdir(parents=True, exist_ok=True)
    (src / "boom.c").write_text("int kaboom(void) { *(volatile int *)0 = 1; return 0; }\n")
    _compile_c(src, build, "boom.c")
    spec = {
        "src_dir": str(src),
        "work_dir": str(work),
        "build_dir": str(build),
        "language": "c",
        "tests": [
            {
                "id": "t",
                "kind": "function",
                "target_function": "kaboom",
                "cases": [{"arguments": []}],
            }
        ],
    }
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec))
    doc = _run(str(path))
    case = doc["tests"][0]["cases"][0]
    assert case["worker"]["ok"] is False
    assert case["worker"]["error"]["type"] == "Crash"


@pytest.mark.skipif(not _has_gtest(), reason="needs baked libgtest (sandbox image)")
def test_unit_test_gtest(tmp_path: Path) -> None:
    src = tmp_path / "src"
    build = tmp_path / "build"
    work = tmp_path / "work"
    for d in (src, build, work, work / "jt"):
        d.mkdir(parents=True, exist_ok=True)
    (src / "calc.c").write_text(CALC_C)
    _compile_c(src, build, "calc.c")
    spec = {
        "src_dir": str(src),
        "work_dir": str(work),
        "build_dir": str(build),
        "language": "c",
        "tests": [
            {
                "id": "ut",
                "kind": "unit_test",
                "source": GTEST_SRC,
            }
        ],
    }
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec))
    doc = _run(str(path))
    test = doc["tests"][0]
    assert test["exit_code"] == 0, test.get("stderr")
    names = {c["name"]: c["status"] for c in test["cases"]}
    assert names.get("CalcTest.Adds") == "passed"
    assert names.get("CalcTest.Shouts") == "passed"
