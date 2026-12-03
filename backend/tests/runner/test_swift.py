"""Unit tests for the Swift language runtime and the in-sandbox harness's
pure source/discovery helpers (ADR 0107).

Live ``swiftc`` verification requires the sandbox image; these tests
cover the contract and generated-source shape without a toolchain.
"""

from pathlib import Path

import pytest

from cornmark_runner import swift_harness as sh
from cornmark_runner.languages import get_language
from cornmark_runner.languages.base import LanguageError, LanguageRuntime
from cornmark_runner.service import RunnerConfig


def _swift() -> LanguageRuntime:
    return get_language("swift")


# --- SwiftRuntime contract hooks -------------------------------------------


def test_swift_runtime_registered() -> None:
    rt = _swift()
    assert rt.name == "swift"
    assert rt.is_source_member("src/Calc.swift")
    assert rt.is_source_member("Main.SWIFT")
    assert not rt.is_source_member("Calc.lhs")
    assert not rt.is_source_member("Calc.py")
    assert not rt.is_source_member(".swift")


def test_swift_runtime_version() -> None:
    assert _swift().validate_runtime_version("6.4") == "6.4"
    assert _swift().validate_runtime_version("6.4.3") == "6.4.3"
    for bad in ("latest", "swift-6.4", "6.4/../../x", "", ".6"):
        with pytest.raises(LanguageError):
            _swift().validate_runtime_version(bad)


def test_swift_entrypoint_rules() -> None:
    rt = _swift()
    assert rt.validate_entrypoint("Sources/main.swift") == "Sources/main.swift"
    for bad in (
        "../main.swift",
        "/abs/main.swift",
        "a\\b.swift",
        "main.swift/",
        "main.py",
        "",
    ):
        with pytest.raises(LanguageError):
            rt.validate_entrypoint(bad)


def test_swift_requirements_reject_everything() -> None:
    rt = _swift()
    assert rt.validate_requirements(None) == []
    assert rt.validate_requirements("") == []
    assert rt.validate_requirements("# nothing\n") == []
    with pytest.raises(LanguageError):
        rt.validate_requirements("Alamofire")
    assert rt.requirements_filename() == "dependencies.txt"


def test_swift_images() -> None:
    rt = _swift()
    cfg = RunnerConfig()
    assert rt.sandbox_image(cfg, "6.4") == "cornmark-runner-sandbox:swift6.4"
    assert rt.sandbox_dockerfile() == "backend/sandbox.swift.Dockerfile"
    tag = rt.environment_image_tag(cfg, "6.4", [], "sha256:abc")
    assert tag.startswith("cornmark-runner-env:swift6.4-")
    assert tag == rt.environment_image_tag(cfg, "6.4", [], "sha256:abc")
    assert tag != rt.environment_image_tag(cfg, "6.4", [], "sha256:abd")


def test_swift_compile_and_exec_argv() -> None:
    rt = _swift()
    argv = rt.compile_argv(src_dir="/work/src", build_dir="/work/build")
    assert argv is not None and "swiftc" in argv[-1] and "-typecheck" in argv[-1]
    exec_argv = rt.exec_argv()
    assert exec_argv[0] == "python3"
    assert exec_argv[1].endswith("swift_harness.py")
    env = rt.exec_env()
    assert any(e.startswith("PYTHONPATH=/opt/cornmark") for e in env)
    assert any(e.startswith("PATH=/usr/bin") for e in env)


# --- _strip_swift -----------------------------------------------------------


def test_strip_swift_blanks_comments_strings_preserves_offsets() -> None:
    src = (
        "func add(_ a: Int, _ b: Int) -> Int { a + b } // trailing\n"
        "/* block /* nested */ still comment */\n"
        'let s = "a // not comment \\" quote"\n'
        'let t = """multi\nline"""\n'
        'let r = #"raw \\#(x) #"#\n'
        'let i = "val \\(add(1, 2)) end"\n'
    )
    stripped = sh._strip_swift(src)
    assert len(stripped) == len(src)
    assert stripped.count("\n") == src.count("\n")
    assert "func add" in stripped
    assert "trailing" not in stripped
    assert "nested" not in stripped
    assert "not comment" not in stripped
    assert "multi" not in stripped
    assert "raw" not in stripped
    # Interpolation contents sit inside the string span and are blanked
    # too — declarations cannot hide there anyway.
    assert "add(1, 2)" not in stripped


