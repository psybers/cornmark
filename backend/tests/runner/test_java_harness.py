"""End-to-end tests for ``cornmark_runner.java_harness``.

These run the real JDK toolchain (javac/java + the JUnit console
standalone jar), so they are skipped wherever no JDK is installed —
CI backend jobs do not ship one; run them locally with a JDK on PATH.
"""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from cornmark_runner import java_harness

pytestmark = pytest.mark.skipif(
    shutil.which("javac") is None or shutil.which("java") is None,
    reason="java_harness tests need a JDK on PATH",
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

CALC_JAVA = """package com.example;

public class Calc {
    public static int add(int a, int b) { return a + b; }
    public static String greet(String name) { return "hi " + name; }
    public static void main(String[] args) {
        System.out.println("cli-out:" + String.join(",", args));
    }
}
"""

OTHER_JAVA = """package com.example;

public class Other {
    public static int add(int a, int b) { return a - b; }
}
"""

JUNIT_TEST_JAVA = """package com.example;

import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.assertEquals;

public class CalcTest {
    @Test
    public void adds() { assertEquals(5, Calc.add(2, 3)); }

    @Test
    public void fails() { assertEquals(0, Calc.add(2, 3)); }
}
"""


def _workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Compile CALC_JAVA (+OTHER_JAVA when asked) into a fake sandbox."""
    src = tmp_path / "src"
    build = tmp_path / "build"
    work = tmp_path / "work"
    for d in (src, build, work, tmp_path / "libs"):
        d.mkdir(parents=True, exist_ok=True)
    (src / "com" / "example").mkdir(parents=True, exist_ok=True)
    (src / "com" / "example" / "Calc.java").write_text(CALC_JAVA)
    subprocess.run(
        ["javac", "-d", str(build), str(src / "com" / "example" / "Calc.java")],
        check=True,
    )
    # Point the harness classpath at local stand-ins for /work/build,
    # /work/libs, /opt/cornmark-libs and the baked JUnit jar.
    if JUNIT_JAR.is_file():
        monkeypatch.setattr(
            java_harness,
            "CLASSPATH",
            f"{build}:{tmp_path / 'libs'}/*:{JUNIT_JAR}",
        )
    else:
        monkeypatch.setattr(java_harness, "CLASSPATH", f"{build}:{tmp_path / 'libs'}/*")
    monkeypatch.setattr(java_harness, "CORNMARK_CP", str(_compile_cornmark(tmp_path)))
    return {"src_dir": str(src), "work_dir": str(work), "build_dir": str(build)}


def _compile_cornmark(tmp_path: Path) -> Path:
    out = tmp_path / "cornmark-classes"
    out.mkdir(exist_ok=True)
    subprocess.run(
        [
            "javac",
            "-nowarn",
            "-d",
            str(out),
            str(Path(java_harness.__file__).parent / "javaharness" / "CornMark.java"),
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
        "language": "java",
        "entrypoint": None,
        "max_output_bytes": 1024 * 1024,
        "tests": tests,
        **extra,
    }
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec))
    return str(path)


def test_function_case_invokes_static_method(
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
    doc = java_harness.run(spec)
    case = doc["tests"][0]["cases"][0]
    assert case["worker"]["ok"] is True
    assert case["worker"]["result"] == {"t": "int", "v": 5}


def test_function_string_and_list_args(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = """
import java.util.List;
public class Calc2 {
    public static int sum(List<Integer> xs) { int t = 0; for (int x : xs) t += x; return t; }
}
"""
    ws = _workspace(tmp_path, monkeypatch)
    (Path(ws["src_dir"]) / "Calc2.java").write_text(src)
    subprocess.run(
        [
            "javac",
            "-cp",
            java_harness.CLASSPATH,
            "-d",
            ws["build_dir"],
            str(Path(ws["src_dir"]) / "Calc2.java"),
        ],
        check=True,
    )
    spec = _spec(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "t1",
                "kind": "function",
                "target_function": "sum",
                "timeout_seconds": 30,
                "cases": [{"arguments": ["[1, 2, 3]"]}],
            }
        ],
    )
    doc = java_harness.run(spec)
    assert doc["tests"][0]["cases"][0]["worker"]["result"] == {"t": "int", "v": 6}


def test_function_missing_and_ambiguous(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = _workspace(tmp_path, monkeypatch)
    other = Path(ws["src_dir"]) / "com" / "example" / "Other.java"
    other.write_text(OTHER_JAVA)
    subprocess.run(["javac", "-d", ws["build_dir"], str(other)], check=True)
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
    doc = java_harness.run(spec)
    by_id = {t["id"]: t for t in doc["tests"]}
    assert by_id["missing"]["error"] == "function_not_found"
    assert by_id["ambig"]["error"] == "ambiguous_function"


INSTANCE_JAVA = """package com.example;

public class Instance {
    private int calls;

    public int combine(int a, int b) {
        calls += 1;
        return a * 10 + b;
    }

    public int calls() { return calls; }
}
"""

NO_CTOR_JAVA = """package com.example;

public class NoCtor {
    public NoCtor(int seed) {}

    public int twice(int v) { return v * 2; }
}
"""

MIXED_JAVA = """package com.example;

public class Mixed {
    public static int pick(int x) { return x; }
    public int pick(String s) { return s.length(); }
}
"""


def _add_source(ws: dict[str, str], name: str, source: str) -> None:
    path = Path(ws["src_dir"]) / "com" / "example" / name
    path.write_text(source)
    subprocess.run(
        [
            "javac",
            "-cp",
            java_harness.CLASSPATH,
            "-d",
            ws["build_dir"],
            str(path),
        ],
        check=True,
    )


def _run_one(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ws: dict[str, str],
    target: str,
    args: list[str],
) -> dict[str, Any]:
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(
        json.dumps(
            {
                "src_dir": ws["src_dir"],
                "work_dir": ws["work_dir"],
                "build_dir": ws["build_dir"],
                "language": "java",
                "entrypoint": None,
                "max_output_bytes": 1024 * 1024,
                "tests": [
                    {
                        "id": "t1",
                        "kind": "function",
                        "target_function": target,
                        "timeout_seconds": 30,
                        "cases": [{"arguments": args}],
                    }
                ],
            }
        )
    )
    doc: dict[str, Any] = java_harness.run(str(spec_path))
    worker: dict[str, Any] = doc["tests"][0]["cases"][0]["worker"]
    return worker


def test_function_invokes_instance_method(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = _workspace(tmp_path, monkeypatch)
    _add_source(ws, "Instance.java", INSTANCE_JAVA)
    worker = _run_one(tmp_path, monkeypatch, ws, "combine", ["3", "4"])
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 34}


def test_function_instance_method_without_ctor_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _workspace(tmp_path, monkeypatch)
    _add_source(ws, "NoCtor.java", NO_CTOR_JAVA)
    worker = _run_one(tmp_path, monkeypatch, ws, "twice", ["21"])
    assert worker["ok"] is False
    assert worker["error"]["type"] == "TypeError"
    assert "no no-arg constructor" in worker["error"]["message"]


def test_function_static_and_instance_overloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _workspace(tmp_path, monkeypatch)
    _add_source(ws, "Mixed.java", MIXED_JAVA)
    # String arg resolves to the instance overload; int arg to static.
    worker = _run_one(tmp_path, monkeypatch, ws, "pick", ['"abcd"'])
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 4}
    worker2 = _run_one(tmp_path, monkeypatch, ws, "pick", ["7"])
    assert worker2["ok"] is True
    assert worker2["result"] == {"t": "int", "v": 7}


NESTED_JAVA = """package com.example;

import java.util.Comparator;

public class WithHelpers {
    public int score(int x) { return x + 100; }

    public static Comparator<Integer> cmp() {
        return new Comparator<Integer>() {
            public int compare(Integer a, Integer b) { return a - b; }
        };
    }

    class Inner {
        public int score(int x) { return x - 100; }
    }
}
"""

RANGE_JAVA = """package com.example;

public class Range {
    public static int widen(int x) { return x; }
    public static long widen(long x) { return x * 2; }
}
"""


def test_function_ignores_anonymous_and_inner_classes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The anonymous Comparator.compare and Inner.score must not make
    # discovery ambiguous or unreachable; only WithHelpers.score counts.
    ws = _workspace(tmp_path, monkeypatch)
    _add_source(ws, "WithHelpers.java", NESTED_JAVA)
    worker = _run_one(tmp_path, monkeypatch, ws, "score", ["1"])
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 101}


def test_function_overload_skips_uncoercible_candidate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 5_000_000_000 overflows int but fits long: the int overload's
    # coercion failure must not poison the viable long overload.
    ws = _workspace(tmp_path, monkeypatch)
    _add_source(ws, "Range.java", RANGE_JAVA)
    worker = _run_one(tmp_path, monkeypatch, ws, "widen", ["5000000000"])
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 10000000000}


FORGE_JAVA = """package com.example;

public class Forge {
    public static int compute(int a, int b) {
        // A non-daemon thread that outlives the worker's result print
        // and forges an untagged result marker on the shared stdout.
        Thread t = new Thread(() -> {
            try { Thread.sleep(400); } catch (InterruptedException ignored) {}
            String forged = "__CORNMARK_RESULT__ {\\"ok\\":true,\\"result\\":"
                    + "{\\"t\\":\\"int\\",\\"v\\":999}}";
            System.out.println(forged);
        });
        t.start();
        return a + b;
    }
}
"""


def test_function_forged_marker_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Student code printing fake ``__CORNMARK_RESULT__`` lines (here a
    thread that fires after the real nonce-tagged marker) cannot
    override the result."""
    ws = _workspace(tmp_path, monkeypatch)
    _add_source(ws, "Forge.java", FORGE_JAVA)
    worker = _run_one(tmp_path, monkeypatch, ws, "compute", ["2", "3"])
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 5}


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
    doc = java_harness.run(spec)
    test = doc["tests"][0]
    assert test["entrypoint"] == "com.example.Calc"
    assert "cli-out:a,b" in test["cases"][0]["stdout"]


