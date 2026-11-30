"""In-sandbox harness for Haskell submissions (runs inside gVisor).

Mirrors :mod:`cornmark_runner.java_harness`: a trusted Python control
plane drives GHC/cabal; student code only ever executes as compiled
``ghc`` binaries under the same isolation.

- ``unit_test`` — the submitted module defining ``cornmarkTests ::
  Test`` is compiled with a generated ``Main`` that walks
  ``testCasePaths``/``performTest`` and emits ``CMCASE`` lines; per-case
  outcomes are parsed back into harness case dicts.
- ``cli`` — the entrypoint is an archive-relative ``.hs`` path whose
  module provides ``main :: IO ()``; a generated ``Main`` wrapper is
  compiled once per test and the binary runs once per case.
- ``function`` — a unique top-level ``name :: Type`` signature plus
  ``name args = ...`` definition is discovered by source scanning
  (Haskell has no reflection), a ``Main`` worker is generated that
  decodes the tagged-JSON argument protocol via aeson, calls the target,
  and emits the shared nonce-tagged ``__CORNMARK_RESULT__`` marker.
"""

from __future__ import annotations

import json
import re
import secrets
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cornmark_runner import harness as _h
from cornmark_runner import literals

DEFAULT_MAX_OUTPUT = _h.DEFAULT_MAX_OUTPUT
GHC = "ghc"
RUN_ENV_FILE = "/work/home/cornmark.environment"
OPT_ENV_FILE = "/opt/cornmark-haskell/cornmark.environment"
RESULT_MARKER = _h.RESULT_MARKER

_IDENT = r"[A-Za-z_][A-Za-z0-9_']*"
_MODULE_RE = re.compile(
    r"^\s*module\s+([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)"
    r"\s*(?:\([^)]*\))?\s+where\b",
    re.M,
)
_MAIN_SIG_RE = re.compile(r"(?m)^\s*main\s*::\s*IO\s*\(\s*\)")
_MAIN_DEF_RE = re.compile(r"(?m)^\s*main\s*(?:::[^\n=]+)?\s*=(?!=)")


# ---------------------------------------------------------------------------
# source scanning / discovery
# ---------------------------------------------------------------------------


def _haskell_env(spec: dict[str, Any]) -> dict[str, str]:
    return _h._worker_env(spec)


def _run(
    cmd: list[str],
    *,
    stdin: bytes | None,
    cwd: Path,
    env: dict[str, str],
    timeout: float,
    max_output: int,
    marker_prefix: str | None = None,
) -> dict[str, Any]:
    return _h._run_limited(
        cmd,
        stdin_bytes=stdin,
        cwd=cwd,
        env=env,
        timeout=timeout,
        max_output=max_output,
        marker_prefix=marker_prefix,
    )


def _strip_hs(text: str) -> str:
    """Blank comments/strings/chars while preserving newlines/length.

    Haskell identifier primes (``foldl'``) must not be mistaken for char
    literals, and ``{- -}`` comments nest, so the scanner tracks both.
    """
    out = list(text)
    i, n = 0, len(text)
    state = "code"
    block_depth = 0

    def prev_is_ident(j: int) -> bool:
        if j <= 0:
            return False
        return text[j - 1].isalnum() or text[j - 1] in "_'"

    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if state == "code":
            if c == "-" and nxt == "-":
                state = "line"
                out[i] = out[i + 1] = " "
                i += 2
                continue
            if c == "{" and nxt == "-":
                state = "block"
                block_depth = 1
                out[i] = out[i + 1] = " "
                i += 2
                continue
            if c == '"':
                state = "string"
                out[i] = " "
                i += 1
                continue
            if c == "'" and not prev_is_ident(i):
                state = "char"
                out[i] = " "
                i += 1
                continue
            i += 1
            continue
        if state == "line":
            if c == "\n":
                state = "code"
            else:
                out[i] = " "
            i += 1
            continue
        if state == "block":
            if c == "{" and nxt == "-":
                block_depth += 1
                out[i] = out[i + 1] = " "
                i += 2
                continue
            if c == "-" and nxt == "}":
                out[i] = out[i + 1] = " "
                i += 2
                block_depth -= 1
                if block_depth == 0:
                    state = "code"
                continue
            if c != "\n":
                out[i] = " "
            i += 1
            continue
        # string / char literal
        if c == "\\" and nxt:
            out[i] = " "
            if nxt != "\n":
                out[i + 1] = " "
            i += 2
            continue
        if (state == "string" and c == '"') or (state == "char" and c == "'"):
            out[i] = " "
            state = "code"
            i += 1
            continue
        out[i] = "\n" if c == "\n" else " "
        i += 1
    return "".join(out)


def _iter_hs_files(src_dir: Path) -> list[Path]:
    # Intake accepts any ``.hs`` casing (``is_source_member`` lowercases);
    # the harness must see the same set or uppercase sources would be
    # silently skipped.
    return sorted(p for p in src_dir.rglob("*") if p.is_file() and p.suffix.lower() == ".hs")


def _module_name(text: str, path: Path) -> str | None:
    m = _MODULE_RE.search(text)
    if m:
        return m.group(1)
    if path.stem == "Main":
        return "Main"
    return None


# ``ghc-pkg dump`` and ``.conf`` files emit ``exposed-modules:`` /
# ``reexported-modules:`` as a ``key:`` line whose module list wraps onto
# indented continuation lines, so the value spans every following line
# that is blank or begins with whitespace (the next field starts at
# column 0). Matching the field name liberally only ever over-denies;
# under-matching is the unsafe direction.
_MODULE_FIELD_RE = re.compile(r"^[ \t]*(?:exposed|reexported)-modules:[ \t]*(.*)$")
_MODULE_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_']*(?:\.[A-Za-z_][A-Za-z0-9_']*)*")


