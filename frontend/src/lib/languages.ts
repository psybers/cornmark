/**
 * Programming-language UI metadata for code projects.
 *
 * Mirrors the backend registries (`apps/projects/languages.py` on the
 * Django side, `cornmark_runner/languages/` in the sandbox runner): the
 * `language` field on project payloads selects which copy and field
 * hints the UI shows. adding a
 * language means adding one entry here plus the backend/runner
 * adapters — no component changes.
 */

export interface LanguageUi {
  /** Registry key stored on project payloads (e.g. `"python"`). */
  name: string;
  /** Display label (e.g. `"Python"`). */
  label: string;
  /** Noun phrase for dependency fields, e.g. `"Python packages"`. */
  dependencyLabel: string;
  /**
   * Whether the language accepts dependency manifests at all. When
   * false the requirements/package inputs are hidden — the backend
   * rejects manifests outright (e.g. C, ADR 0061).
   */
  supportsDependencies: boolean;
  /** Placeholder for the dependency-manifest input. */
  requirementsPlaceholder: string;
  /** Hint under function-case argument inputs. */
  argumentHint: string;
  /** Placeholder for the function-test target input (default: Python-style name). */
  targetFunctionPlaceholder?: string;
  /**
   * Entry-point guard syntax used to break function-name ties at run
   * time (rendered in `<code>`), or null when the language has no
   * equivalent discovery rule.
   */
  entrypointGuard: string | null;
  /** Hint under the matcher-expression input. */
  matcherHint: string;
  /**
   * Name of the language's unit-test runner shown in test-form labels
   * (e.g. `"pytest"`).
   */
  unitTestRunner: string;
  /**
   * Helper paragraph under the unit-test source field describing how
   * the runner discovers call targets (or that it does not).
   */
  unitTestSourceHint: string;
  /** Example source shown in the unit-test textarea placeholder. */
  unitTestSourcePlaceholder: string;
}

const PYTHON: LanguageUi = {
  name: "python",
  label: "Python",
  dependencyLabel: "Python packages",
  supportsDependencies: true,
  requirementsPlaceholder: "List packages, one per line, in pip requirements.txt format",
  argumentHint: "Each argument is a Python literal (strings quoted) or a JSON value; validated server-side.",
  entrypointGuard: "if __name__ == '__main__':",
  matcherHint:
    "Safe Python expression evaluated with $result bound to the return value; passes when truthy. Allowed: literals, arithmetic/boolean operators, subscripting, conditionals, and calls to approved builtins plus re, math, json — no imports, lambdas, or comprehensions.",
  unitTestRunner: "pytest",
  unitTestSourceHint:
    "Functions your test calls but never defines or imports are auto-discovered in the student's files (same lookup as function tests); ambiguous or missing names fail with NameError.",
  unitTestSourcePlaceholder: "def test_add():\n    assert add(1, 2) == 3",
};

const JAVA: LanguageUi = {
  name: "java",
  label: "Java",
  dependencyLabel: "Java libraries (Maven)",
  supportsDependencies: true,
  requirementsPlaceholder:
    "Maven coordinates, one per line, e.g. com.google.guava:guava:33.4.8-jre",
  argumentHint:
    "Each argument is a Python-style literal (strings quoted, lists/dicts supported) or a JSON value; validated server-side.",
  // Java discovery has no main-guard tiebreak — ambiguity is an error.
  entrypointGuard: null,
  matcherHint:
    "Safe Python expression evaluated with $result bound to the return value; passes when truthy. Allowed: literals, arithmetic/boolean operators, subscripting, conditionals, and calls to approved builtins plus re, math, json — no imports, lambdas, or comprehensions.",
  unitTestRunner: "JUnit",
  unitTestSourceHint:
    "Write a JUnit test class (org.junit.jupiter.api.Test). It is compiled with javac and run through the JUnit console launcher; dependencies come from the project's Maven coordinates.",
  unitTestSourcePlaceholder:
    "import static org.junit.jupiter.api.Assertions.assertEquals;\n\nimport org.junit.jupiter.api.Test;\n\npublic class CalculatorTest {\n    @Test\n    public void adds() {\n        assertEquals(3, Calculator.add(1, 2));\n    }\n}",
};

