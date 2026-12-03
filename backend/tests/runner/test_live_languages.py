"""Live per-language sandbox verification (requires ``RUNNER_LIVE=1``).

``test_live.py`` proves the Python path through the real isolation
boundary; this module extends that evidence to **every** registered
code-project language. Each language gets one ``evaluate`` request —
the same ``POST /v1/runs`` path the runner-worker uses — containing a
``function``, a ``cli``, and a ``unit_test`` case against a small
fixture submission, executed inside the language's real sandbox image.

Prerequisites (same as ``test_live.py`` plus per-language images):

- docker with the configured runtime (``runsc`` on the Linux deploy
  host; ``RUNNER_ALLOW_RUNC=1`` is the documented dev-only fallback on
  hosts without gVisor, e.g. macOS);
- each language's sandbox image built on the host — a missing image
  skips that language's test with the expected tag in the reason, so
  ``docker image inspect`` (or ``RunnerService``'s ``image_unavailable``
  path) tells you exactly what to build. Build via
  ``docker compose --profile sandbox build sandbox-image`` with
  ``SANDBOX_DOCKERFILE``/``SANDBOX_IMAGE`` or direct ``docker build -f
  backend/sandbox.<lang>.Dockerfile`` — see ``docs/operations.md`` §11;
- ``RUNNER_*_IMAGE_TEMPLATE`` / ``CORNMARK_CODE_PROJECT_*_VERSION``
  matching the built tags when they differ from the defaults (the
  suite resolves both through ``RunnerConfig.from_env()`` and the
  Django-side language adapters, i.e. the same pins published
  ``ProjectVersion`` snapshots record);
- the package-proxy environment the deployed runner gets from Compose
  — notably ``RUNNER_PROXY_HOST`` (the ``runner`` service sets
  ``runner-proxy``; the ``RunnerConfig`` default ``runner`` only
  resolves inside the Compose network alias setup). Without it,
  package stages for ``unit_test`` kinds fail DNS on the proxy host.
- the image-presence/arch probes shell out to the ``docker`` CLI
  (``DOCKER_HOST``/contexts apply), while ``RunnerService`` talks to
  ``RUNNER_DOCKER_SOCKET`` — on hosts where those diverge (rootless
  Docker, remote daemons) the skip checks and the runs can disagree;
  keep them pointed at the same daemon.

Every registered language must have a fixture below — the
``test_every_language_has_fixture`` guard fails the live run otherwise,
so adding a language without live coverage is visible immediately.
"""

import base64
import io
import json
import os
import shutil
import subprocess
import zipfile
from dataclasses import dataclass
from typing import Any

import pytest

from cornmark_runner import languages as runner_languages
from cornmark_runner import service


def _have_docker() -> bool:
    return shutil.which("docker") is not None


pytestmark = [
    pytest.mark.skipif(not _have_docker(), reason="docker CLI not available"),
    pytest.mark.skipif(
        os.environ.get("RUNNER_LIVE") != "1",
        reason="live sandbox verification requires RUNNER_LIVE=1",
    ),
]


# --- fixture model ---------------------------------------------------------


@dataclass(frozen=True)
class LiveFixture:
    """One minimal submission plus the tests that prove it runs.

    ``files`` are ZIP member paths → contents (source files only).
    ``tests`` are ``/v1/runs`` test entries; ``entrypoint`` is the
    optional request-level CLI override (left ``None`` so discovery is
    exercised).
    """

    files: dict[str, str]
    tests: list[dict[str, Any]]
    entrypoint: str | None = None


def _zip(files: dict[str, str]) -> str:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return base64.b64encode(buf.getvalue()).decode()


def _function_test(
    target: str, *, args: tuple[str, ...] = ("2", "3"), expected: str = "5"
) -> dict[str, Any]:
    return {
        "id": "function",
        "kind": "function",
        "target_function": target,
        "cases": [
            {
                "arguments": [{"literal": a} for a in args],
                "expected": {"literal": expected},
            }
        ],
        "timeout_seconds": 300,
    }