# --- _swift_type_kind --------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("Int", "int"),
        ("Swift.Int", "int"),
        ("Double", "double"),
        ("Float", "float"),
        ("Bool", "bool"),
        ("String", "string"),
        ("Character", "char"),
        ("()", "void"),
        ("Int?", "optional:int"),
        ("[Int]", "list:int"),
        ("Array<String>", "list:string"),
        ("Set<Int>", "set:int"),
        ("[String: Int]", "dict:int"),
        ("Dictionary<String, Double>", "dict:double"),
        ("[[Int]]", "list:list:int"),
        ("[String: [Int]?]", "dict:optional:list:int"),
    ],
)
def test_swift_type_kind_supported(text: str, kind: str) -> None:
    assert sh._swift_type_kind(text) == kind


@pytest.mark.parametrize(
    "text",
    [
        "Int!",
        "any P",
        "some Collection",
        "Int -> Int",
        "(Int, Int)",
        "inout Int",
        "[Int: String]",  # non-String key has no literal form
        "[String: Any]",
        "MyStruct",
        "Int...",
        "",
    ],
)
def test_swift_type_kind_unsupported(text: str) -> None:
    assert sh._swift_type_kind(text) is None


# --- function discovery -------------------------------------------------------


def _swift_src(tmp_path: Path, files: dict[str, str]) -> dict[str, str]:
    src = tmp_path / "src"
    src.mkdir(parents=True, exist_ok=True)
    for rel, text in files.items():
        path = src / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return {"src_dir": str(src)}


CALC_SWIFT = """func add(_ a: Int, _ b: Int) -> Int { a + b }

func greet(name: String, punctuation: Character = "!") -> String {
    name + String(punctuation)
}

func maybeDouble(_ x: Int?) -> Int? { x.map { $0 * 2 } }

func dictSum(_ m: [String: Int]) -> Int { m.values.reduce(0, +) }

func isPositive(_ x: Int) throws -> Bool { x >= 0 }

func noRet(_ x: Int) { print(x) }
"""


def test_discover_function_finds_unique_supported_declaration(tmp_path: Path) -> None:
    spec = _swift_src(tmp_path, {"calc.swift": CALC_SWIFT})
    target, err = sh._discover_function_swift(spec, "add")
    assert err is None and target is not None
    assert target.params == [(None, "int"), (None, "int")]
    assert target.ret == "int" and not target.throws

    target, err = sh._discover_function_swift(spec, "greet")
    assert err is None and target is not None
    assert target.params == [("name", "string"), ("punctuation", "char")]
    assert target.ret == "string"

    target, err = sh._discover_function_swift(spec, "maybeDouble")
    assert err is None and target is not None
    assert target.params == [(None, "optional:int")]
    assert target.ret == "optional:int"

    target, err = sh._discover_function_swift(spec, "dictSum")
    assert err is None and target is not None
    assert target.params == [(None, "dict:int")]

    target, err = sh._discover_function_swift(spec, "isPositive")
    assert err is None and target is not None
    assert target.throws and target.ret == "bool"

    target, err = sh._discover_function_swift(spec, "noRet")
    assert err is None and target is not None
    assert target.ret == "void"


def test_discover_function_skips_nested_and_comments(tmp_path: Path) -> None:
    spec = _swift_src(
        tmp_path,
        {
            "calc.swift": (
                "struct S {\n"
                "    func add(_ a: Int, _ b: Int) -> Int { a + b }\n"
                "}\n"
                "// func add(_ a: Int) -> Int { 0 }\n"
                'let s = "func add(_ a: Int) -> Int { 0 }"\n'
            )
        },
    )
    _, err = sh._discover_function_swift(spec, "add")
    assert err == "function_not_found"


