"""End-to-end tests for ``cornmark_runner.kotlin_harness``.

These run the real JVM toolchain (kotlinc/java + the JUnit console
standalone jar), so they are skipped wherever kotlinc or a JDK is not
installed — CI backend jobs do not ship either; run them locally with
both on PATH.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from cornmark_runner import kotlin_harness

KOTLINC = shutil.which("kotlinc")
JAVA = shutil.which("java")
JAVAC = shutil.which("javac")

pytestmark = pytest.mark.skipif(
    KOTLINC is None or JAVA is None or JAVAC is None,
    reason="kotlin_harness tests need kotlinc and a JDK on PATH",
)

JUNIT_JAR = (
    Path.home()
    / ".m2"
    / "repository"
    / "org"
    / "junit"
    / "platform"
    / ("junit-platform-console-standalone/6.1.2/junit-platform-console-standalone-6.1.2.jar")
)

CALC_KT = """package com.example

fun add(a: Int, b: Int): Int = a + b
fun greet(name: String): String = "hi " + name

class Calc {
    fun combine(a: Int, b: Int): Int = a * 10 + b

    companion object {
        fun pick(x: Int): Int = x + 1
    }
}

object Singleton {
    fun twice(v: Int): Int = v * 2
}
"""

MAIN_KT = """package com.example

fun main(args: Array<String>) {
    println("cli-out:" + args.joinToString(","))
}
"""

OTHER_KT = """package com.example

class Other {
    fun add(a: Int, b: Int): Int = a - b
}
"""


def _kotlinc_home() -> Path:
    assert KOTLINC is not None
    return Path(KOTLINC).resolve().parent.parent


def _stdlib_jars() -> tuple[str, ...]:
    lib = _kotlinc_home() / "lib"
    names = (
        "kotlin-stdlib.jar",
        "kotlin-stdlib-jdk7.jar",
        "kotlin-stdlib-jdk8.jar",
        "annotations-13.0.jar",
    )
    return tuple(str(lib / name) for name in names if (lib / name).is_file())


def _student_cp(tmp_path: Path) -> str:
    parts = [*_stdlib_jars(), str(tmp_path / "libs"), str(tmp_path / "envlibs")]
    if JUNIT_JAR.is_file():
        parts.append(str(JUNIT_JAR))
    return ":".join(parts)


def _workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Compile the Kotlin fixtures into a fake sandbox layout."""
    src = tmp_path / "src"
    build = tmp_path / "build"
    work = tmp_path / "work"
    libs = tmp_path / "libs"
    envlibs = tmp_path / "envlibs"
    for d in (src, build, work, libs, envlibs):
        d.mkdir(parents=True, exist_ok=True)
    (src / "com" / "example").mkdir(parents=True, exist_ok=True)
    (src / "com" / "example" / "Calc.kt").write_text(CALC_KT)
    (src / "com" / "example" / "Main.kt").write_text(MAIN_KT)
    assert KOTLINC is not None
    subprocess.run(
        [
            KOTLINC,
            "-nowarn",
            "-no-stdlib",
            "-no-reflect",
            "-classpath",
            _student_cp(tmp_path),
            "-d",
            str(build),
            str(src / "com" / "example" / "Calc.kt"),
            str(src / "com" / "example" / "Main.kt"),
        ],
        check=True,
    )
    classpath_parts = [str(build), *_stdlib_jars(), f"{libs}/*", f"{envlibs}/*"]
    if JUNIT_JAR.is_file():
        classpath_parts.append(str(JUNIT_JAR))
    monkeypatch.setattr(kotlin_harness, "CLASSPATH", ":".join(classpath_parts))
    monkeypatch.setattr(kotlin_harness, "BUILD_DIR", str(build))
    monkeypatch.setattr(kotlin_harness, "JAVA_DEPS_DIR", str(libs))
    monkeypatch.setattr(kotlin_harness, "ENV_DEPS_DIR", str(envlibs))
    monkeypatch.setattr(kotlin_harness, "KOTLIN_STDLIB_JARS", _stdlib_jars())
    monkeypatch.setattr(
        kotlin_harness,
        "JUNIT_JAR",
        str(JUNIT_JAR) if JUNIT_JAR.is_file() else str(tmp_path / "missing-junit.jar"),
    )
    monkeypatch.setattr(kotlin_harness, "CORNMARK_CP", str(_compile_cornmark(tmp_path)))
    return {"src_dir": str(src), "work_dir": str(work), "build_dir": str(build)}


def _compile_cornmark(tmp_path: Path) -> Path:
    out = tmp_path / "cornmark-classes"
    out.mkdir(exist_ok=True)
    assert JAVAC is not None
    subprocess.run(
        [
            JAVAC,
            "-nowarn",
            "-d",
            str(out),
            str(Path(kotlin_harness.__file__).parent / "javaharness" / "CornMark.java"),
        ],
        check=True,
    )
    return out