def _cli_test(expected_stdout: str, *, args: tuple[str, ...] = ("a", "b")) -> dict[str, Any]:
    return {
        "id": "cli",
        "kind": "cli",
        "cases": [
            {
                "args": list(args),
                "stdin": "",
                "expected_stdout": expected_stdout,
                "expected_stderr": "",
                "expected_exit_code": 0,
            }
        ],
        "timeout_seconds": 300,
    }


def _unit_test(source: str) -> dict[str, Any]:
    # Compiled-language harnesses (GHC/cargo/kotlinc/swiftc) can take
    # minutes inside the sandbox; the service caps at
    # ``max_test_timeout_seconds`` anyway.
    return {"id": "unit_test", "kind": "unit_test", "source": source, "timeout_seconds": 900}


# --- per-language fixtures -------------------------------------------------
#
# Every fixture must let all three kinds pass against a *correct*
# submission: the function returns the expected literal, the CLI prints
# the expected stdout for ``args=("a", "b")``, and the unit-test source
# passes against the submitted code.

_CLI_OUT = "cli-out:a,b\n"

PY_CALC = "def add(a, b):\n    return a + b\n"
PY_CLI = (
    "import sys\n\nif __name__ == '__main__':\n    print('cli-out:' + ','.join(sys.argv[1:]))\n"
)
PY_UNIT = "from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"

JAVA_CALC = """package com.example;

public class Calc {
    public static int add(int a, int b) { return a + b; }

    public static void main(String[] args) {
        System.out.println("cli-out:" + String.join(",", args));
    }
}
"""
JAVA_UNIT = """package com.example;

import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.assertEquals;

public class CalcTest {
    @Test
    public void adds() { assertEquals(5, Calc.add(2, 3)); }
}
"""

KOTLIN_CALC = """package com.example

fun add(a: Int, b: Int): Int = a + b
"""
KOTLIN_MAIN = """package com.example

fun main(args: Array<String>) {
    println("cli-out:" + args.joinToString(","))
}
"""
KOTLIN_UNIT = """package com.example

import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Test

class CalcTest {
    @Test
    fun adds() {
        assertEquals(5, add(2, 3))
    }
}
"""

C_CALC = """#include <stdio.h>

int add(int a, int b) { return a + b; }

int main(int argc, char **argv) {
    for (int i = 1; i < argc; i++) printf("%s\\n", argv[i]);
    return 0;
}
"""
C_UNIT = """#include <gtest/gtest.h>

extern "C" int add(int a, int b);

TEST(CalcTest, Adds) { EXPECT_EQ(add(2, 3), 5); }

int main(int argc, char **argv) {
    ::testing::InitGoogleTest(&argc, argv);
    return RUN_ALL_TESTS();
}
"""

CPP_CALC = """#include <cstdio>

int add(int a, int b) { return a + b; }

int main(int argc, char **argv) {
    for (int i = 1; i < argc; i++) std::printf("%s\\n", argv[i]);
    return 0;
}
"""
CPP_UNIT = """#include <gtest/gtest.h>

int add(int a, int b);

TEST(CalcTest, Adds) { EXPECT_EQ(add(2, 3), 5); }

int main(int argc, char **argv) {
    ::testing::InitGoogleTest(&argc, argv);
    return RUN_ALL_TESTS();
}
"""

JS_CALC = "export function add(a, b) { return a + b; }\n"
JS_CLI = """function main() {
  const args = process.argv.slice(2);
  console.log("cli-out:" + args.join(","));
}
if (require.main === module) main();
module.exports = { main };
"""
JS_UNIT = """import { test } from 'node:test';
import assert from 'node:assert/strict';
import { add } from '../src/calc.mjs';

test('adds', () => {
  assert.equal(add(2, 3), 5);
});
"""

TS_CALC = """export function add(a: number, b: number): number {
  return a + b;
}
"""
TS_CLI = """function main() {
  const args = process.argv.slice(2);
  console.log("cli-out:" + args.join(","));
}
if (require.main === module) main();
export {};
"""
TS_UNIT = """import { test } from 'node:test';
import assert from 'node:assert/strict';
import { add } from '../src/calc.js';

test('adds', () => {
  const sum: number = add(2, 3);
  assert.equal(sum, 5);
});
"""