def test_discover_function_reports_ambiguous_and_unsupported(tmp_path: Path) -> None:
    spec = _swift_src(
        tmp_path,
        {
            "a.swift": "func add(_ a: Int, _ b: Int) -> Int { a + b }\n",
            "b.swift": "func add(_ a: Int, _ b: Int) -> Int { a - b }\n",
        },
    )
    _, err = sh._discover_function_swift(spec, "add")
    assert err == "ambiguous_function"

    spec = _swift_src(
        tmp_path / "bad",
        {"calc.swift": "func maybe<T>(_ x: T) -> T { x }\nfunc ok() -> Int { 1 }\n"},
    )
    _, err = sh._discover_function_swift(spec, "maybe")
    assert err == "unsupported_signature"
    _, err = sh._discover_function_swift(spec, "missing")
    assert err == "function_not_found"


def test_discover_function_private_is_unsupported(tmp_path: Path) -> None:
    spec = _swift_src(tmp_path, {"calc.swift": "private func hidden() -> Int { 1 }\n"})
    _, err = sh._discover_function_swift(spec, "hidden")
    assert err == "unsupported_signature"


# --- entrypoint resolution ----------------------------------------------------


def test_resolve_entrypoint_requires_unique_main_marker(tmp_path: Path) -> None:
    main_swift = "let args = CommandLine.arguments\nprint(args.count)\n"
    spec = _swift_src(tmp_path, {"main.swift": main_swift, "calc.swift": CALC_SWIFT})
    entrypoint, err = sh._resolve_entrypoint_swift(spec)
    assert err is None and entrypoint == "main.swift"

    spec = _swift_src(
        tmp_path / "atmain",
        {
            "app.swift": "@main\nenum App {\n    static func main() { print(1) }\n}\n",
            "calc.swift": CALC_SWIFT,
        },
    )
    entrypoint, err = sh._resolve_entrypoint_swift(spec)
    assert err is None and entrypoint == "app.swift"

    spec = _swift_src(
        tmp_path / "two",
        {
            "a.swift": "@main\nenum A { static func main() {} }\n",
            "b.swift": "@main\nenum B { static func main() {} }\n",
        },
    )
    _, err = sh._resolve_entrypoint_swift(spec)
    assert err == "ambiguous_entrypoint"

    spec = _swift_src(tmp_path / "none", {"calc.swift": CALC_SWIFT})
    _, err = sh._resolve_entrypoint_swift(spec)
    assert err == "entrypoint_not_found"

    spec = _swift_src(
        tmp_path / "explicit",
        {
            "app.swift": "@main\nenum App { static func main() {} }\n",
            "other.swift": "@main\nenum Other { static func main() {} }\n",
        },
    )
    entrypoint, err = sh._resolve_entrypoint_swift({**spec, "entrypoint": "other.swift"})
    assert err is None and entrypoint == "other.swift"
    _, err = sh._resolve_entrypoint_swift({**spec, "entrypoint": "../x.swift"})
    assert err == "entrypoint_not_found"


# --- XCTest discovery ---------------------------------------------------------


def test_discover_xctests_finds_classes_and_methods() -> None:
    source = (
        "import XCTest\n\n"
        "final class CalcTests: XCTestCase {\n"
        "    func testAdd() { XCTAssertEqual(add(1, 2), 3) }\n"
        "    func testGreet() throws { try something() }\n"
        "    private func testHidden() {}\n"
        "    static func testStatic() {}\n"
        "    func helper() {}\n"
        "    func testAsync() async { await foo() }\n"
        "}\n\n"
        "class Plain {\n"
        "    func testNotATest() {}\n"
        "}\n"
    )
    entries, skipped = sh._discover_xctests(source)
    assert entries == [("CalcTests", "testAdd"), ("CalcTests", "testGreet")]
    assert skipped == 1