def _module_names_in_fields(text: str) -> set[str]:
    names: set[str] = set()
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        match = _MODULE_FIELD_RE.match(lines[i])
        if not match:
            i += 1
            continue
        chunk = match.group(1)
        j = i + 1
        while j < len(lines) and (not lines[j].strip() or lines[j][0] in " \t"):
            chunk += " " + lines[j].strip()
            j += 1
        names.update(_MODULE_TOKEN_RE.findall(chunk))
        i = j
    return names


def _package_db_modules(db_dir: Path) -> set[str]:
    """Exposed/reexported module names from a GHC package db's ``*.conf``."""
    names: set[str] = set()
    try:
        confs = sorted(db_dir.glob("*.conf"))
    except OSError:
        return names
    for conf in confs:
        try:
            text = conf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        names.update(_module_names_in_fields(text))
    return names


def _installed_module_names(spec: dict[str, Any]) -> set[str] | None:
    """Module names installed packages expose to ``ghc --make``.

    ``ghc --make`` gives home-package modules priority over package
    modules of the same name, so a student file declaring e.g.
    ``module Data.Aeson`` would replace the trusted function worker's
    aeson imports and could forge ``__CORNMARK_RESULT__`` markers or
    ``CMCASE`` lines (ADR 0092). The set bounds which student module
    declarations are unsafe. Returns ``None`` when the package dbs
    cannot be enumerated — callers fail closed for kinds that compile
    trusted wrappers.
    """
    workdir = Path(spec["work_dir"])
    out = _run(
        ["ghc-pkg", "dump"],
        stdin=None,
        cwd=workdir,
        env=_haskell_env(spec),
        timeout=60,
        max_output=32_000_000,
    )
    if (
        out["exit_code"] != 0
        or out["spawn_error"]
        or out["timed_out"]
        or out.get("output_exceeded")
    ):
        return None
    names = _module_names_in_fields(str(out["stdout"]))
    # Canary: base always exposes Prelude/Data.List — an empty or
    # differently-shaped dump must fail closed, not silently under-deny.
    if not {"Prelude", "Data.List"} <= names:
        return None
    # ``ghc-pkg dump`` covers the global/user dbs only; Cabal store
    # package dbs are enumerated from their ``*.conf`` files directly.
    for store in (workdir / "home" / "store", Path("/opt/cornmark-haskell/store")):
        try:
            dbs = sorted(store.glob("ghc-*/package.db"))
        except OSError:
            continue
        for db in dbs:
            names.update(_package_db_modules(db))
    return names


def _student_module_names(src_dir: Path) -> set[str]:
    names: set[str] = set()
    for path in _iter_hs_files(src_dir):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        module = _module_name(_strip_hs(text), path)
        if module:
            names.add(module)
    return names


def _pkg_args(spec: dict[str, Any]) -> list[str]:
    workdir = Path(spec["work_dir"])
    candidates = [workdir / "home" / "cornmark.environment", Path(OPT_ENV_FILE)]
    for path in candidates:
        if path.is_file():
            return ["-package-env", str(path)]
    return []


def _compile_haskell(
    spec: dict[str, Any],
    *,
    name: str,
    sources: list[str],
    timeout: float,
    max_output: int,
    extra_packages: list[str] | None = None,
) -> dict[str, Any]:
    workdir = Path(spec["work_dir"])
    jt = workdir / "jt"
    src_dir = Path(spec["src_dir"])
    outdir = jt / f"ghc-{_h._sanitize_test_id(name)}"
    outdir.mkdir(parents=True, exist_ok=True)
    binary = jt / f"bin-{_h._sanitize_test_id(name)}"
    package_flags = [arg for pkg in extra_packages or [] for arg in ("-package", pkg)]
    cmd = [
        GHC,
        "--make",
        f"-i{src_dir}",
        f"-i{jt}",
        *_pkg_args(spec),
        *package_flags,
        "-outputdir",
        str(outdir),
        "-o",
        str(binary),
        *sources,
    ]
    return _run(
        cmd,
        stdin=None,
        cwd=workdir,
        env=_haskell_env(spec),
        timeout=timeout,
        max_output=max_output,
    )


# --- function discovery -------------------------------------------------


@dataclass(frozen=True)
class HSFunction:
    name: str
    module: str
    relpath: str
    args: list[str]
    ret: str