HASKELL_CALC = """module Calc where

add :: Int -> Int -> Int
add x y = x + y
"""
HASKELL_MAIN = """module Main where

import Data.List (intercalate)
import System.Environment (getArgs)

main :: IO ()
main = do
  args <- getArgs
  putStrLn ("cli-out:" ++ intercalate "," args)
"""
HASKELL_UNIT = """module CalcTest where

import Test.HUnit
import Calc (add)

cornmarkTests :: Test
cornmarkTests =
  TestList [TestLabel "adds" $ TestCase $ assertEqual "adds" (5 :: Int) (add 2 3)]
"""

RACKET_STUDENT = """#lang racket

(provide add)

(define (add a b) (+ a b))
"""
RACKET_MAIN = """#lang racket

(module+ main
  (define args (current-command-line-arguments))
  (for ([a (in-vector args)])
    (displayln a)))
"""
RACKET_UNIT = """#lang racket

(require rackunit "student.rkt")

(check-equal? (add 1 2) 3)
"""

PROLOG_CALC = "add(X, Y, Z) :- Z is X + Y.\n"
PROLOG_CLI = """:- initialization(main, main).
main(Argv) :-
    forall(member(A, Argv), format("~w~n", [A])),
    halt.
"""
PROLOG_UNIT = """:- begin_tests(live).
test(adds) :- add(2, 3, 5).
:- end_tests(live).
"""

GO_CALC = """package main

import (
	"fmt"
	"os"
	"strings"
)

func Add(a, b int) int { return a + b }

func main() {
	fmt.Println("cli-out:" + strings.Join(os.Args[1:], ","))
}
"""
GO_UNIT = """package main

import "testing"

func TestAdd(t *testing.T) {
	if Add(2, 3) != 5 {
		t.Errorf("Add(2, 3) = %d, want 5", Add(2, 3))
	}
}
"""

SWIFT_CALC = "func add(_ a: Int, _ b: Int) -> Int { a + b }\n"
SWIFT_APP = """@main
enum App {
    static func main() {
        let args = CommandLine.arguments.dropFirst()
        print("cli-out:" + args.joined(separator: ","))
    }
}
"""
SWIFT_UNIT = """import XCTest

final class CalcTests: XCTestCase {
    func testAdd() {
        XCTAssertEqual(add(2, 3), 5)
    }
}
"""

RUST_CALC = "pub fn add(a: i32, b: i32) -> i32 { a + b }\n"
RUST_CLI = """fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    println!("cli-out:{}", args.join(","));
}
"""
RUST_UNIT = """use cornmark_student::calc::add;

#[test]
fn adds() {
    assert_eq!(add(2, 3), 5);
}
"""