def test_discover_xctests_skips_file_private_classes() -> None:
    """``private``/``fileprivate`` classes are invisible to the generated
    ``XCTMain`` (separate file), so they must not be discovered."""
    source = (
        "import XCTest\n\n"
        "private class HiddenTests: XCTestCase {\n"
        "    func testHidden() {}\n"
        "}\n\n"
        "final private class AlsoHiddenTests: XCTestCase {\n"
        "    func testAlsoHidden() {}\n"
        "}\n\n"
        "fileprivate class FileHiddenTests: XCTestCase {\n"
        "    func testFileHidden() {}\n"
        "}\n\n"
        "final class VisibleTests: XCTestCase {\n"
        "    func testVisible() {}\n"
        "}\n"
    )
    entries, skipped = sh._discover_xctests(source)
    assert entries == [("VisibleTests", "testVisible")]
    assert skipped == 0


def test_xctest_main_source_shape() -> None:
    source = sh._xctest_main_source([("CalcTests", "testAdd"), ("CalcTests", "testGreet")])
    assert "@main enum CornMarkTestMain" in source
    assert "import XCTest" in source
    assert (
        'testCase([("testAdd", CalcTests.testAdd), ("testGreet", CalcTests.testGreet)])' in source
    )
    assert "XCTMain([" in source


# --- worker source ------------------------------------------------------------


def test_worker_source_uses_tagged_json_and_labels() -> None:
    target = sh.SwiftFunction(
        name="greet",
        params=[("name", "string"), ("punctuation", "char")],
        ret="string",
        throws=False,
        relpath="calc.swift",
    )
    source = sh._worker_source_swift(target)
    assert "@main enum CornMarkFnDriver" in source
    assert "let a0 = try String.cmFrom(vals[0])" in source
    assert "let a1 = try Character.cmFrom(vals[1])" in source
    assert "greet(name: a0, punctuation: a1)" in source
    assert "try r.cmTagged()" in source
    assert "vals.count == 2" in source


def test_worker_source_unlabeled_and_void() -> None:
    target = sh.SwiftFunction(
        name="noRet", params=[(None, "int")], ret="void", throws=False, relpath="c.swift"
    )
    source = sh._worker_source_swift(target)
    assert "noRet(a0)" in source
    assert 'cmEmitOK(nonce: nonce, resultTagged: "{\\"t\\":\\"none\\",\\"v\\":null}")' in source


# --- @main neutralization for library compiles --------------------------------


def test_library_source_paths_rewrites_main_attribute(tmp_path: Path) -> None:
    work = tmp_path / "work"
    src = tmp_path / "src"
    src.mkdir(parents=True)
    (work / "jt").mkdir(parents=True)
    plain = src / "calc.swift"
    plain.write_text("func add(_ a: Int, _ b: Int) -> Int { a + b }\n")
    entry = src / "app.swift"
    entry.write_text('@main\nenum App {\n    static func main() { print("@main") }\n}\n')
    spec = {"work_dir": str(work), "src_dir": str(src)}
    paths = sh._library_source_paths(spec)
    assert len(paths) == 2
    rewritten = [p for p in paths if "/libsrc/" in p]
    assert len(rewritten) == 1
    text = Path(rewritten[0]).read_text()
    assert "@main" not in text.split("print")[0]
    # The string literal keeps its @main text — only the attribute is blanked.
    assert '"@main"' in text
    # Untouched files keep their original path.
    assert str(plain) in paths


# --- case parsing ---------------------------------------------------------------


def test_xctest_cases_parses_statuses() -> None:
    stdout = (
        "Test Suite 'All tests' started\n"
        "Test Case 'CalcTests.testAdd' passed (0.001 seconds)\n"
        "Test Case 'CalcTests.testFail' failed (0.0 seconds)\n"
        "Test Case 'CalcTests.testSkip' skipped (0.0 seconds)\n"
        "noise\n"
    )
    assert sh._xctest_cases(stdout) == [
        {"name": "CalcTests.testAdd", "status": "passed"},
        {"name": "CalcTests.testFail", "status": "failed"},
        {"name": "CalcTests.testSkip", "status": "skipped"},
    ]
