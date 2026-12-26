---
title: Project tests and criteria
description: Automated test kinds, per-language authoring notes, manual rubric criteria, and points readiness.
category: Code projects
order: 21
---

Tests, manual criteria, and the points total live on the project's **Tests** tab (between **Settings** and **Submissions** in the section navigation).

## Automated tests

Tests support three kinds: unit-test source, CLI cases (argv/stdin → stdout/exit), and function cases (typed arguments → result). Each test has points, visibility, a timeout, and controls for which input/output details students can see. Hidden tests and their details are never exposed to students — before or after release; the server enforces this on every endpoint.

Language notes: Python supports pip requirements and pytest unit tests; Java and Kotlin support Maven coordinates and JUnit unit tests; C and C++ accept no external packages (any `dependencies.txt` content is rejected) and use GoogleTest unit tests; Prolog accepts no packages either, runs unit tests through plunit (`begin_tests`/`test` blocks in `.pl`/`.plt`/`.pro` sources), and names function-test targets as `name/arity` with Prolog term arguments and expected results; Go accepts pinned `module/path@version` specs and runs `go test` unit tests. Swift accepts no packages either, runs unit tests through XCTest (`XCTestCase` subclasses with `test*` methods), compiles CLI cases from a `main.swift` top-level entry point or an `@main` type, and discovers function-test targets as top-level `func` declarations; function and unit-test compiles treat submissions as libraries, so `main.swift` top-level code is not allowed there (use `@main` for the entry point instead). `Set` parameters take set literals (`{1, 2}`) rather than lists, and `Float` results are compared as their exact `Double` value. Rust accepts Cargo dependency entries (`dependencies.txt`), runs unit tests through `cargo test` on `#[test]` functions in submitted `.rs` files, and names function-test targets as `name` or `module::name` with scalar/`String`/`Vec` arguments.

![Project tests and manual criteria](images/code-project-detail.png)

## Manual criteria and points

Manual rubric criteria are configured separately for instructor-graded aspects. The combined test + criteria total must match the assignment maximum before publishing; zero-point assignments require all tests at 0 points and no manual criteria. For an unlinked CornMark assignment, staff can change the maximum points on the project **Settings** tab before the first learner attempt.

See [Code projects for staff](code-projects-staff.md) for the overall project workflow.
