"""Safe typed encoding for Python values crossing the sandbox boundary.

Student function results and author-supplied literal arguments/expected
outputs are arbitrary Python objects. They must never cross the boundary
via ``pickle`` or any untrusted deserialization. Instead every value is
encoded as a tagged JSON document::

    {"t": <type tag>, "v": <payload>}

Supported tags mirror the literal-safe type set used by authoring-side
validation (``apps.projects.case_validation``): ``none``, ``bool``,
``int``, ``float`` (finite only), ``str``, ``bytes`` (base64),
``complex`` (repr source), ``list``, ``tuple``, ``set``, and ``dict``
(items as ``[[key, value], ...]`` pairs so non-string keys survive).
Anything else raises :class:`UnsupportedValueError` — the runner reports
it as a test error rather than guessing.

Decoding is equally strict: unknown tags, malformed payloads, excessive
depth/node counts, and non-finite floats are rejected, so a compromised
sandbox cannot smuggle arbitrary objects into the evaluator.
"""

import ast
import base64
import binascii
import json
import math
from typing import Any

MAX_LITERAL_SOURCE_LENGTH = 8000
MAX_ENCODE_DEPTH = 100
MAX_ENCODE_NODES = 200_000
MAX_DECODE_DEPTH = 100
MAX_DECODE_NODES = 200_000


class LiteralError(ValueError):
    """A literal source or encoded value failed validation."""


class UnsupportedValueError(LiteralError):
    """A Python value has no safe typed encoding."""


def literal_eval_source(source: str, *, where: str = "literal") -> Any:
    """``ast.literal_eval`` with explicit bounds; never ``eval``/``pickle``."""
    if not isinstance(source, str) or not source.strip():
        raise LiteralError(f"{where}: expected a non-empty literal expression.")
    if len(source) > MAX_LITERAL_SOURCE_LENGTH:
        raise LiteralError(f"{where}: literal source is too long.")
    try:
        value = ast.literal_eval(source)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError) as exc:
        raise LiteralError(f"{where}: invalid Python literal: {exc}") from None
    _check_literal_value(value, where)
    return value


def _check_literal_value(value: Any, where: str) -> None:
    allowed = (str, bytes, int, float, complex, bool, type(None), list, tuple, dict, set)
    depth, size = _shape(value)
    if depth > MAX_ENCODE_DEPTH or size > MAX_ENCODE_NODES:
        raise LiteralError(f"{where}: literal is too large or deeply nested.")
    if isinstance(value, float) and not math.isfinite(value):
        raise LiteralError(f"{where}: non-finite numbers are not allowed.")
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, (str, bytes, int, float, bool, type(None), tuple)):
                raise LiteralError(f"{where}: dict keys must be literal-safe types.")
            _check_literal_value(key, where)
            _check_literal_value(item, where)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            _check_literal_value(item, where)
    elif not isinstance(value, allowed):
        raise UnsupportedValueError(f"{where}: unsupported literal type {type(value).__name__}.")
    try:
        if ast.literal_eval(repr(value)) != value:
            raise LiteralError(f"{where}: literal cannot be represented safely.")
    except (ValueError, SyntaxError, MemoryError, RecursionError) as exc:
        raise LiteralError(f"{where}: literal cannot be represented safely.") from exc


def _shape(value: Any) -> tuple[int, int]:
    if isinstance(value, dict):
        children = list(value.values())
    elif isinstance(value, (list, tuple, set, frozenset)):
        children = list(value)
    else:
        return 1, 1
    depth, size = 1, 0
    for child in children:
        d, s = _shape(child)
        depth = max(depth, d + 1)
        size += s
    return depth, size + 1


def encode_result(value: Any) -> dict[str, Any]:
    """Encode a Python value as a tagged JSON-safe document.

    Raises :class:`UnsupportedValueError` for values outside the
    literal-safe type set (including non-finite floats and frozensets).
    """
    return _encode(value, depth=0)


