# ADR 0106: Go as an eleventh code-project language

- Status: Accepted (implementation in progress on branch `cornmark-go-language`).
- Source: User request — add Go as another programming language for code
  projects, following `docs/code-language-support.md`.
- Affected phases: P15/P16 code projects.
- Supersedes: None.
- Superseded by: None.

## Context and problem

CornMark code projects support Python, Java, Kotlin, C, C++,
JavaScript, TypeScript, Haskell, Racket, and Prolog (ADRs 0094, 0104).
Go is a compiled,
statically typed language with a first-class module/dependency system
(`go.mod`/`go.sum`, the Go module proxy) and no conventional unit-test
manifest — it exercises the same language-abstraction seams (ADR 0051)
as Java: a compile stage, a per-run package stage, and a sandbox image.

## Options considered

- **Trust student `go.mod`/`go.sum` verbatim** — rejected: `replace`
  directives could point at local paths or arbitrary remotes, forged
  `go.sum` entries could bypass checksum verification, and a `go` toolchain
  directive could trigger toolchain downloads outside the pinned proxy.
  Submissions are instead materialized into a single generated module by
  `cornmark_runner.goenv` (fixed module path `cornmark.local/submission`),
  which strips `go.mod`/`go.sum`/`_test.go` files and pins
  `GOTOOLCHAIN=local`.
- **Per-directory packages (`./...`)** — chosen: student archives may
  contain multiple packages; the generated module preserves directory
  layout so `import "cornmark.local/submission/pkg/x"` paths keep working.
- **Vendor directory** — rejected: vendoring is redundant with the
  module cache and complicates archive size/limits.
- **Native Go harness only** — a hybrid was chosen: `goindex` (a baked
  Go binary built from `cornmark_runner/goharness`) does AST-level
  function/package/main discovery, while `go_harness.py` (Python control
  plane, mirroring the Java harness pattern) marshals cases, injects
  `_test.go` shims into a writable module copy, compiles the test binary
  with `go test -c`, and runs it directly — cases (nonces + encoded
  arguments) travel over stdin so hidden inputs never touch the
  filesystem. Function invocation uses reflection through the
  `internal/cornmarkfn` helper package injected into the module copy.

## Decision

Implement `go` following `docs/code-language-support.md`:

- Language key `go`; runtime pinned by `CODE_PROJECT_GO_VERSION`
  (`MAJOR.MINOR`, default `"1.25"`).
- Sources: `.go` files (case-insensitive); `_test.go` files in student
  archives are stripped by `goenv prepare` (instructor `unit_test`
  sources are injected at run time instead).
- Dependencies: `dependencies.txt` holds one pinned `module/path@version`
  spec per line (validated by `cornmark_runner.gomoddeps`, shared by the
  app adapter and runner runtime); module paths must be dot-containing
  host paths, versions must be full semver — dist-tags, URLs, `replace`
  syntax, and shell metacharacters are rejected.
- Module resolution is pinned: `GOPROXY=https://proxy.golang.org`,
  `GOSUMDB=sum.golang.org`, `GOTOOLCHAIN=local`, `GOWORK=off`,
  `CGO_ENABLED=0`; `proxy.golang.org`/`sum.golang.org` join the
  package-proxy allowlist. `goenv prepare` also strips student
  `go.work`/`go.work.sum`/`vendor/` so workspace replace directives and
  vendored deps cannot bypass the pinned module set.
- Images: sandbox `cornmark-runner-sandbox:go{version}`
  (`sandbox.go.Dockerfile`, `golang:<version>-bookworm` + python3 +
  `goindex`); env images hash requirements + base image id and store the
  module cache and instructor manifest under `/opt/cornmark-go` (outside
  `/work`) so `docker commit` captures them.
- Package stage: `goenv prepare` builds `/work/build`, `go mod download`
  fills `/work/gomodcache` (bound read-only at `/work/gomodcache` for run
  and compile stages); env images seed `GOPROXY` with a `file://` prefix
  over `/opt/cornmark-go/gomodcache` plus the instructor `go.sum`.
- Compile stage: `go build ./...` in `/work/build` with
  `GOPROXY=off GOSUMDB=off GOFLAGS=-mod=readonly`; compile failures do
  not consume attempts (existing pipeline behavior).
- `cli` tests: the `package main` directory named by `entrypoint` (or the
  unique discovered `func main`) is built once and run per case.
- `unit_test` tests: the author's `package`-clause test file is injected
  into a writable module copy and run with `go test -v`; per-test
  `--- PASS/FAIL/SKIP` lines become the case list.
- `function` tests: `target_function` is a Go identifier (not `main` /
  `init`); ambiguous names across packages fail. Case arguments/results
  keep the shared Python-literal/tagged-JSON contract — the
  `cornmarkfn` helper converts tagged values to Go types via reflection.

## Consequences and tradeoffs

- No contract or authoring-semantics change: literals, matchers, test
  kinds, and the run payload are identical to other compiled languages.
- `go.mod`/`go.sum` in uploads are inert (stripped); instructors express
  dependencies only through `dependencies.txt` pins.
- The generated module path means student code cannot `import` itself
  by a vanity path; cross-package imports inside the archive work via
  `cornmark.local/submission/...`.
- Function tests support a single non-generic function per package; two
  functions with the same name in different packages are ambiguous —
  same rule as other languages.
- `go test` runs with `-mod=readonly` at exec time; all modules must
  already be in the cache (frozen at package/env-build time), so no
  network is needed during grading.
- The sandbox image is larger (full Go toolchain + goindex); env-image
  builds are heavier — prefer publishing-time env images for Go courses.
- New package-proxy hosts: `proxy.golang.org`, `sum.golang.org` (plus
  `github.com`, already allowed, for direct VCS fallbacks — though
  `GOPROXY` pinning normally prevents them).