def _spec(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tests: list[dict[str, object]],
    **extra: object,
) -> str:
    ws = _workspace(tmp_path, monkeypatch)
    spec = {
        "src_dir": ws["src_dir"],
        "work_dir": ws["work_dir"],
        "build_dir": ws["build_dir"],
        "language": "kotlin",
        "entrypoint": None,
        "max_output_bytes": 1024 * 1024,
        "tests": tests,
        **extra,
    }
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec))
    return str(path)


def test_function_case_invokes_top_level_function(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "t1",
                "kind": "function",
                "target_function": "add",
                "timeout_seconds": 30,
                "cases": [{"arguments": ["2", "3"]}],
            }
        ],
    )
    doc = kotlin_harness.run(spec)
    case = doc["tests"][0]["cases"][0]
    assert case["worker"]["ok"] is True
    assert case["worker"]["result"] == {"t": "int", "v": 5}


def test_function_invokes_instance_object_and_companion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "inst",
                "kind": "function",
                "target_function": "combine",
                "timeout_seconds": 30,
                "cases": [{"arguments": ["3", "4"]}],
            },
            {
                "id": "object",
                "kind": "function",
                "target_function": "twice",
                "timeout_seconds": 30,
                "cases": [{"arguments": ["21"]}],
            },
            {
                "id": "companion",
                "kind": "function",
                "target_function": "pick",
                "timeout_seconds": 30,
                "cases": [{"arguments": ["6"]}],
            },
        ],
    )
    doc = kotlin_harness.run(spec)
    by_id = {t["id"]: t for t in doc["tests"]}
    assert by_id["inst"]["cases"][0]["worker"]["result"] == {"t": "int", "v": 34}
    assert by_id["object"]["cases"][0]["worker"]["result"] == {"t": "int", "v": 42}
    assert by_id["companion"]["cases"][0]["worker"]["result"] == {"t": "int", "v": 7}


def test_function_missing_and_ambiguous(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = _workspace(tmp_path, monkeypatch)
    other = Path(ws["src_dir"]) / "com" / "example" / "Other.kt"
    other.write_text(OTHER_KT)
    assert KOTLINC is not None
    subprocess.run(
        [
            KOTLINC,
            "-nowarn",
            "-no-stdlib",
            "-no-reflect",
            "-classpath",
            _student_cp(tmp_path),
            "-d",
            ws["build_dir"],
            str(other),
        ],
        check=True,
    )
    spec = _spec(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "missing",
                "kind": "function",
                "target_function": "nope",
                "timeout_seconds": 30,
                "cases": [{"arguments": []}],
            },
            {
                "id": "ambig",
                "kind": "function",
                "target_function": "add",
                "timeout_seconds": 30,
                "cases": [{"arguments": ["1", "2"]}],
            },
        ],
    )
    doc = kotlin_harness.run(spec)
    by_id = {t["id"]: t for t in doc["tests"]}
    assert by_id["missing"]["error"] == "function_not_found"
    assert by_id["ambig"]["error"] == "ambiguous_function"


def test_cli_discovers_main_and_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = _spec(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "c1",
                "kind": "cli",
                "timeout_seconds": 30,
                "cases": [{"args": ["a", "b"], "stdin": ""}],
            }
        ],
    )
    doc = kotlin_harness.run(spec)
    test = doc["tests"][0]
    assert test["entrypoint"] == "com.example.MainKt"
    assert "cli-out:a,b" in test["cases"][0]["stdout"]


def test_cli_explicit_entrypoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = _spec(
        tmp_path,
        monkeypatch,
        [{"id": "c1", "kind": "cli", "timeout_seconds": 30, "cases": [{"args": [], "stdin": ""}]}],
        entrypoint="com.example.MainKt",
    )
    doc = kotlin_harness.run(spec)
    assert doc["tests"][0]["cases"][0]["exit_code"] == 0


JUNIT_TEST_KT = """package com.example

import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Test

class CalcTest {
    @Test
    fun adds() {
        assertEquals(5, add(2, 3))
    }

    @Test
    fun fails() {
        assertEquals(0, add(2, 3))
    }
}
"""


@pytest.mark.skipif(not JUNIT_JAR.is_file(), reason="junit standalone jar not in ~/.m2")
def test_unit_test_junit_xml_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = _spec(
        tmp_path,
        monkeypatch,
        [{"id": "u1", "kind": "unit_test", "timeout_seconds": 60, "source": JUNIT_TEST_KT}],
    )
    doc = kotlin_harness.run(spec)
    test = doc["tests"][0]
    statuses = {c["name"]: c["status"] for c in test["cases"]}
    assert statuses.get("CalcTest::adds") == "passed"
    assert statuses.get("CalcTest::fails") == "failed"