def _encode(value: Any, *, depth: int) -> dict[str, Any]:
    if depth > MAX_ENCODE_DEPTH:
        raise UnsupportedValueError("result is too deeply nested.")
    if value is None:
        return {"t": "none", "v": None}
    if isinstance(value, bool):
        return {"t": "bool", "v": value}
    if isinstance(value, int):
        return {"t": "int", "v": value}
    if isinstance(value, float):
        if not math.isfinite(value):
            raise UnsupportedValueError("result contains a non-finite float.")
        return {"t": "float", "v": value}
    if isinstance(value, str):
        return {"t": "str", "v": value}
    if isinstance(value, bytes):
        return {"t": "bytes", "v": base64.b64encode(value).decode("ascii")}
    if isinstance(value, complex):
        return {"t": "complex", "v": repr(value)}
    if isinstance(value, dict):
        items = [
            [_encode(key, depth=depth + 1), _encode(item, depth=depth + 1)]
            for key, item in value.items()
        ]
        # Canonical order so equal dicts encode identically regardless of
        # insertion order (needed for exact literal comparison).
        items.sort(key=lambda pair: json.dumps(pair[0], sort_keys=True))
        return {"t": "dict", "v": items}
    if isinstance(value, (list, tuple)):
        tag = "list" if isinstance(value, list) else "tuple"
        return {"t": tag, "v": [_encode(item, depth=depth + 1) for item in value]}
    if isinstance(value, set):
        # Deterministic order so identical sets encode identically.
        encoded = [_encode(item, depth=depth + 1) for item in value]
        encoded.sort(key=lambda item: json.dumps(item, sort_keys=True))
        return {"t": "set", "v": encoded}
    raise UnsupportedValueError(f"result type {type(value).__name__} is not supported.")


def decode_result(encoded: Any) -> Any:
    """Decode a tagged document back into a Python value.

    Strict inverse of :func:`encode_result`; raises
    :class:`LiteralError` on malformed input so a hostile sandbox cannot
    inject objects.
    """
    return _decode(encoded, depth=0)


def _decode(node: Any, *, depth: int) -> Any:
    if depth > MAX_DECODE_DEPTH or not isinstance(node, dict):
        raise LiteralError("malformed encoded value.")
    tag = node.get("t")
    payload = node.get("v")
    if tag == "none":
        return None
    if tag == "bool":
        if not isinstance(payload, bool):
            raise LiteralError("malformed bool payload.")
        return payload
    if tag == "int":
        if isinstance(payload, bool) or not isinstance(payload, int):
            raise LiteralError("malformed int payload.")
        return payload
    if tag == "float":
        if isinstance(payload, bool) or not isinstance(payload, (int, float)):
            raise LiteralError("malformed float payload.")
        value = float(payload)
        if not math.isfinite(value):
            raise LiteralError("non-finite float in encoded value.")
        return value
    if tag == "str":
        if not isinstance(payload, str):
            raise LiteralError("malformed str payload.")
        return payload
    if tag == "bytes":
        if not isinstance(payload, str):
            raise LiteralError("malformed bytes payload.")
        try:
            return base64.b64decode(payload, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise LiteralError("malformed bytes payload.") from exc
    if tag == "complex":
        if not isinstance(payload, str):
            raise LiteralError("malformed complex payload.")
        try:
            value = ast.literal_eval(payload)
        except (ValueError, SyntaxError, MemoryError, RecursionError) as exc:
            raise LiteralError("malformed complex payload.") from exc
        if not isinstance(value, complex):
            raise LiteralError("malformed complex payload.")
        return value
    if tag in ("list", "tuple", "set"):
        if not isinstance(payload, list):
            raise LiteralError(f"malformed {tag} payload.")
        items = [_decode(item, depth=depth + 1) for item in payload]
        if tag == "list":
            return items
        if tag == "tuple":
            return tuple(items)
        try:
            return set(items)
        except TypeError as exc:
            raise LiteralError("malformed set payload.") from exc
    if tag == "dict":
        if not isinstance(payload, list):
            raise LiteralError("malformed dict payload.")
        result: dict[Any, Any] = {}
        for pair in payload:
            if not isinstance(pair, list) or len(pair) != 2:
                raise LiteralError("malformed dict payload.")
            key = _decode(pair[0], depth=depth + 1)
            item = _decode(pair[1], depth=depth + 1)
            try:
                result[key] = item
            except TypeError as exc:
                # A hostile sandbox can forge unhashable decoded keys
                # (e.g. a ``list`` tag); that must be a contract error,
                # not an evaluator crash.
                raise LiteralError("malformed dict payload.") from exc
        return result
    raise LiteralError(f"unknown encoded value tag {tag!r}.")


def canonical_json(value: Any) -> str:
    """Deterministic JSON rendering used to compare encoded values."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def encoded_equal(left: Any, right: Any) -> bool:
    """Compare two *encoded* tagged documents for equality."""
    return canonical_json(left) == canonical_json(right)


def decode_node_count(node: Any) -> int:
    """Count nodes in a decoded JSON document (bounded walk)."""
    count = 0
    stack = [node]
    while stack:
        item = stack.pop()
        count += 1
        if count > MAX_DECODE_NODES:
            raise LiteralError("encoded value is too large.")
        if isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return count
