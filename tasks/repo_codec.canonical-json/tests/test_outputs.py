import math

import pytest

from canon_codec import CanonicalJSONError, content_digest, dumps_canonical


def test_compact_sorted_unicode():
    obj = {"b": 1, "a": {"é": True, "z": False, "α": None}}
    assert dumps_canonical(obj) == '{"a":{"z":false,"é":true,"α":null},"b":1}'


def test_signed_zero_and_integral_floats():
    assert dumps_canonical({"neg_zero": -0.0, "whole": 42.0, "neg": -5.0, "frac": 1.25}) == (
        '{"frac":1.25,"neg":-5,"neg_zero":0,"whole":42}'
    )
    assert content_digest({"x": 1}) == content_digest({"x": 1.0})
    assert content_digest({"x": 0}) == content_digest({"x": -0.0})


def test_non_finite_floats_rejected():
    for bad in (math.nan, math.inf, -math.inf):
        with pytest.raises(CanonicalJSONError):
            dumps_canonical({"v": bad})


def test_non_string_dict_keys_rejected():
    with pytest.raises(CanonicalJSONError):
        dumps_canonical({1: "one"})
    with pytest.raises(CanonicalJSONError):
        dumps_canonical({"nested": {True: "yes"}})


def test_nested_digest_invariance():
    a = {"k2": [1.0, -0.0, {"b": "café", "a": 2}], "k1": True}
    b = {"k1": True, "k2": [1, 0, {"a": 2.0, "b": "café"}]}
    assert dumps_canonical(a) == dumps_canonical(b)
    assert content_digest(a) == content_digest(b)
