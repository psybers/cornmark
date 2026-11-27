"""Tests for the safe typed literal encoding (cornmark_runner.literals)."""

from typing import Any

import pytest

from cornmark_runner import literals


def test_round_trip_scalars() -> None:
    for value in [None, True, False, 0, -7, 2**80, 1.5, -0.25, "hello", "", b"\x00\xff"]:
        encoded = literals.encode_result(value)
        assert literals.canonical_json(encoded)
        assert literals.decode_result(encoded) == value


def test_round_trip_containers() -> None:
    value = {
        "a": [1, 2.5, "x"],
        "b": (True, None),
        "c": {1, 2, 3},
        4: b"bytes",
        "nested": {"deep": [{"k": "v"}]},
    }
    encoded = literals.encode_result(value)
    decoded = literals.decode_result(encoded)
    assert decoded["a"] == [1, 2.5, "x"]
    assert decoded["b"] == (True, None)
    assert decoded["c"] == {1, 2, 3}
    assert decoded[4] == b"bytes"


def test_dict_key_order_canonical() -> None:
    a = literals.encode_result({"x": 1, "y": 2})
    b = literals.encode_result({"y": 2, "x": 1})
    assert literals.canonical_json(a) == literals.canonical_json(b)
    assert literals.encoded_equal(a, b)


def test_set_order_canonical() -> None:
    a = literals.encode_result({3, 1, 2})
    b = literals.encode_result({1, 2, 3})
    assert literals.encoded_equal(a, b)


def test_tuple_vs_list_distinct() -> None:
    assert not literals.encoded_equal(
        literals.encode_result([1, 2]), literals.encode_result((1, 2))
    )


def test_complex_round_trip() -> None:
    value = 3 + 4j
    assert literals.decode_result(literals.encode_result(value)) == value


def test_unsupported_type_rejected() -> None:
    with pytest.raises(literals.UnsupportedValueError):
        literals.encode_result(object())
    with pytest.raises(literals.UnsupportedValueError):
        literals.encode_result(frozenset({1}))


def test_non_finite_float_rejected() -> None:
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(literals.UnsupportedValueError):
            literals.encode_result(bad)


def test_literal_eval_source() -> None:
    assert literals.literal_eval_source("[1, 'a', (2, 3)]") == [1, "a", (2, 3)]
    with pytest.raises(literals.LiteralError):
        literals.literal_eval_source("__import__('os')")
    with pytest.raises(literals.LiteralError):
        literals.literal_eval_source("1+1")


def test_decode_rejects_malformed() -> None:
    with pytest.raises(literals.LiteralError):
        literals.decode_result({"t": "evil", "v": None})
    with pytest.raises(literals.LiteralError):
        literals.decode_result({"t": "str", "v": 123})
    with pytest.raises(literals.LiteralError):
        literals.decode_result({"t": "float", "v": "nan"})
    with pytest.raises(literals.LiteralError):
        literals.decode_result("not a dict")
    with pytest.raises(literals.LiteralError):
        literals.decode_result({"t": "bytes", "v": "!!!not-b64!!!"})


def test_decode_rejects_deep_nesting() -> None:
    node: dict[str, Any] = {"t": "none", "v": None}
    for _ in range(literals.MAX_DECODE_DEPTH + 5):
        node = {"t": "list", "v": [node]}
    with pytest.raises(literals.LiteralError):
        literals.decode_result(node)


def test_decode_rejects_unhashable_structures() -> None:
    """Forged tagged docs with unhashable dict keys/set members must be
    contract errors, not ``TypeError`` crashes in the evaluator."""
    with pytest.raises(literals.LiteralError):
        literals.decode_result({"t": "dict", "v": [[{"t": "list", "v": []}, {"t": "int", "v": 1}]]})
    with pytest.raises(literals.LiteralError):
        literals.decode_result({"t": "set", "v": [[{"t": "list", "v": []}]]})