FIXTURES: dict[str, LiveFixture] = {
    "python": LiveFixture(
        files={"calc.py": PY_CALC, "cli.py": PY_CLI},
        tests=[_function_test("add"), _cli_test(_CLI_OUT), _unit_test(PY_UNIT)],
    ),
    "java": LiveFixture(
        files={"com/example/Calc.java": JAVA_CALC},
        tests=[_function_test("add"), _cli_test(_CLI_OUT), _unit_test(JAVA_UNIT)],
    ),
    "kotlin": LiveFixture(
        files={"com/example/Calc.kt": KOTLIN_CALC, "com/example/Main.kt": KOTLIN_MAIN},
        tests=[_function_test("add"), _cli_test(_CLI_OUT), _unit_test(KOTLIN_UNIT)],
    ),
    "c": LiveFixture(
        files={"calc.c": C_CALC},
        tests=[_function_test("add"), _cli_test("a\nb\n"), _unit_test(C_UNIT)],
    ),
    "cpp": LiveFixture(
        files={"calc.cpp": CPP_CALC},
        tests=[_function_test("add"), _cli_test("a\nb\n"), _unit_test(CPP_UNIT)],
    ),
    "javascript": LiveFixture(
        files={"calc.mjs": JS_CALC, "cli.cjs": JS_CLI},
        tests=[_function_test("add"), _cli_test(_CLI_OUT), _unit_test(JS_UNIT)],
    ),
    "typescript": LiveFixture(
        files={"calc.ts": TS_CALC, "cli.ts": TS_CLI},
        tests=[_function_test("add"), _cli_test(_CLI_OUT), _unit_test(TS_UNIT)],
    ),
    "haskell": LiveFixture(
        files={"Calc.hs": HASKELL_CALC, "Main.hs": HASKELL_MAIN},
        tests=[_function_test("add"), _cli_test(_CLI_OUT), _unit_test(HASKELL_UNIT)],
    ),
    "racket": LiveFixture(
        files={"student.rkt": RACKET_STUDENT, "main.rkt": RACKET_MAIN},
        tests=[_function_test("add"), _cli_test("a\nb\n"), _unit_test(RACKET_UNIT)],
    ),
    "prolog": LiveFixture(
        files={"calc.pl": PROLOG_CALC, "cli.pl": PROLOG_CLI},
        tests=[
            _function_test("add/3", args=("1", "2"), expected="3"),
            _cli_test("a\nb\n"),
            _unit_test(PROLOG_UNIT),
        ],
    ),
    "go": LiveFixture(
        files={"calc.go": GO_CALC},
        tests=[_function_test("Add"), _cli_test(_CLI_OUT), _unit_test(GO_UNIT)],
    ),
    "swift": LiveFixture(
        files={"calc.swift": SWIFT_CALC, "app.swift": SWIFT_APP},
        tests=[_function_test("add"), _cli_test(_CLI_OUT), _unit_test(SWIFT_UNIT)],
    ),
    "rust": LiveFixture(
        files={"calc.rs": RUST_CALC, "cli.rs": RUST_CLI},
        tests=[_function_test("add"), _cli_test(_CLI_OUT), _unit_test(RUST_UNIT)],
    ),
}


# --- live run ---------------------------------------------------------------


# Mirrors the RUNNER_*_IMAGE_TEMPLATE defaults docker-compose.yml injects
# into the runner service (C and C++ share the ``c{version}`` tag). Local
# runs replicate that here so ``SANDBOX_TAG_SUFFIX`` (e.g. ``-amd64`` on
# Apple Silicon, see docs/operations.md §11) resolves the same tags the
# sandbox-image compose target built.
_IMAGE_TEMPLATE_DEFAULTS = {
    "RUNNER_IMAGE_TEMPLATE": "cornmark-runner-sandbox:py{version}",
    "RUNNER_JAVA_IMAGE_TEMPLATE": "cornmark-runner-sandbox:java{version}",
    "RUNNER_KOTLIN_IMAGE_TEMPLATE": "cornmark-runner-sandbox:kotlin{version}",
    "RUNNER_C_IMAGE_TEMPLATE": "cornmark-runner-sandbox:c{version}",
    "RUNNER_CPP_IMAGE_TEMPLATE": "cornmark-runner-sandbox:c{version}",
    "RUNNER_JAVASCRIPT_IMAGE_TEMPLATE": "cornmark-runner-sandbox:js{version}",
    "RUNNER_TYPESCRIPT_IMAGE_TEMPLATE": "cornmark-runner-sandbox:ts{version}",
    "RUNNER_HASKELL_IMAGE_TEMPLATE": "cornmark-runner-sandbox:haskell{version}",
    "RUNNER_RACKET_IMAGE_TEMPLATE": "cornmark-runner-sandbox:racket{version}",
    "RUNNER_PROLOG_IMAGE_TEMPLATE": "cornmark-runner-sandbox:prolog{version}",
    "RUNNER_GO_IMAGE_TEMPLATE": "cornmark-runner-sandbox:go{version}",
    "RUNNER_SWIFT_IMAGE_TEMPLATE": "cornmark-runner-sandbox:swift{version}",
    "RUNNER_RUST_IMAGE_TEMPLATE": "cornmark-runner-sandbox:rust{version}",
}