const KOTLIN: LanguageUi = {
  name: "kotlin",
  label: "Kotlin",
  dependencyLabel: "Kotlin libraries (Maven)",
  supportsDependencies: true,
  requirementsPlaceholder:
    "Maven coordinates, one per line, e.g. org.jetbrains.kotlinx:kotlinx-coroutines-core:1.10.2",
  argumentHint:
    "Each argument is a Python-style literal (strings quoted, lists/dicts supported) or a JSON value; validated server-side.",
  // JVM discovery has no main-guard tiebreak — ambiguity is an error.
  entrypointGuard: null,
  matcherHint:
    "Safe Python expression evaluated with $result bound to the return value; passes when truthy. Allowed: literals, arithmetic/boolean operators, subscripting, conditionals, and calls to approved builtins plus re, math, json — no imports, lambdas, or comprehensions.",
  unitTestRunner: "JUnit",
  unitTestSourceHint:
    "Write a JUnit test class (org.junit.jupiter.api.Test). It is compiled with kotlinc and run through the JUnit console launcher; dependencies come from the project's Maven coordinates.",
  unitTestSourcePlaceholder:
    "import org.junit.jupiter.api.Assertions.assertEquals\nimport org.junit.jupiter.api.Test\n\nclass CalculatorTest {\n    @Test\n    fun adds() {\n        assertEquals(3, Calculator.add(1, 2))\n    }\n}",
};

const C: LanguageUi = {
  name: "c",
  label: "C",
  dependencyLabel: "C libraries",
  supportsDependencies: false,
  requirementsPlaceholder: "(C projects do not support external packages)",
  argumentHint:
    "Each argument is a Python-style literal (int, float, bool, string, or null) or a JSON value; validated server-side.",
  entrypointGuard: null,
  matcherHint:
    "Safe Python expression evaluated with $result bound to the return value; passes when truthy. Allowed: literals, arithmetic/boolean operators, subscripting, conditionals, and calls to approved builtins plus re, math, json — no imports, lambdas, or comprehensions.",
  unitTestRunner: "GoogleTest",
  unitTestSourceHint:
    "Write a C++ GoogleTest suite (.cc source compiled with g++ and linked against the project objects). Wrap project functions in extern \"C\" declarations and provide a main() that calls RUN_ALL_TESTS().",
  unitTestSourcePlaceholder:
    '#include <gtest/gtest.h>\n\nextern "C" int add(int a, int b);\n\nTEST(CalcTest, Adds) {\n    EXPECT_EQ(add(1, 2), 3);\n}\n\nint main(int argc, char** argv) {\n    ::testing::InitGoogleTest(&argc, argv);\n    return RUN_ALL_TESTS();\n}',
};

const CPP: LanguageUi = {
  name: "cpp",
  label: "C++",
  dependencyLabel: "C++ libraries",
  supportsDependencies: false,
  requirementsPlaceholder: "(C++ projects do not support external packages)",
  argumentHint:
    "Each argument is a Python-style literal (int, float, bool, string, or null) or a JSON value; validated server-side.",
  entrypointGuard: null,
  matcherHint:
    "Safe Python expression evaluated with $result bound to the return value; passes when truthy. Allowed: literals, arithmetic/boolean operators, subscripting, conditionals, and calls to approved builtins plus re, math, json — no imports, lambdas, or comprehensions.",
  unitTestRunner: "GoogleTest",
  unitTestSourceHint:
    "Write a C++ GoogleTest suite (compiled with g++ -std=gnu++20 and linked against the project objects). Declare the project functions you test and provide a main() that calls RUN_ALL_TESTS().",
  unitTestSourcePlaceholder:
    '#include <gtest/gtest.h>\n\nint add(int a, int b);\n\nTEST(CalcTest, Adds) {\n    EXPECT_EQ(add(1, 2), 3);\n}\n\nint main(int argc, char** argv) {\n    ::testing::InitGoogleTest(&argc, argv);\n    return RUN_ALL_TESTS();\n}',
};

const JAVASCRIPT: LanguageUi = {
  name: "javascript",
  label: "JavaScript",
  dependencyLabel: "JavaScript packages (npm)",
  supportsDependencies: true,
  requirementsPlaceholder: "npm package specs, one per line, e.g. lodash@4.17.21",
  argumentHint:
    "Each argument is a Python-style literal (strings quoted, lists/dicts supported) or a JSON value; dict arguments arrive as plain objects with string keys; validated server-side.",
  // Only CommonJS files can carry the main guard; ESM entrypoints must
  // be named explicitly.
  entrypointGuard: "if (require.main === module) { ... }",
  matcherHint:
    "Safe Python expression evaluated with $result bound to the return value; passes when truthy. Allowed: literals, arithmetic/boolean operators, subscripting, conditionals, and calls to approved builtins plus re, math, json — no imports, lambdas, or comprehensions.",
  unitTestRunner: "node:test",
  unitTestSourceHint:
    "Write a node:test suite (.mjs source run under Node's built-in test runner). Import the student's modules with a relative path like '../src/myModule.js' — ESM and CommonJS student files both work.",
  unitTestSourcePlaceholder:
    "import { test } from 'node:test';\nimport assert from 'node:assert/strict';\nimport { add } from '../src/calculator.js';\n\ntest('adds', () => {\n  assert.equal(add(1, 2), 3);\n});",
};

