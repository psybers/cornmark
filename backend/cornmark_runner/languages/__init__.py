"""Programming-language runtimes for the code-project runner.

The runner contract is language-agnostic: a request names a ``language``
and a ``runtime_version`` and the matching :class:`LanguageRuntime`
supplies every language-specific behaviour — archive source-file rules,
entrypoint shape, dependency (package manifest) policy, sandbox/env image
naming, install/freeze commands, and the in-sandbox harness invocation.

``python``, ``java``, ``kotlin``, ``c``, ``cpp``, ``javascript``,
``typescript``, ``haskell``, ``racket``, ``prolog``, ``go``,
``swift``, and ``rust`` are implemented; adding a language means
adding one module here and registering it — the contract, service
orchestration, and the evaluation pipeline stay unchanged.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cornmark_runner.languages.base import LanguageRuntime

DEFAULT_LANGUAGE = "python"

_REGISTRY: dict[str, LanguageRuntime] = {}


def register(runtime: LanguageRuntime) -> LanguageRuntime:
    """Register a language runtime under its ``name``."""
    existing = _REGISTRY.get(runtime.name)
    if existing is not None and existing is not runtime:
        raise ValueError(f"language {runtime.name!r} is already registered")
    _REGISTRY[runtime.name] = runtime
    return runtime


def get_language(name: str) -> LanguageRuntime:
    """Return the registered runtime for ``name``.

    Raises :class:`KeyError` for unknown languages; callers map that to
    their own contract/validation error.
    """
    return _REGISTRY[name]


def language_names() -> list[str]:
    return sorted(_REGISTRY)


def is_registered(name: str) -> bool:
    return name in _REGISTRY


# Importing the implementation modules performs registration.
from cornmark_runner.languages import c as _c  # noqa: E402
from cornmark_runner.languages import cpp as _cpp  # noqa: E402
from cornmark_runner.languages import go as _go  # noqa: E402
from cornmark_runner.languages import haskell as _haskell  # noqa: E402
from cornmark_runner.languages import java as _java  # noqa: E402
from cornmark_runner.languages import javascript as _javascript  # noqa: E402
from cornmark_runner.languages import kotlin as _kotlin  # noqa: E402
from cornmark_runner.languages import prolog as _prolog  # noqa: E402
from cornmark_runner.languages import python as _python  # noqa: E402
from cornmark_runner.languages import racket as _racket  # noqa: E402
from cornmark_runner.languages import rust as _rust  # noqa: E402
from cornmark_runner.languages import swift as _swift  # noqa: E402
from cornmark_runner.languages import typescript as _typescript  # noqa: E402

register(_python.PythonRuntime())
register(_java.JavaRuntime())
register(_kotlin.KotlinRuntime())
register(_c.CRuntime())
register(_cpp.CppRuntime())
register(_javascript.JavaScriptRuntime())
register(_typescript.TypeScriptRuntime())
register(_haskell.HaskellRuntime())
register(_racket.RacketRuntime())
register(_prolog.PrologRuntime())
register(_go.GoRuntime())
register(_swift.SwiftRuntime())
register(_rust.RustRuntime())