@pytest.fixture(scope="module")
def runner_config() -> service.RunnerConfig:
    env = dict(os.environ)
    suffix = env.get("SANDBOX_TAG_SUFFIX", "")
    if suffix:
        for var, default in _IMAGE_TEMPLATE_DEFAULTS.items():
            env.setdefault(var, default + suffix)
    # The suite calls ``handle()`` directly, so runner auth is orthogonal;
    # a deploy ``.env`` exporting RUNNER_AUTH_TOKEN would otherwise 401
    # every case.
    env.pop("RUNNER_AUTH_TOKEN", None)
    return service.RunnerConfig.from_env(env)


@pytest.fixture(scope="module")
def runner_service(runner_config: service.RunnerConfig) -> service.RunnerService:
    return service.RunnerService(runner_config)


def _runtime_version(language: str) -> str:
    """The app-side pin a published snapshot would record for ``language``."""
    from apps.projects import languages as app_languages

    return app_languages.get_language(language).runtime_version()


def _sandbox_image(language: str, config: service.RunnerConfig) -> str:
    runtime = runner_languages.get_language(language)
    return runtime.sandbox_image(config, _runtime_version(language))


def _image_present(image: str) -> bool:
    out = subprocess.run(["docker", "image", "inspect", image], capture_output=True, timeout=30)
    return out.returncode == 0


def _docker_server_arch() -> str:
    out = subprocess.run(
        ["docker", "version", "--format", "{{.Server.Arch}}"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    return out.stdout.strip() if out.returncode == 0 else ""


def _racket_amd64_on_arm_host(image: str) -> bool:
    """True when the Racket image can never run on this Docker host.

    The upstream ``racket/racket`` image publishes linux/amd64 only, and
    amd64-under-Rosetta fails in Racket's boot loader (signal 6) — see
    the Racket paragraph in ``docs/operations.md`` §11. An arm64 host
    needs a locally built arm64 variant selected via
    ``RUNNER_RACKET_IMAGE_TEMPLATE``; an amd64 host runs the stock tag.
    """
    if _docker_server_arch() not in ("arm64", "aarch64"):
        return False
    out = subprocess.run(
        ["docker", "image", "inspect", image, "--format", "{{.Architecture}}"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    return out.returncode == 0 and out.stdout.strip() == "amd64"


def test_every_language_has_fixture() -> None:
    missing = [name for name in runner_languages.language_names() if name not in FIXTURES]
    assert not missing, (
        f"registered languages without a live fixture: {missing} — "
        "add one to FIXTURES in test_live_languages.py"
    )


@pytest.mark.parametrize("language", runner_languages.language_names())
def test_language_end_to_end_under_sandbox(
    language: str,
    runner_config: service.RunnerConfig,
    runner_service: service.RunnerService,
) -> None:
    fixture = FIXTURES[language]
    image = _sandbox_image(language, runner_config)
    if not _image_present(image):
        pytest.skip(f"sandbox image {image!r} is not built on this host")
    if language == "racket" and _racket_amd64_on_arm_host(image):
        pytest.skip(
            f"sandbox image {image!r} is amd64-only and cannot run under "
            "Rosetta on this arm64 host — build an arm64 variant and set "
            "RUNNER_RACKET_IMAGE_TEMPLATE (docs/operations.md §11)"
        )

    payload = {
        "request_id": f"live-{language}-1",
        "kind": "evaluate",
        "language": language,
        "runtime_version": _runtime_version(language),
        "archive_b64": _zip(fixture.files),
        "requirements": "",
        "tests": fixture.tests,
    }
    if fixture.entrypoint is not None:
        payload["entrypoint"] = fixture.entrypoint

    status, response = runner_service.handle("POST", "/v1/runs", body=json.dumps(payload).encode())
    assert status == 200, response
    assert response.get("status") == "ok", response
    by_id = {str(t.get("id")): t for t in response.get("tests", [])}
    for spec in fixture.tests:
        test = by_id.get(spec["id"])
        assert test is not None, f"missing result for test {spec['id']!r}: {response}"
        assert test.get("status") == "passed", (
            f"{language}/{spec['id']} did not pass: {json.dumps(test)[:2000]}"
        )