const TYPESCRIPT: LanguageUi = {
  name: "typescript",
  label: "TypeScript",
  dependencyLabel: "TypeScript packages (npm)",
  supportsDependencies: true,
  requirementsPlaceholder: "npm package specs, one per line, e.g. lodash@4.17.21",
  argumentHint:
    "Each argument is a Python-style literal (strings quoted, lists/dicts supported) or a JSON value; dict arguments arrive as plain objects with string keys; validated server-side.",
  // Only CommonJS-compiled files can carry the main guard; ESM
  // entrypoints must be named explicitly.
  entrypointGuard: "if (require.main === module) { ... }",
  matcherHint:
    "Safe Python expression evaluated with $result bound to the return value; passes when truthy. Allowed: literals, arithmetic/boolean operators, subscripting, conditionals, and calls to approved builtins plus re, math, json — no imports, lambdas, or comprehensions.",
  unitTestRunner: "node:test",
  unitTestSourceHint:
    "Write a node:test suite in TypeScript — it is transpiled and run under Node's built-in test runner (type errors are not checked). Import student modules with a relative path like '../src/myModule.js', using the emitted extension (.js for .ts, .mjs for .mts, .cjs for .cts).",
  unitTestSourcePlaceholder:
    "import { test } from 'node:test';\nimport assert from 'node:assert/strict';\nimport { add } from '../src/calculator.js';\n\ntest('adds', () => {\n  const sum: number = add(1, 2);\n  assert.equal(sum, 3);\n});",
};

const HASKELL: LanguageUi = {
  name: "haskell",
  label: "Haskell",
  dependencyLabel: "Haskell packages (Hackage)",
  supportsDependencies: true,
  requirementsPlaceholder: "aeson==2.2.5.1\ntext",
  argumentHint:
    "Each argument is a Python-style literal (int, float, bool, string, or null) or a JSON value; validated server-side.",
  entrypointGuard: null,
  matcherHint:
    "Safe Python expression evaluated with $result bound to the return value; passes when truthy. Allowed: literals, arithmetic/boolean operators, subscripting, conditionals, and calls to approved builtins plus re, math, json — no imports, lambdas, or comprehensions.",
  unitTestRunner: "HUnit",
  unitTestSourceHint:
    "Write a Haskell module that imports the project modules under test and defines cornmarkTests :: Test. The suite is compiled with ghc and run through the HUnit runner; dependencies come from the project's Hackage requirements.",
  unitTestSourcePlaceholder:
    'module CalcTest where\n\nimport Test.HUnit\nimport qualified Calc as Calc\n\ncornmarkTests :: Test\ncornmarkTests = TestList\n  [ testCase "adds" $ assertEqual "sum" 3 (Calc.add 1 2)\n  ]',
};

const RACKET: LanguageUi = {
  name: "racket",
  label: "Racket",
  dependencyLabel: "Racket packages",
  supportsDependencies: true,
  requirementsPlaceholder:
    "Catalog package names, one per line, e.g. data or math-lib:<checksum>",
  argumentHint:
    "Each argument is a Python-style literal (int, float, bool, string, list, dict, or null) or a JSON value; validated server-side.",
  entrypointGuard: "(module+ main",
  matcherHint:
    "Safe Python expression evaluated with $result bound to the return value; passes when truthy. Allowed: literals, arithmetic/boolean operators, subscripting, conditionals, and calls to approved builtins plus re, math, json — no imports, lambdas, or comprehensions.",
  unitTestRunner: "rackunit",
  unitTestSourceHint:
    "Write rackunit checks (check-equal?, test, test-begin, ...) in a #lang racket module with (require rackunit). The module is loaded and each executed check is reported individually; test-suite forms are lazy and are not run.",
  unitTestSourcePlaceholder:
    '#lang racket\n(require rackunit "student.rkt")\n\n(check-equal? (add 1 2) 3 "adds")',
};

const PROLOG: LanguageUi = {
  name: "prolog",
  label: "Prolog",
  dependencyLabel: "Prolog libraries",
  supportsDependencies: false,
  requirementsPlaceholder: "(Prolog projects do not support external packages)",
  argumentHint:
    "Each argument is a Prolog term (e.g. f(a, [1, 2]), 'quoted atom', \"string\") written as term source; the target_function is name/arity.",
  targetFunctionPlaceholder: "e.g. add/2",
  entrypointGuard: ":- initialization(main, main).",
  matcherHint:
    "Safe Python expression evaluated with $result bound to the canonical Prolog term text; passes when truthy. Allowed: literals, arithmetic/boolean operators, subscripting, conditionals, and calls to approved builtins plus re, math, json — no imports, lambdas, or comprehensions.",
  unitTestRunner: "plunit",
  unitTestSourceHint:
    "Write a plunit test file: begin_tests(Unit) ... test(name) :- body ... end_tests(Unit) blocks. Submitted .pl/.plt/.pro sources (including their own begin_tests blocks) are loaded alongside it.",
  unitTestSourcePlaceholder:
    ":- begin_tests(calc).\n\ntest(add) :- add(1, 2, 3).\ntest(member) :- member(a, [a, b]).\n\n:- end_tests(calc).",
};