def _split_top_arrows(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    cur: list[str] = []
    i = 0
    while i < len(text):
        if text.startswith("->", i) and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
            i += 2
            continue
        ch = text[i]
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        cur.append(ch)
        i += 1
    parts.append("".join(cur).strip())
    return parts


def _strip_outer_parens(text: str) -> str:
    text = text.strip()
    while text.startswith("(") and text.endswith(")"):
        depth = 0
        ok = True
        for i, ch in enumerate(text):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and i != len(text) - 1:
                    ok = False
                    break
        if not ok or depth != 0:
            return text
        text = text[1:-1].strip()
    return text


def _hs_simple_kind(text: str) -> str | None:
    text = _strip_outer_parens(text)
    if not text:
        return None
    if text.startswith("[") and text.endswith("]"):
        inner = _strip_outer_parens(text[1:-1])
        kind = _hs_simple_kind(inner)
        if kind is None or kind.startswith("list:"):
            return None
        return f"list:{kind}"
    names = {
        "Int": "int",
        "Integer": "integer",
        "Double": "double",
        "Float": "float",
        "Bool": "bool",
        "String": "string",
        "Char": "char",
    }
    return names.get(text)


def _hs_type_kinds(sig: str) -> tuple[list[str], str] | None:
    parts = _split_top_arrows(sig)
    if len(parts) < 2:
        return None
    args = parts[:-1]
    ret = parts[-1]
    arg_kinds = [_hs_simple_kind(a) for a in args]
    ret_kind = _hs_simple_kind(ret)
    if ret_kind is None or any(k is None for k in arg_kinds):
        return None
    return [k for k in arg_kinds if k is not None], ret_kind


# Top-level scanning below is deliberately layout-insensitive
# (``^\s*``): indented ``where``/``let`` bindings can false-positive a
# signature or equation, but a wrong match only produces a compile
# error or ``ambiguous_function`` — generated wrappers import the real
# module, so discovery mistakes fail closed rather than forge results.
def _signature_type(text: str, name: str) -> str | None:
    m = re.search(rf"(?m)^\s*{re.escape(name)}\s*::\s*([^\n]+)", text)
    if not m:
        return None
    return m.group(1).strip()


def _definition_arity(text: str, name: str) -> int | None:
    # Simple top-level equations only: `name p1 p2 = ...` / `name = ...`,
    # including guarded equations (`name x | p = ...`) whose first
    # match still exposes the same arity.
    pattern = re.compile(rf"(?m)^\s*{re.escape(name)}(?:\s+([^=\n|]+?))?\s*(?:\||=(?!=))")
    m = pattern.search(text)
    if not m:
        return None
    params = m.group(1)
    if params is None:
        return 0
    params = params.strip()
    return len(params.split()) if params else 0


def _scan_function_file(
    path: Path, src_root: Path, name: str
) -> tuple[HSFunction | None, str | None]:
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None, None
    code = _strip_hs(raw)
    module = _module_name(code, path)
    sig = _signature_type(code, name)
    arity = _definition_arity(code, name)
    if sig is None and arity is None:
        return None, None
    if module is None or module == "Main":
        return None, "unsupported_signature"
    if sig is None or arity is None:
        return None, "unsupported_signature"
    kinds = _hs_type_kinds(sig)
    if kinds is None:
        return None, "unsupported_signature"
    args, ret = kinds
    if len(args) != arity:
        return None, "unsupported_signature"
    rel = str(path.relative_to(src_root))
    return HSFunction(name=name, module=module, relpath=rel, args=args, ret=ret), None


def _discover_function_haskell(
    spec: dict[str, Any], name: str
) -> tuple[HSFunction | None, str | None]:
    src_root = Path(spec["src_dir"])
    found: list[HSFunction] = []
    saw_bad = False
    for path in _iter_hs_files(src_root):
        target, err = _scan_function_file(path, src_root, name)
        if err:
            saw_bad = True
        if target is not None:
            found.append(target)
    if len(found) == 1:
        return found[0], None
    if len(found) > 1:
        return None, "ambiguous_function"
    return None, "unsupported_signature" if saw_bad else "function_not_found"


def _entrypoint_has_main(text: str) -> bool:
    code = _strip_hs(text)
    return bool(_MAIN_SIG_RE.search(code) and _MAIN_DEF_RE.search(code))


def _resolve_entrypoint_haskell(spec: dict[str, Any]) -> tuple[str | None, str | None]:
    src_root = Path(spec["src_dir"])
    explicit = spec.get("entrypoint")
    if explicit:
        rel = str(explicit).lstrip("/")
        path = src_root / rel
        if not path.is_file() or not rel.lower().endswith(".hs"):
            return None, "entrypoint_not_found"
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None, "entrypoint_not_found"
        if not _entrypoint_has_main(text):
            return None, "entrypoint_not_found"
        return rel, None
    mains: list[str] = []
    for path in _iter_hs_files(src_root):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if _entrypoint_has_main(text):
            mains.append(str(path.relative_to(src_root)))
    if len(mains) == 1:
        return mains[0], None
    if not mains:
        return None, "entrypoint_not_found"
    return None, "ambiguous_entrypoint"


# --- generated Haskell sources -------------------------------------------


def _esc_haskell(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def _hs_ident(text: str) -> str:
    """Map arbitrary text to characters legal in a Haskell module name
    (ASCII alphanumerics/underscore only — ``isalnum`` alone would admit
    Unicode code points GHC rejects)."""
    return "".join(ch for ch in text if ch.isascii() and (ch.isalnum() or ch == "_")) or "x"


def _compile_name(kind: str, test_id: str) -> str:
    """Sanitized base name shared by ``_compile_haskell``'s output
    directory, binary, and the caller's binary-path reconstruction."""
    return f"{kind}-{_h._sanitize_test_id(test_id)}"


def _compiled_binary(jt: Path, compile_name: str) -> Path:
    # Must mirror ``_compile_haskell``'s ``bin-<sanitized name>`` exactly —
    # including its 80-char truncation — or long ids break the lookup.
    return jt / f"bin-{_h._sanitize_test_id(compile_name)}"


def _wrap_module_decl(module: str, source: str) -> str:
    """Prepend ``module <m> where`` after leading comments, blank lines,
    and ``{-# ... #-}`` pragmas, which must precede the module header."""
    stripped = _strip_hs(source)
    offset = len(source)
    for idx, ch in enumerate(stripped):
        if not ch.isspace():
            offset = idx
            break
    return f"{source[:offset]}module {module} where\n{source[offset:]}"


def _hunit_runner_source(module: str) -> str:
    return f"""module Main where
import qualified {module} as T
import Test.HUnit.Base
import Data.IORef
import System.Exit (exitFailure, exitSuccess)
import System.IO (hPutStrLn, stderr)
import Data.List (intercalate)

nodeName (Label l) = l
nodeName (ListItem i) = show i
pathName p = intercalate "/" (map nodeName (reverse p))
esc = map (\\c -> if fromEnum c < 32 || c == toEnum 92 then ' ' else c)

main :: IO ()
main = do
  probs <- newIORef []
  let repStart _ _ = return ()
      addProb kind ss msg = modifyIORef' probs (++ [(pathName (path ss), kind, msg)])
      repErr _loc msg ss _ = addProb "error" ss msg
      repFail _loc msg ss _ = addProb "failed" ss msg
  (counts, _) <- performTest repStart repErr repFail () T.cornmarkTests
  ps <- readIORef probs
  let emit p = do
        let n = pathName p
            hit = case [ (s,d) | (m,s,d) <- ps, m == n ] of
                    ((s,d):_) -> (s,d)
                    [] -> ("passed", "")
        putStrLn ("CMCASE\\t" ++ esc n ++ "\\t" ++ fst hit ++ "\\t" ++ esc (snd hit))
  mapM_ emit (testCasePaths T.cornmarkTests)
  if errors counts + failures counts == 0
    then exitSuccess
    else exitFailure
"""


_HS_WORKER_PRELUDE = r"""{-# LANGUAGE OverloadedStrings #-}
module Main where
import qualified TARGET_MODULE as CM
import qualified Data.Aeson as A
import Data.Aeson (object, (.=))
import qualified Data.Aeson.KeyMap as KM
import qualified Data.ByteString.Lazy.Char8 as BL
import qualified Data.Vector as V
import qualified Data.Scientific as S
import qualified Data.Text as T
import Control.Exception (SomeException, evaluate, try)
import Control.Monad (guard)
import Data.Maybe (fromMaybe)

tagOf (A.Object o) = case KM.lookup "t" o of
  Just (A.String t) -> T.unpack t
  _ -> ""
tagOf _ = ""
payloadOf (A.Object o) = KM.lookup "v" o
payloadOf _ = Nothing

scInt :: A.Value -> Maybe Int
scInt (A.Number n) = S.toBoundedInteger n
scInt _ = Nothing
scInteger :: A.Value -> Maybe Integer
scInteger (A.Number n) = case S.floatingOrInteger n of
  Right i -> Just i
  Left _ -> Nothing
scInteger _ = Nothing
scDouble :: A.Value -> Maybe Double
scDouble (A.Number n) = Just (S.toRealFloat n)
scDouble _ = Nothing
scFloat :: A.Value -> Maybe Float
scFloat (A.Number n) = Just (realToFrac (S.toRealFloat n :: Double))
scFloat _ = Nothing

cm_to_int :: A.Value -> Maybe Int
cm_to_int v = case tagOf v of
  "int" -> payloadOf v >>= scInt
  _ -> Nothing
cm_to_integer :: A.Value -> Maybe Integer
cm_to_integer v = case tagOf v of
  "int" -> payloadOf v >>= scInteger
  _ -> Nothing
cm_to_double :: A.Value -> Maybe Double
cm_to_double v = case tagOf v of
  "float" -> payloadOf v >>= scDouble
  "int" -> fmap fromIntegral (payloadOf v >>= scInteger)
  _ -> Nothing
cm_to_float :: A.Value -> Maybe Float
cm_to_float v = case tagOf v of
  "float" -> payloadOf v >>= scFloat
  "int" -> fmap (realToFrac . fromIntegral) (payloadOf v >>= scInteger)
  _ -> Nothing
cm_to_bool :: A.Value -> Maybe Bool
cm_to_bool v = case (tagOf v, payloadOf v) of
  ("bool", Just (A.Bool b)) -> Just b
  _ -> Nothing
cm_to_string :: A.Value -> Maybe String
cm_to_string v = case (tagOf v, payloadOf v) of
  ("str", Just (A.String s)) -> Just (T.unpack s)
  _ -> Nothing
cm_to_char :: A.Value -> Maybe Char
cm_to_char v = case (tagOf v, payloadOf v) of
  ("str", Just (A.String s)) -> case T.unpack s of
    [c] -> Just c
    _ -> Nothing
  _ -> Nothing
cm_to_list :: (A.Value -> Maybe a) -> A.Value -> Maybe [a]
cm_to_list conv v = case (tagOf v, payloadOf v) of
  ("list", Just (A.Array a)) -> mapM conv (V.toList a)
  _ -> Nothing

encTag t val = object ["t" .= T.pack t, "v" .= val]
cm_enc_int :: Int -> A.Value
cm_enc_int x = encTag "int" (A.toJSON x)
cm_enc_integer :: Integer -> A.Value
cm_enc_integer x = encTag "int" (A.toJSON x)
cm_enc_double :: Double -> A.Value
cm_enc_double x
  | isNaN x || isInfinite x = encTag "float" A.Null
  | otherwise = encTag "float" (A.toJSON x)
cm_enc_float :: Float -> A.Value
cm_enc_float x
  | isNaN x || isInfinite x = encTag "float" A.Null
  | otherwise = encTag "float" (A.toJSON (realToFrac x :: Double))
cm_enc_bool :: Bool -> A.Value
cm_enc_bool x = encTag "bool" (A.toJSON x)
cm_enc_string :: String -> A.Value
cm_enc_string x = encTag "str" (A.toJSON x)
cm_enc_char :: Char -> A.Value
cm_enc_char x = encTag "str" (A.toJSON [x])
cm_enc_list :: (a -> A.Value) -> [a] -> A.Value
cm_enc_list f xs = encTag "list" (A.toJSON (map f xs))

cm_marker :: String
cm_marker = "__CORNMARK_RESULT__ "

cm_emit_ok :: String -> (a -> A.Value) -> a -> IO ()
cm_emit_ok nonce enc x = do
  let payload = object ["ok" .= True, "result" .= enc x]
      bs = A.encode payload
  r <- try (evaluate (BL.length bs))
  case r of
    Left e -> cm_emit_err nonce "Error" (show (e :: SomeException))
    Right _ -> BL.putStrLn (BL.append (BL.pack (cm_marker ++ nonce ++ " ")) bs)

cm_emit_err :: String -> String -> String -> IO ()
cm_emit_err nonce typ msg = do
  let payload = object
        [ "ok" .= False
        , "error" .= object
            [ "type" .= T.pack typ
            , "message" .= T.pack (take 2000 msg)
            ]
        ]
  BL.putStrLn (BL.append (BL.pack (cm_marker ++ nonce ++ " ")) (A.encode payload))
"""


def _hs_conv_expr(kind: str) -> str:
    if kind.startswith("list:"):
        return f"cm_to_list {_hs_conv_expr(kind[5:])}"
    return {
        "int": "cm_to_int",
        "integer": "cm_to_integer",
        "double": "cm_to_double",
        "float": "cm_to_float",
        "bool": "cm_to_bool",
        "string": "cm_to_string",
        "char": "cm_to_char",
    }[kind]


def _hs_enc_expr(kind: str) -> str:
    if kind.startswith("list:"):
        return f"cm_enc_list {_hs_enc_expr(kind[5:])}"
    return {
        "int": "cm_enc_int",
        "integer": "cm_enc_integer",
        "double": "cm_enc_double",
        "float": "cm_enc_float",
        "bool": "cm_enc_bool",
        "string": "cm_enc_string",
        "char": "cm_enc_char",
    }[kind]


def _worker_source_haskell(target: HSFunction) -> str:
    n = len(target.args)
    vars_ = [f"v{i}" for i in range(n)]
    convs = [_hs_conv_expr(k) for k in target.args]
    args = ", ".join(f"Just a{i}" for i in range(n))
    conv_tuple = ", ".join(f"({c} {v})" for c, v in zip(convs, vars_, strict=True))
    if n == 0:
        case_body = f"cm_emit_ok nonceS {_hs_enc_expr(target.ret)} (CM.{target.name})"
        pattern = "[]"
        conv_case = case_body
    elif n == 1:
        pattern = "[v0]"
        conv_case = (
            f"case {convs[0]} v0 of\n"
            f"                Just a0 -> cm_emit_ok nonceS "
            f"{_hs_enc_expr(target.ret)} (CM.{target.name} a0)\n"
            '                _ -> cm_emit_err nonceS "TypeError" "argument type mismatch"'
        )
    else:
        pattern = "[" + ", ".join(vars_) + "]"
        call = " ".join([f"CM.{target.name}"] + [f"a{i}" for i in range(n)])
        conv_case = (
            f"case ({conv_tuple}) of\n"
            f"                ({args}) -> cm_emit_ok nonceS {_hs_enc_expr(target.ret)} ({call})\n"
            '                _ -> cm_emit_err nonceS "TypeError" "argument type mismatch"'
        )
    return (
        _HS_WORKER_PRELUDE.replace("TARGET_MODULE", target.module)
        + f"""
main :: IO ()
main = do
  raw <- BL.getContents
  case A.decode raw of
    Nothing -> cm_emit_err "" "BadSpec" "worker input is not JSON"
    Just (A.Object o) ->
      case (KM.lookup "nonce" o, KM.lookup "arguments" o) of
        (Just (A.String nonce), Just (A.Array argArr)) -> do
          let nonceS = T.unpack nonce
              vals = V.toList argArr
          case vals of
            {pattern} ->
              {conv_case}
            _ -> cm_emit_err nonceS "TypeError" "wrong argument count"
        _ -> cm_emit_err "" "BadSpec" "worker input missing nonce/arguments"
    _ -> cm_emit_err "" "BadSpec" "worker input must be an object"
"""
    )


# --- freeze ----------------------------------------------------------------


def _freeze_requirements_haskell(spec: dict[str, Any]) -> str | None:
    workdir = Path(spec["work_dir"])
    for path in (workdir / "home" / "cornmark.environment", Path(OPT_ENV_FILE)):
        try:
            if path.is_file():
                text = path.read_text(encoding="utf-8", errors="replace")
                return text[:262144] or ""
        except OSError:
            continue
    return ""


# --- tracing wrappers -------------------------------------------------------


def _trace_haskell_unit(test_id: str, outcome: dict[str, Any]) -> None:
    body = [f"exit: {_h._outcome_status(outcome)}"]
    body.extend(_h._output_excerpts(outcome))
    cases = outcome.get("cases") or []
    if cases:
        body.append(f"cases: {len(cases)}")
        for c in cases[:20]:
            body.append(f"  {c.get('name')}: {c.get('status')}")
    _h._trace_block(f"unit test {test_id} (haskell/hunit)", body)


def _trace_haskell_function(
    name: str, arg_sources: list[str], index: int, outcome: dict[str, Any], worker: dict[str, Any]
) -> None:
    body = [
        f"call: {name}({', '.join(arg_sources)})",
        f"exit: {_h._outcome_status(outcome)}",
    ]
    if worker.get("ok"):
        body.append(f"returned: {json.dumps(worker.get('result'))[:500]}")
    else:
        err = worker.get("error") or {}
        body.append(f"raised: {err.get('type')}: {str(err.get('message'))[:300]}")
    body.extend(_h._output_excerpts(outcome))
    _h._trace_block(f"function test case {index}", body)


def _trace_haskell_cli(
    entrypoint: str, case: dict[str, Any], index: int, outcome: dict[str, Any]
) -> None:
    body = [
        f"cmd: {entrypoint} {' '.join(str(a) for a in case.get('args') or [])}",
        f"exit: {_h._outcome_status(outcome)}",
    ]
    body.extend(_h._output_excerpts(outcome))
    _h._trace_block(f"cli test case {index}", body)


# --- test kind implementations ---------------------------------------------


def _hunit_cases(stdout: str) -> list[dict[str, str]]:
    cases: list[dict[str, str]] = []
    for line in stdout.splitlines():
        if not line.startswith("CMCASE\t"):
            continue
        parts = line.split("\t", 3)
        if len(parts) != 4:
            continue
        # The runner's ``esc`` maps control chars and backslashes to
        # spaces, so names/details arrive already unescaped.
        name = parts[1]
        status = parts[2] if parts[2] in {"passed", "failed", "error", "skipped"} else "error"
        detail = parts[3]
        cases.append({"name": name, "status": status, "detail": detail})
    return cases


def _write_hunit_source(spec: dict[str, Any], test: dict[str, Any]) -> tuple[Path, str, None]:
    source = test.get("source") or ""
    jt = Path(spec["work_dir"]) / "jt"
    jt.mkdir(parents=True, exist_ok=True)
    module_m = _MODULE_RE.search(_strip_hs(source))
    if module_m:
        module = module_m.group(1)
        rel = Path(*module.split("."))
        path = jt / rel.with_suffix(".hs")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path, module, None
    module = f"CornMarkTest{_hs_ident(str(test.get('id') or 'test'))}"
    path = jt / f"{module}.hs"
    path.write_text(_wrap_module_decl(module, source), encoding="utf-8")
    return path, module, None


def _run_unit_test_haskell(
    spec: dict[str, Any], test: dict[str, Any], timeout: float, max_output: int
) -> dict[str, Any]:
    _test_path, module, _ = _write_hunit_source(spec, test)
    test_id = str(test.get("id") or "test")
    runner_path = Path(spec["work_dir"]) / "jt" / f"CornMarkHUnitRunner{_hs_ident(test_id)}.hs"
    runner_path.write_text(_hunit_runner_source(module), encoding="utf-8")
    compile_name = _compile_name("hunit", test_id)
    compile_out = _compile_haskell(
        spec,
        name=compile_name,
        sources=[str(runner_path)],
        timeout=timeout,
        max_output=max_output,
    )
    if compile_out["spawn_error"] or compile_out["timed_out"] or compile_out["exit_code"] != 0:
        compile_out["cases"] = []
        compile_out["jt_source"] = test.get("source") or ""
        return compile_out
    binary = _compiled_binary(Path(spec["work_dir"]) / "jt", compile_name)
    run_out = _run(
        [str(binary)],
        stdin=None,
        cwd=Path(spec["work_dir"]),
        env=_haskell_env(spec),
        timeout=timeout,
        max_output=max_output,
    )
    run_out["cases"] = _hunit_cases(run_out["stdout"])
    run_out["jt_source"] = test.get("source") or ""
    return run_out


def _compile_cli_haskell(
    spec: dict[str, Any],
    test: dict[str, Any],
    entrypoint: str,
    timeout: float,
    max_output: int,
) -> tuple[Path | dict[str, Any] | None, str | None]:
    src_root = Path(spec["src_dir"])
    ep_path = src_root / entrypoint
    try:
        ep_text = ep_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None, "entrypoint_not_found"
    module = _module_name(_strip_hs(ep_text), ep_path)
    test_id = str(test.get("id") or "cli")
    jt = Path(spec["work_dir"]) / "jt"
    if module in (None, "Main"):
        source = str(ep_path)
    else:
        wrapper = jt / f"CornMarkCli{_hs_ident(test_id)}.hs"
        wrapper.write_text(
            f"module Main where\nimport qualified {module} as CM\nmain :: IO ()\nmain = CM.main\n",
            encoding="utf-8",
        )
        source = str(wrapper)
    compile_name = _compile_name("cli", test_id)
    out = _compile_haskell(
        spec,
        name=compile_name,
        sources=[source],
        timeout=timeout,
        max_output=max_output,
    )
    if out["spawn_error"] or out["timed_out"] or out["exit_code"] != 0:
        return out, None
    return _compiled_binary(jt, compile_name), None


def _run_cli_test_haskell(
    spec: dict[str, Any],
    test: dict[str, Any],
    timeout: float,
    max_output: int,
    entrypoint_cache: list[Any],
) -> tuple[dict[str, Any], str | None]:
    if entrypoint_cache[0] is _UNSET:
        entrypoint_cache[0] = _resolve_entrypoint_haskell(spec)
    entrypoint, err = entrypoint_cache[0]
    if err or not entrypoint:
        return {"error": err or "entrypoint_not_found", "cases": []}, None
    binary, comp_err = _compile_cli_haskell(spec, test, entrypoint, timeout, max_output)
    if comp_err:
        return {"error": comp_err, "cases": []}, entrypoint
    if binary is None:
        return {"error": "compile_error", "cases": []}, entrypoint
    if not isinstance(binary, Path):
        # Compilation failed: report each expected case as a student
        # failure carrying the compiler output rather than a harness
        # error, mirroring a runtime crash on every invocation.
        compile_out = binary
        cases_out = []
        for case in test.get("cases") or []:
            cases_out.append(
                {
                    "args": [str(a) for a in case.get("args") or []],
                    "stdin": (case.get("stdin") or "")[:2000],
                    "exit_code": compile_out.get("exit_code")
                    if compile_out.get("exit_code") is not None
                    else 1,
                    "stdout": "",
                    "stderr": (compile_out.get("stderr") or "")[-4000:],
                    "timed_out": bool(compile_out.get("timed_out")),
                    "output_exceeded": bool(compile_out.get("output_exceeded")),
                    "spawn_error": compile_out.get("spawn_error"),
                    "truncated": bool(compile_out.get("truncated")),
                }
            )
        return {"cases": cases_out, "entrypoint": entrypoint}, entrypoint
    cases_out = []
    for case_index, case in enumerate(test.get("cases") or []):
        stdin_text = case.get("stdin") or ""
        outcome = _run(
            [str(binary), *[str(a) for a in case.get("args") or []]],
            stdin=stdin_text.encode("utf-8"),
            cwd=Path(spec["work_dir"]),
            env=_haskell_env(spec),
            timeout=timeout,
            max_output=max_output,
        )
        _trace_haskell_cli(entrypoint, case, case_index, outcome)
        cases_out.append(
            {
                "args": [str(a) for a in case.get("args") or []],
                "stdin": stdin_text[:2000],
                "exit_code": outcome["exit_code"],
                "stdout": outcome["stdout"],
                "stderr": outcome["stderr"],
                "timed_out": outcome["timed_out"],
                "output_exceeded": outcome["output_exceeded"],
                "spawn_error": outcome["spawn_error"],
                "truncated": outcome["truncated"],
            }
        )
    return {"cases": cases_out, "entrypoint": entrypoint}, entrypoint


_UNSET = object()


def _literal_args(case: dict[str, Any]) -> tuple[list[Any] | None, str | None]:
    values: list[Any] = []
    for item in case.get("arguments") or []:
        source = item.get("literal", "") if isinstance(item, dict) else str(item)
        try:
            values.append(literals.literal_eval_source(source, where="argument"))
        except literals.LiteralError as exc:
            return None, str(exc)
    return values, None


def _worker_error_payload(exc_type: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"type": exc_type, "message": message[:2000]}}


def _run_function_test_haskell(
    spec: dict[str, Any],
    test: dict[str, Any],
    timeout: float,
    max_output: int,
    function_cache: dict[str, tuple[HSFunction | None, str | None]],
) -> dict[str, Any]:
    target_name = str(test.get("target_function") or "")
    if target_name not in function_cache:
        function_cache[target_name] = _discover_function_haskell(spec, target_name)
    target, disc_err = function_cache[target_name]
    if disc_err or target is None:
        return {"error": disc_err or "function_not_found", "cases": []}
    # Compile the worker once per test; case arguments travel over stdin.
    test_id = str(test.get("id") or "fn")
    jt = Path(spec["work_dir"]) / "jt"
    jt.mkdir(parents=True, exist_ok=True)
    worker_path = jt / f"CornMarkFn{_hs_ident(test_id)}.hs"
    worker_path.write_text(_worker_source_haskell(target), encoding="utf-8")
    compile_name = _compile_name("fn", test_id)
    compile_out = _compile_haskell(
        spec,
        name=compile_name,
        sources=[str(worker_path)],
        timeout=timeout,
        max_output=max_output,
        # The trusted worker imports aeson's dependency modules directly;
        # a Cabal package environment only exposes the packages it names,
        # so request the support libraries explicitly (ADR 0092).
        extra_packages=["aeson", "bytestring", "text", "vector", "scientific"],
    )
    if compile_out["spawn_error"] or compile_out["timed_out"] or compile_out["exit_code"] != 0:
        worker = _worker_error_payload(
            "CompileError", compile_out.get("stderr") or "compile failed"
        )
        cases_out = []
        for case in test.get("cases") or []:
            cases_out.append(
                {
                    "arguments": [
                        item.get("literal", "") if isinstance(item, dict) else str(item)
                        for item in case.get("arguments") or []
                    ],
                    "exit_code": 0,
                    "stdout": "",
                    "stderr": "",
                    "timed_out": False,
                    "output_exceeded": False,
                    "spawn_error": None,
                    "truncated": False,
                    "worker": worker,
                }
            )
        return {"cases": cases_out, "file": target.relpath, "target_function": target_name}
    binary = _compiled_binary(jt, compile_name)
    cases_out = []
    for case_index, case in enumerate(test.get("cases") or []):
        arg_sources = [
            item.get("literal", "") if isinstance(item, dict) else str(item)
            for item in case.get("arguments") or []
        ]
        values, lit_err = _literal_args(case)
        nonce = secrets.token_hex(16)
        outcome: dict[str, Any]
        if lit_err is not None or values is None:
            worker = _worker_error_payload("BadLiteral", lit_err or "bad argument")
            outcome = {
                "exit_code": 0,
                "stdout": "",
                "stderr": "",
                "timed_out": False,
                "output_exceeded": False,
                "spawn_error": None,
                "truncated": False,
                "marker": None,
            }
        else:
            try:
                encoded = [literals.encode_result(v) for v in values]
            except literals.UnsupportedValueError as exc:
                worker = _worker_error_payload("BadLiteral", str(exc))
                outcome = {
                    "exit_code": 0,
                    "stdout": "",
                    "stderr": "",
                    "timed_out": False,
                    "output_exceeded": False,
                    "spawn_error": None,
                    "truncated": False,
                    "marker": None,
                }
            else:
                worker_spec = json.dumps({"nonce": nonce, "arguments": encoded}).encode("utf-8")
                outcome = _run(
                    [str(binary)],
                    stdin=worker_spec,
                    cwd=Path(spec["work_dir"]),
                    env=_haskell_env(spec),
                    timeout=timeout,
                    max_output=max_output,
                    marker_prefix=_h.RESULT_MARKER + nonce + " ",
                )
                marker = outcome.get("marker")
                worker = (
                    _h._parse_worker_payload(marker)
                    if marker is not None
                    else _h._extract_worker_result_nonce(outcome["stdout"], nonce)
                )
        _trace_haskell_function(target_name, arg_sources, case_index, outcome, worker)
        cases_out.append(
            {
                "arguments": arg_sources,
                "exit_code": outcome["exit_code"],
                "stdout": outcome["stdout"],
                "stderr": outcome["stderr"],
                "timed_out": outcome["timed_out"],
                "output_exceeded": outcome["output_exceeded"],
                "spawn_error": outcome["spawn_error"],
                "truncated": outcome["truncated"],
                "worker": worker,
            }
        )
    return {"cases": cases_out, "file": target.relpath, "target_function": target_name}


# --- main entry -------------------------------------------------------------


def run(spec_path: str) -> dict[str, Any]:
    spec = _h._load_spec(spec_path)
    spec["language"] = "haskell"
    max_output = int(spec.get("max_output_bytes") or DEFAULT_MAX_OUTPUT)
    tests = spec.get("tests") or []
    resolved_requirements = _freeze_requirements_haskell(spec)

    function_cache: dict[str, tuple[HSFunction | None, str | None]] = {}
    entrypoint_cache: list[Any] = [_UNSET]
    results: list[dict[str, Any]] = []

    # Module-shadowing guard (ADR 0092): ``ghc --make`` prefers home
    # modules over package modules, so a student ``module Data.Aeson``
    # (or ``System.Exit``/``Test.HUnit.Base``) would replace trusted
    # imports and forge grading markers. Only kinds that compile
    # trusted wrappers are gated; cli output is compared service-side
    # and cannot be forged this way.
    shadowed: set[str] = set()
    if any(t.get("kind") in ("unit_test", "function") for t in tests):
        try:
            installed = _installed_module_names(spec)
            if installed is None:
                # Cannot prove student modules don't shadow trusted
                # imports — report infrastructure (refunded) rather than
                # failing the attempt as student error.
                return {
                    "ok": False,
                    "error": "module shadow check unavailable",
                    "resolved_requirements": resolved_requirements,
                    "tests": [],
                }
            shadowed = _student_module_names(Path(spec["src_dir"])) & installed
        except Exception:
            return {
                "ok": False,
                "error": "module shadow check unavailable",
                "resolved_requirements": resolved_requirements,
                "tests": [],
            }

    for test in tests:
        test_id = str(test.get("id") or "")
        kind = test.get("kind")
        timeout = float(test.get("timeout_seconds") or 60)
        base: dict[str, Any] = {"id": test_id, "kind": kind}
        try:
            if kind in ("unit_test", "function") and shadowed:
                base.update({"error": "invalid_source", "cases": []})
            elif kind == "unit_test":
                outcome = _run_unit_test_haskell(spec, test, timeout, max_output)
                _trace_haskell_unit(test_id, outcome)
                base.update(
                    {
                        "exit_code": outcome["exit_code"],
                        "stdout": outcome["stdout"],
                        "stderr": outcome["stderr"],
                        "timed_out": outcome["timed_out"],
                        "output_exceeded": outcome["output_exceeded"],
                        "spawn_error": outcome["spawn_error"],
                        "truncated": outcome["truncated"],
                        "cases": outcome.get("cases") or [],
                    }
                )
            elif kind == "cli":
                cli_result, _entry = _run_cli_test_haskell(
                    spec, test, timeout, max_output, entrypoint_cache
                )
                if cli_result.get("error"):
                    base.update({"error": cli_result["error"], "cases": []})
                    _h._trace_block(
                        f"cli test {test_id}: entrypoint discovery failed ({cli_result['error']})",
                        [],
                    )
                else:
                    base.update(
                        {
                            "cases": cli_result.get("cases") or [],
                            "entrypoint": cli_result.get("entrypoint"),
                        }
                    )
            elif kind == "function":
                fn_result = _run_function_test_haskell(
                    spec, test, timeout, max_output, function_cache
                )
                if fn_result.get("error"):
                    base.update({"error": fn_result["error"], "cases": []})
                    _h._trace_block(
                        "function test "
                        f"{test_id}: target {test.get('target_function')!r} — "
                        f"{fn_result['error']}",
                        [],
                    )
                else:
                    base.update(fn_result)
            else:
                base.update({"error": "unknown_test_kind", "cases": []})
        except Exception as exc:  # harness bug must not kill the batch
            base.update({"error": f"harness_error:{type(exc).__name__}", "cases": []})
        results.append(base)

    return {
        "ok": True,
        "resolved_requirements": resolved_requirements,
        "tests": results,
    }


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        sys.stderr.write("usage: haskell_harness.py <spec.json>\n")
        return 2
    try:
        document = run(argv[1])
    except _h.HarnessError as exc:
        sys.stderr.write(f"harness error: {exc}\n")
        return 2
    sys.stdout.write(json.dumps(document) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