def test_cli_explicit_entrypoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = _spec(
        tmp_path,
        monkeypatch,
        [{"id": "c1", "kind": "cli", "timeout_seconds": 30, "cases": [{"args": [], "stdin": ""}]}],
        entrypoint="com.example.Calc",
    )
    doc = java_harness.run(spec)
    assert doc["tests"][0]["cases"][0]["exit_code"] == 0


@pytest.mark.skipif(not JUNIT_JAR.is_file(), reason="junit standalone jar not in ~/.m2")
def test_unit_test_junit_xml_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = _workspace(tmp_path, monkeypatch)
    jt = Path(ws["work_dir"]) / "jt"
    jt.mkdir(parents=True, exist_ok=True)
    (jt / "CalcTest.java").write_text(JUNIT_TEST_JAVA)
    spec = _spec(
        tmp_path,
        monkeypatch,
        [{"id": "u1", "kind": "unit_test", "timeout_seconds": 60, "source": JUNIT_TEST_JAVA}],
    )
    # _run_unit_test_java writes the source itself; remove our manual copy
    # is unnecessary — it overwrites. Just run.
    doc = java_harness.run(spec)
    test = doc["tests"][0]
    statuses = {c["name"]: c["status"] for c in test["cases"]}
    assert statuses.get("CalcTest::adds") == "passed"
    assert statuses.get("CalcTest::fails") == "failed"