const GO: LanguageUi = {
  name: "go",
  label: "Go",
  dependencyLabel: "Go modules",
  supportsDependencies: true,
  requirementsPlaceholder: "Go modules, one per line, e.g. github.com/stretchr/testify@v1.10.0",
  argumentHint:
    "Each argument is a Python-style literal (int, float, bool, string, list, dict, or null) or a JSON value; validated server-side.",
  entrypointGuard: null,
  matcherHint:
    "Safe Python expression evaluated with $result bound to the return value; passes when truthy. Allowed: literals, arithmetic/boolean operators, subscripting, conditionals, and calls to approved builtins plus re, math, json — no imports, lambdas, or comprehensions.",
  unitTestRunner: "go test",
  unitTestSourceHint:
    "Write a Go test file with a package clause matching a student package (package main for the main package, or the package name for libraries; an external foo_test package also works). It is compiled and run with 'go test'; dependencies come from the project's Go modules.",
  unitTestSourcePlaceholder:
    'package main\n\nimport "testing"\n\nfunc TestAdd(t *testing.T) {\n\tif Add(1, 2) != 3 {\n\t\tt.Fatal("bad sum")\n\t}\n}',
};

const SWIFT: LanguageUi = {
  name: "swift",
  label: "Swift",
  dependencyLabel: "Swift packages",
  supportsDependencies: false,
  requirementsPlaceholder: "(Swift projects do not support external packages)",
  argumentHint:
    "Each argument is a Python-style literal (int, float, bool, string, list, dict, or null) or a JSON value; validated server-side.",
  entrypointGuard: null,
  matcherHint:
    "Safe Python expression evaluated with $result bound to the return value; passes when truthy. Allowed: literals, arithmetic/boolean operators, subscripting, conditionals, and calls to approved builtins plus re, math, json — no imports, lambdas, or comprehensions.",
  unitTestRunner: "XCTest",
  unitTestSourceHint:
    "Write an XCTest suite: a class inheriting XCTestCase with test* methods using XCTAssertEqual/XCTAssertTrue and friends. It is compiled with swiftc together with the student sources and run through a generated XCTMain entry; async test methods are not run.",
  unitTestSourcePlaceholder:
    'import XCTest\n\nfinal class CalcTests: XCTestCase {\n    func testAdd() {\n        XCTAssertEqual(add(1, 2), 3)\n    }\n}',
};

const RUST: LanguageUi = {
  name: "rust",
  label: "Rust",
  dependencyLabel: "Rust crates (Cargo)",
  supportsDependencies: true,
  requirementsPlaceholder:
    'Cargo dependency entries, one per line, e.g. serde = "1" or tokio = { version = "1", features = ["full"] }',
  argumentHint:
    "Each argument is a Python-style literal (int, float, bool, string, list, or null) or a JSON value; validated server-side.",
  targetFunctionPlaceholder: "e.g. add or utils::add",
  entrypointGuard: "fn main()",
  matcherHint:
    "Safe Python expression evaluated with $result bound to the return value; passes when truthy. Allowed: literals, arithmetic/boolean operators, subscripting, conditionals, and calls to approved builtins plus re, math, json — no imports, lambdas, or comprehensions.",
  unitTestRunner: "cargo test",
  unitTestSourceHint:
    "Write a Rust integration test file using #[test] functions. It links the generated cornmark_student library — items under test must be pub — and each #[test] is reported individually; dependencies come from the project's Cargo manifest.",
  unitTestSourcePlaceholder:
    'use cornmark_student::calculator::add;\n\n#[test]\nfn adds() {\n    assert_eq!(add(1, 2), 3);\n}',
};

const REGISTRY: Record<string, LanguageUi> = {
  python: PYTHON,
  java: JAVA,
  kotlin: KOTLIN,
  c: C,
  cpp: CPP,
  javascript: JAVASCRIPT,
  typescript: TYPESCRIPT,
  haskell: HASKELL,
  racket: RACKET,
  prolog: PROLOG,
  go: GO,
  swift: SWIFT,
  rust: RUST,
};

/**
 * UI metadata for `language`, falling back to Python for missing or
 * unregistered values so older payloads and future languages degrade
 * gracefully.
 */
export function getLanguageUi(language: string | null | undefined): LanguageUi {
  return (language && REGISTRY[language]) || PYTHON;
}