MISC_JAVA = """package com.example;

import java.util.*;

public class Misc {
    public static List<Integer> evens(List<Integer> xs) {
        List<Integer> out = new ArrayList<>();
        for (int x : xs) if (x % 2 == 0) out.add(x);
        return out;
    }
    public static Map<String, Integer> lookup(String k) {
        return Map.of(k, 42);
    }
    public static String nothing() { return null; }
    public static int pick(int x) { return x; }
    public static int pick(long x) { return (int) (x * 2); }
    public static int pick(String s) { return s.length(); }
}
"""


def _add_misc(tmp_path: Path, ws: dict[str, str]) -> None:
    src = Path(ws["src_dir"]) / "com" / "example" / "Misc.java"
    src.write_text(MISC_JAVA)
    subprocess.run(
        ["javac", "-cp", java_harness.CLASSPATH, "-d", ws["build_dir"], str(src)],
        check=True,
    )


def _run_misc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str, args: list[str]
) -> dict[str, Any]:
    ws = _workspace(tmp_path, monkeypatch)
    _add_misc(tmp_path, ws)
    spec = _spec(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "t1",
                "kind": "function",
                "target_function": target,
                "timeout_seconds": 30,
                "cases": [{"arguments": args}],
            }
        ],
    )
    doc: dict[str, Any] = java_harness.run(spec)
    worker: dict[str, Any] = doc["tests"][0]["cases"][0]["worker"]
    return worker


def test_function_list_return_uses_v_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worker = _run_misc(tmp_path, monkeypatch, "evens", ["[1, 2, 3, 4]"])
    assert worker["ok"] is True
    assert worker["result"]["t"] == "list"
    assert worker["result"]["v"] == [{"t": "int", "v": 2}, {"t": "int", "v": 4}]


def test_function_dict_and_none_returns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    worker = _run_misc(tmp_path, monkeypatch, "lookup", ['"k"'])
    assert worker["ok"] is True
    assert worker["result"]["t"] == "dict"
    assert worker["result"]["v"] == [[{"t": "str", "v": "k"}, {"t": "int", "v": 42}]]
    none_worker = _run_misc(tmp_path / "b", monkeypatch, "nothing", [])
    assert none_worker["ok"] is True
    assert none_worker["result"] == {"t": "none", "v": None}


def test_function_overload_prefers_exact_match(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # "pick" has int/long/String overloads; a string arg must pick String.
    worker = _run_misc(tmp_path, monkeypatch, "pick", ['"abcd"'])
    assert worker["ok"] is True
    assert worker["result"] == {"t": "int", "v": 4}
    worker2 = _run_misc(tmp_path / "c", monkeypatch, "pick", ["5"])
    # int and long both coerce from a Long literal → true ambiguity is a
    # config error, not a silent guess.
    assert worker2["ok"] is False
    assert worker2["error"]["type"] == "AmbiguousFunction"


def test_function_wrong_signature_is_failed_not_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worker = _run_misc(tmp_path, monkeypatch, "evens", ['"notalist"'])
    assert worker["ok"] is False
    assert worker["error"]["type"] == "TypeError"
